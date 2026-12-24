"""在 Gitee 上建发行版并挂附件。

用法：
    set GITEE_TOKEN=xxxx            # 或写到 ~/.xiaoxiongmao/gitee-token.txt
    python tools/gitee_release.py                 # 建 v1.5.13
    python tools/gitee_release.py --only-check    # 只验 token 是否可用
    python tools/gitee_release.py --ver 1.5.14 --tag v1.5.14

Token 获取：https://gitee.com/profile/personal_access_tokens
权限至少勾 projects（仓库读写）。只建发行版 + 传附件，不动代码。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

import requests

OWNER = "xxmtttt"
REPO = "pojia-xm"
API = f"https://gitee.com/api/v5/repos/{OWNER}/{REPO}"
UA = {"User-Agent": "xm-publish/1.0"}
ROOT = Path(__file__).resolve().parents[1]
TOKEN_FILE = Path.home() / ".xiaoxiongmao" / "gitee-token.txt"


def token() -> str:
    t = (os.environ.get("GITEE_TOKEN") or "").strip()
    if t:
        return t
    if TOKEN_FILE.is_file():
        return TOKEN_FILE.read_text(encoding="utf-8").strip()
    print("缺 token：设 GITEE_TOKEN 环境变量，或写入", TOKEN_FILE)
    sys.exit(2)


def check(tok: str) -> bool:
    # 仓库 2026-12 起是私有的：不带 token 读仓库接口一律 404（Not Found Project）
    r = requests.get(f"{API}", params={"access_token": tok}, headers=UA, timeout=40)
    if r.status_code != 200:
        print("仓库不可读", r.status_code, r.text[:120])
        return False
    j = r.json()
    print(f"仓库 {j['full_name']}  private={j['private']}  default={j['default_branch']}")
    r2 = requests.get(f"https://gitee.com/api/v5/user", params={"access_token": tok}, headers=UA, timeout=40)
    if r2.status_code != 200:
        print("token 无效：", r2.status_code, r2.text[:160])
        return False
    u = r2.json()
    print(f"身份 {u.get('login')} ({u.get('name')})  id={u.get('id')}")
    return True


def upload(token_: str, release_id: int, path: Path) -> str:
    """传单个附件，返回下载地址；失败返回空串。"""
    url = f"{API}/releases/{release_id}/attach_files"
    with path.open("rb") as fh:
        files = {"file": (path.name, fh, "application/octet-stream")}
        r = requests.post(url, params={"access_token": token_}, headers=UA, files=files, timeout=600)
    if r.status_code not in (200, 201):
        print(f"  附件 {path.name} 上传失败 {r.status_code} {r.text[:160]}")
        return ""
    j = r.json()
    link = j.get("browser_download_url") or j.get("download_url") or ""
    print(f"  附件 {path.name} -> {link}")
    return link


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ver", default="1.5.13")
    ap.add_argument("--tag", default="")
    ap.add_argument("--repo", default="")
    ap.add_argument("--only-check", action="store_true")
    args = ap.parse_args()
    tag = args.tag or f"v{args.ver}"

    tok = token()
    if not check(tok):
        return 1
    if args.only_check:
        return 0

    notes_path = ROOT / f"RELEASE-{args.ver}.md"
    if not notes_path.is_file():
        print("缺发布说明", notes_path)
        return 2
    body = notes_path.read_text(encoding="utf-8")

    exe = ROOT / "_release" / f"xiaoxiongmao-pojia-{args.ver}.exe"
    sums = ROOT / "_release" / f"SHA256SUMS-release-{args.ver}.txt"
    extra = ""
    if exe.is_file():
        h = hashlib.sha256(exe.read_bytes()).hexdigest()
        extra = (
            "\n\n---\n\n## 下载\n\n"
            f"本页附件：`{exe.name}`（{exe.stat().st_size:,} B）\n\n"
            "```text\n"
            f"sha256  {h}\n"
            "```\n\n"
            "其它镜像：\n"
            f"- GitHub https://github.com/SusieCommons/pojia-xm/releases/tag/{tag}\n"
            f"- GitLab https://gitlab.com/verinot/pojia-xm/-/releases/{tag}\n\n"
            "核对：`certutil -hashfile <文件名> SHA256`\n"
        )

    payload = {
        "access_token": tok,
        "tag_name": tag,
        "name": args.ver,
        "body": body + extra,
        "target_commitish": "main",
        "prerelease": False,
    }
    r = requests.post(f"{API}/releases", data=payload, headers=UA, timeout=120)
    if r.status_code not in (200, 201):
        print("建发行版失败", r.status_code, r.text[:300])
        return 3
    j = r.json()
    rid = j["id"]
    print(f"发行版已建 id={rid}  tag={j.get('tag_name')}  {j.get('html_url', '')}")

    for p in (exe, sums):
        if p.is_file():
            upload(tok, rid, p)

    r2 = requests.get(f"{API}/releases/{rid}", headers=UA, timeout=60)
    if r2.status_code == 200:
        j2 = r2.json()
        print("最终附件：", [(a.get("name"), a.get("size")) for a in j2.get("assets", [])])
        print("页面：", j2.get("html_url", ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
