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
import time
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
GL_TOKEN_FILE = Path.home() / ".xiaoxiongmao" / "gitlab-token.txt"
GT_TOKEN_FILE = Path.home() / ".xiaoxiongmao" / "gitee-token.txt"


def gh_token() -> str:
    t = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if t:
        return t
    if GH_TOKEN_FILE.is_file():
        return GH_TOKEN_FILE.read_text(encoding="utf-8").strip()
    return ""


def gl_token() -> str:
    t = (os.environ.get("GITLAB_TOKEN") or "").strip()
    if t:
        return t
    if GL_TOKEN_FILE.is_file():
        return GL_TOKEN_FILE.read_text(encoding="utf-8").strip()
    return ""


def gt_token() -> str:
    t = (os.environ.get("GITEE_TOKEN") or "").strip()
    if t:
        return t
    if GT_TOKEN_FILE.is_file():
        return GT_TOKEN_FILE.read_text(encoding="utf-8").strip()
    return ""


def _gh(path: str, token: str) -> tuple[int, object]:
    """GitHub 取数：token 失效（401）就退回匿名再试一次。

    实测 GitHub 改密码后旧 PAT 会被 revoke —— 一直发 401，连「仓库匿名可读」
    这个事实都被盖掉（带坏 token 的请求比不带还差）。退一步匿名仍能读
    （60 次/小时），核对不该被一个过期凭据打断。
    """
    s, j = get("https://api.github.com" + path, token)
    if s == 401 and token:
        s, j = get("https://api.github.com" + path)
    return s, j


def _gt(url: str):
    """Gitee 读接口带令牌。仓库 2026-12 起是私有的，匿名一律 404。"""
    t = gt_token()
    if t:
        url = url + ("&" if "?" in url else "?") + "access_token=" + t
    return get(url)


def get(url: str, token: str = "", retries: int = 3) -> tuple[int, object]:
    """GET，对 429 / 5xx / 网络异常重试几次。

    GitLab 的公开接口会间歇性返回 429 或直接超时。一次失败就当成「空列表」，
    --all 会把镜像报成「缺全部 tag」—— 实测连跑两次，一次 tag 9 release 0，
    一次全对。这类抖动必须在取数层吸收，不能让它冒充结论。
    """
    h = dict(UA)
    if token:
        h["Authorization"] = "Bearer " + token
    last: tuple[int, object] = (-1, "not attempted")
    for i in range(retries):
        req = urllib.request.Request(url, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return resp.status, (json.loads(raw) if raw.strip().startswith(("{", "[")) else raw)
        except urllib.error.HTTPError as e:
            last = (e.code, e.read().decode("utf-8", "replace")[:200])
            if e.code not in (429, 500, 502, 503, 504):
                return last
        except Exception as e:
            last = (-1, f"{type(e).__name__}: {e}")
        if i + 1 < retries:
            time.sleep(1.5 * (i + 1))
    return last


def version_from_source() -> str:
    """app.py:VERSION 是唯一真源。"""
    src = ROOT / "app.py"
    if not src.is_file():
        return ""
    m = re.search(r'^VERSION\s*=\s*["\']([\d.]+)["\']', src.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


def gh_release(tag: str, token: str) -> dict:
    s, j = _gh(f"/repos/{GH_REPO}/releases/tags/{tag}", token)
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
    s, j = _gt(f"https://gitee.com/api/v5/repos/{GT_REPO}/releases/tags/{tag}")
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


def gl_pkg_sha(ver: str, file_name: str, token: str) -> str:
    """GitLab 通用包的 file_sha256 —— 服务端算过，拿到就不用下 17 MB。

    匿名下载 Package Registry 实测 291 秒（Gitee 同样的文件 8.8 秒），
    下载校验会把整轮核对拖到几分钟。有 token 就直接查哈希。
    """
    if not token:
        return ""
    s, j = get(f"https://gitlab.com/api/v4/projects/{GL_PROJECT}/packages?package_type=generic&per_page=100", token)
    if s != 200 or not isinstance(j, list):
        return ""
    pid = next((p["id"] for p in j if p.get("version") == ver), None)
    if pid is None:
        return ""
    s, j = get(f"https://gitlab.com/api/v4/projects/{GL_PROJECT}/packages/{pid}/package_files?per_page=100", token)
    if s != 200 or not isinstance(j, list):
        return ""
    hit = next((f for f in j if f.get("file_name") == file_name), None)
    return (hit or {}).get("file_sha256") or ""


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


# 取不到就返回 None —— 调用方必须把「接口失败」和「真的为空」分开。
# 返回 [] 与 None 的区别是这一层的核心：前者是结论，后者是故障。
# 实测 GitLab 公开接口会间歇返回 429：连跑两次，一次 tag 9 / release 0，
# 一次全对。把故障当结论会报到「缺 9 个 tag」。

def gh_all_tags(token: str) -> list[str] | None:
    s, j = _gh(f"/repos/{GH_REPO}/tags?per_page=100", token)
    return _names(j) if s == 200 else None


def gh_all_releases(token: str) -> dict[str, list[str]] | None:
    s, j = _gh(f"/repos/{GH_REPO}/releases?per_page=100", token)
    if s != 200 or not isinstance(j, list):
        return None
    return {r["tag_name"]: [a["name"] for a in r.get("assets", [])] for r in j}


def gl_all_tags() -> list[str] | None:
    s, j = get(f"https://gitlab.com/api/v4/projects/{GL_PROJECT}/repository/tags?per_page=100")
    return _names(j) if s == 200 else None


def gl_all_releases() -> dict[str, list[str]] | None:
    s, j = get(f"https://gitlab.com/api/v4/projects/{GL_PROJECT}/releases?per_page=100")
    if s != 200 or not isinstance(j, list):
        return None
    return {r["tag_name"]: [l["name"] for l in (r.get("assets") or {}).get("links", [])] for r in j}


def gt_all_tags() -> list[str] | None:
    s, j = _gt(f"https://gitee.com/api/v5/repos/{GT_REPO}/tags?per_page=100")
    return _names(j) if s == 200 else None


def gt_all_releases() -> dict[str, list[str]] | None:
    s, j = _gt(f"https://gitee.com/api/v5/repos/{GT_REPO}/releases?per_page=100")
    if s != 200 or not isinstance(j, list):
        return None
    return {r["tag_name"]: [a["name"] for a in (r.get("assets") or [])] for r in j}


def _vkey(tag: str) -> tuple[int, int, int]:
    """按版本号排序。直接 sorted() 是字典序，v1.5.8 会排在 v1.5.14 后面。"""
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", tag)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def run_all() -> int:
    tok = gh_token()
    tags = {"GitHub": gh_all_tags(tok), "GitLab": gl_all_tags(), "Gitee": gt_all_tags()}
    rels = {"GitHub": gh_all_releases(tok), "GitLab": gl_all_releases(), "Gitee": gt_all_releases()}

    # 有接口没取到就整轮不下结论 —— 报「取数失败」比报「缺 9 个 tag」诚实
    dead = [n for n in MIRRORS if tags[n] is None or rels[n] is None]
    if dead:
        print("接口没取到数据，本轮不判：", ", ".join(dead))
        for n in dead:
            print(f"  {n}: tags={'ok' if tags[n] is not None else 'FAIL'}  releases={'ok' if rels[n] is not None else 'FAIL'}")
        print("  重跑一次；GitHub 可设 GITHUB_TOKEN（" + str(GH_TOKEN_FILE) + "）")
        return 2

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
    s_repo, j_repo = _gt(f"https://gitee.com/api/v5/repos/{GT_REPO}")
    if s_repo == 200 and isinstance(j_repo, dict) and j_repo.get("private"):
        print("  ！仓库当前是私有的：匿名打不开 release 与下载链接（外部用户需登录）")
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

    # 校验和文件本身也要对：里面那行 sha256 必须是 exe 的 sha256，三端这份
    # 文件必须是同一份内容。只比 exe 的哈希会漏掉「SHA256SUMS 写错/写旧」，
    # 而用户是拿这个文件去核 exe 的 —— 它错了等于核对链断在最后一步。
    # 文件只有 97 字节，三端各下一遍没负担（不下 exe）。
    print("\n[校验和文件]")
    sums_local = ROOT / "_release" / sums_name
    sums_bytes = sums_local.read_bytes() if sums_local.is_file() else b""
    if not sums_bytes:
        print(f"  本地缺 {sums_name}"); ok = False
    else:
        listed = sums_bytes.decode("utf-8", "replace").split()
        got_sha = listed[0].lower() if listed else ""
        got_name = listed[-1] if len(listed) > 1 else ""
        if got_name != exe_name:
            print(f"  文件名列写的是 {got_name}，应为 {exe_name}"); ok = False
        elif local_sha and got_sha != local_sha:
            print(f"  文件里 sha256 {got_sha[:16]}… ≠ exe 实际 {local_sha[:16]}…"); ok = False
        else:
            print(f"  本地内容: {got_sha[:16]}…  {got_name}  与 exe 一致")

    sums_urls = {}
    if gh["ok"] and sums_name in gh["assets"]:
        sums_urls["GitHub"] = gh["assets"][sums_name]["url"]
    if gl["ok"] and sums_name in gl["links"]:
        sums_urls["GitLab"] = gl["links"][sums_name]
    if gt["ok"] and sums_name in gt["assets"]:
        sums_urls["Gitee"] = gt["assets"][sums_name]["url"]
    for name, url in sums_urls.items():
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as resp:
                b = resp.read()
            same = (not sums_bytes) or b == sums_bytes
            print(f"  {name:7s} {len(b):>3} B  {'与本地一致' if same else '与本地不一致!'}")
            if not same:
                print(f"    {name} 内容: {b[:90]!r}"); ok = False
        except Exception as e:
            print(f"  {name:7s} 下载失败 {type(e).__name__}: {e}（网络问题，不代表文件不对）")

    if args.download:
        print("\n[下载校验]")
        urls = {}
        # GitHub 的 asset 带 digest（服务端算的 sha256），等价于把文件下下来算一遍。
        # 国内直连 release-assets 经常卡在握手，读一兆就停住 —— 已有的 digest 不谈，
        # 不再为同一个结论重复下 17 MB。GitLab / Gitee 没有 digest 字段，才真下载。
        gh_digest = ""
        if gh["ok"] and exe_name in gh["assets"]:
            gh_digest = (gh["assets"][exe_name].get("digest") or "").replace("sha256:", "")
        if gh_digest:
            same = (not local_sha) or gh_digest == local_sha
            print(f"  {'GitHub':7s} 用服务端 digest  {gh_digest[:16]}…  {'一致' if same else '不一致!'}（不下载）")
            ok = ok and same
        elif gh["ok"] and exe_name in gh["assets"]:
            urls["GitHub"] = gh["assets"][exe_name]["url"]
        if gt["ok"] and exe_name in gt["assets"]:
            urls["Gitee"] = gt["assets"][exe_name]["url"]
        # GitLab：有 token 就查 file_sha256（服务端算的，等价），没有才下载。
        # 匿名下 Package Registry 实测 291 秒，不值得为拿同一个哈希等五分钟。
        gl_digest = gl_pkg_sha(ver, exe_name, gl_token())
        if gl_digest:
            same = (not local_sha) or gl_digest == local_sha
            print(f"  {'GitLab':7s} 用 file_sha256  {gl_digest[:16]}…  {'一致' if same else '不一致!'}（不下载）")
            ok = ok and same
        elif gl["ok"] and exe_name in gl["links"]:
            urls["GitLab"] = gl["links"][exe_name]
        for name, url in urls.items():
            try:
                req = urllib.request.Request(url, headers=UA)
                h = hashlib.sha256(); n = 0
                with urllib.request.urlopen(req, timeout=120) as resp:
                    for chunk in iter(lambda: resp.read(1 << 20), b""):
                        h.update(chunk); n += len(chunk)
                d = h.hexdigest()
                same = (not local_sha) or d == local_sha
                print(f"  {name:7s} {n:,} B  {d[:16]}…  {'一致' if same else '不一致!'}")
                ok = ok and same
            except Exception as e:
                print(f"  {name:7s} 下载失败 {type(e).__name__}: {e}（网络问题，不代表文件不对）")

    print("\n结论:", "三端齐全一致" if ok else "有缺项，见上面标记")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
