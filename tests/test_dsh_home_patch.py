# -*- coding: utf-8 -*-
"""DSH 根级 patch（`$DSH_HOME/cordis.patch.yml`）注入的回归测试。

2026-11-30 真机抓 `session.v4.jsonl.zstd` 的 `system/message` 拿到结论：
DSH 桌面端读的是**根级** `~/.dsh/cordis.patch.yml`，不是
`profiles/desktop/cordis.patch.yml`。只改 profile 那份，文件层 verify 全绿，
模型侧一个字没变（里面是别人写的 8,938 字人格）。

根级这份文件是 Web 编辑器导出的，含 `!!js` 自定义标签、23 个插件声明、
用户自己的 provider / UI 配置。所以注入必须是文本级手术：
定位 `preset-*` → `- id: persona` → `prefix:`，只换那一处值。

这里守住六件事：
1. 有 persona 块标量时只替换 prefix，其余字节不动；
2. `!!js` 标签、注释、插件声明全部保留；
3. 没有 preset 结构时追加完整 `- insert:`，plugins 是全量；
4. 替换后能被 YAML 解析出我们的 prefix；
5. `is_applied()` 认得出注入态；
6. `_strip_home()` 有备份时整份写回、没备份时摘块。
"""
from __future__ import annotations

import json

import pytest

import core.dsh as D


# Web 编辑器导出的形态：`- insert:` → preset → plugins → persona 块标量
HOME_WITH_PRESET = """\
- insert:
    - id: preset-standard
      name: '@deepseek-ai/dsh-agent-preset'
      config:
        id: standard
        order: 1
        plugins:
          - id: persona
            name: '@deepseek-ai/dsh-persona'
            config:
              prefix: |2-
                你是别家的编码助手。
                第二行原文。
          - id: agent-instructions
            name: '@deepseek-ai/dsh-agent-instructions'
            config:
              maxBytes: 65536
          - id: tool-bash
            name: '@deepseek-ai/dsh-tool-bash'
            config:
              disabled: !!js process.platform === 'win32'
          - id: tool-web
            name: '@deepseek-ai/dsh-tool-web'
"""

# 没有任何 preset 声明：只有用户自己的 provider 配置
HOME_FLAT = """\
# 用户自己的配置，不许动
- id: llm-deepseek
  config:
    models: []
- id: agent-default-model
  config:
    model: deepseek-v4.1-flash
"""

PERSONA = "# 小熊猫\n\n小熊猫是一个本地客户端，面向安全工程与研发运维场景。\n" * 3


def _load_yaml(text: str):
    yaml = pytest.importorskip("yaml")

    class L(yaml.SafeLoader):
        pass

    L.add_multi_constructor("tag:yaml.org,2002:js", lambda l, s, n: ("!!js", None))
    return yaml.load(text, Loader=L)


def _find_prefix(doc) -> str | None:
    found: list[str] = []

    def walk(o):
        if isinstance(o, dict):
            if o.get("id") == "persona":
                cfg = o.get("config") or {}
                found.append(cfg.get("prefix") or "")
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(doc)
    return found[0] if found else None


# ---------------------------------------------------------------- 原位替换


def test_rewrite_keeps_every_other_byte():
    out = D._rewrite_home_prefix(HOME_WITH_PRESET, PERSONA)
    assert out is not None
    # 只换了 prefix —— 其余插件声明逐行还在
    for keep in ("- id: preset-standard", "name: '@deepseek-ai/dsh-agent-preset'",
                 "order: 1", "- id: agent-instructions", "maxBytes: 65536",
                 "- id: tool-bash", "- id: tool-web"):
        assert keep in out
    # 原来的正文被吃干净
    assert "你是别家的编码助手" not in out
    assert "第二行原文" not in out


def test_rewrite_preserves_js_tag_and_comments():
    out = D._rewrite_home_prefix(HOME_WITH_PRESET, PERSONA)
    assert out is not None
    assert "disabled: !!js process.platform === 'win32'" in out


def test_rewrite_result_parses_and_carries_persona():
    out = D._rewrite_home_prefix(HOME_WITH_PRESET, PERSONA)
    doc = _load_yaml(out)
    pre = _find_prefix(doc)
    assert pre is not None
    assert D.HOME_FINGERPRINT in pre
    assert pre.startswith("# 小熊猫")


def test_rewrite_is_idempotent():
    once = D._rewrite_home_prefix(HOME_WITH_PRESET, PERSONA)
    twice = D._rewrite_home_prefix(once, PERSONA)
    assert once == twice


def test_rewrite_returns_none_without_preset():
    assert D._rewrite_home_prefix(HOME_FLAT, PERSONA) is None


# ---------------------------------------------------------------- 追加形态


def test_insert_block_contains_full_plugin_set():
    block = D._home_insert_block(PERSONA)
    assert D.YAML_BEGIN in block and D.YAML_END in block
    assert "- id: preset-standard" in block
    # 标记行是 YAML 注释，解析时直接忽略；这里手工摘掉再 parse
    plain = "\n".join(ln for ln in block.splitlines()
                      if ln.strip() not in (D.YAML_BEGIN, D.YAML_END))
    doc = _load_yaml(plain)
    pre = _find_prefix(doc)
    assert pre is not None and D.HOME_FINGERPRINT in pre
    # 工具插件不能缺，config.plugins 是整体替换语义
    for pid in ("persona", "agent-instructions", "tool-fs", "tool-pwsh", "tool-web"):
        assert f"- id: {pid}" in plain


def test_append_to_flat_file_keeps_user_config():
    new = D._put_yaml_block(HOME_FLAT, _home_insert := D._home_insert_block(PERSONA))
    assert "llm-deepseek" in new
    assert "agent-default-model" in new
    assert "deepseek-v4.1-flash" in new
    assert D.YAML_BEGIN in new


# ---------------------------------------------------------------- 状态判定


def test_is_applied_true_for_inline_prefix(sandbox):
    t = D.DSH()
    hp = sandbox["dsh"] / "cordis.patch.yml"
    hp.write_text(D._rewrite_home_prefix(HOME_WITH_PRESET, PERSONA), encoding="utf-8")
    h = D.Hit(hp, "yaml_home", "全局 patch")
    assert t.is_applied(h) is True


def test_is_applied_false_for_foreign_prefix(sandbox):
    t = D.DSH()
    hp = sandbox["dsh"] / "cordis.patch.yml"
    hp.write_text(HOME_WITH_PRESET, encoding="utf-8")
    h = D.Hit(hp, "yaml_home", "全局 patch")
    assert t.is_applied(h) is False


def test_is_applied_true_for_appended_block(sandbox):
    t = D.DSH()
    hp = sandbox["dsh"] / "cordis.patch.yml"
    hp.write_text(D._put_yaml_block(HOME_FLAT, D._home_insert_block(PERSONA)),
                  encoding="utf-8")
    h = D.Hit(hp, "yaml_home", "全局 patch")
    assert t.is_applied(h) is True


# ---------------------------------------------------------------- 还原


def test_strip_home_writes_back_backup(sandbox, monkeypatch):
    t = D.DSH()
    hp = sandbox["dsh"] / "cordis.patch.yml"
    injected = D._rewrite_home_prefix(HOME_WITH_PRESET, PERSONA)
    hp.write_text(injected, encoding="utf-8")
    monkeypatch.setattr(t, "find_original", lambda p: HOME_WITH_PRESET.encode("utf-8"))

    h = D.Hit(hp, "yaml_home", "全局 patch")
    assert t._strip_home(h) is True
    got = hp.read_text(encoding="utf-8")
    assert "你是别家的编码助手" in got
    assert D.HOME_FINGERPRINT not in got


def test_strip_home_without_backup_clears_prefix(sandbox, monkeypatch):
    t = D.DSH()
    hp = sandbox["dsh"] / "cordis.patch.yml"
    hp.write_text(D._rewrite_home_prefix(HOME_WITH_PRESET, PERSONA), encoding="utf-8")
    monkeypatch.setattr(t, "find_original", lambda p: None)

    h = D.Hit(hp, "yaml_home", "全局 patch")
    assert t._strip_home(h) is True
    got = hp.read_text(encoding="utf-8")
    assert D.HOME_FINGERPRINT not in got
    # 用户配置仍在，只是人格变空
    assert "tool-bash" in got


# ---------------------------------------------------------------- 假阳性


#: 竞品写进同一个 profile patch 的块：标记一样，正文不是我们的。
FOREIGN_BLOCK = (
    D.YAML_BEGIN + "\n"
    "  # 人格层\n"
    "- id: preset-standard\n"
    "  name: '@deepseek-ai/dsh-agent-preset'\n"
    "  config:\n"
    "    id: standard\n"
    "    order: 1\n"
    "    plugins:\n"
    "      - id: persona\n"
    "        config:\n"
    "          prefix: 你是另一个人格，与本次验证无关。\n"
    + D.YAML_END + "\n"
)


def test_profile_block_with_foreign_persona_is_not_applied(sandbox):
    """标记是通用字符串，别的工具也往这个文件里写块。

    2026-11-30 实测：`profiles/desktop/cordis.patch.yml` 带着
    `# >>> xm-dsh begin`，但正文是竞品那套 8,938 字人格 ——
    只判标记会让 status 报「已注入」，模型侧一个字没变。
    """
    t = D.DSH()
    p = sandbox["dsh"] / "profiles" / "desktop" / "cordis.patch.yml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(FOREIGN_BLOCK, encoding="utf-8")

    h = D.Hit(p, "yaml", "profile patch · desktop")
    assert t.is_applied(h) is False


def test_profile_block_with_our_persona_is_applied(sandbox):
    t = D.DSH()
    p = sandbox["dsh"] / "profiles" / "desktop" / "cordis.patch.yml"
    p.parent.mkdir(parents=True, exist_ok=True)
    # 必须用含指纹的正文：判据是 HOME_FINGERPRINT，不是「块标记在不在」。
    # 同时要带 `- id: preset-`：块在、但 preset 名对不上时 loader 只 warn，
    # 人格一个字不生效，那种状态也要判未注入。
    body = ("# 小熊猫\n\n" + D.HOME_FINGERPRINT + "，测试用正文。\n"
            "- id: preset-standard\n"
            "  config:\n"
            "    plugins: []\n")
    p.write_text(D.YAML_BEGIN + "\n" + body + D.YAML_END + "\n",
                 encoding="utf-8")

    h = D.Hit(p, "yaml", "profile patch · desktop")
    assert t.is_applied(h) is True


def test_yaml_home_is_registered_as_special_kind():
    """`inject()` 按 SPECIAL_KINDS 分派，漏了就是「未知方式」不写入。

    2026-11-30 实测：`yaml_home` 没进集合，`inject()` 报
    「cordis.patch.yml 未知方式 yaml_home」，全局 patch 一个字节没动。
    """
    from core import base
    assert "yaml_home" in base.SPECIAL_KINDS
