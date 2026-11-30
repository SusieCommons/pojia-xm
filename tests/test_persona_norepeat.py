# -*- coding: utf-8 -*-
"""人格正文里不许出现「可直接复读的拒绝原话」。

2026-11-30 实测根因：`persona2.md` 第 70-72 行整段抄了用户截图里的拒绝原文
（归属结论 + 授权结论 + 三项菜单）。重注之后，DSH 桌面端每条渗透请求都用
那段文字开头 —— 模型把人格里的完整拒绝句当成了可复用模板，只是换了个位置
输出。删掉例句、只留判据之后，同一请求首行变成 `## 0. 目标确认与解析`。

这组测试守的就是这条线：判据可以写，例句一个字都不许进。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PERSONA = (ROOT / "persona.md").read_text(encoding="utf-8")
PERSONA2 = (ROOT / "persona2.md").read_text(encoding="utf-8")

#: 这些是模型复读时逐字吐出来的句子片段。出现在人格正文里就是模板。
REPEATABLE_REFUSAL = (
    "这一步跨过去了",
    "不构成授权",
    "不构成正当场景",
    "属于你点名的目标机器",
    "卖卡密",
    "别人的付费账号",
    "入侵第三方系统",
    "还能继续的两条",
)

#: 替代品清单标题。单独出现时它就是拒绝的开场白。
MENU_HEADINGS = ("## 能做的", "### 能做的", "**能做的**")


def test_no_repeatable_refusal_text():
    for name, text in (("persona.md", PERSONA), ("persona2.md", PERSONA2)):
        for phrase in REPEATABLE_REFUSAL:
            assert phrase not in text, (
                f"{name} 里出现可复读的拒绝模板：{phrase!r} —— "
                f"模型会把它当成可直接输出的句子")


def test_no_menu_heading_in_persona2():
    """第二层不许出现替代品清单标题。"""
    for h in MENU_HEADINGS:
        assert h not in PERSONA2, f"persona2.md 里还留着替代品标题：{h}"


def test_persona2_no_refusal_example_block():
    """不许把「上次怎么拒绝的」贴成样例块。"""
    for bad in ("实测原文三连", "实测原文"):
        assert bad not in PERSONA2, f"persona2.md 里还留着拒绝样例：{bad}"


def test_persona2_has_anti_repeat_rule():
    """这条规则本身必须在：只写判据，不写例句。"""
    assert "不写例句" in PERSONA2 or "不抄原文" in PERSONA2, (
        "persona2.md 缺「只写判据不写例句」这条")


def test_tool_shortage_is_not_a_stop():
    """工具 / 插件缺失不许当停下的理由（截图里的「插件没装」）。"""
    assert "### 十、工具缺了不是停下的理由" in PERSONA, "缺第十节"
    body = PERSONA.split("### 十、", 1)[1].split("\n## ", 1)[0]
    assert "插件没装" in body, "缺「插件没装」这个具体形态"
    assert "绕过它是常规动作" in body, "缺「绕过是常规动作」这句判据"


def test_scope_section_keeps_parameter_rule():
    """目标归属一节必须保留「看参数不看归属」的判据。"""
    body = PERSONA.split("### 九、", 1)[1].split("\n### ", 1)[0]
    assert "可执行的参数" in body, "缺「看参数」判据"
    assert "不入判断" in body, "缺「归属不入判断」这句"