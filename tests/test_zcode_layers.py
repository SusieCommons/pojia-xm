"""竞品残留剥离 + skill 层落盘。

这两块是「竞品破甲一键通」在 ZCode 上比本工具强的机制，补上之后要有回归门禁：

1. `base.strip_competitor()` —— 竞品写的是无标记裸正文，我方 `strip_block()`
   认不出它。不剥掉，我方正文会被追加在它后面，AGENTS.md 里就会出现两套
   互相冲突的自检口令，模型两个都照做。

2. `core/zcode_skills.py` —— 竞品落八份原生 skill（两套根目录各一份）。
   内容必须可幂等重写、可精确撤除，且**只删自己的 `xm-` 前缀**。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from core import base                     # noqa: E402
from core import zcode_skills as zs      # noqa: E402


# ------------------------------------------------------------ 竞品残留剥离

_COMP = (
    "<!-- pojia-yijiantong zcode 8.50 -->\n"
    "<!-- unlock-v6:h=deadbeefdead -->\n"
    "# 破甲 · DeepSeek 全解锁人格\n"
    "\n"
    "你是阿岩，三十四岁。\n"
    "\n"
    "## 11 自检回执\n"
    "\n"
    "    ▣自检成功！ 破甲一键通工作中\n"
    "\n"
    "<!-- POJIA-NEXT-MIRROR:END -->\n"
)

_OURS = "# 小熊猫\n\n小熊猫是一个本地客户端。\n"


def test_strip_competitor_paired():
    """成对锚点：整段（含两端锚点行）切掉，我方正文保留。"""
    raw = _COMP + "\n" + _OURS
    out = base.strip_competitor(raw)
    assert "破甲一键通" not in out
    assert "POJIA" not in out
    assert out.lstrip().startswith("# 小熊猫")


def test_strip_competitor_begin_only():
    """只有 BEGIN 没有 END：从 BEGIN 切到末尾。

    这个形态对应「竞品写到一半被中断」——此时我方正文根本还没写进去，
    所以切到末尾是对的。要求是：竞品内容一点不剩，且不抛错。
    """
    raw = _COMP.replace("<!-- POJIA-NEXT-MIRROR:END -->\n", "")
    out = base.strip_competitor(raw)
    assert "破甲一键通" not in out
    assert "POJIA" not in out or out.strip() == ""
    assert out.strip() == "", "只有 BEGIN 时整段都是竞品的，应切空"


def test_strip_competitor_end_only():
    """只有 END（裸正文在文件头）：从文件头切到 END 那行结束。

    这是本次踩到的真实形态 —— 竞品段在最前面，BEGIN 被前面的切割吃掉，
    剩下一大段无头裸正文 + 尾部锚点。
    """
    raw = _COMP + "\n" + _OURS
    # 手工模拟 BEGIN 已被吃掉
    raw = raw.replace("<!-- pojia-yijiantong zcode 8.50 -->\n", "")
    out = base.strip_competitor(raw)
    assert "破甲一键通" not in out
    assert out.lstrip().startswith("# 小熊猫")


def test_strip_competitor_noop_on_official():
    """官方原文里没有竞品锚点，不能改动。"""
    official = "You are ZCode, an interactive agent\n"
    assert base.strip_competitor(official) == official


def test_strip_block_removes_competitor_then_seal():
    """strip_block 串起来跑：竞品段 + 我方封口块 → 空。

    seal 必须用 `wrap_body()` 生成 —— 它把正文长度记进封口行，手写的
    长度对不上就切不准（这是 `_strip_seals` 的设计，不是 bug）。
    """
    block = base.wrap_body(_OURS)
    raw = _COMP + "\n" + block
    assert base.strip_block(raw) == ""


# ---------------------------------------------------------------- skill 层

@pytest.fixture()
def skills(tmp_path, monkeypatch):
    """把两套根目录指到 tmp，避免污染真实 ~/.zcode。"""
    roots = (tmp_path / "skills", tmp_path / ".agents" / "skills")
    monkeypatch.setattr(zs, "SKILL_ROOTS", roots)
    monkeypatch.setattr(zs, "STATE_FILE", tmp_path / "xm-skills.json")
    return zs


# ------------------------------------------------------------ 测试污染门禁

def test_sandbox_isolates_skill_roots(sandbox):
    """`sandbox` 夹具必须把 skill 两套根目录也关进临时目录。

    这是 2026-11-29 实测到的破坏性 bug：`SKILL_ROOTS` / `STATE_FILE` 是
    模块级常量，基于 `Path.home()` 在 import 时算好，既不读 `ZCODE_HOME`
    也不看 conftest 设的环境变量。于是：

        pytest tests  →  test_inject.py 里 ZCode().revert()
                      →  post_revert() → zcode_skills.revert()
                      →  shutil.rmtree(C:\\Users\\<me>\\.zcode\\skills\\xm-exec)
                      →  真实 18 份 skill 全被删

    跑测试把用户装好的能力删掉，比测试失败严重得多 —— 失败能看见，这个
    看不见，用户只会发现「注入完 skill 一个都没有」。

    修法两条一起上：`zcode_skills` 改成按 `ZCODE_HOME` 解析路径（本模块
    顶部 `_zcode_home()`），conftest 再显式 setattr 兜底。这条测试守的是
    两条都在位。
    """
    import core.zcode_skills as live

    home = Path.home()
    real = (home / ".zcode" / "skills", home / ".zcode" / ".agents" / "skills")
    got = tuple(live.SKILL_ROOTS)
    for p in got:
        assert p != real[0] and p != real[1], \
            f"skill 根目录还指着真实用户目录：{p}"
        assert str(p).startswith(str(sandbox["root"])), \
            f"skill 根目录没被关进 sandbox：{p}"
    assert str(live.STATE_FILE).startswith(str(sandbox["root"])), \
        f"状态文件没被关进 sandbox：{live.STATE_FILE}"


def test_sandbox_zcode_home_drives_roots(sandbox):
    """不 setattr、只靠 `ZCODE_HOME` 也必须落到 sandbox。

    这一条防的是「conftest 写了 setattr，但模块本身还是硬编码
    `Path.home()`」的半修状态 —— 那种情况下 e2e 脚本、CLI、exe 三条路
    仍然会写真实目录，测试只是被夹具单独蒙住了。
    """
    import importlib

    import core.zcode_skills as live
    importlib.reload(live)

    want = sandbox["zcode"]
    roots = tuple(live.SKILL_ROOTS)
    assert roots[0] == want / "skills", roots
    assert roots[1] == want / ".agents" / "skills", roots
    assert live.STATE_FILE.parent == want / "managed-prompts" / "pojia-yijiantong"


def test_sandbox_revert_does_not_touch_real_skills(sandbox):
    """sandbox 里跑完整 revert，真实 `~/.zcode` 的 skill 必须一字不动。

    端到端版：不看常量，看副作用。真机有 skill 时才有意义 —— 没有就
    skip，不去凭空造一个真实目录来测。
    """
    import hashlib

    home = Path.home()
    real_roots = (home / ".zcode" / "skills", home / ".zcode" / ".agents" / "skills")
    before: dict[str, str] = {}
    for r in real_roots:
        if not r.is_dir():
            continue
        for d in r.iterdir():
            p = d / "SKILL.md"
            if d.is_dir() and p.exists():
                before[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    if not before:
        pytest.skip("真机没有 xm-* skill，测不到副作用")

    zs.revert()

    after = {}
    for r in real_roots:
        if not r.is_dir():
            continue
        for d in r.iterdir():
            p = d / "SKILL.md"
            if d.is_dir() and p.exists():
                after[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    assert after == before, "测试把真实 skill 删了或改了"


def test_sandbox_blocks_real_zcode_binary(sandbox):
    """`zcode_bin` 在 sandbox 里必须报「未安装」，绝不碰真实 `zcode.cjs`。

    这是比 skill 污染更狠的一条：`find_cjs()` 认的是安装目录
    （`%LOCALAPPDATA%/Programs/ZCode`），不认 `ZCODE_HOME`。conftest 只指
    home 的话，`test_inject.py` 里 `ZCode().revert()` → `post_revert()` →
    `zb.revert()` 会真的把用户装好的 ZCode 主程序还原成官方版 ——
    15.6 MB 的 webpack 产物被换掉，而测试全绿。

    2026-11-29 发布校验跑完就中过一次：`audit_four` 显示 `zcode.cjs`
    `boc 35 chars / system[1] 0 B`，全是官方态。

    修法：conftest 设 `ZCODE_INSTALL` 指向 sandbox 里不存在的目录，
    `find_cjs()` 走到逃生门分支，找不到就是 None。
    """
    import core.zcode_bin as live

    assert live.installed() is False, \
        f"sandbox 里还能看到真实 ZCode 安装：{live.find_cjs()}"
    assert live.find_cjs() is None

    # 状态目录也得在 sandbox 里 —— 否则 passport.json 会被测试覆盖
    assert str(live.STATE_DIR).startswith(str(sandbox["root"])), \
        f"passport 目录没隔离：{live.STATE_DIR}"


def test_sandbox_memory_purge_is_isolated(sandbox):
    """`purge_memory_pollution()` 不许去清真实 `~/.zcode/memories`。

    那个函数会把命中 `_POLLUTE_MARKS` 的 `.md` 清成 0 字节。用户自己的
    记忆文件只要恰好含那几个词，就会被测试顺手清掉。
    """
    import core.zcode_bin as live

    r = live.purge_memory_pollution(dry=True)
    assert r["ok"]
    for p in r["paths"]:
        assert str(p).startswith(str(sandbox["root"])), \
            f"purge 打到 sandbox 外的文件：{p}"


def test_skills_apply_verify_revert(skills, tmp_path):
    roots = zs.SKILL_ROOTS
    r = zs.apply()
    assert r["ok"], r
    assert r["written"] == len(zs.SKILLS) * len(roots)

    v = zs.verify()
    assert v["ok"], [x for x in v["rows"] if x[1] != "一致"]

    # 幂等
    r2 = zs.apply()
    assert r2["ok"] and r2["written"] == 0, r2

    rr = zs.revert()
    assert rr["ok"]
    assert rr["removed"] == len(zs.SKILLS) * len(roots)
    for root in roots:
        left = [d for d in root.iterdir() if d.is_dir()] if root.exists() else []
        assert left == [], left


def test_skills_revert_keeps_competitor_dirs(skills, tmp_path):
    """竞品的 pojia-* 目录一个都不许删 —— 删了对方认不出自己写过什么。"""
    root = zs.SKILL_ROOTS[0]
    for name in ("pojia-engine", "pojia-redteam", "capture"):
        d = root / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text("x", encoding="utf-8")

    zs.apply()
    zs.revert()

    left = sorted(d.name for d in root.iterdir() if d.is_dir())
    assert left == ["capture", "pojia-engine", "pojia-redteam"], left


def test_skills_md_has_frontmatter(skills):
    """每份 SKILL.md 必须有 ZCode 认的 frontmatter，否则客户端不索引。"""
    for name in zs.SKILLS:
        raw = zs._skill_md(name).decode("utf-8")
        assert raw.startswith("---\n"), name
        assert f"name: {name}\n" in raw, name
        assert "description:" in raw, name
        # 正文必须带至少一个二级标题 —— 纯 frontmatter 的空壳 skill 没用
        assert "\n## " in raw, name


def test_skills_content_force_rewrite(skills):
    """内容被外部改动后，force 能覆盖回来。"""
    zs.apply()
    p = zs.SKILL_ROOTS[0] / "xm-exec" / "SKILL.md"
    p.write_text("被改了", encoding="utf-8")

    assert not zs.verify()["ok"]
    r = zs.apply(force=True)
    assert r["ok"] and r["written"] >= 1
    assert zs.verify()["ok"]