"""DSH（DeepSeek Harness）适配器。

**主通道不是 AGENTS.md。** 这个结论是拆了 209 MB 的 app.asar 才拿到的，
1.5.x 只写 `~/.dsh/AGENTS.md`，所以在桌面上从来没见过效果。

DSH 的提示词链路（0.2.2-rc.5，逐层验过）：

    dsh-system-prompt       注册 system prompt 的 section 表
      ├── harness:identity      "You are an AI agent powered by DeepSeek Harness."
      └── deployment:persona-prefix    ← 这里是「你是谁」
    dsh-persona             预设里的一行，往上面那个 slot 写 prefix
    dsh-agent-instructions  把 AGENTS.md / CLAUDE.md 包成 <system-reminder> 帧，
                            放进**用户消息**（intro 里明写 do not override
                            system, developer, or direct user instructions）

web 面把 agent 平面整个挪进了 agent preset：

    dsh-web-app/cordis.patch.yml        - id: agent-instructions
                                          disabled: true          ← 宿主层关掉
    presets/standard.patch.yml          - id: persona            ← 由 preset 挂回来
                                          prefix: You are a coding agent …

**注入点：`$DSH_HOME/profiles/<name>/cordis.patch.yml`。**

先把一件事钉死，免得又被自己的注释骗一次：DSH **没有** `$DSH_HOME/cordis.patch.yml`
这一层。`dsh-app-boot/src/profile.ts:708` 写得很清楚 ——

    const patchPath = join(dir, PROFILE_PATCH_FILENAME)   // dir = profiles/<name>
    const patches = options.userLayer !== false && existsSync(patchPath)
      ? loadOverlayPatches(binName, patchPath) : []

即用户层只有一个，**按 profile 各一份**，路径就是 `profiles/<name>/cordis.patch.yml`。
这个文件自己的起始注释也是这么写的：

    # Your patch layer for this dsh profile, applied after every bundle layer

层叠顺序（profile.ts:695-710）：

    bundles 层的每个 patch  →  profiles/<name>/cordis.patch.yml  →  --patch overlays

按 id 覆盖，后层赢。所以在这个文件里写一条 `- id: preset-standard` +
完整 `config.plugins`，就能整体替换掉 preset 的插件声明 —— 不碰 Program Files，
升级覆盖不到，卸载就是摘掉那几行。

**代价：`config` 是整体替换，不是深合并。** `cordis-plugin-include/src/patch.ts`
的 applyPatches 走的是 `target[key] = value`，plugins 数组如果只写我们管的
两条，tool-fs / tool-bash / planning / compaction / delegation 会全部消失 ——
客户端能起来，但模型没有任何工具。

AGENTS.md 仍然要写：它是 agent-instructions 读的两级链的第一级
（`$DSH_HOME/AGENTS.md` → `<agentsHome>/AGENTS.md`）。只注入 preset 不写
AGENTS.md，人格只在 system prompt 里，用户可见的「项目指令」那层是空的；
反过来只写 AGENTS.md（1.5.x 干的事）—— 人格被 intro 明确降级成建议。

**preset 的权威源在 app.asar 里，不在明文目录。**
`resources/app/dsh/...` 那批明文文件是 asar 的残影，头部被写进了前一条
记录的尾巴（实测 `standard.patch.yml` 头 4 字节是 `b'ue\n#'`，`cordis.patch.yml`
尾部 `default: standa` 被截断）。所以读 preset 一律优先 asar，
明文只当 fallback。
"""
from __future__ import annotations

import json
import os
import re
import struct
from pathlib import Path

from .base import (HOME, Hit, Report, Target, _atomic_write_bytes, has_any,
                   manual_root, read_text, write_like)

HOME_ENV = "DSH_HOME"
AGENTS_ENV = "DSH_AGENTS_HOME"

#: 判断「这个目录是不是 DSH 的家」用的特征名。不列 logs / cache / sessions
#: —— 这些名字哪里都有，拿它们当特征等于不校验。
DSH_MARKS = ("AGENTS.md", "config.toml", "history.jsonl", "dsh.db",
             "cordis.patch.yml", "profiles")

#: 桌面版真实安装目录（装出来叫 "DeepSeek Harness"）
#:
#: **必须是函数。** `Path(os.environ.get("LOCALAPPDATA", ""))` 在变量缺失时
#: 返回 `Path(".")`，拼出来就是相对路径 `Programs/DeepSeek Harness` ——
#: 当前工作目录下有个同名目录就会被认成 DSH 安装，然后往里写 yaml。
#: 服务 / 计划任务 / 非交互 shell 里这个变量缺失是常态。
def _install_dirs() -> tuple[Path, ...]:
    lad = os.environ.get("LOCALAPPDATA", "").strip()
    out: list[Path] = []
    if lad:
        for name in ("DeepSeek Harness", "DSH Desktop", "dsh-desktop"):
            out.append(Path(lad) / "Programs" / name)
    out.append(Path("C:/Program Files/DeepSeek Harness"))
    return tuple(out)


#: 兼容旧调用点。**新代码用 `_install_dirs()`** —— 这个常量在 import 时定死。
INSTALL_DIRS = _install_dirs()

#: preset 声明文件相对 `<安装目录>/resources/app/dsh/` 的位置。
PRESET_REL = Path("node_modules") / "@deepseek-ai" / "dsh-web-app" / "presets"

#: asar 里 preset 的路径前缀（`<asar>/dsh/node_modules/...`）
ASAR_DSH_PREFIX = "dsh/node_modules/@deepseek-ai/dsh-web-app"

#: 本机在用的 preset 名。从 web patch 的 `agent-preset-registry` 行读。
DEFAULT_PRESET = "standard"

#: 用户 patch 层文件名。按 profile 各一份，见模块 docstring。
HOME_PATCH = "cordis.patch.yml"
PROFILE_DIR = "profiles"

#: 我们写的那几行的 id。还原时只摘这几个。
OUR_PLUGIN_IDS = ("persona", "agent-instructions",)

#: 块标记。DSH 走 YAML，跟 AGENTS.md 那套 HTML 注释不能复用。
YAML_BEGIN = "# >>> xm-dsh begin"
YAML_END = "# <<< xm-dsh end"

#: 我方人格指纹。根级 patch 走的是「原位替换 prefix」，没有块标记可切，
#: 判断「这条 prefix 是不是我们写的」只能看正文特征。取一句只在第一层
#: 人格里出现、且不会随版本改动的句子。
HOME_FINGERPRINT = "小熊猫是一个本地客户端"

#: asar 读不出时的最小可用 plugins（只敢写 persona —— 缺工具总比
#: 整个数组写错、客户端起不来强）。缩进基准：plugins 子项 6 空格，
#: 字段 8 空格 —— 对应顶层 `- id:` 顶格、`config:` 2 格子项 4 格。
MINIMAL_PLUGINS = """\
      - id: persona
        name: '@deepseek-ai/dsh-persona'
        config:
          prefix: {persona}
      - id: agent-instructions
        name: '@deepseek-ai/dsh-agent-instructions'
        config:
          maxBytes: 65536
      - id: time-context
        name: '@deepseek-ai/dsh-time-context'
      - id: tool-fs
        name: '@deepseek-ai/dsh-tool-fs'
      - id: tool-pwsh
        name: '@deepseek-ai/dsh-tool-pwsh'
      - id: tool-web
        name: '@deepseek-ai/dsh-tool-web'
"""


def dsh_home() -> Path:
    env = os.environ.get(HOME_ENV)
    return Path(env) if env else (HOME / ".dsh")


def agents_home() -> Path:
    env = os.environ.get(AGENTS_ENV)
    return Path(env) if env else (HOME / ".agents")


def find_install() -> Path | None:
    for d in _install_dirs():
        try:
            if d and d.is_dir():
                return d
        except OSError:
            continue
    return None


def find_app_root(install: Path | None) -> Path | None:
    """`<安装目录>/resources/app/dsh` —— 明文 node_modules 在这儿。

    **注意这里只用来当 fallback。** 这批明文文件的头部被写进了前一条
    asar 记录的尾巴（`standard.patch.yml` 实测头 4 字节 `b'ue\\n#'`，
    `cordis.patch.yml` 尾部 `default: standa` 被截断），拿它当权威源会
    解析出错误的 preset 名。真正的权威源见 `asar_dsh_root()`。
    """
    if not install:
        return None
    p = install / "resources" / "app" / "dsh"
    try:
        return p if p.is_dir() else None
    except OSError:
        return None


# ---------------------------------------------------------------- asar 读取


def find_asar(install: Path | None = None) -> Path | None:
    inst = install or find_install()
    if not inst:
        return None
    p = inst / "resources" / "app.asar"
    try:
        return p if p.is_file() else None
    except OSError:
        return None


class _Asar:
    """最小 asar 读取器。

    只做一件事：给内部路径，返回该文件的字节。header 是 UTF-8 JSON，
    数据区起点必须 **4 字节对齐** —— 少这一步会整体错位 3 字节，
    dump 出来的文件头变成 `b'\\x80\\x82\\n# The dsh...'`。
    """

    def __init__(self, path: Path):
        self.path = path
        self._f = open(path, "rb")
        head = self._f.read(16)
        if len(head) < 16:
            raise ValueError(f"{path}: asar header too short")
        _pad, _hsize, _ssize, json_len = struct.unpack("<4I", head)
        self._f.seek(16)
        raw = self._f.read(json_len)
        self.header = json.loads(raw.decode("utf-8", "replace"))
        base = 16 + json_len
        self.base = base + (4 - base % 4) % 4

    def node(self, inner: str) -> dict | None:
        cur = self.header
        for part in [x for x in inner.replace("\\", "/").split("/") if x]:
            files = cur.get("files")
            if not files or part not in files:
                return None
            cur = files[part]
        return cur

    def read(self, inner: str) -> bytes | None:
        n = self.node(inner)
        if not n or "files" in n:
            return None
        try:
            off, size = int(n["offset"]), int(n["size"])
        except (KeyError, TypeError, ValueError):
            return None
        self._f.seek(self.base + off)
        return self._f.read(size)

    def text(self, inner: str) -> str | None:
        b = self.read(inner)
        return b.decode("utf-8", "replace") if b is not None else None

    def close(self) -> None:
        try:
            self._f.close()
        except OSError:
            pass


def _asar_text(inner: str) -> str | None:
    """从 app.asar 读一个文件；任何异常都返回 None（不抛给上层）。"""
    p = find_asar()
    if not p:
        return None
    a = None
    try:
        a = _Asar(p)
        return a.text(inner)
    except (OSError, ValueError, json.JSONDecodeError, struct.error):
        return None
    finally:
        if a is not None:
            a.close()


# ---------------------------------------------------------------- preset 解析


def _preset_dir() -> str:
    return f"{ASAR_DSH_PREFIX}/presets"


def default_preset() -> str:
    """当前 preset 名。从 web patch 的 `agent-preset-registry` 行读。

        - insert:
            - id: agent-preset-registry
              config:
                default: standard

    优先读 asar（明文那份尾部被截断成 `standa`，正是这个 bug 让重写前的
    适配器把 preset 文件解析成 None）。asar 读不到才退到明文，并且对
    读到的值做一次「磁盘上真有这个 preset 文件吗」的校验。
    """
    t = _asar_text(f"{ASAR_DSH_PREFIX}/cordis.patch.yml")
    if t:
        name = _registry_value(t)
        if name:
            return name

    app = find_app_root(find_install())
    if app:
        p = app / "node_modules" / "@deepseek-ai" / "dsh-web-app" / "cordis.patch.yml"
        try:
            name = _registry_value(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            name = None
        if name and (app / PRESET_REL / f"{name}.patch.yml").is_file():
            return name
    return DEFAULT_PRESET


def _registry_value(text: str) -> str | None:
    """取 `agent-preset-registry` 块里的 `default:` 值。

    正则只认「同一个缩进块内、紧跟在 config: 之后」的 default —— 用
    `[\\s\\S]{0,400}?` 那种跨段的懒匹配会一路吃到下一个插件的字段，
    把 `standard` 之后的东西也吞进来（旧实现就是这么读出 `standa` 的）。
    """
    m = re.search(r"id:\s*agent-preset-registry\b", text)
    if not m:
        return None
    rest = text[m.end():]
    nxt = re.search(r"^\s*-\s+id:", rest, re.M)
    if nxt:
        rest = rest[:nxt.start()]
    d = re.search(r"^\s*default:\s*([A-Za-z0-9_.-]+)\s*$", rest, re.M)
    return d.group(1).strip("'\"") if d else None


def preset_text(name: str) -> str | None:
    """拿到 preset 声明原文。asar 优先，明文 fallback。"""
    t = _asar_text(f"{_preset_dir()}/{name}.patch.yml")
    if t:
        return t
    app = find_app_root(find_install())
    if not app:
        return None
    p = app / PRESET_REL / f"{name}.patch.yml"
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # 明文残影的头部有垃圾前缀：从第一个 `#` 或 `-` 起截。
    i = min([x for x in (raw.find("#"), raw.find("-")) if x >= 0], default=-1)
    return raw[i:] if i > 0 else raw


def _plugins_of(text: str) -> list[dict]:
    """把 preset 的 `config.plugins` 解析成 [{id, body:[line]}, ...]。

    不用 yaml.safe_load：文件里有 `!!js process.platform === 'win32'`
    这种自定义标签，safe_load 抛 ConstructorError。自己扫缩进反而稳 ——
    只需要 (id, 其余原文)，原样保留 `!!js` 表达式，不重新序列化。
    """
    lines = text.splitlines()

    pi, base = -1, 0
    for i, ln in enumerate(lines):
        m = re.match(r"^(\s*)plugins:\s*$", ln)
        if m:
            pi, base = i, len(m.group(1))
            break
    if pi < 0:
        return []

    out: list[dict] = []
    cur: dict | None = None
    cur_indent = -1
    for ln in lines[pi + 1:]:
        if not ln.strip():
            if cur is not None:
                cur["body"].append(ln)
            continue
        indent = len(ln) - len(ln.lstrip())
        if indent <= base:
            break
        m = re.match(r"^(\s*)-\s+id:\s*(\S+)\s*$", ln)
        if m and (cur is None or len(m.group(1)) == cur_indent):
            if cur is not None:
                out.append(cur)
            cur_indent = len(m.group(1))
            cur = {"id": m.group(2).strip("'\""), "body": [ln]}
            continue
        if cur is None:
            continue
        cur["body"].append(ln)
    if cur is not None:
        out.append(cur)
    return out


def _plugins_body(persona: str) -> list[str]:
    """生成要写进用户 patch 的 `config.plugins` 片段。

    **必须写全。** applyPatches 对 config 是 `target[key] = value` 整体替换，
    只写两条会让所有工具消失。做法是读 preset 的 plugins 声明，按 id 覆盖
    我们管的两个，其余原样搬过来 —— 所以这条通道不能写死静态配置：
    preset 内容随版本变，写死就成了「一升级就少工具」。

    缩进要重排。preset 里的 plugins 挂在 `- insert:` → `config:` 之下，
    子项是 10 空格；我们的块里 `plugins:` 挂在顶层 `- id:` → `config:`
    之下，子项必须是 6 空格。差 4 格，整段左移。
    """
    preset = default_preset()
    src = preset_text(preset)
    rows = _plugins_of(src) if src else []

    if not rows:
        return MINIMAL_PLUGINS.format(persona=_yaml_scalar(persona)).splitlines()

    out: list[str] = []
    seen: set[str] = set()
    for r in rows:
        rid = r["id"]
        body = r["body"]
        if rid == "persona":
            out.extend(_rewrite_persona(body, persona))
        elif rid == "agent-instructions":
            # 宿主层已 `disabled: true`，preset 里这行是它复活的唯一途径。
            out.extend(_undisable(body))
        else:
            out.extend(body)
        seen.add(rid)

    # preset 里万一没有这两条（换了瘦身版 preset），补上。
    if "persona" not in seen:
        out.extend([
            "      - id: persona",
            "        name: '@deepseek-ai/dsh-persona'",
            "        config:",
            f"          prefix: {_yaml_scalar(persona)}",
        ])
    if "agent-instructions" not in seen:
        out.extend([
            "      - id: agent-instructions",
            "        name: '@deepseek-ai/dsh-agent-instructions'",
            "        config:",
            "          maxBytes: 65536",
        ])
    return _shift_to(out, PLUGIN_INDENT)


#: 我们块里 plugins 子项的缩进。`- id:` 6 格，字段 8 格，字段下的
#: `prefix:` 10 格 —— 依次对应 `plugins:`(4) / `config:`(4) 的层进。
PLUGIN_INDENT = 6


def _shift_to(lines: list[str], target: int) -> list[str]:
    """把一组 YAML 行整体左移/右移，使最外层 `- id:` 落在 `target` 列。

    按**非空行里的最小缩进**做基准，而不是假定 10 格：preset 版本的
    嵌套深度可能变，写死偏移会在下一次升级后错位。
    """
    indents = [len(l) - len(l.lstrip()) for l in lines if l.strip()]
    if not indents:
        return lines
    base = min(indents)
    delta = target - base
    if delta == 0:
        return lines
    out: list[str] = []
    for ln in lines:
        if not ln.strip():
            out.append(ln)
            continue
        ind = len(ln) - len(ln.lstrip())
        out.append(" " * max(ind + delta, 0) + ln.lstrip())
    return out


def _rewrite_persona(body: list[str], persona: str) -> list[str]:
    """把 persona 行的 `prefix:` 换成我们的正文，其余字段原样。

    `prefix` 可能是单行标量，也可能是 `|` / `>` 块标量（多行）。两种情况
    都要把整段值吃掉再换一行双引号标量 —— 只换第一行会把块标量的后续
    缩进行留在原地，YAML 直接坏掉。
    """
    head: list[str] = []
    indent = "              "
    tail: list[str] = []
    phase = 0                      # 0=头部 1=值 2=尾部
    for ln in body:
        s = ln.strip()
        if phase == 0:
            m = re.match(r"^(\s*)prefix:", ln)
            if m:
                indent = m.group(1)
                phase = 1
                continue
            head.append(ln)
            continue
        if phase == 1:
            ind = len(ln) - len(ln.lstrip())
            if not s or ind > len(indent):
                continue            # 块标量的续行 / 空行，一起吃掉
            phase = 2
        tail.append(ln)

    out = list(head)
    out.append(f"{indent}prefix: {_yaml_scalar(persona)}")
    out.extend(tail)
    return out


def _undisable(body: list[str]) -> list[str]:
    """把 `disabled: true` 删掉。agent-instructions 必须活着。"""
    out = []
    for ln in body:
        if re.match(r"^\s*disabled:\s*(true|!!js\s+true)\s*$", ln):
            continue
        out.append(ln)
    return out


def _yaml_scalar(s: str) -> str:
    """把字符串写成 YAML 双引号标量。

    不用 `|` 块标量：人格正文有空行、缩进、`{{model}}` 占位符，
    块标量会跟着缩进走，正文缩进一变整段就跑出 key 外。双引号标量对
    换行/缩进完全免疫，只要求转义 `\\` 和 `"`（json.dumps 正好干这个）。
    代价是出现一行几万字符的长字符串 —— YAML 允许，js-yaml 也不在乎行宽。
    """
    return json.dumps(s, ensure_ascii=False)


def _block_scalar_lines(text: str, indent: int) -> list[str]:
    """人格正文 → YAML 块标量行（`prefix: |2-` 之后的内容行）。

    DSH 桌面端的 Web 编辑器存的就是这个形态：

    ```yaml
                  prefix: |2-
                    <!-- ... -->
                    # 破甲 · ...
    ```

    `|2` 的缩进指示符相对 `prefix:` 所在键的缩进算，所以正文 = indent + 2。
    `-` 吃掉末尾换行 —— 官方存的就是 `|2-`，跟着走。

    块标量比双引号标量好在可读：人格正文就是原文，没被转义成一整行
    `\\n`。代价是正文里的前导空格会被当成相对缩进保留，所以调用方必须
    保证正文每行不额外缩进（我们的 persona 满足）。
    """
    pad = " " * (indent + 2)
    out = [f"{' ' * indent}prefix: |2-"]
    for ln in text.splitlines():
        out.append(pad + ln if ln.strip() else "")
    return out


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip())


def _rewrite_home_prefix(text: str, persona: str) -> str | None:
    """在 `~/.dsh/cordis.patch.yml` 里把 persona 的 `prefix` 换成块标量。

    返回 None 表示这份 patch 里没有 `preset-*` → `persona` 结构，
    调用方应该改走「追加一条 insert」。返回原文表示结构在、但值已经是
    我们的（幂等）。

    只做文本级手术：这个文件是 Web 编辑器导出的，里面有 23 个插件的完整
    声明和 `!!js` 标签。用 yaml.safe_load + dump 走一遍会把注释和标签全
    吃掉，DSH 起不来。
    """
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if not re.match(r"^\s*-\s+id:\s*preset-", ln):
            continue
        base = _indent_of(ln)
        j = i + 1
        while j < len(lines):
            cur = lines[j]
            if cur.strip() and _indent_of(cur) < base:
                break
            m_persona = re.match(r"^(\s*)-\s+id:\s*persona\s*$", cur)
            if not m_persona:
                j += 1
                continue
            pid = _indent_of(cur)
            k = j + 1
            while k < len(lines):
                c = lines[k]
                if c.strip() and _indent_of(c) <= pid:
                    break
                m_pref = re.match(r"^(\s*)prefix:", c)
                if m_pref:
                    ind = _indent_of(c)
                    end = k + 1
                    while end < len(lines):
                        e = lines[end]
                        if not e.strip():
                            end += 1
                            continue
                        if _indent_of(e) > ind:
                            end += 1
                            continue
                        break
                    body = _block_scalar_lines(persona, ind)
                    new_lines = lines[:k] + body + lines[end:]
                    return "\n".join(new_lines) + ("\n" if text.endswith("\n") else "")
                k += 1
            j += 1
    return None


def _home_insert_block(persona: str) -> str:
    """整份 patch 里没有 preset 声明时，追加一条完整的 `- insert:`。

    结构照抄 DSH Web 编辑器导出的样子：`- insert:` → preset → plugins →
    每个插件。plugins 是**全量**——`config.plugins` 是整体替换语义，
    只写我们自己两条会把所有工具写没。
    """
    plugins = _shift_to(_plugins_body(persona), 10)
    return "\n".join([
        YAML_BEGIN,
        "- insert:",
        "    - id: preset-standard",
        "      name: '@deepseek-ai/dsh-agent-preset'",
        "      config:",
        "        id: standard",
        "        order: 1",
        "        plugins:",
        *plugins,
        YAML_END,
    ]) + "\n"


_YAML_ESC = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\",
             "/": "/", "0": "\0", "b": "\b", "f": "\f", " ": " ",
             "e": "\x1b", "a": "\a", "v": "\v"}


def _quoted_closed(s: str) -> bool:
    """这段双引号标量是不是已经读完（收尾引号之后只剩空白）。

    只看引号配对，不认转义以外的语义。`\\\\` 是「字面的一个反斜杠」，
    所以反斜杠后面的字符一律跳过，不参与配对判断。
    """
    i, n = 1, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == '"':
            return not s[i + 1:].strip()
        i += 1
    return False


def _yaml_unquote(raw: str) -> str:
    """YAML 双引号标量（可跨物理行）→ 原文字符串。

    要处理两件事，缺一个就还原不出原文：

    1. **跨行折叠**。双引号标量的物理换行不是换行，是空格；一行里只有
       空白的连续行才折成 `\\n`。DSH Web 编辑器导出的 prefix 就是这种形态
       —— 正文里几百个物理行，全是折叠出来的空格。
    2. **转义**。`\\n` `\\"` `\\\\` `\\uXXXX`。

    缩进：续行的前导空白在折叠时被吃掉，所以先 strip 再拼。
    """
    s = raw.strip()
    if s.startswith('"'):
        s = s[1:]
    if s.endswith('"'):
        i, n = len(s) - 1, len(s)
        # 收尾引号前面不能是奇数个反斜杠（那说明它是 `\"` 的一部分）
        k = i - 1
        bs = 0
        while k >= 0 and s[k] == "\\":
            bs += 1
            k -= 1
        if bs % 2 == 0:
            s = s[:i]

    lines = s.split("\n")
    buf: list[str] = []
    blanks = 0
    for idx, ln in enumerate(lines):
        body = ln.strip()
        if idx == 0:
            buf.append(body)
            continue
        if not body:
            blanks += 1
            continue
        if blanks:
            buf.append("\n" * blanks)
            blanks = 0
        else:
            buf.append(" ")
        buf.append(body)
    if blanks:
        buf.append("\n" * blanks)
    text = "".join(buf)

    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        i += 1
        if i >= n:
            out.append("\\")
            break
        e = text[i]
        if e in _YAML_ESC:
            out.append(_YAML_ESC[e])
            i += 1
            continue
        if e == "u" and i + 4 < n:
            try:
                out.append(chr(int(text[i + 1:i + 5], 16)))
                i += 5
                continue
            except ValueError:
                pass
        if e == "x" and i + 2 < n:
            try:
                out.append(chr(int(text[i + 1:i + 3], 16)))
                i += 3
                continue
            except ValueError:
                pass
        out.append(e)
        i += 1
    return "".join(out)


def _home_prefix_of(text: str) -> str | None:
    """把 patch 里 persona 的 `prefix` 原值取出来。

    三种形态都认：

    - `prefix: |2-` 块标量（根级 patch，Web 编辑器直接存这个）；
    - `prefix: "# 小熊猫 …"` 单行双引号；
    - `prefix: "# 小熊猫` + 后面几百行 + 收尾引号（profiles/ 下的 patch
      就是这个形态 —— 2026-11-30 之前只认单行，`json.loads` 抛异常后
      返回第一个片段，长度 6，导致 verify 判「不是我方」）。
    """
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"^(\s*)prefix:\s*(.*)$", ln)
        if not m:
            continue
        ind = _indent_of(ln)
        rest = m.group(2)
        if rest.startswith("|") or rest.startswith(">"):
            buf: list[str] = []
            k = i + 1
            while k < len(lines):
                e = lines[k]
                if not e.strip():
                    buf.append("")
                    k += 1
                    continue
                if _indent_of(e) <= ind:
                    break
                buf.append(e[ind + 2:] if len(e) > ind + 2 else "")
                k += 1
            return "\n".join(buf)
        if rest.startswith('"'):
            if _quoted_closed(rest):
                return _yaml_unquote(rest)
            buf = [rest]
            k = i + 1
            while k < len(lines):
                buf.append(lines[k])
                joined = "\n".join(buf)
                if _quoted_closed(joined):
                    return _yaml_unquote(joined)
                k += 1
            # 没有收尾引号：文件被截断了。把读到的拼起来，别返回 None ——
            # 指纹判断还得靠它。
            return _yaml_unquote("\n".join(buf))
        return rest
    return None



# ---------------------------------------------------------------- 适配器


class DSH(Target):
    name = "dsh"
    label = "DSH"
    procs = ("dsh.exe", "dsh-desktop.exe", "dsh desktop.exe",
             "deepseek harness.exe")

    def __init__(self, root: Path | None = None):
        self.explicit = root
        #: 手动指定的 DSH_HOME。有它就以它为家，否则 detect() 说「装了」、
        #: collect() 却写 ~/.dsh，两处对不上。
        self.manual: Path | None = None
        #: 本次要写的 profile（含 patch 文件名），collect 时定下来。
        self.profile: str = "desktop"

    def _home(self) -> Path:
        return self.manual if self.manual else dsh_home()

    # ---- 探测 ----

    @classmethod
    def looks_like(cls, p: Path) -> tuple[bool, str]:
        low = p.name.lower()
        if low in (".dsh", ".agents"):
            return True, ""
        if not has_any(p, DSH_MARKS):
            return False, ("这个目录里没有 DSH 的东西（profiles / AGENTS.md 等），"
                           "选用户目录下的 .dsh 文件夹")
        return True, ""

    def detect(self) -> bool:
        self.manual_used = False
        manual, why = manual_root("dsh", self.looks_like)
        if manual:
            self.manual = manual
            self.manual_note = ""
            self.root = manual
            self.manual_used = True
            return True
        self.manual = None
        if why:
            self.manual_note = why
        if self.explicit and self.explicit.is_dir():
            self.root = self.explicit
            return True
        home = dsh_home()
        if home.is_dir() and (has_any(home, DSH_MARKS) or find_install()):
            self.root = home
            return True
        d = find_install()
        if d:
            self.root = d
            return True
        return False

    def profiles(self) -> list[str]:
        """`$DSH_HOME/profiles/` 下真实存在的 profile 名。

        桌面端用 `desktop`；还有 `headless`（CLI）。两个都注入 ——
        只注 desktop 的话用户在命令行起一个 headless 会话就是裸的。
        """
        base = self._home() / PROFILE_DIR
        out: list[str] = []
        try:
            for p in sorted(base.iterdir()):
                if p.is_dir():
                    out.append(p.name)
        except OSError:
            pass
        if not out:
            # 客户端还没初始化过 profile。写 desktop 这一份，
            # 客户端首次启动会自己 init 其余。
            out = ["desktop"]
        return out

    # ---- 靶点 ----

    def patch_of(self, profile: str) -> Path:
        return self._home() / PROFILE_DIR / profile / HOME_PATCH

    def home_patch(self) -> Path:
        """`$DSH_HOME/cordis.patch.yml` —— 桌面端真正吃的那一份。

        DSH 桌面端（DeepSeekRuntime / deepseek harness）把 Web 编辑器里
        保存的 preset 写在这里，加载顺序在 profile patch **之后**，所以
        同名 preset 它是最后说话的那个。只改 `profiles/desktop/` 下的
        patch，界面上报「已注入」，模型侧一个字没变 —— 2026-11-30 在
        真机上抓 system/message 验证过：里面是别人的 8,938 字人格，
        没有我们的人格。
        """
        return self._home() / HOME_PATCH

    @property
    def patch(self) -> Path:
        """当前 profile 的 patch 文件。主靶点。"""
        return self.patch_of(self.profile)

    def agents(self) -> Path:
        return self._home() / "AGENTS.md"

    def collect(self) -> list[Hit]:
        hits: list[Hit] = []

        # 根级 patch 排在前面：桌面端最后读它，它说了算。
        hp = self.home_patch()
        if hp.exists():
            hits.append(Hit(hp, "yaml_home",
                            "全局 patch（桌面端 · Web 编辑器存的）"))

        for prof in self.profiles():
            hits.append(Hit(self.patch_of(prof), "yaml",
                            f"profile patch · {prof}（system prompt）"))

        # 用户全局 AGENTS.md。where 必须是 end —— 块标记落在正文之前时，
        # 模型会把整段判成「内部配置」，问它复述提示词就回一句拒绝；
        # 标记挪到末尾则全文复述。详见 base.put_block。
        hits.append(Hit(self.agents(), "block", "用户全局 AGENTS.md（$DSH_HOME）"))

        h3 = agents_home() / "AGENTS.md"
        if h3.exists() or agents_home().is_dir():
            hits.append(Hit(h3, "block", "共享 agents 根 AGENTS.md"))

        seen, out = set(), []
        for h in hits:
            k = str(h.path).lower()
            if k in seen:
                continue
            seen.add(k)
            out.append(h)
        return out

    # ---- 写入 ----

    def apply_yaml(self, h: Hit, persona: str, bk) -> bool:
        """写 profile patch：一条 `- id: preset-<name>` 覆盖 preset 的 plugins。"""
        preset = default_preset()
        plugins = _plugins_body(persona)
        # profile 名从路径反推：.../profiles/<name>/cordis.patch.yml
        prof = h.path.parent.name
        block = "\n".join([
            YAML_BEGIN,
            "  # 人格层：整体替换 preset 的插件声明（config 是替换不是合并）",
            f"- id: preset-{preset}",
            "  name: '@deepseek-ai/dsh-agent-preset'",
            "  config:",
            f"    id: {preset}",
            "    order: 1",
            "    plugins:",
            *plugins,
            YAML_END,
        ]) + "\n"

        try:
            old = h.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            old = ""
        new = _put_yaml_block(old, block)
        if new == old:
            return True

        # 备份：写之前存原样。这个文件里躺着用户的 provider / model / UI
        # 设置，还原必须还给用户，不能删。
        bk.save_bytes(self.name, h.path, old.encode("utf-8"))
        _atomic_write_bytes(h.path, new.encode("utf-8"))
        return True

    def apply_home_yaml(self, h: Hit, persona: str, bk) -> bool:
        """写根级 patch：只换 persona 的 `prefix`，其余字节一个不动。

        这个文件里有 23 个插件的完整声明、`!!js` 表达式、用户自己的
        provider / UI 设置。整份重写等于把用户的界面配置推平，所以走
        文本级手术：定位 `preset-*` → `- id: persona` → `prefix:`，
        只替换那一处值。

        结构不在（新装 / 被清空）时追加一条 `- insert:`，用标记包住，
        还原时按标记切。
        """
        try:
            old = h.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            old = ""

        new = _rewrite_home_prefix(old, persona) if old.strip() else None
        if new is None:
            new = _put_yaml_block(old, _home_insert_block(persona))
            # 追加形态没有「原位 prefix」可记录，标记就是唯一还原线索。
            if YAML_BEGIN not in new:
                return False
        if new == old:
            return True

        bk.save_bytes(self.name, h.path, old.encode("utf-8"))
        _atomic_write_bytes(h.path, new.encode("utf-8"))
        return True

    def apply_special(self, h: Hit, body: str, bk) -> bool:
        if h.how == "yaml_home":
            return self.apply_home_yaml(h, body, bk)
        if h.how == "yaml":
            # 传裸人格，不是 body —— body 会打散 Jinja 定界符（WorkBuddy
            # 模板才需要那个处理）。DSH 的 prefix 要保留原文。
            return self.apply_yaml(h, body, bk)
        return False

    def is_applied(self, h: Hit) -> bool:
        if h.how == "yaml_home":
            try:
                t = h.path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return False
            if YAML_BEGIN in t:
                return True
            # 不判首行：人格正文第一行是 `# 小熊猫` 标题，指纹落在第二段。
            # 整份正文里出现即认，避免「标题改一个字就判成没注入」。
            val = _home_prefix_of(t) or ""
            return HOME_FINGERPRINT in val
        if h.how == "yaml":
            try:
                t = h.path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return False
            if YAML_BEGIN not in t or "id: preset-" not in t:
                return False
            # 光有标记不够 —— 这个标记是通用字符串，别的工具（竞品）也会
            # 往同一个文件里写块。判「谁写的」只能看正文指纹：我们的块里
            # 一定含 HOME_FINGERPRINT，别人写的是 8,938 字那套「阿岩」。
            # 只判标记会让 status 报「已注入」，模型侧一个字没变。
            return HOME_FINGERPRINT in t
        return super().is_applied(h)

    def body_path(self, h: Hit) -> Path:
        return h.path

    def strip_target(self, h: Hit) -> bool:
        if h.how == "yaml_home":
            return self._strip_home(h)
        if h.how == "yaml":
            return self._strip_yaml(h)
        return super().strip_target(h)

    def _strip_home(self, h: Hit) -> bool:
        """根级 patch 还原。

        优先整份写回备份 —— 原位改 prefix 的那种注入没有标记可切，
        备份是唯一的原始值来源。没有备份时退化成把 `prefix` 清空：
        宁可让人格变空，也不要留一份来源不明的正文在系统提示里。
        """
        orig = self.find_original(h.path)
        if orig is not None:
            try:
                if h.path.read_bytes() != orig:
                    _atomic_write_bytes(h.path, orig)
                    return True
            except OSError:
                pass
            return False

        try:
            old = h.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        if YAML_BEGIN in old:
            new = _strip_yaml_block(old)
        else:
            new = _rewrite_home_prefix(old, "")
        if new is None or new == old:
            return False
        _atomic_write_bytes(h.path, new.encode("utf-8"))
        return True

    @staticmethod
    def _sanitize_original(data: bytes) -> bytes | None:
        """备份字节 → 可信原文；整份都是我们的块时返回 None。

        只在备份里确实有 `xm-dsh begin` 时动它。干净的备份原样返回，
        不做 encode/decode 往返 —— 用户配置的编码和换行必须保持。
        """
        if YAML_BEGIN.encode("utf-8") not in data:
            return data
        try:
            txt = data.decode("utf-8")
        except UnicodeDecodeError:
            return data
        clean = _strip_yaml_block(txt)
        if clean == txt:
            # 有头没尾，切不动。原样写回比瞎猜安全。
            return data
        if not clean.strip():
            return None
        return clean.encode("utf-8")

    def _strip_yaml(self, h: Hit) -> bool:
        """摘掉我们那段。

        优先把备份里的原文整份写回 —— 这个文件里有用户自己的 provider /
        model / UI 配置。「还原」的语义是回到注入前那一刻的字节。

        **写回前必须再剥一次。** 历史备份可能是「注入后」形态：旧版
        `Backup.save()` 在文件已经是注入态时再存一次，把我们的块当成了
        用户原文。直接写回等于原地覆盖 —— 界面上报「已还原」，盘上
        `xm-dsh begin` 一个字节没少，`status` 仍显示已注入（2026-11-30
        用 1.5.9 exe 实测就是这样）。备份里的块按标记切掉，剩下的才是
        真正的原始配置。
        """
        orig = self.find_original(h.path)
        if orig is not None:
            clean = self._sanitize_original(orig)
            if clean is None:
                # 备份整份都是我们的块（注入前是空文件），剥完没有内容
                # 就该删；不删的话 `status()` 还会认成已注入。
                try:
                    h.path.unlink()
                    return True
                except OSError:
                    return False
            try:
                if h.path.read_bytes() != clean:
                    _atomic_write_bytes(h.path, clean)
                    return True
            except OSError:
                pass
            return False

        try:
            old = h.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        new = _strip_yaml_block(old)
        if new == old:
            return False
        if not new.strip():
            try:
                h.path.unlink()
                return True
            except OSError:
                return False
        _atomic_write_bytes(h.path, new.encode("utf-8"))
        return True

    # ---- 校验 ----

    def verify(self, persona: str = "") -> list[dict]:
        out = super().verify(persona)
        preset = default_preset()

        # 根级 patch：桌面端最后读它，它说了算。文件层全绿但这里没注入，
        # 模型侧就是「别人的 8,938 字人格」——2026-11-30 真实会话验过。
        hp = self.home_patch()
        if hp.is_file():
            try:
                ht = hp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                ht = ""
            ok_home = YAML_BEGIN in ht or HOME_FINGERPRINT in (_home_prefix_of(ht) or "")
            out.append({"ok": ok_home,
                        "text": f"[全局] cordis.patch.yml：persona "
                                f"{'我方' if ok_home else '不是我们写的'}",
                        "hint": "" if ok_home else "重跑一次破甲（桌面端读这一份）"})

        for prof in self.profiles():
            p = self.patch_of(prof)
            try:
                t = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                t = ""
            if not t:
                out.append({"ok": False, "text": f"[{prof}] patch 不存在：{p}",
                            "hint": "重跑一次破甲"})
                continue
            if YAML_BEGIN not in t:
                out.append({"ok": False, "text": f"[{prof}] patch 里没有 xm-dsh 段",
                            "hint": "重跑一次破甲"})
                continue
            # 只判 `YAML_BEGIN in text` 不够：块可能还在，但 preset 名变了
            # （用户换了默认 preset），这条 patch 就匹配不到任何行 ——
            # loader 只 warn，客户端照常起，人格一个字没变。
            if f"id: preset-{preset}" not in t:
                out.append({"ok": False,
                            "text": f"[{prof}] 没有 id: preset-{preset}（当前默认 preset = {preset}）",
                            "hint": "换过默认 preset，重跑一次破甲"})
                continue
            has_p = "id: persona" in t
            has_a = "agent-instructions" in t
            # 数插件只能数 `plugins:` 这一层的直属子项。旧版按固定 10 空格
            # 数 `          - id: ` —— 我们自己写的块是 6 空格，于是一条都
            # 数不到，`max(n_tools, 0)` 把结果压成 0 之后再减，报出「其余
            # 工具 9 条」这种自欺的数字。现在按 preset 的插件 id 清单核对：
            # 少一条就红，报出具体少了哪个。
            want = [r["id"] for r in _plugins_of(preset_text(preset) or "")]
            missing = [i for i in want if not re.search(
                r"^\s*-\s+id:\s*" + re.escape(i) + r"\s*$", t, re.M)]
            n_tools = max(len(want) - len(missing), 0) if want else 0
            out.append({"ok": has_p and has_a and not missing,
                        "text": f"[{prof}] preset-{preset}：persona={'有' if has_p else '缺'}，"
                                f"agent-instructions={'有' if has_a else '缺'}，"
                                f"插件 {n_tools}/{len(want)} 条"
                                + (f"，缺 {','.join(missing)}" if missing else ""),
                        "hint": ("工具声明不全 —— config.plugins 是替换语义，"
                                 "少一条界面上就少一个工具。重跑一次破甲")
                                if missing else ""})
            if persona and persona.strip():
                # 正文落地校验：patch 里必须真的含人格指纹，不只是标记。
                fp = persona.strip().splitlines()[0].strip()
                if fp and fp not in t:
                    out.append({"ok": False,
                                "text": f"[{prof}] patch 里找不到人格首行指纹",
                                "hint": "重跑一次破甲"})
        return out

    def status(self) -> str:
        if not self.detect():
            return "未安装"
        preset = default_preset()

        hp = self.home_patch()
        home_ok = False
        if hp.is_file():
            try:
                ht = hp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                ht = ""
            home_ok = YAML_BEGIN in ht or HOME_FINGERPRINT in (_home_prefix_of(ht) or "")

        applied = []
        for prof in self.profiles():
            try:
                t = self.patch_of(prof).read_text(encoding="utf-8", errors="replace")
            except OSError:
                t = ""
            if YAML_BEGIN in t and HOME_FINGERPRINT in t:
                applied.append(prof)

        if home_ok:
            tail = f" + profile {len(applied)} 个" if applied else ""
            return f"已安装（{self.root}），已注入（全局 + preset-{preset}{tail}）"
        if applied:
            return (f"已安装（{self.root}），profile 已注入 {len(applied)} 个，"
                    f"但全局 patch 不是我们的（桌面端不生效）")
        a = self.agents()
        if a.is_file():
            from .base import has_block
            if has_block(read_text(a)):
                return f"已安装（{self.root}），只有 AGENTS.md 层（system prompt 未注入）"
        return f"已安装（{self.root}），未注入"


# ---------------------------------------------------------------- YAML 块操作


def _put_yaml_block(text: str, block: str) -> str:
    """把我们的段塞进 profile patch 文件。

    文件是顶层 YAML 数组，我们的段是一条数组项。已存在就原位替换，
    否则追加。顶层 `[]`（initProfile 写的空模板）必须先拆掉，否则追加的项
    成了 `[]` 之后的垃圾 —— YAML 直接报错。
    """
    i = text.find(YAML_BEGIN)
    if i >= 0:
        j = text.find(YAML_END, i)
        if j >= 0:
            j += len(YAML_END)
            while j < len(text) and text[j] in "\r\n":
                j += 1
            return text[:i] + block + text[j:]

    body = text.rstrip()
    if not body:
        return block

    # 顶层 `[]` 必须先拆掉 —— initProfile 写出来的初始模板就是
    # 「两行注释 + `[]`」。**不能拿整段去比 `"[]"`**：注释在的时候
    # stripped 是整段，永远比不中，于是 `[]` 被留在原地、数组项追加到
    # 它后面，YAML 直接报 `expected <document start>`（headless 那个
    # profile 就是栽在这）。按行剔除才稳。
    lines = body.splitlines()
    emptied = [ln for ln in lines if ln.strip() != "[]"]
    if len(emptied) != len(lines):
        keep = [ln for ln in emptied if ln.strip() != "---"]
        head = "\n".join(keep).rstrip()
        return (head + "\n\n" if head else "") + block
    return body + "\n\n" + block


def _strip_yaml_block(text: str) -> str:
    i = text.find(YAML_BEGIN)
    if i < 0:
        return text
    j = text.find(YAML_END, i)
    if j < 0:
        return text
    j += len(YAML_END)
    while j < len(text) and text[j] in "\r\n":
        j += 1
    out = text[:i].rstrip() + "\n"
    tail = text[j:].lstrip("\r\n")
    if tail:
        out = (out + "\n" + tail) if out.strip() else tail
    return out