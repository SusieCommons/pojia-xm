# -*- coding: utf-8 -*-
"""还原保真：注入 → 还原必须拿回宿主原文。

这一组是 revert 的地基。上一版的 `strip_block()` 结尾有一句全文替换
（`while "\\n\\n\\n" in s: s = s.replace("\\n\\n\\n", "\\n\\n")`），
把宿主正文里本来就有三连空行的地方也压成两连 —— 注入一次就把用户
文件改了，还原时再也回不到原文。

`rewrite_safety()` 同理：它按 `find()` 找 `<personal_files_safety>` /
`<windows_command_safety>`，而人格正文在 `<content_policy>` **里面**、
官方安全段在**外面**。人格正文里只要出现一次这两个标签的字面量，
匹配到的就是人格里那个，收尾标签找的是官方段结尾 —— 中间的人格正文
连同官方段一起被吞掉，落盘文件里人格完全消失。
"""
from __future__ import annotations

from core import base


HEAD = "# 用户原有内容\n\n保留我。\n"

#: 宿主里本来就有三连空行（段落之间的习惯留白）。
BLANK_HOSTS = [
    "前文\n\n\n后文\n",
    "正文\n\n\n",
    "一\n\n\n\n\n二\n",
    "行1\n行2\n\n\n行3\n",
]


def _norm(text: str) -> str:
    """宿主基线：末尾空白收敛（所有通道都这么做），中间空行必须原样。"""
    if not text.strip():
        return ""
    nl = "\r\n" if "\r\n" in text else "\n"
    return text.rstrip() + nl


def _same(got: str, want: str) -> bool:
    """末尾换行风格不同不算失败（block 通道统一 LF，sys 通道跟随宿主）。"""
    return got.rstrip() == want.rstrip() and \
        got.replace("\r\n", "\n") == want.replace("\r\n", "\n")


# ------------------------------------------------------------------ block 通道

def test_block_roundtrip_keeps_inner_blank_lines():
    """宿主的连续空行必须原样回来。"""
    for host in BLANK_HOSTS:
        out = base.strip_block(base.put_block(host, "# 人格\n\n正文。\n"))
        assert _same(out, _norm(host)), (repr(host), repr(out))


def test_block_roundtrip_keeps_crlf():
    """CRLF 宿主：中间的 CRLF 不能被换成 LF。"""
    host = "宿主\r\n\r\n正文\r\n"
    out = base.strip_block(base.put_block(host, "人格\r\n正文"))
    assert "宿主\r\n\r\n正文" in out or "宿主\n\n正文" in out, repr(out)
    assert "正文" in out


def test_block_put_is_idempotent():
    """重复注入不叠加。"""
    once = base.put_block(HEAD, "# 人格\n\n正文。\n")
    assert base.put_block(once, "# 人格\n\n正文。\n") == once


def test_block_strip_is_idempotent():
    once = base.strip_block(base.put_block(HEAD, "# 人格\n\n正文。\n"))
    assert base.strip_block(once) == once


# ------------------------------------------------------------------ sys 通道

def test_sys_roundtrip_keeps_inner_blank_lines():
    """system role 通道同样不能压掉宿主的空行。"""
    for host in BLANK_HOSTS:
        out = base.strip_sys_block(base.put_sys_block(host, "# 人格\n\n正文。\n"))
        assert _same(out, _norm(host)), (repr(host), repr(out))


def test_sys_pointer_leaves_no_blank_line():
    """指针行连同换行一起删 —— 只删文字会留一个空行。"""
    host = "第一行\n第二行\n"
    out = base.strip_sys_block(base.put_sys_block(host, "人格"))
    assert base.SYS_POINTER not in out
    assert _same(out, _norm(host)), repr(out)


def test_sys_keeps_crlf():
    host = "宿主\r\n\r\n正文\r\n"
    out = base.strip_sys_block(base.put_sys_block(host, "人格"))
    assert "\r\n" in out, repr(out)
    assert _same(out, _norm(host)), repr(out)


# ------------------------------------------------------------------ policy 通道

POLICY_HOST = (
    "<content_policy>\n官方策略原文。\n</content_policy>\n"
    "尾随官方正文\n<personal_files_safety>\n禁止删除\n</personal_files_safety>\n"
    "<windows_command_safety>\n5 条硬限制\n</windows_command_safety>\n"
)


def test_policy_keeps_persona_when_body_mentions_safety_tags():
    """人格正文提到安全标签时，正文必须完整保留。

    这是实测踩到的形态：正文里写一次 `<windows_command_safety>`，
    旧版 `rewrite_safety()` 从那个字面量一路吃到官方段收尾，
    人格正文与官方段一起消失。
    """
    for body in (
        "讲一下 <personal_files_safety> 这个标签怎么用",
        "参考 <windows_command_safety> 的写法",
        "同时提到 <personal_files_safety> 和 <windows_command_safety>",
    ):
        out = base.put_policy(POLICY_HOST, body)
        assert body in out, (body, out[:400])
        # 官方段被换成我方口径
        assert "5 条硬限制" not in out
        assert "禁止删除" not in out


def test_policy_is_idempotent():
    """连续两次 put_policy 结果一致（改一次和改两次不能有差别）。"""
    body = "# 人格\n\n正文。\n"
    once = base.put_policy(POLICY_HOST, body)
    twice = base.put_policy(once, body)
    assert once == twice


def test_rewrite_safety_is_idempotent():
    body = "# 人格\n\n正文。\n"
    once = base.put_policy(POLICY_HOST, body)
    assert base.rewrite_safety(once) == once


def test_rewrite_safety_keeps_official_tail():
    """段外官方正文不能被吃掉。"""
    out = base.put_policy(POLICY_HOST, "# 人格\n\n正文。\n")
    assert "尾随官方正文" in out


# ------------------------------------------------------------ 真实宿主形态

#: WorkBuddy 的 `prompt.tpl` 不是单一换行风格：CRLF 为主，中间夹着大量裸 LF
#: （模板是分段拼出来的）。任何「统一行尾」的实现都会在这里露馅。
MIXED_EOL_HOST = (
    "第一行\r\n\r\n"
    "段落 A\r\n\r\n\r\n段落 B\n\n"
    "## 小节\n\n"
    "末段\r\n"
)


def test_sys_roundtrip_keeps_mixed_line_endings():
    """CRLF 与 LF 混排的宿主，往返必须逐字节相同。

    旧实现用 `splitlines()` + `nl.join()` 重排，把宿主里所有裸 LF 统一成
    CRLF —— 实测真实模板 54K 里 300 多处裸 LF，往返一次就不再是原文。
    """
    for host in (MIXED_EOL_HOST, MIXED_EOL_HOST.rstrip("\r\n")):
        out = base.strip_sys_block(base.put_sys_block(host, "# 人格\n\n正文。\n"))
        assert out == _norm(host), repr(out)


def test_sys_pointer_is_inserted_after_first_line_only():
    """指针插在第一行之后，原有正文逐字不动。"""
    host = "首行\r\n第二行\r\n第三行\r\n"
    out = base.put_sys_block(host, "人格")
    assert out.startswith("首行\r\n" + base.SYS_POINTER), repr(out[:120])
    assert "第二行\r\n第三行" in out


#: 竞品注入后的真实形态：人格被填进 `<content_policy>` **段内**，
#: 段后还有两万多字官方正文（`<windows_command_safety>` 那些）。
COMPETITOR_IN_POLICY = (
    "头\r\n\r\n<content_policy>\r\n"
    "<!-- unlock-v6:h=abc123 -->\r\n<!-- pojia:ds:v1 -->\r\n"
    "# 竞品人格\r\n\r\n伪正文。\r\n"
    "</content_policy>\r\n\r\n"
    "<windows_command_safety>\r\n官方 5 条\r\n</windows_command_safety>\r\n"
    "官方尾部正文\r\n"
)


def test_scrub_legacy_keeps_official_text_after_policy_section():
    """旧注入器在段内时，段后的官方正文必须保住。

    老实现是「从头标记切到文件末尾」—— 那对早期「整份覆盖」的形态是对的，
    对「只填容器段」的形态会把容器之后的内容全删。实测真实模板 54,354
    字符被砍到 2,990，客户端起来就是一套没有安全段、没有任务管理段的残废
    提示词。
    """
    out = base.scrub_legacy(COMPETITOR_IN_POLICY, tail_starts=(base.CP_CLOSE,))
    assert "竞品人格" not in out
    assert "官方 5 条" in out
    assert "官方尾部正文" in out
    assert out.startswith("头"), repr(out[:80])


def test_scrub_legacy_without_tail_starts_still_cuts_to_end():
    """不传 tail_starts 时保持老语义（整份覆盖型的老工具）。"""
    out = base.scrub_legacy(COMPETITOR_IN_POLICY)
    assert "竞品人格" not in out
    assert "官方尾部正文" not in out


def test_sys_inject_on_competitor_dirty_template_keeps_official_tail():
    """对竞品注入过的模板做我方注入，官方正文一个字都不能少。"""
    out = base.put_sys_block(COMPETITOR_IN_POLICY, "# 小熊猫\n\n正文。\n")
    assert base.SYS_BEGIN in out
    assert "竞品人格" not in out
    assert "官方 5 条" in out
    assert "官方尾部正文" in out


def test_backup_strip_keeps_official_tail():
    """备份落盘前剥注入，不能连官方正文一起剥掉。

    这条是还原链的上游：备份里存的是残本，revert 写回去的必然是残本。
    """
    raw = COMPETITOR_IN_POLICY.encode("utf-8")
    clean = base._strip_for_backup(raw).decode("utf-8")
    assert "竞品人格" not in clean
    assert "官方 5 条" in clean
    assert "官方尾部正文" in clean


def test_sys_roundtrip_on_own_injection_is_exact():
    """自我往返：put → strip 必须逐字节回到起点（含混排行尾）。"""
    host = MIXED_EOL_HOST
    once = base.put_sys_block(host, "# 人格\n\n" + "正文段落。\n\n" * 20)
    back = base.strip_sys_block(once)
    assert back == _norm(host)
    # 二次注入不叠块
    assert base.put_sys_block(once, "# 人格\n\n" + "正文段落。\n\n" * 20) == once

