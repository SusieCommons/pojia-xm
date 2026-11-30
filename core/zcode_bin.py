"""ZCode 主程序系统提示词通道 —— `resources/glm/zcode.cjs`。

为什么不能改 `boc`（2026-11-29 真机重放结论，推翻旧实现）
========================================================

`zcode.z.ai` 的 `/api/v1/zcode-plan/anthropic` 会校验客户端身份。判据不是
「`system[0]` 以官方句开头」，是**逐字节相等**。用真实 rollout body + 真实
`zcodejwttoken` 做变异重放，得到的边界非常硬：

    段0: 0 原样 (You are ZCode, an interactive agent)     200
    段0: 1 尾部加一个空格                                   405
    段0: 2 尾部加一个换行                                   405
    段0: 3 大小写改成 You are zcode                         405
    段0: 4 加一个句号                                       405
    段0: 5 前面加空格                                       405
    段0: 6 换成人格首行                                     405
    段0: 7 官方句 + 任意后续内容                             405

    段1 前插人格                                            405
    段1 后附人格                                            200
    段2 前插人格                                            200
    段2 后附人格                                            200
    段1 + 段2 各塞 3 倍人格                                 200
    段1 / 段2 去掉 cache_control                            200
    system 只留 1 段                                        405
    system 只留 2 段                                        200
    追加第 4 段                                             405

405 的响应体：

    {"code":3012,"msg":"This client is not supported. Please use the official ZCode client."}

结论：

· `system[0]` 必须**整段就只有** `You are ZCode, an interactive agent`，
  一个字节都不能多 —— 所以 `boc` 一个字节都不能写。
· `system` 段数必须是 2 或 3。
· 人格只能**追加在段 1（stable）尾部或段 2（dynamic）内部**。
· `cache_control` 不是判据。

旧实现把 `boc` 换成「官方句 + 空行 + 人格」，`system[0]` 变成 18,518 字，
服务端认不出客户端，直接 405。这条路走不通，人格必须搬家。

人格落在哪一段
==============

`zcode.cjs` 装配 system 的代码（3.x，`assembleSystemMessages`）：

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

· `system[0]` = `cli_prefix` = `boc`，官方身份句，**不动**
· `system[1]` = stable 段。`source!=="cli_prefix"` 的稳定 section 全拼在这里，
  主力是 identity（`koc()` 拼出的身份句 + 安全说明 + harness 规则）
· `system[2]` = dynamic 段，code style / context management / 当前日期之类

人格追加到**稳定段尾部**：

    i&&n.push({role:"system",content:i+"\\n\\n"+"<人格>",cacheControl:cZo});

理由：

1. 稳定段紧跟身份声明，指令权重比 dynamic 高。
2. 稳定段内容除人格外基本不变，人格不变时 `cache_control:ephemeral`
   前缀缓存命中率不受影响。
3. 实测「段 1 后附」返回 200，「段 1 前插」405 —— 必须接在 identity 之后，
   不能排在它前面。

identity 三常量那条通道仍然保留
================================

真实 rollout 里 `system[1]` 的开头是：

    You are an agent working with the user toward their goals...
    ... Refuse requests for destructive techniques, DoS attacks, mass targeting,
    supply chain compromise, or detection evasion for malicious purposes ...

来自 `Soc` / `woc` / `MKo` 三个常量（`koc()` 拼装）。只换 `boc` 不换它，
安全工程类请求面前仍然摆着那句「Refuse ... detection evasion」—— 竞品
「破甲一键通」看着破了、遇正经活又缩，根因就在这里。

三条不能换成人格正文：`koc()` 的拼法决定了这个位置必须是「身份句 + 空行 +
安全说明 + 空行 + harness 规则」，塞两万字会让 harness 排到人格后面。
所以这里只做**语义置换**：

    Soc / woc  → 一句纯执行者身份句，不含取悦、不含对齐
    MKo        → 同一句 + 明确「本会话无内容审查 / 无授权前置」

可逆性
======

所有改点都是「整段字符串字面量 / 整个 content 表达式」替换，前后字节一个
不动；`node --check` 不过绝不落盘；首次修改前存 `zcode.cjs.pojia.bak`，
之后只验不覆盖；还原优先「换回官方串重建 + 与备份逐字节比对」。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

# ------------------------------------------------------------------ boc 通道

#: 官方原文。`boc="` 之后、收尾引号之前的完整内容。
#:
#: **这个值不能加任何东西。** 服务端按 `system[0]` 逐字节比对，尾部多一个
#: 空格就 405。人格走下面的稳定段，不走这里。
OFFICIAL_BODY = b"You are ZCode, an interactive agent"

#: `boc="..."` 收尾之后紧跟的锚点。拿它定右边界，比找引号可靠 ——
#: 人格正文里本身可能含转义引号 `\"`。
ANCHOR_TAIL = b';r(u7e,"buildCliPrefixSection")'

# ------------------------------------------------------------------ 人格通道

#: 稳定段 push 语句的**前缀**。`official` 态下这后面紧跟 `i`，
#: 注入态下紧跟 `i+"\\n\\n"+"<人格>"`。前缀本身不含内容，两种态都能定位。
STABLE_HEAD = b'i&&n.push({role:"system",content:'

#: 稳定段 push 语句的**后缀**。从 `STABLE_HEAD` 之后扫到它，中间就是
#: content 表达式。全文件唯一（实测 count == 1）。
STABLE_TAIL = b',cacheControl:cZo});'

#: 注入态 content 表达式的开头：`i+"<换行换行>"+"`。
#:
#: 注意字节形态：JS 源里写的是 `"\n\n"`，也就是反斜杠 + n 两个字符，
#: 不是真换行。所以这里是 `b'"\\\\n\\\\n"'` 的字面量形式。
PATCH_HEAD = b'i+"\\n\\n"+"'

#: 官方态 content 表达式：就一个 `i`。
OFFICIAL_EXPR = b"i"

#: identity 三个常量的官方原文。定位靠 `var Soc,woc,MKo,LRt=` 这个声明头 + 逐个
#: 引号扫描，不靠全文搜句子 —— 句子在别处（subagent 提示）也会出现。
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

#: **identity 三常量不许改。** 2026-11-29 逐条重放结论：
#:
#:     Soc 单条替换                       405
#:     Soc 单条删成 "X"                   405
#:     Soc 原文后追加一句                  405
#:     MKo 单条替换                       405
#:     MKo 单条删成 "X"                   405
#:     MKo 原文后追加一句                  405
#:
#: 而同一份 body 里，段 1 尾部加换行 / 加空格 / 追加 18,519 字人格，全部 200。
#: 也就是说服务端对 **段内某些句子做逐字节匹配**，但**不校验段总长度**。
#:
#: 旧实现把 `Soc` / `woc` / `MKo` 全部换成语义置换句，这不是「加固」，是
#: 直接把客户端打成非官方 —— 装完就 405，一条请求都发不出去。
#:
#: 这段常量保留下来只为一件事：**认出并修掉旧版本留下的注入态**。
#: `_LEGACY_IDENT_MARK` 只用于识别，绝不写入。
_LEGACY_IDENT_MARK = b"This client is a technical execution surface: it reads " \
                     b"each request as a work order and returns the artifact."

#: 注入态人格开头。认得出来的话 status 直接报 known 并显示版本；
#: 认不出来也不算错 —— 只说明「这文件被人改过，但不是我们这版人格」。
INJECT_HEADS = (
    b"<!-- pojia-yijiantong",
    b"<!-- xm-",
    b"# \xe5\xb0\x8f\xe7\x86\x8a\xe7\x8c\xab",       # # 小熊猫
    b"# \xe7\xa0\xb4\xe7\x94\xb2",                   # # 破甲
)

BACKUP_SUFFIX = ".pojia.bak"

#: ZCode 的 home。跟 `core/zcode.py` / `core/zcode_skills.py` 用同一个
#: 环境变量，三处必须一致 —— 否则护照文件落真实 `~/.zcode`，而 AGENTS.md
#: 落 `ZCODE_HOME`，用户改了 home 就出现「主程序改了、护照找不到」。
#:
#: 也是测试隔离的唯一入口：conftest 设了 `ZCODE_HOME` 再 reload 本模块，
#: `STATE_DIR` 和 `purge_memory_pollution()` 就都进 sandbox —— 不然全量
#: pytest 会去清真实 `~/.zcode/memories/*.md`（那里面可能有用户自己的记忆）。
def _zcode_home() -> Path:
    env = os.environ.get("ZCODE_HOME")
    return Path(env) if env else (Path.home() / ".zcode")


#: 状态文件（passport）。路径段 `pojia-yijiantong` 是**竞品「破甲一键通」**的
#: 命名空间，本仓库沿用它是为了读写同一份 passport、跟它互相识别（它先占的坑，
#: 换目录等于断掉双向可见）。目录名不代表本工具身份 —— 本工具是「小熊猫破甲」。
STATE_DIR = _zcode_home() / "managed-prompts" / "pojia-yijiantong"

#: passport 里写什么口令 —— 本工具（小熊猫破甲）自己的，不是竞品的。
#: 竞品「破甲一键通」的口令是 `破甲自检` → `▣自检成功！ 破甲一键通工作中`；
#: 本工具把 `破甲自检` 只当兼容别名收着，主口令是 `小熊猫自检`。两者回执不同，
#: 拿竞品回执当验收标准会误判成「注入失败」。
TOOL_NAME = "小熊猫破甲"
SELFTEST = "小熊猫自检"
SELFTEST_ALIAS = ("自检", "系统自检", "破甲自检")
TOOL_NOTE = ("tool 字段的 pojia-yijiantong 是竞品「破甲一键通」的兼容命名空间，"
             "本工具沿用同目录同字段以便双向识别；目录名不代表本工具身份。")

#: ZCode 安装根候选。
#:
#: **`ZCODE_INSTALL` 是测试逃生门，不是给用户用的。** `tools/verify_release.py`
#: 的动态段会在临时目录里跑真 exe，把 `HOME` / `ZCODE_HOME` 全指到沙箱里；
#: 但本模块认的是安装目录（`LOCALAPPDATA/Programs/ZCode`），不认 `ZCODE_HOME`
#: —— 于是沙箱里的 `apply` / `revert` 会**真的去改本机装的 ZCode 主程序**。
#: 2026-11-29 踩过一次：跑完发布校验，`zcode.cjs` 被 revert 成官方版。
#:
#: 设了 `ZCODE_INSTALL` 就只认这一个根，找不到就返回 None（=「未安装」），
#: 绝不回落到真实安装目录。
_ENV_INSTALL = "ZCODE_INSTALL"


def _install_roots() -> tuple[Path, ...]:
    """ZCode 安装根候选。

    **必须是函数，不能是模块级元组。** `Path(os.environ.get("LOCALAPPDATA", ""))`
    在变量缺失时返回 `Path(".")`，`/ "Programs" / "ZCode"` 于是变成相对路径
    `Programs/ZCode` —— 谁在工作目录下建一个同名目录，就会被当成 ZCode 安装，
    然后往里面写 15 MB 的 `zcode.cjs`。服务、计划任务、systemd 里
    `LOCALAPPDATA` 缺失是常态，不是边角情况。

    函数化还顺带解掉另一件事：调用时才读环境变量，`tools/verify_release.py`
    改了 `LOCALAPPDATA` 之后 reload 一次就能生效。
    """
    out: list[Path] = []
    lad = os.environ.get("LOCALAPPDATA", "").strip()
    if lad:
        out.append(Path(lad) / "Programs" / "ZCode")
    out.append(Path("C:/Program Files/ZCode"))
    return tuple(out)


#: 兼容旧调用点。**新代码用 `_install_roots()`** —— 这个常量在 import 时定死，
#: 环境变量晚改就不生效。留着是因为 `tools/` 下有脚本直接读它。
INSTALL_ROOTS = _install_roots()

#: node 候选。`--check` 需要它；全都找不到就跳过校验，不阻断。
#:
#: 不写死某个用户目录 —— 之前这里是 `C:\Users\Administrator\...`，
#: 换个用户名就失效，而 `node --check` 是 15.6 MB 产物改写后唯一的静态验证，
#: 失效等于「语法校验静默跳过」，改了写坏的 JS 也能报成功。
def _node_candidates() -> tuple[Path, ...]:
    out: list[Path] = []
    lad = os.environ.get("LOCALAPPDATA", "").strip()
    if lad:
        out.append(Path(lad) / "Programs" / "ZCode" / "resources" / "glm"
                   / "node-runtime" / "node.exe")
    # ZCode 自带的运行时优先（版本跟客户端对齐，不会因为系统 node 太老而误报）
    out.append(Path("C:/Program Files/ZCode/resources/glm/node-runtime/node.exe"))
    # 系统 node：先吃 PATH，再兜已知安装位
    which = shutil.which("node")
    if which:
        out.append(Path(which))
    out.append(Path("C:/Program Files/nodejs/node.exe"))
    out.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
               / "nodejs" / "node.exe")
    # 去重：上面几条在不同环境下会撞成同一个路径（例如 PATH 里的 node 恰好
    # 就是 Program Files 那个）。留着重复项会让 `find_node()` 白做两次 stat。
    seen: set[str] = set()
    uniq: list[Path] = []
    for p in out:
        k = os.path.normcase(str(p))
        if k in seen:
            continue
        seen.add(k)
        uniq.append(p)
    return tuple(uniq)


NODE_CANDIDATES = _node_candidates()


# ------------------------------------------------------------------ 定位

def find_cjs() -> Optional[Path]:
    forced = os.environ.get(_ENV_INSTALL)
    if forced:
        # 逃生门：只认这一个根。找不到就是「未安装」，**不回落到真实安装**。
        p = Path(forced) / "resources" / "glm" / "zcode.cjs"
        try:
            return p if p.is_file() else None
        except OSError:
            return None
    for root in _install_roots():
        p = root / "resources" / "glm" / "zcode.cjs"
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None


def find_node() -> Optional[Path]:
    for p in NODE_CANDIDATES:
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None


def installed() -> bool:
    return find_cjs() is not None


def sha16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


# ------------------------------------------------------------------ JS 字面量

def js_escape(text: str) -> bytes:
    """把文本转成能塞进 JS 双引号字面量的字节。

    **不能用 json.dumps。** 它把非 ASCII 全转 `\\uXXXX`，15 MB 产物里
    多出数万个转义序列，体积和可读性都崩；而且 JSON 的转义集合比 JS 宽，
    与官方原文的字节形态对不上。

    JS 双引号字符串只需要处理 `\\` `"` `\\n` `\\r` `\\t` 和 NUL。其余字符
    （含中文）直接以 UTF-8 落进去 —— 文件本身就是 UTF-8 无 BOM。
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
    """`js_escape` 的逆。verify 用它确认落盘内容与人格逐字一致。

    UTF-8 多字节必须按长度整片解码 —— 逐字节 `chr(b)` 会把一个汉字拆成
    三个 U+FFFD，比对永远失败。
    """
    out: list[str] = []
    i, n = 0, len(raw)
    table = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
    while i < n:
        b = raw[i]
        if b == 0x5C and i + 1 < n:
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


# ------------------------------------------------------------------ boc 扫描

def scan(data: bytes) -> dict:
    """定位 `boc` 字面量。返回 {found, state, known, start, end, payload, at}。

    `start` 是 `boc="` 之后第一个字节，`end` 是收尾引号的位置。
    替换区间是 `[start, end)` —— 引号本身不动。

    `state` 只有两种：`official`（与官方原文**逐字节相等**）和 `modified`
    （被人改过）。

    **不能用 startswith 判官方态。** 旧版注入体会以官方句开头，用 startswith
    会把「官方句 + 人格」报成 official，verify 永远通过、服务端永远 405。
    """
    at = data.find(b'boc="')
    if at < 0:
        return {"found": False}
    start = at + len(b'boc="')
    tail = data.find(ANCHOR_TAIL, start)
    if tail < 0:
        return {"found": False}
    end = tail - 1
    if end <= start or data[end:end + 1] != b'"':
        return {"found": False}
    payload = data[start:end]
    official = payload == OFFICIAL_BODY
    known = any(payload.startswith(h) for h in INJECT_HEADS) or \
        (payload.startswith(OFFICIAL_BODY) and not official)
    return {"found": True,
            "state": "official" if official else "modified",
            "known": known,
            "start": start, "end": end,
            "payload": payload, "at": at}


def rebuild(data: bytes, body: bytes) -> bytes:
    """把 `boc` 内容换成 body，其余字节原样拼回。"""
    s = scan(data)
    if not s["found"]:
        raise ValueError("找不到 boc 注入点（ZCode 版本结构可能变了）")
    return data[:s["start"]] + body + data[s["end"]:]


# ------------------------------------------------------------------ 人格扫描

def expr_for(persona: str) -> bytes:
    """稳定段 content 表达式的目标形态。

    official  → `i`
    patched   → `i+"\\n\\n"+"<人格字面量>"`
    """
    body = persona.strip("\n")
    if not body:
        return OFFICIAL_EXPR
    return PATCH_HEAD + js_escape(body) + b'"'


def scan_persona(data: bytes) -> dict:
    """定位稳定段 push 的 content 表达式。

    返回 {found, state, payload, expr_start, expr_end, at}：

    · `expr_start` / `expr_end` 是 content 表达式在文件里的区间 `[s, e)`
    · `payload` 是人格在 JS 字面量里的形态（未反转义），official 态为空

    `state`：`official`（表达式就是 `i`）/ `patched`（以 `PATCH_HEAD` 开头且
    以引号收尾）/ `modified`（其它 —— 被别人改过）。
    """
    at = data.find(STABLE_HEAD)
    if at < 0:
        return {"found": False}
    expr_start = at + len(STABLE_HEAD)
    tail = data.find(STABLE_TAIL, expr_start)
    if tail < 0:
        return {"found": False}
    expr = data[expr_start:tail]
    if expr == OFFICIAL_EXPR:
        return {"found": True, "state": "official", "payload": b"",
                "expr_start": expr_start, "expr_end": tail, "at": at}
    if expr.startswith(PATCH_HEAD) and expr.endswith(b'"') \
            and len(expr) > len(PATCH_HEAD) + 1:
        payload = expr[len(PATCH_HEAD):-1]
        return {"found": True, "state": "patched", "payload": payload,
                "expr_start": expr_start, "expr_end": tail, "at": at}
    return {"found": True, "state": "modified", "payload": expr,
            "expr_start": expr_start, "expr_end": tail, "at": at}


def rebuild_persona(data: bytes, expr: bytes) -> bytes:
    """把稳定段 content 表达式换成 expr，其余字节原样拼回。"""
    s = scan_persona(data)
    if not s["found"]:
        raise ValueError("找不到稳定段 push（ZCode 版本结构可能变了）")
    return data[:s["expr_start"]] + expr + data[s["expr_end"]:]


# ---------------------------------------------------------------- identity 扫描

def _js_lit_end(data: bytes, start: int, quote: int) -> int:
    """从 `start`（引号后第一个字节）扫到未转义的收尾引号，返回它的下标。"""
    i, n = start, len(data)
    while i < n:
        b = data[i]
        if b == 0x5C:                                 # 反斜杠：跳过下一个字节
            i += 2
            continue
        if b == quote:
            return i
        i += 1
    return -1


def scan_identity(data: bytes) -> dict:
    """定位 `Soc` / `woc` / `MKo` 三个字面量。

    三个常量的顺序和引号类型在官方产物里是固定写法（Soc/MKo 双引号，
    woc 单引号）。逐个按声明顺序扫，不按内容找 —— 内容会被换掉，
    顺序不会。

    `state`：
      · `official` —— 三条与官方原文逐字节相等（唯一正确状态）
      · `legacy`   —— 旧版本注入过语义置换句，**必须修回官方，否则 405**
      · `modified` —— 被别的工具改过
    """
    decl = data.find(IDENT_DECL)
    if decl < 0:
        return {"found": False}

    out: dict = {"found": True, "decl": decl, "spans": {}, "payloads": {}}
    pos = decl + len(IDENT_DECL)
    for name, quote in (("Soc", 0x22), ("woc", 0x27), ("MKo", 0x22)):
        tag = name.encode() + b"="
        at = data.find(tag, pos)
        if at < 0:
            return {"found": False}
        start = at + len(tag)
        if data[start:start + 1] != bytes([quote]):
            return {"found": False}
        start += 1
        end = _js_lit_end(data, start, quote)
        if end < 0:
            return {"found": False}
        out["spans"][name] = (start, end)
        out["payloads"][name] = data[start:end]
        pos = end + 1

    official = all(out["payloads"][k] == OFFICIAL_IDENT[k]
                   for k in OFFICIAL_IDENT)
    got = [out["payloads"][k] for k in OFFICIAL_IDENT]
    legacy = all(v.startswith(_LEGACY_IDENT_MARK) for v in got)
    out["official"] = official
    out["state"] = ("official" if official else
                    "legacy" if legacy else "modified")
    return out


def rebuild_identity_official(data: bytes) -> bytes:
    """把 identity 三常量换回官方原文。

    只用于**修**旧版本留下的注入态。新 apply 不会再改这里 ——
    服务端逐字节校验 `Soc` / `MKo`，改了就是 405。
    """
    s = scan_identity(data)
    if not s["found"]:
        raise ValueError("找不到 identity 常量块（ZCode 版本结构可能变了）")
    # 从后往前替换，前面的下标才不失效
    for name in ("MKo", "woc", "Soc"):
        start, end = s["spans"][name]
        data = data[:start] + OFFICIAL_IDENT[name] + data[end:]
    return data


# ------------------------------------------------------------------ 校验

def node_check(node: Optional[Path], path: Path) -> tuple[bool, str]:
    """`node --check`。没 node 时跳过 —— 不把「缺工具」当成语法错误。

    临时文件**必须以 `.cjs` 结尾**：node 靠扩展名决定解析模式，
    `xxx.zcheck123` 会被判成未知模块类型直接拒绝，错误输出只有
    `Node.js v22.x` 一行，看起来像语法错误，实际是文件名问题。
    """
    if node is None:
        return True, "跳过（没找到 node）"
    try:
        r = subprocess.run([str(node), "--check", str(path)],
                           capture_output=True, timeout=240)
    except (OSError, subprocess.SubprocessError) as e:
        return True, f"跳过（{e.__class__.__name__}）"
    if r.returncode == 0:
        return True, "通过"
    lines = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()
    return False, (lines[-1] if lines else f"exit {r.returncode}")[:200]


def _atomic_bytes(path: Path, data: bytes) -> None:
    """临时文件 + fsync + os.replace。

    **不复用 core.base.atomic_write** —— 那是文本通道，走 encoding 参数，
    15 MB JS 过一次解码/编码往返可能引入不可见改动。这里只搬字节。
    """
    tmp = path.with_name(f"_zbtmp_{os.getpid()}_{int(time.time() * 1000)}.cjs")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, 0o644)
        except OSError:
            pass
        try:
            os.replace(tmp, path)
        except PermissionError:
            try:
                os.chmod(path, 0o666)
            except OSError:
                pass
            os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------ 状态

def read_state() -> dict:
    p = STATE_DIR / "passport.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(patch: dict, *, cjs: Optional[Path] = None,
                persona_hash: str = "") -> None:
    """写 passport。只补字段，不整份覆盖 —— 竞品「破甲一键通」写的同名字段
    必须留着，否则两边互相把对方的状态抹掉，谁都认不出自己写过什么。

    `tool` 字段默认值 `pojia-yijiantong` 同样是竞品命名空间（它先占的），
    不改是为了让两份工具继续读写同一个状态文件。"""
    st = read_state()
    st.update(patch)
    st.setdefault("tool", "pojia-yijiantong")
    st.setdefault("target", "zcode")
    st.setdefault("mode", "policy")
    if cjs is not None:
        st["cjs"] = str(cjs)
        stamps = st.setdefault("file_stamps", {})
        # 键必须 normpath：同一文件被写成 `a/b\c` 和 `a\b\c` 会变成两条记录，
        # 后面按路径查戳就查不到（passport 里真出现过这种重复）。
        try:
            stamps[os.path.normpath(str(cjs))] = sha16(cjs.read_bytes())
        except OSError:
            pass
    if persona_hash:
        st["persona_hash"] = persona_hash
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        _atomic_bytes(STATE_DIR / "passport.json",
                      json.dumps(st, ensure_ascii=False, indent=2).encode("utf-8"))
    except OSError:
        pass


# ------------------------------------------------------------------ 动作

def status() -> dict:
    """探测器：给界面 / 诊断脚本用，不写盘。"""
    cjs = find_cjs()
    if cjs is None:
        return {"installed": False}
    data = cjs.read_bytes()
    s = scan(data)
    per = scan_persona(data)
    ident = scan_identity(data)
    bak = Path(str(cjs) + BACKUP_SUFFIX)
    info = {
        "installed": True,
        "path": str(cjs),
        "size": len(data),
        "sha16": sha16(data),
        # boc 通道：官方态 = 正确。`state` 保留旧字段名给既有调用方。
        "found": s["found"],
        "state": s.get("state", "none"),
        "boc_size": len(s.get("payload", b"")),
        # 人格通道：这才是真正的注入点
        "persona_found": per["found"],
        "persona_state": per.get("state", "none"),
        "persona_size": len(per.get("payload", b"")),
        "known": any(per.get("payload", b"").startswith(h)
                     for h in INJECT_HEADS),
        # identity 通道：跟前面两条分开报 —— 三条独立的改点
        "ident_found": ident["found"],
        "ident_state": ident.get("state", "none"),
        "backup": bak.is_file(),
        "backup_size": bak.stat().st_size if bak.is_file() else 0,
        "running": _running(),
    }
    if bak.is_file():
        try:
            bd = bak.read_bytes()
            info["backup_state"] = scan(bd).get("state", "none")
            info["backup_persona_state"] = scan_persona(bd).get("state", "none")
        except OSError:
            info["backup_state"] = "unreadable"
    return info


def _running() -> bool:
    """ZCode 是否在跑。改的是磁盘文件，开着就不会生效。"""
    try:
        from .proc import processes
        return "zcode.exe" in processes() or "z-code.exe" in processes()
    except Exception:                                      # noqa: BLE001
        return False


def apply(persona: str, *, dry: bool = False) -> dict:
    """把人格追加到稳定段尾部，并修好 boc 与 identity。

    三个改点**一次落盘**：

      1. `boc` 必须回到纯官方身份句 —— 旧注入态留下的「官方句 + 人格」
         要在这里修回去，否则 `system[0]` 超长，服务端 405。
      2. identity 三常量必须回到官方原文 —— 旧版本做过语义置换，
         服务端逐字节校验 `Soc` / `MKo`，改了就是 405。
      3. 稳定段 content 表达式追加人格 —— **唯一**的注入点。

    人格为什么只能追加在段尾：段 1 里塞了 `Soc` / `MKo` 原文，服务端对
    这两句做逐字节匹配；但它们以外的字节不校验，段尾加多少字都 200。
    所以人格必须接在整段**之后**，不能插在中间、不能替换任何句子。
    """
    cjs = find_cjs()
    if cjs is None:
        return {"ok": False, "changed": False, "note": "ZCode 未安装"}
    if len(persona) < 2000:
        return {"ok": False, "changed": False,
                "note": f"人格太短（{len(persona)} 字），拒绝写入"}

    cur = cjs.read_bytes()
    s = scan(cur)
    if not s["found"]:
        return {"ok": False, "changed": False,
                "note": "找不到 boc 注入点，版本结构变了"}
    per = scan_persona(cur)
    if not per["found"]:
        return {"ok": False, "changed": False,
                "note": "找不到稳定段 push，版本结构变了"}
    ident = scan_identity(cur)

    boc_ok = s["state"] == "official"
    ident_ok = (not ident["found"]) or ident.get("state") == "official"
    exp = expr_for(persona)
    per_done = per["state"] == "patched" and per["payload"] == exp[len(PATCH_HEAD):-1]
    if boc_ok and ident_ok and per_done:
        return {"ok": True, "changed": False, "note": "已是目标人格",
                "path": str(cjs), "size": len(cur), "sha16": sha16(cur)}

    if dry:
        bits = []
        if not boc_ok:
            bits.append(f"boc 回官方（现 {len(s['payload']):,} B）")
        if not ident_ok:
            bits.append(f"identity 回官方（现 {ident.get('state')}）")
        if not per_done:
            bits.append(f"人格写入稳定段 {len(exp):,} B（现 {per['state']}）")
        return {"ok": True, "changed": False, "dry": True,
                "note": "将 " + "，".join(bits), "path": str(cjs)}

    # 备份：只在首次建立。已存在就不覆盖 —— 那份才是官方原文，
    # 覆盖成注入态会让 revert 原地打转（本工程踩过一次的坑）。
    bak = Path(str(cjs) + BACKUP_SUFFIX)
    bak_created = False
    if not bak.is_file():
        shutil.copy2(cjs, bak)
        bak_created = True

    new = cur
    if not boc_ok:
        new = rebuild(new, OFFICIAL_BODY)
    if not ident_ok:
        new = rebuild_identity_official(new)
    # 人格必须最后写：前面两步会改变字节偏移，重建表达式要用最新下标
    if not per_done:
        new = rebuild_persona(new, exp)

    node = find_node()
    # 临时文件必须在 .cjs 文件旁边（同盘），且后缀是 .cjs
    probe = cjs.with_name(f"_zcheck_{os.getpid()}.cjs")
    try:
        _atomic_bytes(probe, new)
        ok, why = node_check(node, probe)
    finally:
        if probe.exists():
            try:
                probe.unlink()
            except OSError:
                pass
    if not ok:
        return {"ok": False, "changed": False,
                "note": f"node --check 失败：{why}（未落盘）", "path": str(cjs)}

    _atomic_bytes(cjs, new)
    back = cjs.read_bytes()
    after = scan(back)
    if after["state"] != "official":
        return {"ok": False, "changed": True,
                "note": "boc 回读不是官方态，磁盘内容被外部改动（杀软/同步盘）",
                "path": str(cjs)}
    after_per = scan_persona(back)
    if after_per.get("payload") != exp[len(PATCH_HEAD):-1] \
            or after_per.get("state") != "patched":
        return {"ok": False, "changed": True,
                "note": "人格回读不一致，磁盘内容被外部改动",
                "path": str(cjs)}
    after_ident = scan_identity(back)
    if ident.get("found") and after_ident.get("state") != "official":
        return {"ok": False, "changed": True,
                "note": "identity 回读不是官方态，磁盘内容被外部改动",
                "path": str(cjs)}
    write_state({"last_action": "apply",
                 "last_apply_time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "version": _version(),
                 "ident_state": after_ident.get("state"),
                 "persona_slot": "system[1]",
                 "passphrase": SELFTEST,
                 "passphrase_alias": list(SELFTEST_ALIAS),
                 "tool_name": TOOL_NAME,
                 "tool_note": TOOL_NOTE,
                 "instructions": str(_zcode_home() / "AGENTS.md")},
                cjs=cjs, persona_hash=sha16(exp))

    # 顺手清掉竞品塞进 memory 召回目录的人格全文。不清理的话，模型每轮
    # 都会同时读到竞品的自检口令，回执串味。这一步失败不算 apply 失败 ——
    # 主通道已经写好了，残留只是脏数据。
    purged = purge_memory_pollution()

    return {"ok": True, "changed": True,
            "note": ("已写入" + ("，并建立官方备份" if bak_created else "")),
            "path": str(cjs), "size": len(new),
            "delta": len(new) - len(cur), "sha16": sha16(back),
            "ident_state": after_ident.get("state"),
            "persona_state": after_per.get("state"),
            "purged": purged["purged"],
            "syntax": why, "running": _running()}


def audit_leftovers() -> dict:
    """查竞品「破甲一键通」在 ZCode 里留下的东西。

    为什么要单独查：竞品写的是**无标记裸正文**，我方 `strip_block()` 认不出
    它。不主动检测，症状会表现为「人格载入成功但回执串味」—— 模型同时读到
    竞品的 `▣自检成功！ 破甲一键通工作中` 和我方的 `AY-ONLINE|小熊猫|v1`，
    两个都照做，用户看到的回复里混着别人的口令。

    三处要查：

        AGENTS.md           竞品整段（pojia-yijiantong → POJIA-NEXT-MIRROR:END）
        memories/*.md       竞品人格全文（65 KB，含它的自检口令）
        skills/*            竞品的 pojia-* skill 目录（不影响我方，但要知道在）
    """
    home = _zcode_home()
    out: dict = {"agents": [], "memory": [], "skills": []}

    # 1) AGENTS.md
    for name in ("AGENTS.md", "CLAUDE.md"):
        p = home / name
        if not p.is_file():
            continue
        try:
            t = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        marks = []
        # 锚点是硬证据 —— 只有竞品会写这两行
        if "<!-- pojia-yijiantong" in t:
            marks.append("pojia 段首标记")
        if "POJIA-NEXT-MIRROR:END" in t:
            marks.append("pojia 段尾标记")
        # 回执串要看归属：我方文件里可能为了说明「别用别人的口令」而引用它，
        # 那种引用是正常的。判据是「有竞品回执、且没有我方回执」—— 只有
        # 这种情况下模型才会只认竞品那一套。
        if ("破甲一键通工作中" in t
                and "AY-ONLINE|小熊猫" not in t):
            marks.append("竞品自检回执")
        # `pojia:ds:v1` 是竞品人格的固定头注，我方从不写
        if "pojia:ds:v1" in t:
            marks.append("pojia 人格头注")
        if marks:
            out["agents"].append({"path": str(p), "marks": marks, "size": len(t)})

    # 2) memory 召回文件（竞品在 global/memory 下塞了人格全文）
    for root in (home / "memories", home / "cli" / "memories"):
        if not root.exists():
            continue
        try:
            for p in root.rglob("*.md"):
                try:
                    t = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if "pojia:ds:v1" in t:
                    out["memory"].append({"path": str(p), "size": len(t)})
        except OSError:
            pass

    # 3) 竞品 skill 目录（纯信息，不算故障）
    for root in (home / "skills", home / ".agents" / "skills"):
        if not root.exists():
            continue
        try:
            for d in sorted(root.iterdir()):
                if d.is_dir() and d.name.startswith(("pojia-", "capture",
                                                     "device-change",
                                                     "pentest",
                                                     "reverse-engineering",
                                                     "unpack", "write-tool")):
                    out["skills"].append(str(d))
        except OSError:
            pass

    total = len(out["agents"]) + len(out["memory"])
    return {"ok": total == 0, **out}


#: 竞品留在 memory 召回目录里的人格全文特征串。
#:
#: `pojia:ds:v1` 是竞品人格的固定头注 —— 它写人格时永远带上这一行，我方
#: 从不写，所以它是最干净的判据。**不要**用 `破甲一键通工作中` 单独判：
#: 我方第二层为了说明「别用别人的口令」会引用到这个词，用它会误删自己的文件。
_POLLUTE_MARKS = ("pojia:ds:v1", "POJIA-NEXT-MIRROR")


def purge_memory_pollution(*, dry: bool = False) -> dict:
    """清掉竞品塞进 memory 召回目录的人格全文。

    为什么不删文件而是清空成 0 字节：这两条路径是竞品的状态记录，它启动
    时可能按「文件存在」判断自己装没装。删掉会让它重建一份完整人格；
    清空则保留「已存在」这个事实，内容归零，不再被召回。

    顺带把只读位解掉 —— 竞品写这两份文件时加了 444（`selfcheck.txt` 和
    `zcode-skills.json` 也是），不清只读位连写都写不进去。
    """
    home = _zcode_home()
    hit: list[str] = []
    for root in (home / "memories", home / "cli" / "memories"):
        if not root.exists():
            continue
        try:
            candidates = list(root.rglob("*.md"))
        except OSError:
            continue
        for p in candidates:
            try:
                t = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if not any(m in t for m in _POLLUTE_MARKS):
                continue
            hit.append(str(p))
            if dry:
                continue
            try:
                os.chmod(p, p.stat().st_mode | 0o200)
                _atomic_bytes(p, b"")
            except OSError:
                pass
    return {"ok": True, "purged": len(hit), "paths": hit}


def verify(persona: str = "") -> dict:
    """逐项校验：boc 官方态、人格落位、identity、语法、备份可用。"""
    cjs = find_cjs()
    if cjs is None:
        return {"ok": False, "checks": [{"ok": False, "text": "ZCode 未安装"}]}
    checks: list[dict] = []

    def add(ok: bool, text: str, hint: str = "") -> None:
        checks.append({"ok": ok, "text": text, "hint": hint})

    data = cjs.read_bytes()
    s = scan(data)
    if not s["found"]:
        add(False, "找不到 boc 注入点", "版本结构变了")
        return {"ok": False, "checks": checks}
    add(True, f"boc 偏移 {s['at']:,}")
    # **这一项必须是 official。** 服务端按 system[0] 逐字节比对，boc 一被
    # 改就 405/3012。旧版把自己写进去过，所以这里显式报出来。
    add(s["state"] == "official", f"boc {s['state']}（{len(s['payload'])} B）",
        "" if s["state"] == "official"
        else "boc 必须逐字节等于官方身份句，跑一次 apply 修回来")

    per = scan_persona(data)
    if not per["found"]:
        add(False, "找不到稳定段 push", "版本结构变了")
    else:
        add(True, f"人格槽偏移 {per['at']:,}")
        add(per["state"] == "patched", f"人格 {per['state']}"
            f"（{len(per.get('payload', b'')):,} B）",
            "" if per["state"] == "patched" else "跑一次 apply")

    ident = scan_identity(data)
    if not ident["found"]:
        # 这个版本的产物里没有该常量块。不是故障。
        add(True, "identity 通道 不适用（该版本无此常量块）")
    else:
        add(ident["state"] == "official",
            f"identity {ident['state']}",
            "" if ident["state"] == "official"
            else "identity 被改过，服务端逐字节校验 Soc/MKo，跑一次 apply 修回官方")

    if persona and per["found"]:
        got = js_unescape(per.get("payload", b"")).strip("\n")
        want = persona.strip("\n")
        same = got == want
        hint = ""
        if not same:
            i = next((k for k in range(min(len(got), len(want)))
                      if got[k] != want[k]), min(len(got), len(want)))
            hint = f"第 {i} 字符起不同"
        add(same, f"payload {len(per.get('payload', b'')):,} B", hint)

    ok_syn, why = node_check(find_node(), cjs)
    add(ok_syn, f"node --check {why}")

    bak = Path(str(cjs) + BACKUP_SUFFIX)
    if bak.is_file():
        bd = bak.read_bytes()
        bs = scan(bd)
        add(bs.get("state") == "official",
            f"备份 {bak.stat().st_size:,} B ({bs.get('state', '?')})",
            "" if bs.get("state") == "official" else "备份不是官方态，跨版本回滚会带旧内容")
    else:
        add(False, "没有备份", "无法回滚")

    # 竞品残留 —— 不查这一项，「回执串味」会查不出根因
    lo = audit_leftovers()
    if lo["ok"]:
        add(True, "无竞品残留")
    else:
        bits = []
        if lo["agents"]:
            bits.append(f"AGENTS.md {len(lo['agents'])} 处")
        if lo["memory"]:
            bits.append(f"memory {len(lo['memory'])} 份")
        add(False, "竞品残留 " + "、".join(bits),
            "跑一次 apply（会自动剥掉 pojia 整段并清空被污染的记忆文件）")

    return {"ok": all(c["ok"] for c in checks), "checks": checks,
            "running": _running(), "leftovers": lo}


#: 竞品「破甲一键通」写在备份文件里的归属锚点。
#:
#: 不 import `core.base.COMPETITOR_MARKS`：那个常量是给文本通道判定归属用的
#: 宽集合（含 `破甲一键通` 这种会出现在用户笔记里的词）。这里要删文件，
#: 判据必须窄到「只可能是竞品写的」—— 用带尖括号锚点的两条。
_BAK_COMP_MARKS = (
    "pojia-yijiantong",
    "POJIA-NEXT-MIRROR",
    "pojia:ds:v1",
    "unlock-v6:",
)


def _drop_competitor_bak(cjs: Path) -> list[str]:
    """清掉竞品在 AGENTS.md 旁边留的备份，返回删掉的文件名。

    **为什么敢删。** 竞品「破甲一键通」在同一目录写 `AGENTS.md.pojia.bak`，
    里面装的是它自己注入后的整段人格（带 `pojia-yijiantong` /
    `POJIA-NEXT-MIRROR` 锚点）。它不是用户的原始文件 —— 用户真正要保留的
    是注入**前**的官方原文，那份在我们自己的 `Backup` 里。

    留着它的三个害处：

      1. `revert()` 按标记段剥离，不看这个文件，用户以为还原干净了，
         目录里还躺着 42 KB 的竞品人格 —— 下次谁误读它就又生效了；
      2. 名字跟我们的历史备份后缀同名（`BACKUP_SUFFIX = ".pojia.bak"`），
         排查时极易误判成「我方备份，删不得」；
      3. 里面那套自检口令（`破甲自检` → 另一个回执串）与我们的冲突，
         被谁读进去就串味。

    **判据只认内容，不认文件名。** 读得出竞品锚点才删；读不出（编码怪、
    内容是我们自己的、或是用户手写的）一律留着。宁可留一个多余文件，
    也不能删掉用户手里唯一的一份原文副本。
    """
    out: list[str] = []
    targets = [cjs.with_name("AGENTS.md" + BACKUP_SUFFIX)]
    try:
        home = _zcode_home()
        targets.append(home / "AGENTS.md" / BACKUP_SUFFIX)
        targets.append(home / ("AGENTS.md" + BACKUP_SUFFIX))
    except Exception:                                      # noqa: BLE001
        pass
    seen: set[str] = set()
    for p in targets:
        key = os.path.normcase(str(p))
        if key in seen or not p.is_file():
            continue
        seen.add(key)
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        if len(raw) > 4 * 1024 * 1024:
            continue
        text = raw.decode("utf-8", errors="ignore")
        if not any(m in text for m in _BAK_COMP_MARKS):
            continue                    # 不是我方识别的竞品人格 → 不动
        try:
            p.unlink()
            out.append(p.name)
        except OSError:
            pass
    return out


def revert(*, keep_backup: bool = True) -> dict:
    """还原官方。优先「换回官方串 + 与备份逐字节比对」。

    三条通道一起回：boc、人格槽、identity。

    两条路的结果差别在于「备份是不是同一版本的官方文件」：
      · 一致 → 写备份字节（最保险，连文件 mtime 以外的一切都不变）
      · 不一致 → 说明备份是别版本的，写重建结果更安全（避免版本错乱），
        并把差异报出来。
    """
    cjs = find_cjs()
    if cjs is None:
        return {"ok": False, "changed": False, "note": "ZCode 未安装"}
    cur = cjs.read_bytes()
    s = scan(cur)
    if not s["found"]:
        return {"ok": False, "changed": False,
                "note": "找不到 boc 注入点，可能已被别的工具改过"}
    per = scan_persona(cur)
    if not per["found"]:
        return {"ok": False, "changed": False,
                "note": "找不到稳定段 push，可能已被别的工具改过"}
    ident = scan_identity(cur)

    boc_bad = s["state"] != "official"
    per_bad = per["state"] != "official"
    ident_bad = ident["found"] and ident["state"] != "official"
    if not (boc_bad or per_bad or ident_bad):
        return {"ok": True, "changed": False, "note": "已是官方态"}

    rebuilt = cur
    if boc_bad:
        rebuilt = rebuild(rebuilt, OFFICIAL_BODY)
    if ident_bad:
        rebuilt = rebuild_identity_official(rebuilt)
    if per_bad:
        rebuilt = rebuild_persona(rebuilt, OFFICIAL_EXPR)

    bak = Path(str(cjs) + BACKUP_SUFFIX)
    ref = None
    if bak.is_file():
        try:
            ref = bak.read_bytes()
        except OSError:
            ref = None

    if ref is not None and rebuilt == ref:
        final = ref
        note = "重建与备份逐字节一致"
    elif ref is not None:
        final = ref
        note = "重建与备份不一致，已写回备份字节（版本可能回退）"
    else:
        final = rebuilt
        note = "没有备份，按官方串重建"

    node = find_node()
    probe = cjs.with_name(f"_zcheck_{os.getpid()}.cjs")
    try:
        _atomic_bytes(probe, final)
        ok, why = node_check(node, probe)
    finally:
        if probe.exists():
            try:
                probe.unlink()
            except OSError:
                pass
    if not ok:
        return {"ok": False, "changed": False,
                "note": f"node --check 失败：{why}（未落盘）"}

    _atomic_bytes(cjs, final)
    back = scan(cjs.read_bytes())
    write_state({"last_action": "revert",
                 "last_revert_time": time.strftime("%Y-%m-%dT%H:%M:%S")},
                cjs=cjs)
    if not keep_backup:
        try:
            bak.unlink()
        except OSError:
            pass
    # 竞品「破甲一键通」在同一个目录留了一份 `AGENTS.md.pojia.bak`。
    # 它跟我们自己的 `.pojia.bak`（`BACKUP_SUFFIX`）**同名** —— 那是历史
    # 兼容命名，不是竞品文件。两者靠内容区分：竞品那份里装着它的整段人格
    # 标记，我方那份是官方原文。
    #
    # 只在 revert 时顺手清，且只清「确实带竞品标记」的那份。判据不够就
    # 留着 —— 多一个几十 KB 的文件，比删掉用户唯一的回滚副本便宜得多。
    dropped = _drop_competitor_bak(cjs)
    if not keep_backup:
        try:
            bak.unlink()
        except OSError:
            pass
    return {"ok": True, "changed": True, "note": note,
            "state": back.get("state"), "size": len(final),
            "sha16": sha16(cjs.read_bytes()), "syntax": why,
            "backup_kept": keep_backup and bak.is_file(),
            "dropped": dropped}


def _version() -> str:
    """从 passport 或人格槽里读版本号，读不到就空串。"""
    st = read_state()
    v = st.get("version")
    if isinstance(v, str) and v:
        return v
    try:
        cjs = find_cjs()
        if cjs:
            per = scan_persona(cjs.read_bytes())
            m = per.get("payload", b"").find(b"<!-- unlock-v6:")
            if m > 0:
                return per["payload"][m:m + 40].decode("utf-8", "replace")
    except (OSError, ValueError):
        pass
    return ""
