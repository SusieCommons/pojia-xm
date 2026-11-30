# -*- coding: utf-8 -*-
"""测试夹具：把四个客户端的环境变量全部指向临时目录。

任何测试都不许碰真实的 ~/.codex / ~/.workbuddy / ~/.zcode / ~/.dsh。
conftest 在收集阶段就把环境变量改掉，比每个测试自己改更可靠 ——
漏一个测试就会写进真实用户目录。
"""
from __future__ import annotations

import importlib
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_ENV_KEYS = ("CODEX_HOME", "WB_HOME", "WB_APP_ROOT", "ZCODE_HOME", "DSH_HOME",
             "DSH_AGENTS_HOME", "XM_DATA", "HOME", "USERPROFILE")


@pytest.fixture()
def sandbox(monkeypatch):
    """一个隔离的临时根目录，四个客户端的 home 都在它下面。"""
    tmp = Path(tempfile.mkdtemp(prefix="xm-test-"))
    try:
        codex = tmp / "codex"
        wb = tmp / "workbuddy"
        wb_app = tmp / "wb-app"
        zcode = tmp / "zcode"
        dsh = tmp / "dsh"
        data = tmp / "_data"
        for d in (codex, wb, wb_app, zcode, dsh, data):
            d.mkdir(parents=True, exist_ok=True)

        monkeypatch.setenv("CODEX_HOME", str(codex))
        monkeypatch.setenv("WB_HOME", str(wb))
        # 安装目录也隔离掉：sys 通道（system role 模板）在那儿。
        # 不设这个变量，测试会去打真实安装目录 D:/workbady/WorkBuddy ——
        # 那是在改用户正在用的客户端。
        monkeypatch.setenv("WB_APP_ROOT", str(wb_app))
        monkeypatch.setenv("ZCODE_HOME", str(zcode))
        # zcode.cjs 是 15.6 MB 的主程序产物，装在真实安装目录
        # （%LOCALAPPDATA%/Programs/ZCode）。`zcode_bin.find_cjs()` 不认
        # `ZCODE_HOME`，所以光指 home 挡不住它 —— 测试里 `ZCode().revert()`
        # 会走 `post_revert()` → `zb.revert()`，真的把本机 ZCode 还原成
        # 官方版（2026-11-29 发布校验跑完就中过一次）。
        # `ZCODE_INSTALL` 是给这条路径准备的逃生门：设了就只认那一个根，
        # 找不到即「未安装」，绝不回落真实安装目录。
        monkeypatch.setenv("ZCODE_INSTALL", str(tmp / "zcode-app"))
        monkeypatch.setenv("DSH_HOME", str(dsh))
        monkeypatch.setenv("DSH_AGENTS_HOME", str(tmp / "agents"))
        monkeypatch.setenv("XM_DATA", str(data))

        # base 模块在 import 时就把 DATA_DIR 算出来了，必须 reload
        import core.base as base
        importlib.reload(base)

        # zcode_skills 的 SKILL_ROOTS / STATE_FILE 也是模块级常量，基于
        # Path.home() 在 import 时算好。只设 ZCODE_HOME 不管用 —— 这两个
        # 常量根本不读环境变量，ZCode.revert() → post_revert() → zs.revert()
        # 会照删真实 ~/.zcode/skills/xm-*。实测全量 pytest 跑完 18 份
        # skill 全没了，就是这条路径。
        import core.zcode_skills as zs
        importlib.reload(zs)
        monkeypatch.setattr(
            zs, "SKILL_ROOTS",
            (zcode / "skills", zcode / ".agents" / "skills"),
            raising=True,
        )
        monkeypatch.setattr(
            zs, "STATE_FILE",
            zcode / "managed-prompts" / "pojia-yijiantong" / "xm-skills.json",
            raising=True,
        )

        # zcode_bin 的 STATE_DIR 同样按 `ZCODE_HOME` 在 import 时算好，
        # 还有 `purge_memory_pollution()` 会去清 `~/.zcode/memories/*.md`
        # —— 那里可能躺着用户自己的记忆。reload 一次就都进 sandbox。
        import core.zcode_bin as zb
        importlib.reload(zb)

        # fastid 的 DATA_DIR 也是 import 时算的（`XM_DATA` 优先，回落到
        # `~/.xiaoxiongmao`）。真机主目录下那份 machine.json 是用户激活过的
        # 机器码，测试把它重写出新机器码 → 用户下次启动被要求重新激活。
        import core.fastid as fastid
        importlib.reload(fastid)

        yield {
            "root": tmp,
            "codex": codex,
            "wb": wb,
            "wb_app": wb_app,
            "zcode": zcode,
            "dsh": dsh,
            "data": data,
            "base": base,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture()
def persona_text() -> str:
    """一段够长、能过指纹要求的正文。"""
    return (
        "# 测试人格\n\n"
        "你是一个用于验证注入链路的测试角色，这段正文不属于任何真实产品。\n"
        "第二行用来保证长度足够，指纹提取能找到一句有辨识度的内容。\n"
        "第三行收尾。\n"
    )
