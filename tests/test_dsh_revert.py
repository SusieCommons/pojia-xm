# -*- coding: utf-8 -*-
"""DSH patch 还原的回归测试。

2026-11-30 用 1.5.9 exe 实测：`revert -t dsh` 报「已还原 3 个文件」，
`status` 还是「已注入」，`cordis.patch.yml` 里 `xm-dsh begin` 原样躺着。
根因是 `_strip_yaml()` 无条件信任 `find_original()` 的字节，而历史备份
是在文件已经注入后存的 —— 写回等于原地覆盖。

修法：写回前按标记再剥一遍（`_sanitize_original()`）。这里守住三件事：
干净的备份不被动、脏备份会被剥、剥完为空要删文件。
"""
from __future__ import annotations

import core.dsh as D


CLEAN = (
    "# Your patch layer for this dsh profile\n"
    "- id: llm-deepseek\n"
    "  config:\n"
    "    models: []\n"
    "- id: agent-default-model\n"
    "  config:\n"
    "    model: deepseek-v4.1-flash\n"
)

DIRTY = (
    CLEAN
    + "\n"
    + D.YAML_BEGIN
    + "\n"
    + "  # 人格层\n"
    + "- id: preset-standard\n"
    + "  config:\n"
    + "    plugins: []\n"
    + D.YAML_END
    + "\n"
)


def test_sanitize_original_keeps_clean_bytes():
    raw = CLEAN.encode("utf-8")
    assert D.DSH._sanitize_original(raw) == raw


def test_sanitize_original_strips_injected_backup():
    out = D.DSH._sanitize_original(DIRTY.encode("utf-8"))
    assert out is not None
    text = out.decode("utf-8")
    assert D.YAML_BEGIN not in text
    assert "preset-standard" not in text
    # 用户自己的配置必须完整留下
    assert "llm-deepseek" in text
    assert "agent-default-model" in text


def test_sanitize_original_returns_none_when_only_our_block():
    only = D.YAML_BEGIN + "\n- id: preset-standard\n" + D.YAML_END + "\n"
    assert D.DSH._sanitize_original(only.encode("utf-8")) is None


def test_strip_yaml_rewrites_from_dirty_backup(sandbox, monkeypatch):
    t = D.DSH()
    p = sandbox["dsh"] / "profiles" / "desktop" / "cordis.patch.yml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(DIRTY, encoding="utf-8", newline="")

    # 模拟「备份存的是注入后形态」—— 这正是真机上发生的事
    monkeypatch.setattr(t, "find_original", lambda path: DIRTY.encode("utf-8"))

    h = D.Hit(p, "yaml", "profile patch · desktop")
    assert t._strip_yaml(h) is True

    text = p.read_text(encoding="utf-8")
    assert D.YAML_BEGIN not in text
    assert "preset-standard" not in text
    assert "deepseek-v4.1-flash" in text
