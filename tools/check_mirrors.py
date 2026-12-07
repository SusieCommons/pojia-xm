"""三端发布核对：GitHub / GitLab / Gitee 的 tag、发行版、附件是否齐、是否一致。

用法：
    python tools/check_mirrors.py                 # 核默认版本（读 app.py:VERSION）
    python tools/check_mirrors.py --ver 1.5.13
    python tools/check_mirrors.py --ver 1.5.13 --download   # 真下 exe 比 sha256

只读，不改任何远端。GitHub 匿名 60 次/小时够用；要更高额度可设 GITHUB_TOKEN。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UA = {"User-Agent": "Mozilla/5.0 (xm-check-mirrors)"}

GH_REPO = "SusieCommons/pojia-xm"
GL_PROJECT = "verinot%2Fpojia-xm"
GT_REPO = "xxmtttt/pojia-xm"

# 三个平台对同一份 exe 的落点不同：
#   GitHub  发行版资产（assets）
#   GitLab  附件 >10MB 走 Package Registry，发行版里只有链接
#   Gitee   发行版资产（attach_files），单附件 100MB
MIRRORS = ("GitHub", "GitLab", "Gitee")

#: GitHub 匿名 API 只有 60 次/小时，多跑几遍就 403 rate limit。
#: token 依次从环境变量、用户配置目录取；都没有就按匿名跑，但要把
#: 「限流」和「发行版真缺」区分开 —— 否则会把限流误报成缺项。
GH_TOKEN_FILE = Path.home() / ".xiaoxiongmao" / "github-token.txt"


def gh_token() -> str:
    t = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if t:
        return t
    if GH_TOKEN_FILE.is_file():
        return GH_TOKEN_FILE.read_text(encoding="utf-8").strip()
    return ""


def get(url: str, token: str = "") -> tuple[int, object]:
    h = dict(UA)
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw.strip().startswith(("{", "[")) else raw)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:200]
    except Exception as e:  # 网络层
        return -1, f"{type(e).__name__}: {e}"


def version_from_source() -> str:
    """app.py:VERSION 是唯一真源。"""
    src = ROOT / "app.py"
    if not src.is_file():
        return ""
    m = re.search(r'^VERSION\s*=\s*["\']([\d.]+)["\']', src.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


def gh_release(tag: str, token: str) -> dict:
    s, j = get(f"https://api.github.com/repos/{GH_REPO}/releases/tags/{tag}", token)
    if s != 200 or not isinstance(j, dict):
        hint = ""
        if s == 403 and isinstance(j, str) and "rate limit" in j.lower():
            hint = "（匿名 API 配额用尽：设 GITHUB_TOKEN，或写 " + str(GH_TOKEN_FILE) + "）"
        return {"ok": False, "err": f"HTTP {s} {j}{hint}"}
    assets = {}
    for a in j.get("assets", []):
        assets[a["name"]] = {"size": a.get("size"), "url": a.get("browser_download_url"),
                             "digest": a.get("digest") or ""}
    return {"ok": True, "page": j.get("html_url"), "assets": assets}



def gl_release(tag: str) -> dict:
    s, j = get(f"https://gitlab.com/api/v4/projects/{GL_PROJECT}/releases/{tag}")
    if s != 200 or not isinstance(j, dict):
        return {"ok": False, "err": f"HTTP {s} {j}"}
    links = {}
    for l in (j.get("assets") or {}).get("links", []):
        links[l.get("name")] = l.get("url")
    return {"ok": True, "page": j.get("_links", {}).get("self"), "links": links}


def gt_release(tag: str) -> dict:
    s, j = get(f"https://gitee.com/api/v5/repos/{GT_REPO}/releases/tags/{tag}")
    if s != 200 or not isinstance(j, dict):
        return {"ok": False, "err": f"HTTP {s} {j}"}
    assets = {}
    for a in j.get("assets", []):
        assets[a.get("name")] = {"size": a.get("size"), "url": a.get("browser_download_url")}
    return {"ok": True, "page": f"https://gitee.com/{GT_REPO}/releases/tag/{tag}", "assets": assets}


def sha256_of_local(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 全量巡检
# --all 走的路径：三端各拉一次 tag 列表和 release 列表，比对集合关系。
#
# 判定标准分两种，因为三个仓库的角色不同：
#   GitHub  主仓 —— tag 与 release 必须一一对应，缺一个算失败
#   GitLab / Gitee 镜像 —— tag 必须全（clone 得下来），release 只保证最新版
#                  （镜像不补历史发行版是正常的，只报告不判失败）
# 跨端 tag 集合必须一致，少了就是漏推。

def _names(j, key="name") -> list[str]:
    return [x.get(key, "") for x in j if isinstance(x, dict)] if isinstance(j, list) else []


def gh_all_tags(token: str) -> list[str]:
    s, j = get(f"https://api.github.com/repos/{GH_REPO}/tags?per_page=100", token)
    return _names(j) if s == 200 else []


def gh_all_releases(token: str) -> dict[str, list[str]]:
    s, j = get(f"https://api.github.com/repos/{GH_REPO}/releases?per_page=100", token)
    if s != 200 or not isinstance(j, list):
        return {}
    return {r["tag_name"]: [a["name"] for a in r.get("assets", [])] for r in j}


def gl_all_tags() -> list[str]:
    s, j = get(f"https://gitlab.com/api/v4/projects/{GL_PROJECT}/repository/tags?per_page=100")
    return _names(j) if s == 200 else []


def gl_all_releases() -> dict[str, list[str]]:
    s, j = get(f"https://gitlab.com/api/v4/projects/{GL_PROJECT}/releases?per_page=100")
    if s != 200 or not isinstance(j, list):
        return {}
    return {r["tag_name"]: [l["name"] for l in (r.get("assets") or {}).get("links", [])] for r in j}


def gt_all_tags() -> list[str]:
    s, j = get(f"https://gitee.com/api/v5/repos/{GT_REPO}/tags?per_page=100")
    return _names(j) if s == 200 else []


def gt_all_releases() -> dict[str, list[str]]:
    s, j = get(f"https://gitee.com/api/v5/repos/{GT_REPO}/releases?per_page=100")
    if s != 200 or not isinstance(j, list):
        return {}
    return {r["tag_name"]: [a["name"] for a in (r.get("assets") or [])] for r in j}


def _vkey(tag: str) -> tuple[int, int, int]:
    """按版本号排序。直接 sorted() 是字典序，v1.5.8 会排在 v1.5.14 后面。"""
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", tag)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def run_all() -> int:
    tok = gh_token()
    tags = {"GitHub": gh_all_tags(tok), "GitLab": gl_all_tags(), "Gitee": gt_all_tags()}
    rels = {"GitHub": gh_all_releases(tok), "GitLab": gl_all_releases(), "Gitee": gt_all_releases()}

    ok = True
    for name in MIRRORS:
        t, r = set(tags[name]), set(rels[name])
        missing = sorted(t - r, key=_vkey)
        print(f"\n[{name}]  tag {len(t)}  release {len(r)}")
        if name == "GitHub":
            print("  tag 无 release:", missing or "无")
            if missing:
                ok = False
            extra = sorted(r - t, key=_vkey)
            if extra:
                print("  release 无 tag:", extra); ok = False
        else:
            # 镜像只发最新版是正常的，列出来但不判失败
            print("  tag 无 release:", missing or "无", "（镜像不补历史发行版，正常）" if missing else "")
        if r:
            newest = max(r, key=_vkey)
            print(f"  最新发行版 {newest}: {len(rels[name][newest])} 个资产 {rels[name][newest]}")

    # 跨端 tag 集合
    union = set().union(*tags.values())
    print("\n[跨端]")
    for name in MIRRORS:
        miss = sorted(union - set(tags[name]), key=_vkey)
        print(f"  {name} 缺 tag:", miss or "无")
        if miss:
            ok = False
    print("\n结论:", "三端 tag 集合一致" + ("；GitHub tag↔release 一一对应" if ok else "；有缺项，见上"))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ver", default="")
    ap.add_argument("--all", action="store_true", help="巡检三端全部 tag 与发行版的对应关系")
    ap.add_argument("--download", action="store_true", help="下载三端 exe 比 sha256（慢，~53MB）")
    args = ap.parse_args()

    if args.all:
        return run_all()


    ver = args.ver or version_from_source()
    if not ver:
        print("没拿到版本号：用 --ver 指定，或确认 app.py 里有 VERSION")
        return 2
    tag = ver if ver.startswith("v") else "v" + ver
    exe_name = f"xiaoxiongmao-pojia-{ver}.exe"
    sums_name = f"SHA256SUMS-release-{ver}.txt"
    print(f"核对 {tag}   exe={exe_name}")

    gh = gh_release(tag, gh_token())
    gl = gl_release(tag)
    gt = gt_release(tag)

    # 本地产物（有就以它为基准）
    local_exe = ROOT / "_release" / exe_name
    local_sha = sha256_of_local(local_exe) if local_exe.is_file() else ""
    if local_sha:
        print(f"本地 {exe_name}  {local_exe.stat().st_size:,} B  sha256 {local_sha[:16]}…")
    else:
        print(f"本地没有 {exe_name}（跳过基准比对）")

    ok = True

    print("\n[GitHub]")
    if not gh["ok"]:
        print("  发行版缺失:", gh["err"]); ok = False
    else:
        print("  页面:", gh.get("page"))
        for n in (exe_name, sums_name):
            a = gh["assets"].get(n)
            if not a:
                print(f"  缺附件 {n}"); ok = False
            else:
                d = (a.get("digest") or "").replace("sha256:", "")
                print(f"  {n}  {a['size']:,} B  digest {d[:16] + '…' if d else 'n/a'}")
                if local_sha and n == exe_name and d and d != local_sha:
                    print("    ! digest 与本地不一致"); ok = False

    print("\n[GitLab]")
    if not gl["ok"]:
        print("  发行版缺失:", gl["err"]); ok = False
    else:
        print("  链接:", gl.get("page"))
        for n in (exe_name, sums_name):
            if n in gl["links"]:
                print(f"  {n} -> {gl['links'][n][:90]}")
            else:
                print(f"  缺链接 {n}"); ok = False
        print("  注意：GitLab 附件 >10MB 走 Package Registry，发行版页面只挂链接")

    print("\n[Gitee]")
    if not gt["ok"]:
        print("  发行版缺失:", gt["err"]); ok = False
    else:
        print("  页面:", gt.get("page"))
        for n in (exe_name, sums_name):
            a = gt["assets"].get(n)
            if not a:
                print(f"  缺附件 {n}"); ok = False
            else:
                print(f"  {n}  {a.get('size') or '?'} B")

    if args.download:
        print("\n[下载校验]")
        urls = {}
        if gh["ok"] and exe_name in gh["assets"]:
            urls["GitHub"] = gh["assets"][exe_name]["url"]
        if gt["ok"] and exe_name in gt["assets"]:
            urls["Gitee"] = gt["assets"][exe_name]["url"]
        if gl["ok"] and exe_name in gl["links"]:
            urls["GitLab"] = gl["links"][exe_name]
        for name, url in urls.items():
            try:
                req = urllib.request.Request(url, headers=UA)
                h = hashlib.sha256(); n = 0
                with urllib.request.urlopen(req, timeout=300) as resp:
                    for chunk in iter(lambda: resp.read(1 << 20), b""):
                        h.update(chunk); n += len(chunk)
                d = h.hexdigest()
                same = (not local_sha) or d == local_sha
                print(f"  {name:7s} {n:,} B  {d[:16]}…  {'一致' if same else '不一致!'}")
                ok = ok and same
            except Exception as e:
                print(f"  {name:7s} 下载失败 {type(e).__name__}: {e}"); ok = False

    print("\n结论:", "三端齐全一致" if ok else "有缺项，见上面标记")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
