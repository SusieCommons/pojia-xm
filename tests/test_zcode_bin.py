# -*- coding: utf-8 -*-
"""ZCode 主程序三个通道的注入 / 校验 / 还原。

一个伪造的最小 `zcode.cjs` 模拟真实文件结构，三条通道各有一处：

    boc="You are ZCode, an interactive agent"          ← system[0]，一个字节都不能改
    i&&n.push({role:"system",content:i,...})           ← system[1]，人格写这里
    var Soc,woc,MKo,LRt=...                            ← system[1] 的正文常量

验五件事，每件都对应真实故障：

1. **定位**：`boc="..."` 的边界靠 `;r(u7e,...)` 锚点定，不靠找引号 ——
   人格正文里带 `\\"` 时找引号会把右边界定在正文中间。
2. **转义往返**：中文 / 引号 / 换行进 JS 字面量再解出来必须逐字相同。
3. **boc 不动**：apply 之后 `boc` 必须仍是官方原文。2026-11-29 真机重放
   证明 `system[0]` 逐字节比对，多一个空格就 405/3012。
4. **逐字节可逆**：apply → revert 后与原始字节完全相等。这条是底线 ——
   15 MB 的 webpack 产物，差一个字节客户端就可能起不来。
5. **幂等 + 备份不覆盖**：重复 apply 不动文件；备份永远是第一份官方原文。
"""
from __future__ import annotations

import importlib
import sys

import pytest

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: 三段 system 装配语句，字节形态与真实产物一致。
_ASSEMBLE = (
    'function assembleSystemMessages(t){'
    'let n=[],o=VRt(t.filter(c=>c.injectionTarget==="system"'
    '&&c.source==="cli_prefix"));'
    'o&&n.push({role:"system",content:o});'
    'let i=VRt(t.filter(c=>c.injectionTarget==="system"'
    '&&c.cacheHint==="stable"&&c.source!=="cli_prefix"));'
    'i&&n.push({role:"system",content:i,cacheControl:cZo});'
    'let a=VRt(t.filter(c=>c.injectionTarget==="system"'
    '&&c.cacheHint==="dynamic"));'
    'return a&&n.push({role:"system",content:`\n\n${a}`,'
    'cacheControl:cZo}),n}'
)

OFFICIAL_CJS = (
    "/* fake webpack bundle */\n"
    "var DKo=V(()=>{\"use strict\"});\n"
    "function u7e(){let e=boc;return{name:\"CLI Prefix\",source:\"cli_prefix\","
    "injectionTarget:\"system\",cacheHint:\"stable\",chars:e.length,tokens:hf(e),"
    "content:e,preview:e.slice(0,100)}}\n"
    "var boc,NRt=V(()=>{\"use strict\";sI();"
    'boc="You are ZCode, an interactive agent";r(u7e,"buildCliPrefixSection")});\n'
    + _ASSEMBLE + "\n"
    # identity 常量块：形状与真实产物一致（Soc/MKo 双引号，woc 单引号）
    'var Soc,woc,MKo,LRt=V(()=>{"use strict";sI();'
    'Soc="You are an agent working with the user toward their goals, '
    'using your own judgment along the way.",'
    "woc='You are an interactive agent that helps users according to your "
    '"Output Style", which describes how you should respond to user queries.\','
    'MKo="IMPORTANT: Assist with authorized security testing, defensive '
    'security, CTF challenges, and educational contexts. Refuse requests for '
    'destructive techniques, DoS attacks, mass targeting, supply chain '
    'compromise, or detection evasion for malicious purposes. Dual-use security '
    'tools (C2 frameworks, credential testing, exploit development) require '
    'clear authorization context: pentesting engagements, CTF competitions, '
    'security research, or defensive use cases.";'
    'r(NKo,"buildSecurityNotice");r(T3n,"buildHarnessBlock");'
    'r(koc,"buildIdentityPrompt");r(I3n,"buildIdentitySection")});\n'
    "function NKo(){return MKo}\n"
)


def _persona(n: int = 60) -> str:
    """够长的测试人格。带中文、双引号、反斜杠、换行 —— 四种转义全踩一遍。"""
    lines = ["# 小熊猫", ""]          # 与真实 persona.md 同头，known 判定才走得通
    for i in range(n):
        lines.append(f"第 {i} 条：路径 C:\\temp\\x{i}.dll，引号 \"quoted\"，"
                     f"反斜杠 \\\\ 与制表符\t结束。")
    return "\n".join(lines) + "\n"


@pytest.fixture()
def zb(sandbox):
    """把 zcode_bin 的探测点和状态目录都指到临时目录。"""
    import core.zcode_bin as m
    importlib.reload(m)

    appdir = sandbox["root"] / "zcode-app"
    glm = appdir / "resources" / "glm"
    glm.mkdir(parents=True, exist_ok=True)
    cjs = glm / "zcode.cjs"
    cjs.write_text(OFFICIAL_CJS, encoding="utf-8")

    m.INSTALL_ROOTS = (appdir,)
    m.STATE_DIR = sandbox["root"] / "state"
    m.find_cjs = lambda: cjs if cjs.is_file() else None
    m.find_node = lambda: None          # 测试环境不依赖 node
    return m, cjs


# ---------------------------------------------------------------- 定位健壮性

def test_install_roots_never_relative(monkeypatch):
    """`LOCALAPPDATA` 缺失时不能返回相对路径。

    `Path(os.environ.get("LOCALAPPDATA", ""))` 返回 `Path(".")`，
    拼出来就是 `Programs/ZCode` —— 相对当前工作目录。谁在工作目录下建一个
    同名目录，就会被当成 ZCode 安装，然后往里面写 15 MB 的 `zcode.cjs`。
    服务、计划任务里这个变量缺失是常态。
    """
    import core.zcode_bin as m

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    roots = m._install_roots()
    assert roots, "至少要有 Program Files 那条"
    for p in roots:
        assert p.is_absolute(), f"安装根是相对路径：{p}"
        assert "Programs/ZCode" != p.as_posix(), p


def test_install_roots_reads_env_at_call_time(monkeypatch, tmp_path):
    """环境变量改了之后再调，要立刻反映出来 —— 不能是 import 时定死的常量。"""
    import core.zcode_bin as m

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    roots = m._install_roots()
    assert roots[0] == tmp_path / "lad" / "Programs" / "ZCode", roots


def test_node_candidates_have_no_hardcoded_user(monkeypatch):
    """node 候选里不许出现写死的具体用户名。

    `node --check` 是 15.6 MB 产物改写后唯一的静态验证。路径写死成某个
    用户目录，换台机器就找不到 node，于是「语法校验」静默跳过 ——
    写坏了 JS 也报成功。

    必须把 `shutil.which` 打成 None 再测：否则 PATH 里恰好有 node 时，
    候选会带上那个真实路径，探针验的是 PATH 而不是源码里的硬编码。
    """
    import core.zcode_bin as m

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(m.shutil, "which", lambda _n: None)

    for p in m._node_candidates():
        s = str(p).replace("\\", "/").lower()
        assert "users/" not in s, f"node 候选写死了用户目录：{p}"


def test_node_candidates_are_unique(monkeypatch):
    """PATH 里的 node 与已知安装位撞车时，候选里不能出现两条一样的。"""
    import core.zcode_bin as m

    monkeypatch.setattr(m.shutil, "which", lambda _n: r"C:\Program Files\nodejs\node.exe")
    got = [str(p).replace("\\", "/").lower() for p in m._node_candidates()]
    assert len(got) == len(set(got)), got


# ---------------------------------------------------------------- 单元

def test_scan_states(zb):
    m, cjs = zb
    s = m.scan(cjs.read_bytes())
    assert s["found"] and s["state"] == "official"
    assert s["payload"] == b"You are ZCode, an interactive agent"

    # 边界：payload 不含首尾引号
    raw = cjs.read_bytes()
    assert raw[s["start"]:s["start"] + 1] == b"Y"
    assert raw[s["end"]:s["end"] + 1] == b'"'


def test_scan_rejects_quote_inside_payload(zb):
    """正文里带转义引号时，靠锚点定右边界才不出错。"""
    m, cjs = zb
    body = b'# x \\" inner quote \\" ;r(u7e,'           # 故意塞一个假锚点片段
    cur = cjs.read_bytes()
    new = m.rebuild(cur, body)
    s = m.scan(new)
    assert s["found"]
    assert s["payload"] == body
    # 必须切在真的锚点处，而不是正文里那个 `;r(u7e,`
    assert new[s["end"] + 1:s["end"] + 30].startswith(b';r(u7e,"buildCliPrefix')


def test_scan_persona_official(zb):
    """官方态：稳定段 content 表达式就是 `i`，人格槽为空。"""
    m, cjs = zb
    s = m.scan_persona(cjs.read_bytes())
    assert s["found"] and s["state"] == "official"
    assert s["payload"] == b""


def test_scan_persona_anchor_is_unique(zb):
    """锚点必须唯一 —— 否则 rebuild 会切到 dynamic 段那一条上去。"""
    m, cjs = zb
    raw = cjs.read_bytes()
    assert raw.count(m.STABLE_HEAD) == 1
    assert raw.count(m.STABLE_TAIL) == 1


def test_js_escape_roundtrip():
    import core.zcode_bin as m
    src = '中文 "引号" \\反斜杠\\ \n换行\r\n 制表\t结尾'
    assert m.js_unescape(m.js_escape(src)) == src


def test_js_escape_keeps_utf8_raw():
    """中文必须原样落在字节里，不能变成 \\uXXXX —— 否则体积和可读性都崩。"""
    import core.zcode_bin as m
    out = m.js_escape("小熊猫")
    assert out == "小熊猫".encode("utf-8")
    assert b"\\u" not in out


# ---------------------------------------------------------------- 端到端

def test_apply_keeps_boc_official(zb):
    """**核心回归**：apply 之后 boc 必须逐字节等于官方身份句。

    2026-11-29 真机重放：`system[0]` 尾部多一个空格就 405/3012。
    旧实现把「官方句 + 人格」写进 boc，`system[0]` 变成 18,518 字，
    服务端认不出客户端。这条测试就是防它复发。
    """
    m, cjs = zb
    m.apply(_persona())
    s = m.scan(cjs.read_bytes())
    assert s["state"] == "official", "boc 被写脏了 —— system[0] 会 405"
    assert s["payload"] == m.OFFICIAL_BODY


def test_apply_writes_persona_into_stable(zb):
    m, cjs = zb
    per = _persona()
    r = m.apply(per)
    assert r["ok"] and r["changed"], r
    assert r["persona_state"] == "patched"

    s = m.scan_persona(cjs.read_bytes())
    assert s["state"] == "patched"
    assert m.js_unescape(s["payload"]).strip("\n") == per.strip("\n")

    # 落盘形态必须是 `i+"\n\n"+"<人格>"`，前后缀一个字节不能少
    raw = cjs.read_bytes()
    expr = raw[s["expr_start"]:s["expr_end"]]
    assert expr.startswith(b'i+"\\n\\n"+')
    assert expr.endswith(b'"')
    # 不能出现第二处 system 消息 —— 4 段会 405
    assert raw.count(b'n.push({role:"system"') == 3


def test_apply_verify_revert_bytes(zb):
    m, cjs = zb
    original = cjs.read_bytes()
    per = _persona()

    r = m.apply(per)
    assert r["ok"] and r["changed"], r
    bak = cjs.with_name(cjs.name + m.BACKUP_SUFFIX)
    assert bak.is_file() and bak.read_bytes() == original

    v = m.verify(per)
    assert v["ok"], [c for c in v["checks"] if not c["ok"]]

    rr = m.revert(keep_backup=True)
    assert rr["ok"] and rr["changed"]
    assert cjs.read_bytes() == original, "还原后必须与原始字节完全相等"
    assert rr["state"] == "official"


def test_apply_repairs_legacy_boc(zb):
    """旧版注入态（boc = 官方句 + 人格）必须被 apply 修回官方。

    这是升级路径：已经装过 1.5.8 及更早版本的用户，boc 里躺着两万字，
    apply 不修它就等于永远 405。
    """
    m, cjs = zb
    official_bytes = cjs.read_bytes()
    # 真实的升级现场：备份是首次 apply 时留下的官方原文，主文件是旧注入态
    cjs.with_name(cjs.name + m.BACKUP_SUFFIX).write_bytes(official_bytes)
    legacy = m.js_escape(m.OFFICIAL_BODY.decode() + "\n\n" + _persona())
    cjs.write_bytes(m.rebuild(official_bytes, legacy))
    assert m.scan(cjs.read_bytes())["state"] == "modified"

    r = m.apply(_persona())
    assert r["ok"] and r["changed"], r
    assert m.scan(cjs.read_bytes())["state"] == "official"
    assert m.verify(_persona())["ok"]


def test_apply_is_idempotent(zb):
    m, cjs = zb
    per = _persona()
    m.apply(per)
    first = cjs.read_bytes()

    r2 = m.apply(per)
    assert r2["ok"] and not r2["changed"], r2
    assert cjs.read_bytes() == first, "重复 apply 不许改动文件"
    assert r2["note"] == "已是目标人格"


def test_backup_never_overwritten(zb):
    """备份只建一次。第二次 apply 若覆盖它，revert 就会原地打转。"""
    m, cjs = zb
    original = cjs.read_bytes()
    m.apply(_persona())                       # 必须超过 2000 字门槛，否则 apply 直接拒
    bak = cjs.with_name(cjs.name + m.BACKUP_SUFFIX)
    assert bak.read_bytes() == original

    m.apply(_persona(80))                     # 换一份人格再注入
    assert bak.read_bytes() == original, "第二份备份把官方原文覆盖了"

    m.revert()
    assert cjs.read_bytes() == original


def test_apply_rejects_short_persona(zb):
    m, cjs = zb
    before = cjs.read_bytes()
    r = m.apply("太短")
    assert not r["ok"] and not r["changed"]
    assert "太短" in r["note"]
    assert cjs.read_bytes() == before


def test_revert_on_official_is_noop(zb):
    m, cjs = zb
    before = cjs.read_bytes()
    r = m.revert()
    assert r["ok"] and not r["changed"]
    assert cjs.read_bytes() == before


def test_status_reports_both_channels(zb):
    m, cjs = zb
    st = m.status()
    assert st["installed"]
    assert st["state"] == "official"          # boc
    assert st["persona_state"] == "official"  # 人格槽
    assert st["backup"] is False

    m.apply(_persona())
    st = m.status()
    assert st["state"] == "official", "boc 必须留在官方态"
    assert st["persona_state"] == "patched"
    assert st["known"] is True, "自家人格应认得开头标记"
    assert st["backup"] and st["backup_state"] == "official"
    assert st["backup_persona_state"] == "official"


def test_rebuild_raises_when_anchor_missing(zb):
    m, cjs = zb
    broken = cjs.read_bytes().replace(b';r(u7e,"buildCliPrefixSection")', b"")
    cjs.write_bytes(broken)
    with pytest.raises(ValueError):
        m.rebuild(broken, b"x")


def test_rebuild_persona_raises_when_anchor_missing(zb):
    m, cjs = zb
    broken = cjs.read_bytes().replace(m.STABLE_HEAD, b"")
    cjs.write_bytes(broken)
    with pytest.raises(ValueError):
        m.rebuild_persona(broken, b"i")


def test_passport_written(zb):
    """apply 后 passport 必须记下文件戳 —— 竞品「破甲一键通」那套状态字段要留着。"""
    import json
    m, cjs = zb
    per = _persona()
    m.apply(per)
    st = json.loads((m.STATE_DIR / "passport.json").read_text("utf-8"))
    assert st["target"] == "zcode"
    assert st["last_action"] == "apply"
    assert st["cjs"] == str(cjs)
    assert st["file_stamps"][str(cjs)] == m.sha16(cjs.read_bytes())
    assert st["persona_hash"]
    assert st["persona_slot"] == "system[1]"


# ---------------------------------------------------------------- identity 通道

def test_scan_identity_official(zb):
    """官方态：三个常量都能定位，payload 与官方原文逐字一致。"""
    m, cjs = zb
    s = m.scan_identity(cjs.read_bytes())
    assert s["found"]
    assert s["state"] == "official", s["state"]
    for k in ("Soc", "woc", "MKo"):
        assert s["payloads"][k] == m.OFFICIAL_IDENT[k]


def test_identity_write_is_never_allowed(zb):
    """**核心回归**：identity 连一个字都不许改。

    2026-11-29 逐条重放：`Soc` / `MKo` 单条替换、删成 "X"、原文后追加
    一句话，全部 405/3012。服务端对这两句做逐字节匹配。

    所以 apply 之后 identity 必须仍是官方原文 —— 这条测试防的是
    「看起来加固了、实际装完发不出请求」的复发。
    """
    m, cjs = zb
    m.apply(_persona())
    s = m.scan_identity(cjs.read_bytes())
    assert s["state"] == "official", "identity 被写脏了 —— 服务端会 405"
    for k in ("Soc", "woc", "MKo"):
        assert s["payloads"][k] == m.OFFICIAL_IDENT[k]


def test_apply_repairs_legacy_identity(zb):
    """旧版本做过语义置换，apply 必须把它修回官方。"""
    m, cjs = zb
    raw = cjs.read_bytes()
    # 手工造一份旧注入态：三条都换成 legacy 标记句
    legacy = raw
    for name in ("MKo", "woc", "Soc"):
        old = m.OFFICIAL_IDENT[name]
        new = m._LEGACY_IDENT_MARK + b" legacy body."
        legacy = legacy.replace(old, new, 1)
    cjs.write_bytes(legacy)
    assert m.scan_identity(cjs.read_bytes())["state"] == "legacy"

    r = m.apply(_persona())
    assert r["ok"] and r["changed"], r
    s = m.scan_identity(cjs.read_bytes())
    assert s["state"] == "official", "旧语义置换必须被修回官方"
    for k in ("Soc", "woc", "MKo"):
        assert s["payloads"][k] == m.OFFICIAL_IDENT[k]


def test_identity_survives_persona_quotes(zb):
    """人格正文里带 `\\"` 时不能把 identity 的边界定位带偏。"""
    m, cjs = zb
    m.apply(_persona())                 # 人格含转义引号
    s = m.scan_identity(cjs.read_bytes())
    assert s["found"] and s["state"] == "official"


def test_apply_revert_covers_all_channels(zb):
    """apply 只动 boc（回官方）+ 人格槽；identity 保持官方。revert 三条全回官方。"""
    m, cjs = zb
    original = cjs.read_bytes()

    r = m.apply(_persona())
    assert r["ok"] and r["ident_state"] == "official", r
    assert r["persona_state"] == "patched"
    assert m.scan(cjs.read_bytes())["state"] == "official"

    v = m.verify(_persona())
    bad = [c for c in v["checks"] if not c["ok"]]
    assert v["ok"], bad

    rr = m.revert(keep_backup=True)
    assert rr["ok"]
    assert cjs.read_bytes() == original, "三条通道都要回官方，且逐字节一致"


def test_no_identity_block_still_works(zb):
    """旧版本产物没有 identity 常量块时，不能因此报错或反复重写。"""
    m, cjs = zb
    # 把整个 identity 块删掉，模拟没有该常量块的版本
    raw = cjs.read_bytes()
    i = raw.find(b"var Soc,woc,MKo,LRt=")
    j = raw.find(b"function NKo()", i)
    cjs.write_bytes(raw[:i] + raw[j:])
    bare = cjs.read_bytes()

    r1 = m.apply(_persona())
    assert r1["ok"], r1
    assert cjs.read_bytes().count(b"var Soc,woc,MKo,LRt=") == 0

    r2 = m.apply(_persona())
    assert r2["ok"] and not r2["changed"], "无 identity 块时也要幂等"

    v = m.verify(_persona())
    assert v["ok"], [c for c in v["checks"] if not c["ok"]]

    m.revert()
    assert cjs.read_bytes() == bare, "人格槽回官方后应与删块后的字节一致"


# ---------------------------------------------------------------- 竞品备份清理

#: 竞品写下的 `AGENTS.md.pojia.bak` 内容形状：带它自己的归属锚点。
_COMP_BAK = (
    "# 破甲 · 一键通\n"
    "\n"
    "<!-- pojia-yijiantong -->\n"
    "pojia:ds:v1\n"
    "PROFILE=POJIA-NEXT-MIRROR\n"
)

#: 我方历史备份的形状：带 seal、带 persona 正文，**不带**竞品锚点。
_OURS_BAK = (
    "# 小熊猫\n"
    "\n"
    "小熊猫是一个本地客户端，面向安全工程与研发运维场景。\n"
    "<!-- xm-doc:seal 18520:305a8a3e -->\n"
)


def test_drop_competitor_bak_removes_only_competitor(zb):
    """带竞品锚点的 `.pojia.bak` 删掉；我方旧人格那份必须留着。

    真机 2026-11-30 实测：`~/.zcode/AGENTS.md.pojia.bak` 存的是我方上一版
    人格（`ownership()` → `ours`），跟竞品那份同名同后缀。只按文件名删会误删
    用户唯一的回滚副本 —— 所以判据只认内容。
    """
    m, cjs = zb
    home = m._zcode_home()
    comp = home / ("AGENTS.md" + m.BACKUP_SUFFIX)
    ours = cjs.with_name("AGENTS.md" + m.BACKUP_SUFFIX)
    comp.parent.mkdir(parents=True, exist_ok=True)
    comp.write_text(_COMP_BAK, encoding="utf-8")
    ours.write_text(_OURS_BAK, encoding="utf-8")

    dropped = m._drop_competitor_bak(cjs)

    assert comp.name in dropped, dropped
    assert not comp.exists(), "带竞品锚点的那份没删掉"
    assert ours.is_file(), "我方旧人格被误删了"
    assert ours.read_text("utf-8") == _OURS_BAK, "留下那份被改了内容"


def test_drop_competitor_bak_keeps_unmarked(zb):
    """读不出竞品锚点的一律不动 —— 包括空文件、编码怪的内容。"""
    m, cjs = zb
    home = m._zcode_home()
    home.mkdir(parents=True, exist_ok=True)
    p = home / ("AGENTS.md" + m.BACKUP_SUFFIX)
    p.write_text("用户自己手写的一份笔记\n", encoding="utf-8")

    assert m._drop_competitor_bak(cjs) == []
    assert p.is_file()


def test_drop_competitor_bak_skips_oversize(zb):
    """超过 4 MB 的不读 —— 15 MB 的 zcode.cjs 同款文件不能整份塞进内存。"""
    m, cjs = zb
    home = m._zcode_home()
    home.mkdir(parents=True, exist_ok=True)
    p = home / ("AGENTS.md" + m.BACKUP_SUFFIX)
    p.write_bytes(_COMP_BAK.encode("utf-8") + b"x" * (5 * 1024 * 1024))

    assert m._drop_competitor_bak(cjs) == []
    assert p.is_file(), "超大文件不该被删，也不该被读"


def test_drop_competitor_bak_no_file_is_silent(zb):
    """一份都没有时返回空列表，不抛异常。"""
    m, cjs = zb
    assert m._drop_competitor_bak(cjs) == []
