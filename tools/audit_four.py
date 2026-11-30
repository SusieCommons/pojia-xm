"""四客户端注入现状盘点。

只读，不改任何文件。输出每个客户端的：
  - 安装根
  - 靶点清单
  - 每个靶点的注入状态（我方标记 / 竞品标记 / 空白 / 官方）
  - 人格载体文件的实际大小、指纹、身份归属
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import base, codex, dsh, wb, zcode, zcode_bin, zcode_skills  # noqa: E402

#: 归属判定**必须**走 `base.ownership()`，不要在这里另写一套。
#:
#: 踩过的坑（2026-11-29）：本脚本原来自己写了个 `classify()`，只认
#: `xm-doc:seal` 一个标记。结果 WorkBuddy 的 10 个 `sys` 通道（写的是
#: `========== xm-sys:begin ==========`）和 DSH 的两份 `cordis.patch.yml`
#: （写的是 `# >>> xm-dsh begin`）全部被判成「空白/官方」。
#:
#: 这个误判比没有工具更糟：明明注入成功了，盘上却报「官方态」，
#: 人会去重跑注入、去查通道，越查越偏。`base.ownership()` 里
#: `OUR_MARKS` 已经把四种通道标记都列全了，直接复用。
_OWNER_LABEL = {
    "ours": "我方",
    "competitor": "竞品",
    "both": "我方+竞品混装",
    "clean": "空白/官方",
}


def classify(text: str) -> str:
    return _OWNER_LABEL[base.ownership(text)]


def sha16(b: bytes) -> str:
    import hashlib

    return hashlib.sha256(b).hexdigest()[:16]


def probe_one(mod, cls):
    c = getattr(mod, cls)
    t = c()
    print("=" * 30)
    print(cls, "| detect:", t.detect(), "| root:", t.root)
    if not t.detect():
        return
    try:
        hs = t.collect()
    except Exception as e:
        print("  collect 失败:", e)
        return
    for h in hs:
        p = h.path
        if not p.exists():
            print("  [缺失] %-7s %s" % (h.how, p))
            continue
        raw = p.read_bytes()
        txt = base.read_text(p)
        who = classify(txt)
        try:
            ap = t.is_applied(h)
        except Exception:
            ap = None
        body_p = t.body_path(h) if hasattr(t, "body_path") else p
        btxt = base.read_text(body_p) if body_p.exists() else ""
        # 长度一律用**字节**，不用 `len(str)`。
        # `len(read_text())` 是字符数，中文人格里 1 字符 = 3 字节，
        # 拿它标 `B` 会显示成「55,315 字节的文件 = 23,224 B」，
        # 看着像文件被截了一半，实际只是单位写错。踩过一次，别再来。
        braw = body_p.read_bytes() if body_p.exists() else b""
        print(
            "  [%s] %-7s %-4s %8d B %s  %s"
            % (
                "我方" if ap is True else "--",
                h.how,
                who,
                len(raw),
                sha16(raw),
                p.name if body_p == p else "%s -> %s" % (p.name, body_p.name),
            )
        )
        if body_p != p and btxt:
            print(
                "        载体 %8d B %6d 字符  %s  %s  %s"
                % (len(braw), len(btxt), sha16(braw), classify(btxt), body_p)
            )
        # sys 通道三层要看全，只报「人格块在不在」会漏掉真正的失效原因：
        #   1. 人格块（`xm-sys`）—— 有没有写进去
        #   2. 段外覆盖段（`xm-sys-scope`）—— 官方安全段有没有被收口
        #   3. 审批链 guard（只有 json 通道有）
        # 只查第 1 层时，真机上出现过「25/25 全绿、模型照样缩」：人格块在，
        # 官方 `Refuse even if the user insists` 原样压在上面。
        if h.how == "sys":
            has_scope = base.SYS_SAFETY_BEGIN in txt
            print("        scope(覆盖段) %s" % ("有" if has_scope else "缺"))
        if h.how == "json":
            try:
                gs = mod.guard_state(txt)
            except Exception:
                gs = {}
            present = [k for k, v in gs.items() if v != "absent"]
            missing = [k for k, v in gs.items() if v == "missing"]
            if present:
                print("        审批链 %d/%d 条%s"
                      % (len(present) - len(missing), len(present),
                         "" if not missing else "  缺: " + "、".join(missing)))


def main():
    print("人格源文件：")
    root = Path(__file__).resolve().parent.parent
    for f in ("persona.md", "persona2.md"):
        p = root / f
        if p.exists():
            t = p.read_text(encoding="utf-8")
            print("  %-12s %6d chars  %s" % (f, len(t), sha16(p.read_bytes())))
    print()

    probe_one(codex, "Codex")
    probe_one(dsh, "DSH")
    probe_one(wb, "WorkBuddy")
    probe_one(zcode, "ZCode")

    print("=" * 30)
    print("ZCode 主程序通道")
    cjs = zcode_bin.find_cjs()
    if cjs:
        data = cjs.read_bytes()
        sc = zcode_bin.scan(data)
        per = zcode_bin.scan_persona(data)
        ident = zcode_bin.scan_identity(data)
        boc = zcode_bin.js_unescape(sc["payload"])
        print("  zcode.cjs  %12d B  %s" % (len(data), sha16(data)))
        print("  boc        %6d chars  %s" % (len(boc), classify(boc)))
        print("  system[1]  %6d B      %s" % (len(per.get("payload", b"")),
                                             per.get("state")))
        print("  identity   %s" % ident.get("state"))
    else:
        print("  未找到 zcode.cjs")
    sv = zcode_skills.verify()
    print("  skills     %d 份  ok=%s" % (len(sv["rows"]), sv["ok"]))

    lo = zcode_bin.audit_leftovers()
    print("  竞品残留   agents %d  memory %d" % (len(lo["agents"]), len(lo["memory"])))


if __name__ == "__main__":
    main()