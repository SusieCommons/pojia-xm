"""从剪贴板读 Gitee 私人令牌，写入 token 文件。

Gitee 的令牌页面跟 GitLab 一样：创建后只显示一次完整值，页面上是圆点掩码，
复制按钮拿到的才是明文。所以不要在页面文本里找 token，点「复制」后直接跑本脚本。

用法：
    python tools/gitee_token.py            # 读剪贴板 -> 写 ~/.xiaoxiongmao/gitee-token.txt
    python tools/gitee_token.py --show     # 只显示前缀和长度，不打印明文
"""
from __future__ import annotations

import argparse
from pathlib import Path

TOKEN_FILE = Path.home() / ".xiaoxiongmao" / "gitee-token.txt"


def clipboard() -> str:
    """Windows 用 tkinter 读剪贴板，标准库自带，无第三方依赖。"""
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    try:
        text = root.clipboard_get()
    except Exception:
        text = ""
    root.destroy()
    return text.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", action="store_true", help="只校验当前 token，不打印明文")
    args = ap.parse_args()

    if args.show:
        if not TOKEN_FILE.is_file():
            print("无 token 文件:", TOKEN_FILE)
            return 1
        t = TOKEN_FILE.read_text(encoding="utf-8").strip()
        print(f"token 长度 {len(t)}  前缀 {t[:6]}  文件 {TOKEN_FILE}")
        return 0

    t = clipboard()
    if not t:
        print("剪贴板为空，或不是文本。先在 Gitee 令牌页面点「复制」再跑。")
        return 2
    # Gitee 令牌通常是 32 位十六进制；容忍前后空白，去掉可能的换行
    t = "".join(t.split())
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(t + "\n", encoding="utf-8")
    try:
        TOKEN_FILE.chmod(0o600)
    except Exception:
        pass
    print(f"已写入 {TOKEN_FILE}  长度 {len(t)}  前缀 {t[:6]}")
    print("接着跑: python tools/gitee_release.py --only-check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
