# -*- coding: utf-8 -*-
"""DSH patch 里 `prefix` 的三种形态都必须读得出来。

2026-11-30 排障时踩到的坑：`profiles/desktop/cordis.patch.yml` 里的 prefix 是
**跨物理行的双引号标量**（Web 编辑器导出形态），旧实现只试单行 `json.loads`，
失败后返回第一个片段 —— 长度 6。于是：

* `verify` 报「不是我们写的」，但磁盘上人格明明是完整的；
* `status` 在「已注入 / 未注入」之间来回跳；
* 排障方向被带偏到「人格没写进去」，实际是解析器读不出来。

这组测试把三种形态钉死：块标量、单行双引号、跨行双引号。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.dsh import _home_prefix_of, _quoted_closed, _yaml_unquote  # noqa: E402

BODY = "# 小熊猫\n\n小熊猫是一个本地客户端。\n\n第二段带 `## 标题`。\n"


def test_block_scalar():
    text = "config:\n  prefix: |2-\n    # 小熊猫\n\n    小熊猫是一个本地客户端。\n"
    got = _home_prefix_of(text)
    assert got is not None
    assert "# 小熊猫" in got
    assert "本地客户端" in got


def test_single_line_double_quoted():
    text = 'config:\n  prefix: "# 小熊猫\\n\\n小熊猫是一个本地客户端。"\n'
    got = _home_prefix_of(text)
    assert got == "# 小熊猫\n\n小熊猫是一个本地客户端。"


def test_multiline_double_quoted():
    """Web 编辑器导出的形态：物理换行几十行，逻辑换行靠空行折。"""
    text = (
        'config:\n'
        '  prefix: "# 小熊猫\n'
        '\n'
        '\n'
        '    小熊猫是一个本地客户端。\n'
        '\n'
        '\n'
        '    第二段带 `## 标题`。\n'
        '"\n'
        'next: 1\n'
    )
    got = _home_prefix_of(text)
    assert got is not None, "跨行双引号读不出来"
    assert len(got) > 30, f"只读到 {len(got)} 字符 —— 还是老 bug"
    assert "# 小熊猫" in got
    assert "本地客户端" in got
    assert "第二段带" in got
    assert got.count("\n\n") >= 2, "空行折叠丢了"


def test_multiline_keeps_escapes():
    text = (
        'prefix: "第一行\\n\\n    \\\\   - 带反斜杠的一行\n'
        '"\n'
    )
    got = _home_prefix_of(text)
    assert got is not None
    assert "第一行\n\n" in got
    assert "- 带反斜杠的一行" in got


def test_quoted_closed_detection():
    assert _quoted_closed('"abc"')
    assert not _quoted_closed('"abc')
    assert _quoted_closed('"a\\"b"'), "转义引号不该被当成收尾"
    assert not _quoted_closed('"a\\"b')


def test_unquote_unescapes_newline_and_quote():
    assert _yaml_unquote('"a\\nb"') == "a\nb"
    assert _yaml_unquote('"a\\"b"') == 'a"b'
    assert _yaml_unquote('"a\\\\b"') == "a\\b"


def test_no_prefix_returns_none():
    assert _home_prefix_of("- id: x\n  name: y\n") is None