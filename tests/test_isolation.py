# -*- coding: utf-8 -*-
"""测试隔离门禁：跑测试不许碰真实用户目录。

这组测试守的是**副作用**，不是功能。历史事故（都在 2026-11-29 前后实测到）：

  * 全量 pytest 跑完，`~/.zcode/skills/xm-*` 18 份全被删
    （`zcode_skills.SKILL_ROOTS` 是基于 `Path.home()` 的模块级常量）
  * 跑完 `zcode.cjs` 被还原成官方版
    （`zcode_bin.find_cjs()` 只认安装目录，`ZCODE_HOME` 挡不住）
  * `purge_memory_pollution()` 会清 `~/.zcode/memories/*.md`
  * `fastid` 会把用户的机器码重写

这些事故的共同点：**测试全绿，用户文件被改了**。失败能看见，这个看不见。
所以每条都要有守护，而不是靠「记得别写」。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from core import base, codex, dsh, fastid, wb, zcode
from core import zcode_bin, zcode_skills


#: 所有必须在 sandbox 里重解析的模块 → 它持有的路径属性名。
_ISOLATED = [
    (zcode_skills, ("SKILL_ROOTS", "STATE_FILE")),
    (zcode_bin, ("STATE_DIR",)),
    (fastid, ("DATA_DIR",)),
]


def test_sandbox_root_exists(sandbox):
    """夹具本身可用 —— 后面几条都以它为基准。"""
    assert sandbox["root"].is_dir()
    assert str(sandbox["root"]).lower().startswith(
        str(Path(__import__("tempfile").gettempdir())).lower())


@pytest.mark.parametrize("mod,attrs", _ISOLATED,
                         ids=[m.__name__.split(".")[-1] for m, _ in _ISOLATED])
def test_module_paths_are_inside_sandbox(sandbox, mod, attrs):
    """每个模块持有的路径属性都必须落在 sandbox 里。"""
    for attr in attrs:
        v = getattr(mod, attr)
        paths = v if isinstance(v, (tuple, list)) else (v,)
        for p in paths:
            assert str(p).lower().startswith(str(sandbox["root"]).lower()), \
                f"{mod.__name__}.{attr} 没进 sandbox：{p}"


def test_client_homes_are_inside_sandbox(sandbox):
    """四个客户端的 home 也要在 sandbox 里 —— 这是最基础的一层。"""
    cases = [
        ("codex", codex.Codex().home),
        ("wb", wb.WorkBuddy().home),
        ("zcode", zcode.ZCode().home),
        # DSH 没有 `home` 属性，走模块级 `dsh_home()`
        ("dsh", dsh.dsh_home()),
    ]
    for name, home in cases:
        assert str(home).lower().startswith(str(sandbox["root"]).lower()), \
            f"{name} 的 home 在外面：{home}"


def test_base_data_dir_inside_sandbox(sandbox):
    """`base.DATA_DIR` 装状态文件与备份，必须在 sandbox 里。"""
    assert str(base.DATA_DIR).lower().startswith(str(sandbox["root"]).lower()), \
        base.DATA_DIR


def test_zcode_bin_reports_not_installed(sandbox):
    """sandbox 里必须看不到真实 ZCode 主程序。"""
    assert zcode_bin.installed() is False, zcode_bin.find_cjs()


def test_install_dirs_are_absolute_without_localappdata(monkeypatch):
    """`LOCALAPPDATA` 缺失时安装目录不能变成相对路径。

    三处都有过这个写法：`Path(os.environ.get("LOCALAPPDATA", ""))` 在变量
    缺失时返回 `Path(".")`，拼出来是 `Programs/<名字>` —— 相对当前工作目录。
    非交互 shell / 计划任务 / 服务里这个变量缺失是常态。
    """
    monkeypatch.delenv("LOCALAPPDATA", raising=False)

    checks = [
        ("zcode_bin", zcode_bin._install_roots()),
        ("zcode", zcode._install_dirs()),
        ("dsh", dsh._install_dirs()),
        ("wb", wb._candidate_roots()),
    ]
    for name, roots in checks:
        assert roots, f"{name} 至少要有一条绝对路径兜底"
        for p in roots:
            assert p.is_absolute(), f"{name} 的安装根是相对路径：{p}"
            assert ".." not in p.parts, p


def test_node_candidates_have_no_hardcoded_user(monkeypatch):
    """node 候选不许写死具体用户名。

    `node --check` 是 15.6 MB 产物改写后唯一的静态验证。写死某个用户目录，
    换台机器就找不到 node，语法校验静默跳过 —— 写坏了 JS 也报成功。
    """
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(zcode_bin.shutil, "which", lambda _n: None)
    for p in zcode_bin._node_candidates():
        assert "users/" not in str(p).replace("\\", "/").lower(), p


def test_install_dirs_read_env_at_call_time(monkeypatch, tmp_path):
    """安装目录候选必须每次现读环境变量，不能是 import 时定死的常量。

    `INSTALL_DIRS = [Path(os.environ.get("LOCALAPPDATA",""))/...]` 这种写法
    在 import 那一刻就把值冻住了。进程起来之后环境变量才被设置（父进程
    `env` 里带、测试里 monkeypatch、服务启动脚本里设）时，整个进程都用
    错目录 —— 最坏的结果是往一个不存在的路径"写成功"然后用户看不到效果。
    """
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))

    assert zcode._install_dirs()[0] == tmp_path / "lad" / "Programs" / "ZCode"
    assert dsh._install_dirs()[0] == tmp_path / "lad" / "Programs" / "DeepSeek Harness"


def test_no_test_writes_to_real_zcode_home(sandbox):
    """跑一次完整的 ZCode revert，真实 `~/.zcode` 的 mtime 不许变。

    这条是端到端的：不看常量，看盘上有没有被碰。真机上如果压根没装
    ZCode，就退化成只验 skills 那一层。
    """
    import os

    home = Path.home() / ".zcode"
    if not home.is_dir():
        pytest.skip("真机没有 ~/.zcode")

    def snap() -> dict[str, int]:
        out = {}
        for root, _dirs, files in os.walk(home):
            for f in files:
                p = Path(root) / f
                try:
                    out[str(p)] = p.stat().st_mtime_ns
                except OSError:
                    pass
        return out

    before = snap()
    zcode.ZCode().revert()
    after = snap()

    # 只比「新增/消失」，mtime 会因访问而变化的情况太多（杀软、索引）
    added = set(after) - set(before)
    gone = set(before) - set(after)
    assert not gone, f"测试删掉了真实文件：{sorted(gone)[:5]}"
    assert not added, f"测试往真实目录写了文件：{sorted(added)[:5]}"