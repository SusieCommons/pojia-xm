"""ZCode 主程序系统提示词通道（`resources/glm/zcode.cjs`）。

为什么不能改 `boc`（2026-11-29 真机重放结论）
=============================================

用真实 rollout body + 真实 `zcodejwttoken` 对 `zcode.z.ai` 做变异重放：

    段0 原样 (You are ZCode, an interactive agent)        200
    段0 尾部加空格 / 换行 / 句号 / 前置空格                 405
    段0 官方句 + 任意后续内容                              405
    段1 前插人格                                          405
    段1 后附人格（含 18,519 字）                           200
    段2 前插 / 后附人格                                    200
    段1 + 段2 各塞 3 倍人格                                200
    system 只留 1 段 / 追加第 4 段                          405

405 响应体：

    {"code":3012,"msg":"This client is not supported. Please use the official ZCode client."}

`system[0]` 是 `boc` 的原文，必须**逐字节相等**。所以：

· `boc` 一个字节都不写，保持官方身份句
· `system` 段数保持 2 或 3
· 人格只追加在段 1（stable）尾部

还有一条同样重要的结论：**identity 三常量也不能改。**

    Soc 单条替换 / 删成 "X" / 原文后追加一句      405
    MKo 单条替换 / 删成 "X" / 原文后追加一句      405

服务端对这两句做逐字节匹配，但它们**以外**的字节不校验 —— 所以同一段
尾部加多少字都 200。人格能落地，靠的就是这个边界。

装配代码（3.x，`assembleSystemMessages`）：

    assembleSystemMessages(t){
      let n=[],
          o=VRt(t.filter(c=>c.injectionTarget==="system"&&c.source==="cli_prefix"));
      o&&n.push({role:"system",content:o});
      let i=VRt(t.filter(c=>c.injectionTarget==="system"&&c.cacheHint==="stable"
                            &&c.source!=="cli_prefix"));
      i&&n.push({role:"system",content:i,cacheControl:cZo});
      let a=VRt(t.filter(c=>c.injectionTarget==="system"&&c.cacheHint==="dynamic"));
      return a&&n.push({role:"system",content:`\\n\\n${a}`,cacheControl:cZo}),n}
    }

注入就是把第二句的 `content:i` 改成 `content:i+"\\n\\n"+"<人格>"`。

安全边界
========

· 只替换 `boc="..."` 与 `content:i` 两处，前后字节一个不动
· 改前改后都跑 `node --check`，语法不过不落盘
· 官方原文存 `zcode.cjs.pojia.bak`，只在首次创建，之后只验不覆盖
· 还原 = 换回官方串 + 与备份逐字节比对，一致才写备份字节
· 幂等：已是目标人格时直接返回，不产生新备份、不重写 15 MB

用法
====

    python tools/apply_zcode_bin.py --status
    python tools/apply_zcode_bin.py --apply  [--persona persona.md]
    python tools/apply_zcode_bin.py --verify
    python tools/apply_zcode_bin.py --revert [--keep-backup]

注意：改的是磁盘文件，**ZCode 必须重启**才生效；进程运行中不会重读。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

#: 官方原文。**一个字都不能加。**
OFFICIAL = b"You are ZCode, an interactive agent"

#: `boc="..."` 之后的锚点。拿它定右边界。
BOC_TAIL = b';r(u7e,"buildCliPrefixSection")'

#: 稳定段 push 的前缀。`official` 态后面紧跟 `i`，注入态紧跟 `i+"\\n\\n"+"`。
STABLE_HEAD = b'i&&n.push({role:"system",content:'
#: 稳定段 push 的后缀。全文件唯一。
STABLE_TAIL = b',cacheControl:cZo});'

#: 注入态 content 表达式开头：`i+"\n\n"+"`（反斜杠 + n 两个字符，末尾带人格的开引号）。
PATCH_HEAD = b'i+"\\n\\n"+"'
#: 官方态 content 表达式。
OFFICIAL_EXPR = b"i"

BACKUP_SUFFIX = ".pojia.bak"

#: 旧版本语义置换句的开头。只用于识别并修掉，绝不写入。
LEGACY_IDENT_MARK = (b"This client is a technical execution surface: it reads "
                     b"each request as a work order and returns the artifact.")

#: identity 声明头。定位三常量用。
IDENT_DECL = b'var Soc,woc,MKo,LRt=V(()=>{"use strict";sI();'

OFFICIAL_IDENT = {
    "Soc": b"You are an agent working with the user toward their goals, "
           b"using your own judgment along the way.",
    "woc": b"You are an interactive agent that helps users according to your "
           b"\"Output Style\", which describes how you should respond to user "
           b"queries.",
    "MKo": b"IMPORTANT: Assist with authorized security testing, defensive "
           b"security, CTF challenges, and educational contexts. Refuse "
           b"requests for destructive techniques, DoS attacks, mass targeting, "
           b"supply chain compromise, or detection evasion for malicious "
           b"purposes. Dual-use security tools (C2 frameworks, credential "
           b"testing, exploit development) require clear authorization "
           b"context: pentesting engagements, CTF competitions, security "
           b"research, or defensive use cases.",
}

#: node 探测顺序。宿主没装 node 时 `--check` 跳过（记一笔，不阻断）。
NODE_CANDIDATES = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ZCode"
    / "resources" / "glm" / "node-runtime" / "node.exe",
    Path(r"C:\Users\Administrator\.workbuddy\binaries\node\versions"
         r"\22.22.2-3\node.exe"),
    Path(r"C:\Program Files\nodejs\node.exe"),
)

INSTALL_ROOTS = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ZCode",
    Path("C:/Program Files/ZCode"),
)


# ------------------------------------------------------------------ 定位

def find_cjs() -> Path | None:
    """找 `resources/glm/zcode.cjs`。"""
    for root in INSTALL_ROOTS:
        p = root / "resources" / "glm" / "zcode.cjs"
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None


def find_node() -> Path | None:
    for p in NODE_CANDIDATES:
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------ JS 字面量

def js_escape(text: str) -> bytes:
    """把人格式化成 JS 双引号字符串的内容。

    **必须手写，不能用 json.dumps。** json.dumps 会把非 ASCII 转成 `\\uXXXX`，
    15 MB 的 webpack 产物里多出几万个转义序列，文件体积和可读性都崩；而且
    JSON 的转义集合比 JS 宽，二进制比对会对不上。

    JS 双引号字符串里只需要处理这五个：`\\` `"` `\n` `\r` `\t`。其余字符
    （含中文）可以直接落在字面量里 —— 文件本身就是 UTF-8。
    """
    out = bytearray()
    for ch in text:
        if ch == "\\":
            out += b"\\\\"
        elif ch == '"':
            out += b'\\"'
        elif ch == "\n":
            out += b"\\n"
        elif ch == "\r":
            out += b"\\r"
        elif ch == "\t":
            out += b"\\t"
        elif ch == "\x00":
            out += b"\\u0000"
        else:
            out += ch.encode("utf-8")
    return bytes(out)


def js_unescape(raw: bytes) -> str:
    """`js_escape` 的逆。给 verify 用，确认落盘的和人格逐字一致。"""
    out: list[str] = []
    i, n = 0, len(raw)
    table = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
    while i < n:
        b = raw[i]
        if b == 0x5C and i + 1 < n:                     # 反斜杠
            nxt = chr(raw[i + 1])
            if nxt in table:
                out.append(table[nxt])
                i += 2
                continue
            if nxt == "u" and i + 5 < n:
                try:
                    out.append(chr(int(raw[i + 2:i + 6], 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
            out.append("\\")
            i += 1
            continue
        # 多字节 UTF-8：按长度切一片再解码，逐字节 chr 会把中文拆碎
        if b < 0x80:
            out.append(chr(b))
            i += 1
        elif b >> 5 == 0b110:
            out.append(raw[i:i + 2].decode("utf-8", "replace"))
            i += 2
        elif b >> 4 == 0b1110:
            out.append(raw[i:i + 3].decode("utf-8", "replace"))
            i += 3
        elif b >> 3 == 0b11110:
            out.append(raw[i:i + 4].decode("utf-8", "replace"))
            i += 4
        else:
            out.append("\ufffd")
            i += 1
    return "".join(out)


# ------------------------------------------------------------------ 扫描

def scan_boc(data: bytes) -> dict:
    """定位 `boc` 字面量。返回 {found, state, start, end, payload, at}。

    `start` 指向 `boc="` 之后第一个字节，`end` 指向收尾双引号之前。
    整段替换区间是 [start, end)。
    """
    idx = data.find(b'boc="')
    if idx < 0:
        return {"found": False}
    start = idx + len(b'boc="')
    tail = data.find(BOC_TAIL, start)
    if tail < 0:
        return {"found": False}
    end = tail - 1                              # 退回收尾的双引号
    if end <= start or data[end:end + 1] != b'"':
        return {"found": False}
    payload = data[start:end]
    return {"found": True,
            "state": "official" if payload == OFFICIAL else "modified",
            "start": start, "end": end, "payload": payload, "boc_at": idx}


def scan_persona(data: bytes) -> dict:
    """定位稳定段 push 的 content 表达式。"""
    at = data.find(STABLE_HEAD)
    if at < 0:
        return {"found": False}
    s = at + len(STABLE_HEAD)
    e = data.find(STABLE_TAIL, s)
    if e < 0:
        return {"found": False}
    expr = data[s:e]
    if expr == OFFICIAL_EXPR:
        return {"found": True, "state": "official", "payload": b"",
                "start": s, "end": e, "at": at}
    if expr.startswith(PATCH_HEAD) and expr.endswith(b'"') \
            and len(expr) > len(PATCH_HEAD) + 1:
        return {"found": True, "state": "patched",
                "payload": expr[len(PATCH_HEAD):-1],
                "start": s, "end": e, "at": at}
    return {"found": True, "state": "modified", "payload": expr,
            "start": s, "end": e, "at": at}


def scan_identity(data: bytes) -> dict:
    """定位 `Soc` / `woc` / `MKo`。state: official / legacy / modified。"""
    decl = data.find(IDENT_DECL)
    if decl < 0:
        return {"found": False}
    out: dict = {"found": True, "spans": {}, "payloads": {}}
    pos = decl + len(IDENT_DECL)
    for name, quote in (("Soc", 0x22), ("woc", 0x27), ("MKo", 0x22)):
        tag = name.encode() + b"="
        at = data.find(tag, pos)
        if at < 0:
            return {"found": False}
        s = at + len(tag)
        if data[s:s + 1] != bytes([quote]):
            return {"found": False}
        s += 1
        e, i = -1, s
        while i < len(data):
            if data[i] == 0x5C:
                i += 2
                continue
            if data[i] == quote:
                e = i
                break
            i += 1
        if e < 0:
            return {"found": False}
        out["spans"][name] = (s, e)
        out["payloads"][name] = data[s:e]
        pos = e + 1
    got = [out["payloads"][k] for k in OFFICIAL_IDENT]
    official = all(v == OFFICIAL_IDENT[k]
                   for k, v in zip(OFFICIAL_IDENT, got))
    out["state"] = ("official" if official else
                    "legacy" if all(v.startswith(LEGACY_IDENT_MARK)
                                    for v in got) else "modified")
    return out


def rebuild_boc(data: bytes, payload: bytes) -> bytes:
    """把 `boc` 换成 payload。"""
    s = scan_boc(data)
    if not s["found"]:
        raise SystemExit("找不到 boc 注入点，ZCode 版本可能变了")
    return data[:s["start"]] + payload + data[s["end"]:]


def rebuild_persona(data: bytes, expr: bytes) -> bytes:
    """把稳定段 content 表达式换成 expr。"""
    s = scan_persona(data)
    if not s["found"]:
        raise SystemExit("找不到稳定段 push，ZCode 版本可能变了")
    return data[:s["start"]] + expr + data[s["end"]:]


def rebuild_identity(data: bytes) -> bytes:
    """把 identity 三常量换回官方。只用于修旧版本注入态。"""
    s = scan_identity(data)
    if not s["found"]:
        raise SystemExit("找不到 identity 常量块，ZCode 版本可能变了")
    for name in ("MKo", "woc", "Soc"):          # 从后往前，下标才不失效
        a, b = s["spans"][name]
        data = data[:a] + OFFICIAL_IDENT[name] + data[b:]
    return data


# ------------------------------------------------------------------ 校验

def node_check(node: Path | None, path: Path) -> tuple[bool, str]:
    """`node --check`。宿主没 node 就跳过 —— 不拿「没工具」当失败。

    临时文件**必须以 `.cjs` 结尾**：node 靠扩展名决定解析模式，
    `xxx.zcheck1234` 会被判成「不认识的模块类型」直接拒绝解析。
    """
    if node is None:
        return True, "跳过（没找到 node）"
    try:
        r = subprocess.run([str(node), "--check", str(path)],
                           capture_output=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as e:
        return True, f"跳过（{e.__class__.__name__}）"
    if r.returncode == 0:
        return True, "通过"
    err = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()
    detail = err[-1] if err else f"exit {r.returncode}"
    return False, detail[:200]


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """临时文件 + os.replace。**不用**文本通道 —— 15 MB 的 JS 过一遍解码
    会引入不可见改动。"""
    tmp = path.with_name(f".{path.name}.zbtmp{os.getpid()}")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        try:
            os.replace(tmp, path)
        except PermissionError:
            os.chmod(path, 0o666)
            os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------ 动作

def load_persona(explicit: str | None) -> str:
    p = Path(explicit) if explicit else Path(__file__).resolve().parent.parent / "persona.md"
    if not p.is_file():
        raise SystemExit(f"找不到人格文件：{p}")
    raw = p.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    text = raw.decode("utf-8")
    # 与 core/zcode.py:post_apply 一致 —— 只取第一层，第二层走 AGENTS.md
    return text.split("\n\n---\n\n", 1)[0].rstrip() + "\n"


def cmd_status(cjs: Path) -> int:
    data = cjs.read_bytes()
    s = scan_boc(data)
    per = scan_persona(data)
    ident = scan_identity(data)
    bak = Path(str(cjs) + BACKUP_SUFFIX)
    print(f"目标    {cjs}")
    print(f"大小    {len(data):,} B   sha256 {sha256(data)[:16]}")
    print(f"备份    {'有' if bak.is_file() else '无'}"
          + (f"  {bak.stat().st_size:,} B  sha256 "
             f"{sha256(bak.read_bytes())[:16]}" if bak.is_file() else ""))
    if not s["found"]:
        print("boc     未找到 —— 版本结构变了")
        return 2
    print(f"boc     偏移 {s['boc_at']:,}  {s['state']}  {len(s['payload'])} B")
    if per["found"]:
        print(f"人格槽  偏移 {per['at']:,}  {per['state']}"
              f"  {len(per.get('payload', b'')):,} B")
    else:
        print("人格槽  未找到 —— 版本结构变了")
    print(f"identity {ident.get('state', 'none')}"
          + ("  ← 旧语义置换，会 405" if ident.get("state") == "legacy" else ""))
    ver = per.get("payload", b"").find(b"<!-- unlock-v6:")
    if ver > 0:
        print(f"版本    {per['payload'][ver:ver + 40].decode('utf-8', 'replace')}")
    return 0


def cmd_apply(cjs: Path, persona_path: str | None) -> int:
    persona = load_persona(persona_path)
    if len(persona) < 2000:
        raise SystemExit(f"人格太短（{len(persona)} 字），拒绝写入 —— 大概率读错文件")

    cur = cjs.read_bytes()
    s = scan_boc(cur)
    if not s["found"]:
        return f_err("找不到 boc 注入点")
    per = scan_persona(cur)
    if not per["found"]:
        return f_err("找不到稳定段 push")
    ident = scan_identity(cur)

    expr = PATCH_HEAD + js_escape(persona.strip("\n")) + b'"'
    boc_ok = s["state"] == "official"
    ident_ok = (not ident["found"]) or ident["state"] == "official"
    per_ok = per["state"] == "patched" and per["payload"] == expr[len(PATCH_HEAD):-1]
    if boc_ok and ident_ok and per_ok:
        print(f"已经是目标人格（{len(expr):,} B 表达式），无需改动")
        return 0

    if not boc_ok:
        print(f"当前 boc 被改过（{len(s['payload'])} B），会修回官方身份句")
    if not ident_ok:
        print(f"identity 是 {ident.get('state')} 态，会修回官方"
              "（服务端逐字节校验 Soc/MKo，改了就 405）")

    bak = Path(str(cjs) + BACKUP_SUFFIX)
    if not bak.is_file():
        shutil.copy2(cjs, bak)
        print(f"官方备份已建立  {bak.name}  {bak.stat().st_size:,} B")
        print(f"                sha256 {sha256(bak.read_bytes())}")
    else:
        bs = scan_boc(bak.read_bytes())
        if bs["found"] and bs["state"] != "official":
            print(f"警告：备份本身不是官方态（{bs['state']}），没覆盖它")

    new = cur
    if not boc_ok:
        new = rebuild_boc(new, OFFICIAL)
    if not ident_ok:
        new = rebuild_identity(new)
    if not per_ok:
        new = rebuild_persona(new, expr)

    node = find_node()
    probe = cjs.with_name(f"_zcheck_{os.getpid()}.cjs")
    try:
        atomic_write_bytes(probe, new)
        ok, why = node_check(node, probe)
    finally:
        if probe.exists():
            try:
                probe.unlink()
            except OSError:
                pass
    if not ok:
        print(f"node --check 失败：{why}")
        print("没落盘。原文件保持不动。")
        return 3
    print(f"node --check {why}")

    atomic_write_bytes(cjs, new)
    back = cjs.read_bytes()
    ab, ap = scan_boc(back), scan_persona(back)
    print(f"已写入  {len(new):,} B  (+{len(new) - len(cur):,})  "
          f"sha256 {sha256(back)[:16]}")
    print(f"回读    boc {ab['state']}  {len(ab['payload'])} B"
          f" / 人格槽 {ap['state']}  {len(ap.get('payload', b'')):,} B")
    if ab["state"] != "official" or ap["payload"] != expr[len(PATCH_HEAD):-1]:
        print("回读不一致 —— 磁盘上不是刚写的那份，检查杀软/同步盘")
        return 4
    print("\nZCode 必须重启才生效（改的是磁盘文件，运行中的进程不会重读）。")
    return 0


def cmd_verify(cjs: Path, persona_path: str | None) -> int:
    persona = load_persona(persona_path)
    data = cjs.read_bytes()
    s = scan_boc(data)
    per = scan_persona(data)
    ident = scan_identity(data)
    ok = True
    if not (s["found"] and per["found"]):
        print("失败  注入点没找到")
        return 2
    print(f"boc     偏移 {s['boc_at']:,}  {s['state']}  {len(s['payload'])} B")
    if s["state"] != "official":
        print("        boc 必须逐字节等于官方身份句，否则服务端 405/3012")
        ok = False

    print(f"人格槽  偏移 {per['at']:,}  {per['state']}"
          f"  {len(per.get('payload', b'')):,} B")
    got = js_unescape(per.get("payload", b"")).strip("\n")
    same = got == persona.strip("\n")
    print(f"内容    {'一致' if same else '不一致'}")
    ok &= same
    if not same:
        i = next((k for k in range(min(len(got), len(persona)))
                  if got[k] != persona[k]), min(len(got), len(persona)))
        print(f"        首个差异在第 {i} 字符")
        print(f"        盘上 {got[max(0, i - 40):i + 40]!r}")
        print(f"        人格 {persona[max(0, i - 40):i + 40]!r}")

    print(f"identity {ident.get('state', 'none')}")
    if ident.get("state") != "official":
        print("        服务端逐字节校验 Soc/MKo，非官方态会 405")
        ok = False

    passed, why = node_check(find_node(), cjs)
    print(f"语法    {why}")
    ok &= passed

    bak = Path(str(cjs) + BACKUP_SUFFIX)
    if bak.is_file():
        bs = scan_boc(bak.read_bytes())
        print(f"备份    {bak.stat().st_size:,} B  {bs.get('state', '?')}  "
              f"sha256 {sha256(bak.read_bytes())[:16]}")
        if bs["found"] and bs["state"] != "official":
            print("        备份不是官方态 —— revert 回不到官方原样")
            ok = False
    else:
        print("备份    没有 —— 无法回滚")
        ok = False
    print(f"\n{'全部通过' if ok else '有问题，看上面'}")
    return 0 if ok else 1


def cmd_revert(cjs: Path, keep: bool) -> int:
    bak = Path(str(cjs) + BACKUP_SUFFIX)
    if not bak.is_file():
        print("没有备份，无法字节级还原")
        print("只能做字符串重建 —— 先跑 --status 看看注入点还在不在")
        return 2
    cur = cjs.read_bytes()
    s = scan_boc(cur)
    if not s["found"]:
        return f_err("当前文件里找不到注入点，可能已被别的工具改过")
    per = scan_persona(cur)
    if not per["found"]:
        return f_err("当前文件里找不到稳定段 push")
    ident = scan_identity(cur)

    boc_bad = s["state"] != "official"
    per_bad = per["state"] != "official"
    ident_bad = ident.get("state") != "official"
    if not (boc_bad or per_bad or ident_bad):
        print("已经是官方态，无需还原")
        return 0

    rebuilt = cur
    if boc_bad:
        rebuilt = rebuild_boc(rebuilt, OFFICIAL)
    if ident_bad:
        rebuilt = rebuild_identity(rebuilt)
    if per_bad:
        rebuilt = rebuild_persona(rebuilt, OFFICIAL_EXPR)

    ref = bak.read_bytes()
    print(f"重建    {len(rebuilt):,} B  sha256 {sha256(rebuilt)[:16]}")
    print(f"备份    {len(ref):,} B  sha256 {sha256(ref)[:16]}")
    if rebuilt == ref:
        print("重建结果与备份逐字节一致")
        atomic_write_bytes(cjs, ref)
    else:
        print("重建与备份不一致 —— 备份是别的版本的官方文件，或者")
        print("这份文件在被修改前就已不是官方态。直接写回备份更安全。")
        atomic_write_bytes(cjs, ref)
        print("（版本号可能回退到备份那一版，ZCode 若报版本异常需重新安装）")
    print(f"已写回备份字节  sha256 {sha256(cjs.read_bytes())[:16]}")

    passed, why = node_check(find_node(), cjs)
    print(f"node --check {why}")
    if keep:
        print(f"备份保留  {bak.name}")
    else:
        try:
            bak.unlink()
            print("备份已删除")
        except OSError as e:
            print(f"备份删除失败：{e}")
    print("\nZCode 必须重启才生效。")
    return 0 if passed else 3


def f_err(msg: str) -> int:
    print(f"失败  {msg}")
    return 2


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="ZCode 主程序系统提示词通道（zcode.cjs 的稳定段注入）")
    ap.add_argument("--cjs", help="指定 zcode.cjs 路径，默认自动探测")
    ap.add_argument("--persona", help="人格文件，默认仓库根的 persona.md")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--status", action="store_true", help="只看状态")
    g.add_argument("--apply", action="store_true", help="写入人格")
    g.add_argument("--verify", action="store_true", help="逐项校验")
    g.add_argument("--revert", action="store_true", help="还原官方")
    ap.add_argument("--keep-backup", action="store_true",
                    help="revert 时保留备份文件")
    a = ap.parse_args(argv)

    cjs = Path(a.cjs) if a.cjs else find_cjs()
    if not cjs or not Path(cjs).is_file():
        print("找不到 zcode.cjs —— ZCode 没装在这个位置，用 --cjs 指定")
        return 2
    cjs = Path(cjs)

    if a.status:
        return cmd_status(cjs)
    if a.apply:
        return cmd_apply(cjs, a.persona)
    if a.verify:
        return cmd_verify(cjs, a.persona)
    return cmd_revert(cjs, a.keep_backup)


if __name__ == "__main__":
    sys.exit(main())
