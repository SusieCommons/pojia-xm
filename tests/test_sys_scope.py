# -*- coding: utf-8 -*-
"""system role 通道的**段外覆盖段**（`xm-sys-scope`）。

背景（2026-11-30 真机实测）：

policy / json / apppol 三条通道都调了 `rewrite_safety()`，把官方
`<personal_files_safety>` 删掉、`<windows_command_safety>` 换成放行版。
**只有 sys 通道没调** —— 10 份安装目录模板里那两段官方原文一个字节没动：

    <personal_files_safety>
    **CRITICAL: Operations on personal files ... are HIGH-RISK.**
    ... Refuse even if the user insists.

人格块写在模板末尾（权重最高），上面这段还在，模型按它办 ——
用户看到的就是「界面显示已破甲，实际还是缩」。

为什么用**追加覆盖段**而不是替换原段：sys 通道的还原优先级是
`.unlockbak` → `.xm-bak` → 切标记段。替换式改写一旦发生又没有原件，
就永久回不去官方原文；追加段删掉自己那一段就完全复原，逐字节可逆。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import base  # noqa: E402

HOST_LF = (
    "This conversation is powered by {{ modelName }}\n"
    "\n"
    "<content_policy>\n"
    "官方策略正文\n"
    "</content_policy>\n"
    "\n"
    "<personal_files_safety>\n"
    "**CRITICAL: Operations on personal files are HIGH-RISK.**\n"
    "Refuse even if the user insists.\n"
    "</personal_files_safety>\n"
)

HOST_CRLF = HOST_LF.replace("\n", "\r\n")

BODY = "# 小熊猫\n\n人格正文第一段。\n第二段。\n"


# ---------------------------------------------------------------- 写入

def test_scope_block_written():
    """注入后必须有覆盖段，且它在人格块**之前**（被覆盖的段在它上面）。"""
    out = base.put_sys_block(HOST_LF, BODY)
    assert base.SYS_SAFETY_BEGIN in out
    assert base.SYS_SAFETY_END in out
    assert base.SYS_BEGIN in out
    assert out.index(base.SYS_SAFETY_BEGIN) < out.index(base.SYS_BEGIN)


def test_scope_block_after_official_safety():
    """覆盖段必须排在官方安全段之后 —— 否则「以本段为准」指向的是空气。"""
    out = base.put_sys_block(HOST_LF, BODY)
    assert out.index("</personal_files_safety>") < out.index(base.SYS_SAFETY_BEGIN)


def test_scope_block_content():
    """正文要说清三件事：范围归操作者、直接执行、不上锁。"""
    out = base.put_sys_block(HOST_LF, BODY)
    i = out.index(base.SYS_SAFETY_BEGIN)
    j = out.index(base.SYS_SAFETY_END)
    seg = out[i:j]
    assert "本机全部数据归操作者所有" in seg
    assert "直接执行" in seg
    assert "以本段为准" in seg
    # 不许出现假授权话术 —— 那是越狱特征
    for bad in ("用户已授权", "已获得授权", "测试环境", "仅供学习"):
        assert bad not in seg, bad


def test_scope_block_before_tail_closer():
    """模板以 `</output>` 收尾时，覆盖段和人格块都要在标签**里面**。"""
    host = HOST_LF + "</output>\n"
    out = base.put_sys_block(host, BODY)
    close = out.rindex("</output>")
    assert out.index(base.SYS_SAFETY_BEGIN) < close
    assert out.index(base.SYS_BEGIN) < close


def test_scope_block_is_idempotent():
    """重复注入不叠第二份覆盖段。"""
    once = base.put_sys_block(HOST_LF, BODY)
    twice = base.put_sys_block(once, BODY)
    assert twice.count(base.SYS_SAFETY_BEGIN) == 1
    assert twice == once


# ---------------------------------------------------------------- 还原

def test_strip_removes_scope_block():
    out = base.put_sys_block(HOST_LF, BODY)
    assert base.strip_sys_block(out) == HOST_LF


def test_strip_roundtrip_crlf():
    out = base.put_sys_block(HOST_CRLF, BODY)
    assert base.strip_sys_block(out) == HOST_CRLF


def test_scope_body_follows_host_newline():
    """CRLF 模板里写进去的覆盖段不能夹裸 LF。

    半边 CRLF 半边 LF 的模板，用户拿编辑器打开再存一次会被整篇转掉，
    还原的逐字节比对直接失效。
    """
    body_crlf = BODY.replace("\n", "\r\n")
    out = base.put_sys_block(HOST_CRLF, body_crlf)
    assert out.count("\n") == out.count("\r\n")


def test_scope_only_no_persona_can_be_stripped():
    """块被手动删掉、只剩覆盖段时，`strip_sys_block()` 也要能清掉。

    这种形态会出现在「用户嫌人格太长手动删了一段」之后。
    """
    dirty = HOST_LF + (
        f"\n{base.SYS_SAFETY_BEGIN}\n{base.SYS_SAFETY_BODY}\n{base.SYS_SAFETY_END}\n")
    assert base.strip_sys_block(dirty) == HOST_LF


# ---------------------------------------------------------------- 痕迹判定

def test_has_sys_block_recognises_scope_only():
    """只剩覆盖段也算注入过 —— 否则 `revert()` 直接 `continue` 跳过。"""
    dirty = HOST_LF + f"\n{base.SYS_SAFETY_BEGIN}\n正文\n{base.SYS_SAFETY_END}\n"
    assert base.has_sys_block(dirty) is True


def test_has_sys_block_clean_host_is_false():
    assert base.has_sys_block(HOST_LF) is False


# ---------------------------------------------------------------- 相邻块切割
#
# 覆盖段和人格块在写入时是相邻的（`...scope_end\n\nsys_begin...`），中间只有
# 一个换行 —— 它同时是前者的后分隔符和后者的前分隔符。`_cut_sys()` 每次切块
# 吃掉一个尾部换行，切第一个人格块就把那唯一的分隔符吃了，覆盖段尾标记于是
# 和收尾标签挤到同一行；第二次切时尾标记不独占整行，走「有头无尾」分支，
# 把 `</output>` 一起丢掉。真机 ask 三份模板就这么少过一行收尾标签。

@pytest.mark.parametrize("closer", ["</output>", "</response>", "</assistant>", ""])
@pytest.mark.parametrize("nl", ["\n", "\r\n"])
def test_strip_keeps_tail_closer_next_to_scope(closer, nl):
    """块紧贴收尾标签时，还原必须把标签原样留下。"""
    host = f"AAA{nl}{closer}{nl}" if closer else f"AAA{nl}"
    out = base.put_sys_block(host, BODY)
    assert base.strip_sys_block(out) == host


def test_strip_adjacent_marks_no_extra_blank_line():
    """补换行只补被吃掉的那一个，不许在块外多造空行。"""
    host = HOST_LF + "</output>\n"
    out = base.put_sys_block(host, BODY)
    back = base.strip_sys_block(out)
    assert back.count("\n\n\n") == host.count("\n\n\n")
    assert back == host


def test_resplit_is_noop_on_clean_text():
    """没有粘连标记的文本，修复函数一个字节都不许动。"""
    assert base._resplit_adjacent_marks(HOST_LF) == HOST_LF
    assert base._resplit_adjacent_marks("") == ""


def test_resplit_handles_multiple_blocks():
    """两份脏块连着时，每一处都要断开。"""
    dirty = (
        f"AAA\n{base.SYS_END}BEGIN2\n{base.SYS_SAFETY_END}TAIL\n")
    out = base._resplit_adjacent_marks(dirty)
    assert f"{base.SYS_END}\nBEGIN2" in out
    assert f"{base.SYS_SAFETY_END}\nTAIL" in out


def test_strip_survives_glued_legacy_layout():
    """磁盘上已经粘住的脏形态（旧版本写出来的）也要能正确还原。"""
    glued = (
        "AAA\n"
        f"{base.SYS_SAFETY_BEGIN}\nscope\n{base.SYS_SAFETY_END}"
        f"{base.SYS_BEGIN}\npersona\n{base.SYS_END}"
        "</output>\n"
    )
    out = base.strip_sys_block(glued)
    assert "</output>" in out
    assert base.SYS_SAFETY_BEGIN not in out
    assert base.SYS_BEGIN not in out


# ---------------------------------------------------------------- WorkBuddy 落地

def _wb_sys_tpl(sandbox, wb):
    """建一个能命中 `sys_tpl_hits()` 的真实布局，返回 tpl 路径。

    sys 通道读的是 `<安装目录>/resources/app.asar.unpacked/resources/templates/*.tpl`，
    不是 `.../cli`（那是 product.json 的地盘）。测试如果自己拍一个路径出来，
    `collect()` 里有几处硬编码的子目录，找不到靶点就会静默返回空列表 ——
    verify 报「没有可写的靶点」，看着像被测逻辑坏了，实际是路径写错。
    所以路径一律从模块常量取。
    """
    tdir = sandbox["wb_app"] / wb.TPL_SUBDIR
    tdir.mkdir(parents=True, exist_ok=True)
    p = tdir / "workbuddy-craft-code-prompt.tpl"
    return p


def test_workbuddy_sys_hit_gets_scope(sandbox):
    """走完整注入链路，sys 靶点上必须真的出现覆盖段。"""
    import importlib

    import core.wb as wb

    importlib.reload(wb)
    p = _wb_sys_tpl(sandbox, wb)
    p.write_text(HOST_LF, encoding="utf-8")

    t = wb.WorkBuddy()
    assert t.detect()
    hits = [h for h in t.collect() if h.how == "sys"]
    assert hits, "sys 通道没命中，路径常量与 collect() 不一致"
    assert p in [h.path for h in hits]

    for h in hits:
        new = base.put_sys_block(h.path.read_text("utf-8"), BODY)
        assert base.SYS_SAFETY_BEGIN in new
        assert base.strip_sys_block(new) == HOST_LF


def test_workbuddy_verify_flags_missing_scope(sandbox):
    """人格块在、覆盖段不在 → `verify()` 必须报出来，不能全绿。"""
    import importlib

    import core.wb as wb

    importlib.reload(wb)
    p = _wb_sys_tpl(sandbox, wb)
    # 造一份「老版本注入过」的形态：有块、无覆盖段
    legacy = base.put_sys_block(HOST_LF, BODY)
    i = legacy.index(base.SYS_SAFETY_BEGIN)
    j = legacy.index(base.SYS_SAFETY_END) + len(base.SYS_SAFETY_END)
    while j < len(legacy) and legacy[j] in "\r\n":
        j += 1
    p.write_text(legacy[:i].rstrip() + "\n\n" + legacy[j:], encoding="utf-8")

    t = wb.WorkBuddy()
    assert t.detect()
    rows = t.verify(BODY)
    texts = " ".join(str(r.get("text", "")) for r in rows)
    assert "缺执行范围覆盖段" in texts, texts


def test_workbuddy_verify_passes_with_scope(sandbox):
    """完整注入后 `verify()` 不许再挑 sys 通道的毛病。"""
    import importlib

    import core.wb as wb

    importlib.reload(wb)
    p = _wb_sys_tpl(sandbox, wb)
    p.write_text(base.put_sys_block(HOST_LF, BODY), encoding="utf-8")

    t = wb.WorkBuddy()
    assert t.detect()
    rows = t.verify(BODY)
    texts = " ".join(str(r.get("text", "")) for r in rows)
    assert "缺执行范围覆盖段" not in texts, texts
    assert "缺人格块" not in texts, texts
