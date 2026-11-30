#!/usr/bin/env python3
"""小熊猫破甲 —— 自动识别本机 AI 客户端，一键注入统一人格。

    python xm.py                  打开窗口（默认）
    python xm.py status           只看状态
    python xm.py apply            给所有已装客户端注入
    python xm.py apply -t codex   只注入 Codex
    python xm.py revert           还原到注入前
    python xm.py apply --dry      只算不写

数据目录：~/.xiaoxiongmao/（备份 + 状态）
"""
from __future__ import annotations

import argparse
import sys
import threading
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from core import LABELS, ORDER, all_targets, resolve  # noqa: E402
from core.zh_argparse import apply_zh  # noqa: E402

TITLE = "小熊猫破甲"
SUB = "自动识别已装的 AI 客户端，选一个注入"


def load_persona(path: str | None = None) -> str:
    p = Path(path) if path else (HERE / "persona.md")
    if not p.exists():
        raise SystemExit(f"找不到人格文件：{p}")
    raw = p.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    text = raw.decode("utf-8", errors="replace")
    if path:
        return text                    # 用户自己写的人格，原样用
    # 源码仓的 persona.md 必须是占位群号（门禁按指纹拦真号）。直接拿它
    # 注入，客户端卡片就会显示「小熊猫交流群 100000000」—— 功能全绿但
    # 用户加不进群。读的时候补一次真号，源头干净，下游不用各自打补丁。
    from core import base
    return base.fill_group(text, HERE)


def load_persona_full(path: str | None = None) -> str:
    """两层拼接版，给 AGENTS.md 用。

    为什么要分两层（取证依据）
    ==========================

    竞品「破甲一键通」8.50 在 ZCode 上是这样布的：

        system[0]  boc       = 第一层（17,886 字符，交付规范）
        AGENTS.md            = 第一层 + 第二层（47,983 字符，前面原样 + 后续 30,059）

    两处内容不一样，是**故意**的：

    - `boc` 走 `cacheHint:"stable"` 前缀缓存。它越长，每轮命中率越差，而且
      `assembleSystemMessages()` 把它单独塞成第一条 system，塞满反而不如留白。
    - `AGENTS.md` 进 `userInstructions`（"OVERRIDE any default behavior"），
      这里才是堆全量的地方 —— 客户端明确要求模型照它做。

    本工具此前两处都写同一份 17 KB，等于把全量规范的额度浪费了。现在：

        boc             ← load_persona()       第一层
        AGENTS.md       ← load_persona_full()  第一层 + 第二层
        skills/xm-*     ← core/zcode_skills.py 原生能力索引

    三层各管一段，互不稀释。
    """
    base = load_persona(path)
    if path:
        return base                     # 用户指定了自定义人格，不再追加
    p2 = HERE / "persona2.md"
    if not p2.exists():
        return base
    raw = p2.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    second = raw.decode("utf-8", errors="replace").strip()
    if not second:
        return base
    return base.rstrip() + "\n\n---\n\n" + second + "\n"


# ---------------------------------------------------------------- CLI

def cmd_status() -> int:
    print(f"{TITLE} · 本机客户端")
    for t in all_targets():
        print(f"  {LABELS[t.name]:<12} {t.status()}")
    # 二进制通道单独一行 —— 它不属于任何一个 Target，写的是宿主程序本体
    from core import zcode_bin as zb
    st = zb.status()
    if st.get("installed"):
        boc_state = {"official": "官方态", "modified": "非官方"}.get(
            st.get("state"), "未知")
        per_state = {"official": "未注入", "patched": "已注入",
                     "modified": "被别人改过"}.get(
            st.get("persona_state"), "未知")
        if st.get("persona_state") == "patched" and st.get("known"):
            per_state = "已注入（认得标记）"
        print(f"  {'zcode.bin':<12} {st['path']}")
        print(f"  {'':12} boc {boc_state} {st['boc_size']} B · "
              f"人格 {per_state} {st['persona_size']:,} B · "
              f"身份 {st.get('ident_state', 'none')} · "
              f"备份 {'有' if st['backup'] else '无'} · "
              f"{'运行中' if st['running'] else '未运行'}")
    else:
        print(f"  {'zcode.bin':<12} 未安装")
    # skill 层单独一行 —— 它跟 bin 通道无关，装了 skill 没改 bin 也是有效状态
    from core import zcode_skills as zs
    sv = zs.verify()
    good = sum(1 for r in sv["rows"] if r[1] == "一致")
    print(f"  {'zcode.skills':<12} {good}/{len(sv['rows'])} 份一致"
          f" · {len(zs.SKILLS)} skill × {len(zs.SKILL_ROOTS)} 套根目录"
          f" · {'齐全' if sv['ok'] else '有缺失'}")
    return 0


def cmd_apply(names, persona_path, dry: bool) -> int:
    # 两层统一交给 `inject()`：吃全量的通道（AGENTS.md / prompt.tpl /
    # patch / model_instructions_file）拿 full，`boc` 那种窄通道由
    # `ZCode.post_apply()` 自己切回第一层。以前这里按 `t.name == "zcode"`
    # 特判、并在外面手工调 `zcode_bin` / `zcode_skills` —— GUI 那条路没有
    # 这段代码，于是 exe 版注入的 ZCode 只有 AGENTS.md，`boc` 和 skills
    # 全是空的。改成挂在基类上之后，三条路（CLI / GUI / 守护）行为一致。
    persona = load_persona_full(persona_path)
    targets = resolve(names)
    if not targets:
        print("没有匹配的目标")
        return 1
    ok = 0
    for t in targets:
        rep = t.inject(persona, dry=dry)
        print("  " + rep.line())
        for s in rep.skipped[:5]:
            print(f"      · {s}")
        if rep.ok:
            ok += 1
    print(f"\n{dry and '预演' or '完成'}：{ok}/{len(targets)} 个目标已处理")
    print("重启客户端后生效")
    return 0 if ok or dry else 1


def cmd_verify(names, persona_path) -> int:
    """逐端体检。磁盘层：文件在不在、块在不在、写进去的是不是这份人格。

    这是 `status` 之后第二步 —— `status` 只数「注入了几处」，
    `verify` 才逐项判「写得对不对」。两条命令分开是因为排障时顺序不同：
    先看覆盖面，再看正确性。
    """
    persona = load_persona_full(persona_path)
    targets = resolve(names)
    if not targets:
        print("没有匹配的目标")
        return 1
    bad = 0
    for t in targets:
        print(f"== {LABELS.get(t.name, t.name)} ==")
        checks = t.verify(persona)
        for c in checks:
            print(("  OK   " if c["ok"] else "  BAD  ") + c["text"]
                  + (f"  —— {c['hint']}" if c.get("hint") else ""))
        n_bad = sum(1 for c in checks if not c["ok"])
        bad += n_bad
        print(f"  {'全部通过' if not n_bad else f'{n_bad} 项有问题'}\n")
    # 主程序通道不属于任何一个 Target，单独体检（用户最常见的就是它没生效）
    if not names or "zcode" in names:
        from core import zcode_bin as zb
        st = zb.status()
        if st.get("installed"):
            print("== ZCode 主程序通道 ==")
            # **必须喂第一层，不能喂全量。** `ZCode.post_apply()` 进 `boc` 的
            # 是 `persona.split("---")[0]`（第二层留给 AGENTS.md），拿全量去
            # 比对必然在结尾判「第 20493 字符起不同」—— 看着像注入坏了，
            # 实际两边都对，只是基准不同。
            layer1 = persona.split("\n\n---\n\n", 1)[0].rstrip() + "\n"
            v = zb.verify(layer1)
            for c in v["checks"]:
                print(("  OK   " if c["ok"] else "  BAD  ") + c["text"]
                      + (f"  —— {c['hint']}" if c.get("hint") else ""))
            if not v["ok"]:
                bad += 1
            print()
    return 0 if bad == 0 else 1


def cmd_revert(names) -> int:
    targets = resolve(names)
    n = 0
    for t in targets:
        # ZCode 的主程序通道和 skill 层由 `post_revert()` 一起收，
        # 这里不再单独调 —— 单独调会跑两遍，第二次报「已经还原」，
        # 用户看到一行成功一行失败，以为还原出问题了。
        rep = t.revert()
        print("  " + rep.line())
        if rep.ok:
            n += 1
    print(f"\n已还原 {n} 个目标")
    return 0


# ---------------------------------------------------------------- GUI

def gui() -> int:
    import tkinter as tk
    from tkinter import messagebox

    ui = ("Microsoft YaHei UI", 10)
    ui_b = ("Microsoft YaHei UI", 11, "bold")
    title_f = ("Microsoft YaHei UI", 16, "bold")

    root = tk.Tk()
    root.title(TITLE)
    root.geometry("760x560")
    root.minsize(680, 480)
    root.configure(bg="#f6f7fb")

    # 顶部
    head = tk.Frame(root, bg="#f6f7fb")
    head.pack(fill="x", padx=22, pady=(18, 6))
    tk.Label(head, text=TITLE, font=title_f, bg="#f6f7fb", fg="#1b1f2a").pack(anchor="w")
    tk.Label(head, text=SUB, font=ui, bg="#f6f7fb", fg="#6b7280").pack(anchor="w", pady=(2, 0))

    # 列表
    body = tk.Frame(root, bg="#ffffff", highlightbackground="#e5e7eb",
                    highlightthickness=1)
    body.pack(fill="both", expand=False, padx=22, pady=10)

    rows = {}
    for i, name in enumerate(ORDER):
        f = tk.Frame(body, bg="#ffffff")
        f.pack(fill="x", padx=14, pady=7)
        var = tk.BooleanVar(value=False)
        cb = tk.Checkbutton(f, text=LABELS[name], variable=var, font=ui_b,
                            bg="#ffffff", activebackground="#ffffff",
                            anchor="w", width=14)
        cb.pack(side="left")
        st = tk.Label(f, text="扫描中…", font=ui, bg="#ffffff", fg="#6b7280", anchor="w")
        st.pack(side="left", fill="x", expand=True)
        rows[name] = (var, st, cb)

    # 按钮
    bar = tk.Frame(root, bg="#f6f7fb")
    bar.pack(fill="x", padx=22, pady=(4, 8))

    def mkbtn(parent, text, cmd, primary=False):
        b = tk.Button(parent, text=text, font=ui_b, relief="flat",
                      bg="#2563eb" if primary else "#e5e7eb",
                      fg="#ffffff" if primary else "#1b1f2a",
                      activebackground="#1d4ed8" if primary else "#d1d5db",
                      activeforeground="#ffffff" if primary else "#1b1f2a",
                      padx=18, pady=7, cursor="hand2", command=cmd)
        return b

    # 日志
    log = tk.Text(root, height=9, font=("Consolas", 9), bg="#0f172a", fg="#cbd5e1",
                  relief="flat", padx=10, pady=8, wrap="word")
    log.pack(fill="both", expand=True, padx=22, pady=(0, 18))
    log.configure(state="disabled")

    def say(msg: str):
        log.configure(state="normal")
        log.insert("end", msg + "\n")
        log.see("end")
        log.configure(state="disabled")

    def scan():
        """探测全部目标。放后台，避免装了很多客户端时界面卡住。"""
        def work():
            for t in all_targets():
                try:
                    s = t.status()
                except Exception as e:                       # noqa: BLE001
                    s = f"探测失败：{e}"
                name = t.name
                root.after(0, lambda n=name, s=s: apply_status(n, s))
            root.after(0, lambda: say("扫描完成。勾选要破甲的客户端，点「开始破甲」。"))

        threading.Thread(target=work, daemon=True).start()

    def apply_status(name: str, text: str):
        var, st, cb = rows[name]
        st.configure(text=text)
        # 能注入的默认勾上；不能注入的灰掉
        usable = "未安装" not in text and "没有文件级靶点" not in text \
                 and "结构未识别" not in text and "无可用靶点" not in text
        if usable:
            var.set(True)
            st.configure(fg="#059669")
        else:
            var.set(False)
            cb.configure(state="disabled")
            st.configure(fg="#9ca3af")

    def do_apply(revert=False):
        picked = [n for n, (v, _, _) in rows.items() if v.get()]
        if not picked:
            messagebox.showinfo(TITLE, "先勾一个客户端")
            return
        action = "还原" if revert else "破甲"
        btn_a.configure(state="disabled")
        btn_b.configure(state="disabled")
        say(f"—— 开始{action}：{', '.join(LABELS[n] for n in picked)}")

        def work():
            try:
                if revert:
                    for t in resolve(picked):
                        rep = t.revert()
                        root.after(0, lambda r=rep: say("  " + r.line()))
                else:
                    persona = load_persona_full(None)
                    for t in resolve(picked):
                        rep = t.inject(persona)
                        root.after(0, lambda r=rep: say("  " + r.line()))
                        for s in rep.skipped[:3]:
                            root.after(0, lambda x=s: say("      · " + x))
                root.after(0, lambda: say(f"—— {action}结束，重启客户端后生效"))
            except Exception:                                # noqa: BLE001
                err = traceback.format_exc(limit=3)
                root.after(0, lambda: say(err))
            finally:
                root.after(0, lambda: (btn_a.configure(state="normal"),
                                       btn_b.configure(state="normal"),
                                       scan()))

        threading.Thread(target=work, daemon=True).start()

    def do_quit():
        root.destroy()

    btn_a = mkbtn(bar, "开始破甲", lambda: do_apply(False), primary=True)
    btn_a.pack(side="left")
    btn_b = mkbtn(bar, "还原", lambda: do_apply(True))
    btn_b.pack(side="left", padx=10)
    mkbtn(bar, "重新扫描", scan).pack(side="left")
    mkbtn(bar, "退出", do_quit).pack(side="right")

    say("正在扫描本机客户端…")
    scan()
    root.mainloop()
    return 0


# ---------------------------------------------------------------- 入口

def main(argv=None) -> int:
    # argparse 的 usage / positional arguments / options 等文案默认是英文，
    # 在 ArgumentParser 构造之前接管 _()，之后加上的 -h 选项才会用中文。
    apply_zh()
    ap = argparse.ArgumentParser(prog="xm", description=TITLE)
    ap.add_argument("cmd", nargs="?", default="gui",
                    choices=["gui", "status", "verify", "apply", "revert",
                             "zcode-bin"])
    ap.add_argument("-t", "--target", action="append",
                    help="codex / wb / zcode / dsh，可重复")
    ap.add_argument("-p", "--persona", help="自定义人格文件")
    ap.add_argument("--dry", action="store_true", help="只算不写")
    ap.add_argument("--action",
                    choices=["status", "apply", "verify", "revert",
                             "skills", "skills-verify", "skills-revert"],
                    help="zcode-bin 子动作，默认 status")
    ap.add_argument("--keep-backup", action="store_true",
                    help="zcode-bin revert 时保留备份")
    a = ap.parse_args(argv)

    # `--action` 只服务 `zcode-bin`。落在别的子命令上时以前是静默丢弃 ——
    # 用户敲 `xm status --action verify` 会看到 status 输出、rc=0，
    # 以为体检过了，实际一个检查都没跑。宁可报错也不能装作成功。
    if a.action and a.cmd != "zcode-bin":
        print(f"错误：--action 只用于 zcode-bin 子命令。"
              f"要体检请用 `xm verify`，要查状态用 `xm status`。")
        return 2

    if a.cmd == "status":
        return cmd_status()
    if a.cmd == "verify":
        return cmd_verify(a.target, a.persona)
    if a.cmd == "apply":
        return cmd_apply(a.target, a.persona, a.dry)
    if a.cmd == "revert":
        return cmd_revert(a.target)
    if a.cmd == "zcode-bin":
        return cmd_zcode_bin(a.action or "status", a.persona, a.dry,
                             a.keep_backup)
    return gui()


def cmd_zcode_bin(action: str, persona_path: str | None, dry: bool,
                  keep: bool) -> int:
    """单独操作主程序通道，绕过 Target 层。给排障用。"""
    from core import zcode_bin as zb

    # skill 层的三个动作不依赖 zcode.cjs 是否存在（用户可能只装了 skill 没改 bin）
    if action in ("skills", "skills-verify", "skills-revert"):
        return _cmd_zcode_skills(action, dry)

    st = zb.status()
    if not st.get("installed"):
        print("ZCode 未安装，或不在默认路径")
        return 2
    if action == "status":
        print(f"目标    {st['path']}")
        print(f"大小    {st['size']:,} B   sha256 {st['sha16']}")
        print(f"boc     {st['state']}   {st['boc_size']} B"
              "   （system[0]，必须是官方身份句）")
        print(f"人格    {st['persona_state']}   {st['persona_size']:,} B"
              "   （system[1] 稳定段尾部）")
        ident = st.get("ident_state", "none")
        if st.get("ident_found"):
            print(f"身份    {ident}   （必须是官方；改动就 405）")
        else:
            print("身份    不适用（该版本无 identity 常量块）")
        print(f"备份    {'有' if st['backup'] else '无'}"
              + (f"  {st['backup_size']:,} B ({st.get('backup_state')})"
                 if st["backup"] else ""))
        print(f"进程    {'运行中' if st['running'] else '未运行'}")
        return 0
    if action == "apply":
        persona = load_persona(persona_path)
        r = zb.apply(persona, dry=dry)
        print(f"{'预演' if dry else '结果'}  {r['note']}")
        if r.get("size"):
            print(f"      {r['size']:,} B  {r.get('delta', 0):+,} B  "
                  f"sha256 {r['sha16']}")
        if r.get("syntax"):
            print(f"      语法 {r['syntax']}")
        if r.get("running"):
            print("      ZCode 正在运行，必须重启才生效")
        return 0 if r["ok"] else 1
    if action == "verify":
        persona = load_persona(persona_path)
        v = zb.verify(persona)
        for c in v["checks"]:
            print(("  OK  " if c["ok"] else "  BAD ") + c["text"]
                  + (f"  —— {c['hint']}" if c.get("hint") else ""))
        print(f"\n{'全部通过' if v['ok'] else '有问题'}"
              + ("（ZCode 运行中，改动未生效）" if v["running"] else ""))
        return 0 if v["ok"] else 1
    r = zb.revert(keep_backup=keep)
    print(f"结果  {r['note']}")
    if r.get("size"):
        print(f"      {r['size']:,} B  {r.get('state')}  sha256 {r['sha16']}")
    if r.get("backup_kept"):
        print("      备份保留")
    return 0 if r["ok"] else 1


def _cmd_zcode_skills(action: str, dry: bool) -> int:
    """skill 层的装 / 查 / 撤。跟 boc 通道分开跑，互不依赖。"""
    from core import zcode_skills as zs

    if action == "skills":
        r = zs.apply(dry=dry)
        print(f"{'预演' if dry else '结果'}  {r['note']}")
        if r.get("roots_made"):
            print("      新建根目录 " + "、".join(r["roots_made"]))
        if dry:
            for root in zs.SKILL_ROOTS:
                print(f"      {root}")
        return 0 if r["ok"] else 1

    if action == "skills-revert":
        r = zs.revert(dry=dry)
        print(f"{'预演' if dry else '结果'}  删除 {r['removed']} 个 skill 目录")
        for p in r["paths"]:
            print(f"      - {p}")
        for e in r["errors"]:
            print(f"      失败 {e}")
        # 竞品那套 pojia-* 在两边都留着，这里主动说一句免得用户以为没删干净
        print("      竞品的 pojia-* 目录未动")
        return 0 if r["ok"] else 1

    v = zs.verify()
    for path, state, want, got in v["rows"]:
        print(f"  {'OK  ' if state == '一致' else 'BAD '} {state}  {path}")
    print(f"\n{'全部一致' if v['ok'] else '有缺失或内容不符'}"
          f"  （{len(v['rows'])} 份 = {len(zs.SKILLS)} skill × {len(zs.SKILL_ROOTS)} 套根目录）")
    return 0 if v["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
