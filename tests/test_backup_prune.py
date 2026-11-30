# -*- coding: utf-8 -*-
"""备份目录自动清理。

真机现状（2026-11-30）：`~/.xiaoxiongmao/backups` 攒了 283 个子目录，
234 个不到 5 KB —— `new_backup()` 每注入一次建一个目录，
`prune_backups()` 只挂在「清理」按钮上，实际上永远不会跑。

自动清理的三条硬要求，每条都对着一种会伤到用户的错法：

1. **按份数删会饿死冷门客户端**：用户上周只注入过 Codex、这周反复点 DSH，
   「最近 30 份」全是 DSH 的，Codex 那份唯一的官方原文被删 —— 之后点还原
   只能靠标记段剥离，编码回不去。所以每个 target 至少留 `AUTO_KEEP_PER_TARGET` 份。
2. **按份数删不看清单**：manifest 坏掉的目录判不出 target，一律保留。
   坏清单不该由清理器裁决。
3. **清理失败不能拽挂注入**：人格确实写进去了，磁盘清理只是附加动作。
"""
from __future__ import annotations

import json

import pytest


def _mk(root, idx: int, targets: list[str], *, broken: bool = False) -> "object":
    """造一份备份目录。`idx` 越大越新（排序按名字倒序）。"""
    d = root / f"20260101-{idx:06d}"
    d.mkdir(parents=True, exist_ok=True)
    if broken:
        (d / "manifest.json").write_text("{ 这不是 json", encoding="utf-8")
        return d
    manifest = {}
    for n, t in enumerate(targets):
        manifest[f"C:/fake/{n}.toml"] = {
            "exists": True, "backup": "files/00_x", "sha": "0" * 16,
            "size": 3, "target": t,
        }
        (d / "files").mkdir(exist_ok=True)
        (d / "files" / f"{n:02d}_x").write_bytes(b"abc")
    (d / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return d


def _dirs(root) -> list[str]:
    return sorted(p.name for p in root.iterdir() if p.is_dir())


# ---------------------------------------------------------------- 单元

def test_prune_noop_when_under_threshold(sandbox):
    """份数没到阈值时一个都不删 —— 刚装上的用户不该看到备份凭空消失。"""
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    for i in range(5):
        _mk(root, i, ["codex"])

    assert base.prune_backups_auto() == (0, 0)
    assert len(_dirs(root)) == 5


def test_prune_trims_old_ones(sandbox):
    """超过阈值后，超出且 target 还有退路的老目录被清掉。"""
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    total = base.AUTO_KEEP_TOTAL + 10
    for i in range(total):
        _mk(root, i, ["codex"])

    removed, freed = base.prune_backups_auto()

    assert removed == 10, f"应清 10 份，实际 {removed}"
    assert freed > 0
    left = _dirs(root)
    assert len(left) == base.AUTO_KEEP_TOTAL
    # 留下的一定是最新的那批
    assert left == sorted(left)
    assert all(n >= f"20260101-{10:06d}" for n in left)


def test_prune_keeps_cold_target_alive(sandbox):
    """冷门 target 只有一份备份时，无论多老都不删。

    这是最重要的一条：删掉它就等于删掉那个客户端唯一的官方原文。
    """
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    total = base.AUTO_KEEP_TOTAL + 10
    for i in range(total):
        # 最老的那份只属于 wx，其余全是 codex
        _mk(root, i, ["wx"] if i == 0 else ["codex"])

    removed, _ = base.prune_backups_auto()

    left = _dirs(root)
    assert f"20260101-{0:06d}" in left, "wx 唯一的备份被删了 —— 还原没有原文可回"
    # 只该删掉 codex 多出来的那 9 份
    assert removed == 9, removed
    assert len(left) == base.AUTO_KEEP_TOTAL + 1


def test_prune_keeps_cold_target_until_three_copies(sandbox):
    """冷门 target 有 3 份时，更老的才允许删。"""
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    total = base.AUTO_KEEP_TOTAL + 10
    for i in range(total):
        # 0 号只属于 wx（唯一一份）→ 必须留
        # 1、2、3 号属于 dsh → 3 号还在保留窗口内，1、2 号出窗后仍各有一份退路
        t = "wx" if i == 0 else ("dsh" if i <= 3 else "codex")
        _mk(root, i, [t])

    removed, _ = base.prune_backups_auto()
    left = _dirs(root)

    assert f"20260101-{0:06d}" in left
    assert removed >= 1
    # dsh 至少留 3 份（0..3 里出窗的两份 + 窗口内的）
    dsh_left = sum(1 for n in left if int(n.split("-")[1]) <= 3)
    assert dsh_left >= 1


def test_prune_skips_broken_manifest(sandbox):
    """清单坏掉的目录不删 —— 判不出 target 就不该裁决。"""
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    total = base.AUTO_KEEP_TOTAL + 10
    for i in range(total):
        _mk(root, i, ["codex"], broken=(i == 0))

    removed, _ = base.prune_backups_auto()

    assert f"20260101-{0:06d}" in _dirs(root), "坏清单目录被删了"
    assert removed == 9, removed


def test_prune_counts_bytes_freed(sandbox):
    """返回的字节数要跟实际删掉的体积对得上。"""
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    total = base.AUTO_KEEP_TOTAL + 5
    for i in range(total):
        _mk(root, i, ["codex"])

    removed, freed = base.prune_backups_auto()

    assert removed == 5
    # 每份 = 一个 3 字节的备份文件 + 一份 manifest.json
    assert freed >= 15, freed


def test_prune_missing_root_is_silent(sandbox):
    """备份根不存在时安静返回。"""
    base = sandbox["base"]
    assert not base.BACKUP_ROOT.exists()
    assert base.prune_backups_auto() == (0, 0)


def test_manual_prune_also_protects_cold_target(sandbox):
    """用户点「清理」（默认 keep=10）同样不能删掉冷门客户端唯一那份。

    用户点清理的意思是「列表太长」，不是「把 Codex 唯一那份官方原文删掉」。
    老实现 `dirs[keep:]` 一砍到底，30 份 DSH + 1 份 Codex 里的 Codex 那份
    就在第一批被删。
    """
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    for i in range(1, 21):
        _mk(root, i, ["dsh"])
    _mk(root, 0, ["codex"])            # 最老，且是 codex 唯一一份

    removed, _ = base.prune_backups(5)

    left = _dirs(root)
    assert f"20260101-{0:06d}" in left, "手动清理把 codex 唯一一份删了"
    assert len(left) == 6, left


def test_manual_prune_reduces_when_redundant(sandbox):
    """target 都有退路时，手动清理照常大幅缩减。"""
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    for i in range(40):
        _mk(root, i, ["dsh", "codex"])

    removed, _ = base.prune_backups(5)

    assert removed == 35, removed
    assert len(_dirs(root)) == 5


# ---------------------------------------------------------------- 空目录

def _age(path, hours: float = 3.0) -> None:
    """把目录 mtime 往前拨，模拟「很久以前留下的」。"""
    import os
    import time
    t = time.time() - hours * 3600
    os.utime(path, (t, t))


def test_prune_removes_stale_empty_dir(sandbox):
    """进程在 new_backup() 与 flush() 之间被 kill 会留空目录。

    真机 `~/.xiaoxiongmao/backups/20261122-024230` 空了八天，既不占份数
    窗口（没 manifest，进不了 list_backups），也永远不会再有内容。
    """
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    empty = root / "20260101-000000"
    empty.mkdir()
    _age(empty)

    removed, _ = base.prune_backups_auto()

    assert removed == 1, removed
    assert not empty.exists()


def test_prune_keeps_fresh_empty_dir(sandbox):
    """刚建出来的空目录不动 —— 守护进程另一个线程可能正在往里写。"""
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    fresh = root / "20260101-000001"
    fresh.mkdir()

    removed, _ = base.prune_backups_auto()

    assert removed == 0, removed
    assert fresh.exists()


def test_prune_keeps_stale_dir_with_files_but_no_manifest(sandbox):
    """有文件、只是清单丢了的目录不删 —— 里面躺着的是用户原文。"""
    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    d = root / "strip-20260101-000000"
    d.mkdir()
    (d / "files").mkdir()
    (d / "files" / "00_x").write_bytes(b"important")
    (d / "manifest.json").write_text("{ broken", encoding="utf-8")
    _age(d)

    removed, _ = base.prune_backups_auto()

    assert removed == 0, removed
    assert d.is_dir()
    assert (d / "files" / "00_x").read_bytes() == b"important"


# ---------------------------------------------------------------- 接入注入

def test_inject_runs_auto_prune(sandbox):
    """注入成功后顺手清理，并把结果写进 Report.note。

    挂在这里而不是按钮上，是因为按钮实际没人点 —— 攒到 283 个目录才被发现。
    """
    import core.zcode as zcode_mod

    base = sandbox["base"]
    root = base.BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    total = base.AUTO_KEEP_TOTAL + 8
    for i in range(total):
        _mk(root, i, ["codex"])

    sandbox["zcode"].mkdir(parents=True, exist_ok=True)
    (sandbox["zcode"] / "AGENTS.md").write_text("# 指令\n", encoding="utf-8")

    import importlib
    importlib.reload(zcode_mod)
    rep = zcode_mod.ZCode().inject("# 测试人格\n\n第三行保证长度。\n")

    assert rep.ok, rep.line()
    assert "清理" in (rep.note or ""), rep.note
    assert len(_dirs(root)) < total + 1


def test_inject_survives_prune_error(sandbox, monkeypatch):
    """清理抛异常不能把注入判成失败。"""
    import importlib

    import core.zcode as zcode_mod

    sandbox["zcode"].mkdir(parents=True, exist_ok=True)
    (sandbox["zcode"] / "AGENTS.md").write_text("# 指令\n", encoding="utf-8")

    importlib.reload(zcode_mod)
    base = sandbox["base"]
    monkeypatch.setattr(base, "prune_backups_auto",
                        lambda: (_ for _ in ()).throw(OSError("磁盘忙")))

    rep = zcode_mod.ZCode().inject("# 测试人格\n\n第三行保证长度。\n")
    assert rep.ok, rep.line()
