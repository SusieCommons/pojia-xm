# -*- coding: utf-8 -*-
"""Codex `config.toml` 的键剥离：字节保真。

`_strip_cfg_key()` 的作用是「把注入写进去的那行键摘掉，剩下的当备份原文」。
它产出的字节会成为 `Backup` 里的**可信原文**，还原时被 `write_orig()`
原样搬回用户磁盘 —— 也就是说，这个函数的任何字节级误差都会永久落到
用户的配置文件上。

这组测试守三件事，每一条都对应一个真实踩过的坑：

  1. **BOM 不许凭空出现。** 老实现按 `("utf-8-sig", "utf-8", ...)` 顺序
     试编码，`utf-8-sig` 永远成功，于是无 BOM 的 UTF-8 配置剥完变带 BOM。
     TOML 规范不允许 BOM，还原后客户端可能整份读空。
  2. **行尾不许被统一。** `"\\n".join()` 硬写 LF；CRLF 的配置还原后每行都变，
     逐字节比对全红。
  3. **编码不许被改变。** GBK 的配置备份进去还是 GBK，还原后用户文件不变。
"""
from __future__ import annotations

from core import codex

KEY_LINE = 'model_instructions_file = "C:\\\\Users\\\\x\\\\.codex\\\\xm-persona.md"'
BOM = b"\xef\xbb\xbf"


def _cfg(newline: str = "\n", with_key: bool = True) -> str:
    rows = ["model_provider = \"custom\"", "model = \"gpt-6.2\""]
    if with_key:
        rows.append(KEY_LINE)
    rows.append("[desktop]")
    rows.append('followUpQueueMode = "steer"')
    return newline.join(rows) + newline


def test_no_bom_added_to_plain_utf8():
    """无 BOM 的 UTF-8 配置，剥完不许带 BOM。

    这是最要命的一条：`utf-8-sig` 排第一，任何 UTF-8 文件都会被加上 BOM，
    而这份字节会作为「可信原文」在还原时写回用户磁盘。
    """
    raw = _cfg().encode("utf-8")
    assert not raw.startswith(BOM)
    out = codex._strip_cfg_key(raw)
    assert not out.startswith(BOM), out[:8]
    assert b"model_instructions_file" not in out
    assert b"model_provider" in out


def test_bom_preserved_when_original_had_one():
    """原文带 BOM 就还得带 —— 那是用户的文件形态，不是我们该改的。"""
    raw = BOM + _cfg().encode("utf-8")
    out = codex._strip_cfg_key(raw)
    assert out.startswith(BOM), out[:8]
    assert b"model_instructions_file" not in out


def test_crlf_preserved():
    """CRLF 的配置剥完还是 CRLF。

    `"\\n".join()` 会让整份文件的行尾变 LF，还原后 `git diff` 是「每一行都变了」。
    """
    raw = _cfg("\r\n").encode("utf-8")
    out = codex._strip_cfg_key(raw)
    assert b"model_instructions_file" not in out
    assert out.count(b"\r\n") == out.count(b"\n"), "混入了裸 LF"
    assert out.count(b"\r\n") >= 3


def test_lf_stays_lf():
    """原本是 LF 的不许变成 CRLF。"""
    raw = _cfg("\n").encode("utf-8")
    out = codex._strip_cfg_key(raw)
    assert b"\r\n" not in out


def test_gbk_stays_gbk():
    """GBK 配置剥完还是 GBK 字节，还原时用户文件一个字节都不变。"""
    text = _cfg()
    raw = text.encode("gbk")
    out = codex._strip_cfg_key(raw)
    assert b"model_instructions_file" not in out
    # 必须是合法 GBK（不能被转成 UTF-8）
    decoded = out.decode("gbk")
    assert "model_provider" in decoded
    # 关键判据：GBK 编码回来的字节跟解出来的文本一致
    assert decoded.encode("gbk") == out


def test_key_absent_is_identity():
    """没有那行键时原样返回 —— 首次注入的情形，剥了等于没剥。"""
    raw = _cfg(with_key=False).encode("utf-8")
    assert codex._strip_cfg_key(raw) == raw


def test_empty_input():
    assert codex._strip_cfg_key(b"") == b""


def test_undecodable_input_is_identity():
    """猜不出编码时原样返回，不许抛。备份不可用由 `original_bytes()` 兜。"""
    raw = b"\xff\xfe\x00\x01\x02\x03garbage\xff\xff"
    assert codex._strip_cfg_key(raw) == raw


def test_blank_line_collapsed_after_removal():
    """删掉键后留下的连续空行收成一个，否则备份字节和删行后的字节差一行。"""
    raw = (
        'model_provider = "custom"\n'
        "\n"
        + KEY_LINE + "\n"
        "\n"
        'model = "gpt-6.2"\n'
    ).encode("utf-8")
    out = codex._strip_cfg_key(raw)
    assert b"model_instructions_file" not in out
    assert b"\n\n\n" not in out, out
