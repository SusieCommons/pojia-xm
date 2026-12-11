"""发版前校验：所有「当前版本」落点必须等于 app.py:VERSION。

为什么单独做一个
----------------
每次发版靠 tools/bump_1xxx.py 正则替换九个落点。正则漏一条，界面就会
一半新版本一半旧版本，而且**不报错** —— exe 照样能打出来，用户装完
发现标题栏写着旧版本。这类错只能靠扫，不能靠看。

用法：
    python tools/check_version_refs.py
    python tools/check_version_refs.py --strict    # 疑似项也判失败
    python tools/check_version_refs.py --ver 1.5.16  # 按指定版本核（发版前试跑）

判定分两层：
  1. 已知落点（KNOWN）—— 必须等于当前版本，不等就是红的，退出码 1
  2. 疑似落点 —— 全仓扫到的其它版本号，排除历史文档后列出来供人工看；
     只有 --strict 才算失败
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: 历史叙述里出现旧版本是正常的，整类跳过
SKIP_DIRS = {
    ".git", "build", "_wp", "_release", "_scratch", "_snapshot", "_ref",
    "_archive", "_zt", "_dbgdata", "__pycache__", ".pytest_cache",
    "node_modules", ".mypy_cache", ".ruff_cache", "dist",
}
SKIP_FILES = re.compile(r"^(CHANGELOG\.md|RELEASE-.*\.md)$")

#: 已知落点：(文件, 正则, 说明)。正则第一组必须是版本号。
KNOWN: tuple[tuple[str, str, str], ...] = (
    ("app.py", r'^VERSION\s*=\s*"([\d.]+)"', "VERSION 常量"),
    ("core/ticket.py", r'^VER\s*=\s*"([\d.]+)"', "ticket 版本"),
    ("ui/index.html", r'id="ver">v([\d.]+)<', "界面标题栏版本"),
    ("ui/index.html", r'local:"([\d.]+)"', "UPD_MOCK 本地版本"),
    ("ui/index.html", r'version:"([\d.]+) \(preview\)"', "boot 预览版本"),
    ("README.md", r'当前版本 \*\*v([\d.]+)\*\*', "README 当前版本"),
    ("README.md", r'github\.com/SusieCommons/pojia-xm/releases/tag/v([\d.]+)', "README GitHub 链接"),
    ("README.md", r'gitlab\.com/verinot/pojia-xm/-/releases/v([\d.]+)', "README GitLab 链接"),
    ("README.md", r'gitee\.com/xxmtttt/pojia-xm/releases/tag/v([\d.]+)', "README Gitee 链接"),
    # 这个落点被漏了十个版本：pyproject 从 1.5.5 起就没再动过，bump 脚本
    # 只覆盖 app.py / ticket / ui / README。pip 装出来的包版本号是错的。
    ("pyproject.toml", r'^version\s*=\s*"([\d.]+)"', "pyproject 版本"),
)

#: 疑似落点只扫「会显示给用户或写进文档」的地方。代码注释里的「1.4.0 起」
#: 是历史叙述，扫进来只会淹掉真问题。只报与当前版本同 minor 系列的值。
SUSPECT_DIRS = ("ui",)
SUSPECT_FILES = ("README.md",)

VER_RE = re.compile(r"(?<![\d.])(\d+\.\d+\.\d+)(?![\d.])")


def current_version() -> str:
    p = ROOT / "app.py"
    if not p.is_file():
        return ""
    m = re.search(r'^VERSION\s*=\s*"([\d.]+)"', p.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


def iter_source_files():
    """只产出疑似扫描要看的文件：ui 目录与 README。"""
    for d in SUSPECT_DIRS:
        base = ROOT / d
        if not base.is_dir():
            continue
        for dp, dns, fns in os.walk(base):
            dns[:] = [x for x in dns if x not in SKIP_DIRS and not x.startswith("dist1")]
            for fn in fns:
                if fn.endswith((".py", ".html", ".md", ".spec", ".toml", ".js")):
                    yield Path(dp) / fn
    for rel in SUSPECT_FILES:
        p = ROOT / rel
        if p.is_file():
            yield p


def _minor(v: str) -> str:
    parts = v.split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else v


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ver", default="", help="按这个版本核，缺省读 app.py:VERSION")
    ap.add_argument("--strict", action="store_true", help="疑似落点也算失败")
    args = ap.parse_args()

    want = args.ver or current_version()
    if not want:
        print("读不到版本号：app.py 里没有 VERSION")
        return 2
    print("期望版本:", want)
    print("-" * 58)

    bad = 0
    print("--- 已知落点 ---")
    for rel, pat, label in KNOWN:
        p = ROOT / rel
        if not p.is_file():
            print(f"[FAIL] {rel} 不存在（{label}）")
            bad += 1
            continue
        hits = re.findall(pat, p.read_text(encoding="utf-8"), re.M)
        if not hits:
            print(f"[FAIL] {rel}: 找不到 {label}（{pat}）")
            bad += 1
        for h in hits:
            if h == want:
                print(f"[ok]   {rel}  {label} = {h}")
            else:
                print(f"[FAIL] {rel}  {label} = {h}，期望 {want}")
                bad += 1

    print("\n--- 疑似落点（人工确认）---")
    suspect = 0
    for f in iter_source_files():
        try:
            text = f.read_text(encoding="utf-8")
        except Exception:
            continue
        rel = f.relative_to(ROOT).as_posix()
        for m in VER_RE.finditer(text):
            v = m.group(1)
            if v == want or _minor(v) != _minor(want):
                continue
            # 已知落点文件里的旧值已经在上一步报过，这里不再重复
            if rel in {k[0] for k in KNOWN}:
                continue
            line = text[:m.start()].count("\n") + 1
            print(f"  {rel}:{line}  {v}")
            suspect += 1

    if not suspect:
        print("  无")

    print("-" * 58)
    if bad:
        print(f"失败 {bad} 项：已知落点与 {want} 不一致")
        return 1
    if suspect and args.strict:
        print(f"已知落点全部一致；另有 {suspect} 处疑似旧版本（--strict 判失败）")
        return 1
    print(f"已知落点全部等于 {want}" + (f"；{suspect} 处疑似项待人工确认" if suspect else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
