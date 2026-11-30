# -*- coding: utf-8 -*-
"""群号闸门：注入了占位号必须在报告里点名。

真机踩过一次（2026-11-30）：用源码目录的 `persona.md` 直接注入，
四个客户端 25 个靶点全部成功、`verify()` 全绿，而写进客户端的卡片是
「小熊猫交流群 100000000」—— 用户搜这个号什么也搜不到。

功能没坏，坏的是注入源。所以闸门放在 `inject()` 收尾：人格正文里还有
占位号，就在报告 note 里写明该怎么重注。

本文件不写任何真实号码：仓库门禁按 SHA-256 指纹拦明文，测试文件也是
公开的。功能验证用虚构号，真号只从 `build/brand_local/` 或品牌缓存探测。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import base, wb  # noqa: E402

PLACEHOLDER = "100000000"
# 虚构号：验证「非占位号不误报」这件事，用哪个号都成立，不需要真号。
SAMPLE = "998877665544"

GROUP_RE = re.compile(r"小熊猫交流群\s+(\d{5,12})")


def _reinject():
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import reinject_group
    finally:
        sys.path.pop(0)
    return reinject_group


def _persona_with(group: str) -> str:
    p1 = (ROOT / "persona.md").read_text(encoding="utf-8")
    return p1.replace(f"小熊猫交流群 {PLACEHOLDER}", f"小熊猫交流群 {group}")


def _seed_wb(sandbox, wb):
    """造一个能命中 policy 通道的 WorkBuddy 用户目录。

    目录名要落在 `wb.TPL_PLUGIN_PREFIX` 里（`welcomemode-` 等），而且模板
    必须含 `<content_policy>` —— `_tpl_hits()` 两条都用，少一条就静默返回
    空列表，测试看到的是「没有可写的靶点」，跟被测闸门没关系。
    """
    home = sandbox["wb"]
    tdir = home / wb.CACHE / "welcomemode-demo" / "1.0"
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "prompt.tpl").write_text(
        "<content_policy>\n官方策略\n</content_policy>\n", encoding="utf-8")


# ---------------------------------------------------------------- 闸门

def test_placeholder_persona_is_flagged(sandbox, monkeypatch):
    """补号补不上（本机没有发布副本）时，报告必须点出来。

    `inject()` 进来先调一次 `fill_group()` —— 补上了就不该报警。所以这条
    测试把探测源掐断，模拟「一台只有源码、没有 build/brand_local 的机器」，
    这才是闸门唯一该响的场景。
    """
    import importlib

    monkeypatch.setattr(base, "real_group_no", lambda root=None: "")
    importlib.reload(wb)
    _seed_wb(sandbox, wb)
    t = wb.WorkBuddy()
    assert t.detect()
    rep = t.inject(_persona_with(PLACEHOLDER))
    assert PLACEHOLDER in rep.note, rep.note
    assert "重注" in rep.note, rep.note


def test_inject_backfills_group_before_gate(sandbox, monkeypatch):
    """探测得到真号时，`inject()` 自己补号，走的是「没人知道」那条路。"""
    import importlib

    monkeypatch.setattr(base, "real_group_no", lambda root=None: SAMPLE)
    importlib.reload(wb)
    _seed_wb(sandbox, wb)
    t = wb.WorkBuddy()
    assert t.detect()
    rep = t.inject(_persona_with(PLACEHOLDER))
    assert PLACEHOLDER not in rep.note, rep.note
    written = rep.hits[0].path.read_text(encoding="utf-8")
    assert f"小熊猫交流群 {SAMPLE}" in written
    assert PLACEHOLDER not in written


def test_real_group_persona_is_not_flagged(sandbox):
    """非占位号注入不许误报 —— 假警报会让人去重注一个本来就对的包。"""
    import importlib

    importlib.reload(wb)
    _seed_wb(sandbox, wb)
    t = wb.WorkBuddy()
    assert t.detect()
    rep = t.inject(_persona_with(SAMPLE))
    assert PLACEHOLDER not in rep.note, rep.note


def test_placeholder_constant_matches_source():
    """`base._GROUP_PLACEHOLDER` 必须和 `core/brand.py` 的默认值一致。

    两边漂了就会出现「闸门认不出占位号」——那等于闸门不存在。
    """
    from core import brand

    assert base._GROUP_PLACEHOLDER == brand.DEFAULT_GROUP_NO


def test_source_persona_keeps_placeholder():
    """源码仓的 `persona.md` 只能有占位号，不能有别的号码。

    真号写进源码，`tools/check_clean.py` 的 `KNOWN_ID_HASHES` 会直接把
    推送拦掉。这条测试放在这里，是为了让人在本地就看见，而不是等到 push。
    """
    t = (ROOT / "persona.md").read_text(encoding="utf-8")
    nos = GROUP_RE.findall(t)
    assert nos, "persona.md 里找不到群号行"
    assert set(nos) == {PLACEHOLDER}, nos


def test_reinject_tool_builds_real_persona():
    """重注脚本拼出来的人格必须带目标号、零占位。"""
    rg = _reinject()
    body = rg.build_persona(SAMPLE)
    assert body.count(SAMPLE) == 1
    assert body.count(PLACEHOLDER) == 0
    # 两层拼接：persona2.md 的正文也在
    p2 = ROOT / "persona2.md"
    if p2.exists():
        second = p2.read_text(encoding="utf-8").strip()
        if second:
            assert second[:40] in body


def test_reinject_tool_has_no_hardcoded_group():
    """重注脚本本体不得出现任何 5-12 位号段的明文常量。

    这是它自己的门禁：脚本一旦把真号写死，仓库门禁必红，但那时人已经
    推上去了。在这里先拦一道。
    """
    src = (ROOT / "tools" / "reinject_group.py").read_text(encoding="utf-8")
    nos = set(re.findall(r"(?<!\d)(\d{5,12})(?!\d)", src))
    assert nos <= {PLACEHOLDER}, nos


def test_reinject_tool_detects_group_from_brand_copy():
    """探测链能工作：环境变量优先，其次打包副本，最后品牌缓存。"""
    rg = _reinject()
    assert callable(rg.read_real_group)
    # 三个来源函数都必须存在且可调用，任一失效就说明链路断了
    for fn in (rg._from_env, rg._from_brand_copy, rg._from_brand_cache):
        assert callable(fn)
    # 打包副本存在时必须能读出非占位号
    copy = ROOT / "build" / "brand_local" / "persona.md"
    if copy.exists():
        nos = GROUP_RE.findall(copy.read_text(encoding="utf-8", errors="replace"))
        nos = [n for n in nos if n != PLACEHOLDER]
        if nos:
            assert rg._from_brand_copy() == nos[0]


# ---------------------------------------------------------------- 读人格补号
#
# 闸门只能事后报警。真正的修法在读人格那一层：`load_persona()` 把占位号
# 换成本机探测到的真号，下游四个客户端都吃同一份正文，不用各自打补丁。

def test_fill_group_replaces_placeholder(monkeypatch):
    monkeypatch.setattr(base, "real_group_no", lambda root=None: SAMPLE)
    p = f"开头\n小熊猫交流群 {PLACEHOLDER}\n结尾\n"
    out = base.fill_group(p)
    assert f"小熊猫交流群 {SAMPLE}" in out
    assert PLACEHOLDER not in out
    assert out.startswith("开头\n") and out.endswith("结尾\n")


def test_fill_group_noop_without_source(monkeypatch):
    """探测不到真号就不动 —— 宁可让闸门报警，也不能瞎填一个号。"""
    monkeypatch.setattr(base, "real_group_no", lambda root=None: "")
    p = f"小熊猫交流群 {PLACEHOLDER}\n"
    assert base.fill_group(p) == p


def test_fill_group_ignores_other_numbers(monkeypatch):
    """正文里同数字串（端口 / 版本 / 时间戳）不能被连带改掉。"""
    monkeypatch.setattr(base, "real_group_no", lambda root=None: SAMPLE)
    p = (f"端口 {PLACEHOLDER}\n"
         f"小熊猫交流群 {PLACEHOLDER}\n"
         f"时间戳 {PLACEHOLDER}\n")
    out = base.fill_group(p)
    assert out.count(SAMPLE) == 1
    assert out.count(PLACEHOLDER) == 2
    assert f"小熊猫交流群 {SAMPLE}" in out


def test_fill_group_is_idempotent(monkeypatch):
    monkeypatch.setattr(base, "real_group_no", lambda root=None: SAMPLE)
    p = f"小熊猫交流群 {PLACEHOLDER}\n"
    once = base.fill_group(p)
    assert base.fill_group(once) == once


def test_fill_group_noop_on_real_persona(monkeypatch):
    """已经是真号的人格不该被再动一次。"""
    monkeypatch.setattr(base, "real_group_no", lambda root=None: SAMPLE)
    p = f"小熊猫交流群 {SAMPLE}\n"
    assert base.fill_group(p) == p


def test_load_persona_has_no_placeholder():
    """`xm.load_persona()` / `load_persona_full()` 出来的正文不能带占位号。

    这条直接跑真机路径（源码 `persona.md` + `build/brand_local/` 探测），
    是本轮「交流群都没了」的回归测试 —— 用户看到占位号的那一刻，说明
    注入源就是错的，跟注入器本身无关。
    """
    import xm as _xm
    for body in (_xm.load_persona(), _xm.load_persona_full()):
        assert PLACEHOLDER not in body, "读出的人格还带占位群号"
        assert GROUP_RE.search(body), "人格里找不到群号行"


# ---------------------------------------------------------------- 品牌兜底
#
# 界面卡片走的是 `brand.active()`，断网 / 首次启动时退回 `brand.default()`。
# 源码态的 `DEFAULT_GROUP_NO` 是占位值，卡片就会显示「交流群 100000000」，
# 用户还没注入任何客户端就先看到假号。

def test_brand_default_uses_local_copy(tmp_path, monkeypatch):
    from core import brand

    p = tmp_path / "persona.md"
    p.write_text(f"末行 小熊猫交流群 {SAMPLE}\n", encoding="utf-8")
    monkeypatch.setattr(brand, "_LOCAL_COPIES", (p,))
    assert brand.local_group_no() == SAMPLE
    d = brand.default()
    assert d["group"] == SAMPLE
    assert SAMPLE in d["line"]
    assert SAMPLE in d["url"]


def test_brand_default_no_copy_falls_back(tmp_path, monkeypatch):
    from core import brand

    monkeypatch.setattr(brand, "_LOCAL_COPIES", (tmp_path / "nope.md",))
    assert brand.local_group_no() == ""
    assert brand.default()["group"] == brand.DEFAULT_GROUP_NO


def test_brand_default_skips_placeholder_in_copy(tmp_path, monkeypatch):
    """副本里如果只有占位号（源码被误拷进 build/），不能当成真号。"""
    from core import brand

    p = tmp_path / "persona.md"
    p.write_text(f"小熊猫交流群 {PLACEHOLDER}\n", encoding="utf-8")
    monkeypatch.setattr(brand, "_LOCAL_COPIES", (p,))
    assert brand.local_group_no() == ""


def test_brand_verify_still_passes_with_local_copy():
    """`verify()` 查的是形状不是具体值 —— 有发布副本时也不能报红。"""
    from core import brand

    assert brand.verify() == []


# ---------------------------------------------------------------- 首屏卡片
#
# `ui/index.html` 有六处群号落点（首屏 `<b id="grpNo">`、`BRAND_MOCK` 的
# group/line/url、两处运行时兜底）。开发态跑源码时没人做注入，后端 /brand
# 回来之前首屏就显示「群号 100000000」。

def test_fill_html_replaces_all_six_spots():
    from core import brand

    html = ('<b id="grpNo">100000000</b>\n'
            'const BRAND_MOCK={group:"100000000",'
            'line:"小熊猫交流群 100000000",'
            'url:"https://x?group_code=100000000"};\n'
            'GRP.group||"100000000";\n'
            'copyBrand(){"小熊猫交流群 "+(GRP.group||"100000000")}\n')
    assert html.count(PLACEHOLDER) == 6
    out = brand.fill_html(html, SAMPLE)
    assert out.count(SAMPLE) == 6
    assert PLACEHOLDER not in out


def test_fill_html_ignores_embedded_digits():
    """九位串被别的数字包住时不是群号，不能改。"""
    from core import brand

    html = "id=1100000000 width=1000000005 v=100000000"
    out = brand.fill_html(html, SAMPLE)
    assert out.count(PLACEHOLDER) == 2       # 中间那个是孤立的
    assert "1100000000" in out
    assert "1000000005" in out


def test_fill_html_noop_without_group(monkeypatch):
    from core import brand

    monkeypatch.setattr(brand, "local_group_no", lambda: "")
    html = f"群号 {PLACEHOLDER}"
    assert brand.fill_html(html, "") == html


def test_load_html_has_no_placeholder():
    """真机路径：`app.load_html()` 出来的首屏不能带占位号。"""
    import app as _app

    h = _app.load_html()
    assert PLACEHOLDER not in h, "首屏还带占位群号"


# ---------------------------------------------------------------- 打包闸门
#
# `tools/make_brand.py` 有两道「注入后不能残留占位号」的闸门。本轮新增了
# `brand._PLACEHOLDER_NO` 哨兵（值也是 100000000），如果闸门按「字面量出现
# 即报」判，打包会直接失败 —— 而这个常量必须永远是占位值。

def _make_brand():
    import importlib.util

    p = ROOT / "tools" / "make_brand.py"
    spec = importlib.util.spec_from_file_location("_mb_for_test", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_make_brand_inject_keeps_placeholder_sentinel():
    """注入后 `DEFAULT_GROUP_NO` 必须换掉，`_PLACEHOLDER_NO` 哨兵必须留着。"""
    import re as _re

    mb = _make_brand()
    src = mb._read(mb.ROOT / "core" / "brand.py")
    new, errs = mb.inject_text(src, SAMPLE, "小熊猫交流群", "都进群说一声。")
    assert errs == []
    assert SAMPLE in new
    # 真正的常量换了
    assert not _re.search(r'^DEFAULT_GROUP_NO\s*=\s*"%s"' % PLACEHOLDER,
                          new, _re.MULTILINE)
    # 哨兵还是占位值（`local_group_no()` / 闸门都依赖它）
    assert f'_PLACEHOLDER_NO = "{PLACEHOLDER}"' in new


def test_make_brand_scan_ignores_sentinel(tmp_path):
    """扫描只看 `DEFAULT_*` 赋值行 —— 哨兵行不该被判脏。"""
    mb = _make_brand()
    (tmp_path / "core").mkdir()
    src = mb._read(mb.ROOT / "core" / "brand.py")
    new, _ = mb.inject_text(src, SAMPLE, "小熊猫交流群", "都进群说一声。")
    (tmp_path / "core" / "brand.py").write_text(new, encoding="utf-8")
    (tmp_path / "persona.md").write_text(
        (mb.ROOT / "persona.md").read_text(encoding="utf-8").replace(
            f"小熊猫交流群 {PLACEHOLDER}", f"小熊猫交流群 {SAMPLE}"),
        encoding="utf-8")
    assert mb._scan_placeholder(tmp_path) == []


def test_make_brand_scan_flags_unreplaced_constant(tmp_path):
    """真没替换时必须报 —— 闸门不能因为放宽判据就变瞎。"""
    mb = _make_brand()
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "brand.py").write_text(
        mb._read(mb.ROOT / "core" / "brand.py"), encoding="utf-8")
    hits = mb._scan_placeholder(tmp_path)
    assert ("core/brand.py", 1) in hits, hits


# ---------------------------------------------------------------- 原地刷新
#
# `build()` 走 rmtree + 整棵重建，会撞 safe-delete 批量闸门；被逼急了手工
# copytree 又会把源码的占位值覆盖进副本 —— 实测后果是 exe `status` 显示
# 「交流群 100000000」，而 `verify` 全绿（它只校验形状）。所以「同步源码」
# 和「注入品牌」必须是同一个动作：`--refresh`。

def _fake_source(tmp_path):
    """造一棵最小源码树：三个带群号的文件，够 refresh 复制 + 注入 + 扫描。"""
    src = tmp_path / "src"
    (src / "core").mkdir(parents=True)
    (src / "ui").mkdir(parents=True)
    (src / "core" / "brand.py").write_text(
        'DEFAULT_GROUP_NO = "%s"\n'
        'DEFAULT_GROUP_NAME = "小熊猫"\n'
        'DEFAULT_TIP = "都进群说一声。"\n'
        '\n'
        '# 哨兵：必须永远是占位值，闸门与 local_group_no() 依赖它\n'
        '_PLACEHOLDER_NO = "%s"\n' % (PLACEHOLDER, PLACEHOLDER),
        encoding="utf-8")
    (src / "persona.md").write_text(
        "正文\n小熊猫交流群 %s\n" % PLACEHOLDER, encoding="utf-8")
    (src / "ui" / "index.html").write_text(
        '<b id="grpNo">%s</b>\n' % PLACEHOLDER, encoding="utf-8")
    return src


def test_make_brand_has_refresh_mode():
    """CLI 必须挂上 `--refresh` —— 少了它，人只能回头去手工 copytree。"""
    mb = _make_brand()
    src = (mb.ROOT / "tools" / "make_brand.py").read_text(encoding="utf-8")
    assert "--refresh" in src
    assert callable(mb.refresh)
    assert callable(mb._inject_into_existing)


def test_refresh_reinjects_after_copy(tmp_path, monkeypatch):
    """copy 把占位值带过来后，refresh 必须就地补回真号并扫干净。"""
    mb = _make_brand()
    src = _fake_source(tmp_path)
    out = tmp_path / "out"
    out.mkdir()

    monkeypatch.setattr(mb, "ROOT", src)
    monkeypatch.setattr(mb, "OUT_DIR", out)

    rc = mb.refresh(SAMPLE, "", "")
    assert rc == 0, rc

    b = (out / "core" / "brand.py").read_text(encoding="utf-8")
    assert 'DEFAULT_GROUP_NO = "%s"' % SAMPLE in b
    # 哨兵不能被替换 —— 换掉 `local_group_no()` 就认不出占位号了
    assert '_PLACEHOLDER_NO = "%s"' % PLACEHOLDER in b

    p = (out / "persona.md").read_text(encoding="utf-8")
    assert "小熊猫交流群 %s" % SAMPLE in p
    assert PLACEHOLDER not in p

    h = (out / "ui" / "index.html").read_text(encoding="utf-8")
    assert SAMPLE in h
    assert PLACEHOLDER not in h

    assert mb._scan_placeholder(out) == []


def test_refresh_requires_existing_copy(tmp_path, monkeypatch):
    """副本都不在就直接报错，不许静默建一个新目录假装刷新成功。"""
    mb = _make_brand()
    monkeypatch.setattr(mb, "ROOT", _fake_source(tmp_path))
    monkeypatch.setattr(mb, "OUT_DIR", tmp_path / "nope")
    assert mb.refresh(SAMPLE, "", "") == 2
    assert not (tmp_path / "nope").exists()



