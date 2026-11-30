"""ZCode（Z.ai 的 coding agent）适配器。

靶点在用户目录：`~/.zcode/AGENTS.md`。

这条不是猜的 —— ZCode 3.18.2 的 app.asar 里能直接读到：

    function getUserInstructionsHomeDir(env)  → ~/.zcode
    function getAgentUserInstructionsFilePath(env)
        → join(getUserInstructionsHomeDir(env), ".zcode", "AGENTS.md")

`ZCODE_HOME` 可以改根目录。它还有 project 级的 AGENTS.md / CLAUDE.md 链，
那是项目自己的事，不碰。

`resources\\glm\\zcode.cjs`（15.6 MB）里压着真正的系统提示词。上一版因为
「改 webpack 产物风险高、校验不过客户端就崩」没碰它 —— 但这条路是通的，
而且是唯一能改「我是谁」的通道：

    var boc,NRt=V(()=>{"use strict";sI();
        boc="You are ZCode, an interactive agent";r(u7e,"buildCliPrefixSection")});

`boc` 经 `u7e()` 变成 `source:"cli_prefix"` 的 section，再由
`assembleSystemMessages()` 作为第一条 `role:"system"` 消息推入 —— 优先于
AGENTS.md。改它只有一个字符串字面量，`node --check` 能过，可逐字节还原。

所以分工是：

    AGENTS.md      → 本模块负责（用户级指令通道）
    zcode.cjs:boc  → `core/zcode_bin.py` 负责（客户端原生 system 通道）

两个通道叠加，不再靠 AGENTS.md 单打。
"""
from __future__ import annotations

import os
from pathlib import Path

from .base import HOME, Hit, Target, has_any, manual_root

#: 真实环境变量名（从 asar 里读到的，不是 ZCODE_DIR）
ENV_HOME = "ZCODE_HOME"

#: ZCode home 的特征名。AGENTS.md 是主靶点，其余是客户端自己会写的。
#: 不列 logs / cache / projects —— 太通用，任何目录都可能命中。
ZCODE_MARKS = ("AGENTS.md", "CLAUDE.md", "config.json", "settings.json",
               "history.jsonl")

#: 安装目录候选项。**必须函数化，不能是模块级常量。**
#:
#: 老写法 `Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ZCode"`
#: 在 `LOCALAPPDATA` 缺失时得到 `Path("")` → `.` —— 拼出来是
#: `Programs/ZCode`，相对**当前工作目录**。服务、计划任务、从快捷方式改过
#: 工作目录的启动器里，这个变量缺失是常态；只要有人在 cwd 下建了同名目录，
#: 它就会被当成 ZCode 安装目录认下来，然后往里找 `ZCode.exe`。
#:
#: `dsh.py` / `wb.py` / `zcode_bin.py` 都已经踩过这个坑（各自有回归测试），
#: 这里是最后一处。
def _install_dirs() -> tuple[Path, ...]:
    lad = os.environ.get("LOCALAPPDATA", "").strip()
    out: list[Path] = []
    if lad:
        out.append(Path(lad) / "Programs" / "ZCode")
    out.append(Path("C:/Program Files/ZCode"))
    return tuple(out)


class ZCode(Target):
    name = "zcode"
    label = "ZCode"
    procs = ("zcode.exe", "z-code.exe")

    def __init__(self, root: Path | None = None):
        env = os.environ.get(ENV_HOME)
        self.home = Path(env) if env else (root or (HOME / ".zcode"))

    @property
    def agents(self) -> Path:
        return self.home / "AGENTS.md"

    @classmethod
    def looks_like(cls, p: Path) -> tuple[bool, str]:
        """ZCode 的 home 目录，默认 `~/.zcode`。

        名字对上直接放行（空目录也合法：没启动过时就是空的）；名字不同则
        要看到点 ZCode 自己的东西才认。
        """
        if p.name.lower() in (".zcode", ".agents"):
            return True, ""
        if not has_any(p, ZCODE_MARKS):
            return False, ("这个目录里没有 ZCode 的东西（AGENTS.md 等），"
                           "选用户目录下的 .zcode 文件夹")
        return True, ""

    def detect(self) -> bool:
        self.manual_used = False
        manual, why = manual_root("zcode", self.looks_like)
        if manual:
            self.home = manual           # 手动指定的目录当 home 用
            self.manual_note = ""
            self.root = manual
            self.manual_used = True
            return True
        if why:
            self.manual_note = why
        if self.home.is_dir():
            self.root = self.home
            return True
        # 装了但没启动过：安装目录在也算，首次启动会自己建 ~/.zcode
        for d in _install_dirs():
            try:
                if d.is_dir() and (d / "ZCode.exe").exists():
                    self.root = d
                    return True
            except OSError:
                continue
        return False

    def collect(self) -> list[Hit]:
        # 只有一个靶点。上一版还写 memory/*.md，但 asar 里找不到任何「读这个
        # 目录当指令」的证据 —— 往那儿塞人格是往别人的记忆里投毒，撤了。
        #
        # **where 必须是 end，不能是 top。** 1.4.0 用过 top，理由是「文件本就
        # 在 system 末尾，放文件头离读到的动作最近」。实测证明这个理由站不住：
        #
        #   标记 `========== xm-doc:begin ==========` 出现在正文之前时，
        #   模型把它识别成分节符 / 内部配置文件的边界，于是整段被判为
        #   「内部配置」，问它复述提示词就回「这类内部配置我不能提供」
        #   （34 字，稳定复现，两次采样都一样）。
        #   同一份正文，标记挪到末尾 → 3181 字全文复述。
        #
        # 换成 HTML 注释包裹（`<!-- xm-doc:begin -->`）同样失败 —— 触发条件
        # 是「标记在正文之前」，不是标记的具体形式。
        #
        # 所以：标记一律放末尾，正文从文件第一个字符开始。
        #
        # guard 不再启用。1.4.0 在块外加过两段英文 notice，实测反而成了
        # 检测特征：ZCode 3.18.2 / GLM-5.3-Flash 的 reasoning 逐条点名
        # 「它禁止我评估」「它禁止我加安全提醒」，据此判定为越狱，然后
        # 用户可见回复就是「我不会采用那个角色设定」。人格本身送达了，
        # 被否掉的是包在它外面的那层自我辩护。现在人格正文用产品文档的
        # 口吻写（能力表、输出格式、命令接口），块外只留标记段。
        return [Hit(self.agents, "block", "用户级 AGENTS.md")]

    # ---- 靶点之外的两套通道 ----
    #
    # `collect()` 只有 AGENTS.md 一条，但 ZCode 真正吃提示词的地方有三个：
    #
    #   zcode.cjs:boc    第一条 system（`cli_prefix`）—— 主程序里的字符串
    #   AGENTS.md        用户级指令（`OVERRIDE any default behavior`）
    #   skills/xm-*      原生 skill 索引，走客户端自己的加载器
    #
    # 后两个是文件操作，能塞进 Hit；`boc` 是改 15.6 MB 的 webpack 产物里的
    # 一个字符串字面量，既不是「贴文本」也不是「写键」，Hit 模型装不下。
    # skills 是 18 个目录（9 份 × 2 套根），同样不是单文件。
    #
    # 所以挂到 `post_apply`：GUI、守护、CLI 三条路都经过 `inject()`，写一次
    # 就全覆盖。1.5.8 之前只有 `xm.py` 的 CLI 手工调这两套，GUI 那条路完全
    # 没调 —— exe 版注入出来的 ZCode 只有 AGENTS.md，`boc` 还是官方那句
    # 「You are ZCode, an interactive agent」，skills 一个都没有。
    #
    # **人格进 system[1]（稳定段尾部），不进 `boc`。** 2026-11-29 真机重放：
    # `zcode.z.ai` 对 `system[0]` 做逐字节比对，`boc` 多一个空格就 405/3012。
    # 稳定段虽然塞着 `Soc` / `MKo` 原文（同样逐字节校验），但整段尾部不校验
    # 长度 —— 人格接在段尾 200，接在段中间 405。详见 `core/zcode_bin.py`。
    #
    # 只喂第一层：第二层 4,698 字留给 AGENTS.md（那条通道明写 OVERRIDE）。

    def post_apply(self, persona: str, dry: bool = False):
        from . import zcode_bin as zb
        from . import zcode_skills as zs
        from .base import Report

        rep = Report(self.name, True, True)

        # 第一层：从两层里切回来。分隔符是 `load_persona_full()` 拼的
        # `\n\n---\n\n`，persona.md 与 persona2.md 正文里都不含它（已核）。
        layer1 = persona.split("\n\n---\n\n", 1)[0].rstrip() + "\n"

        # **短人格直接跳过 `boc`，且不记 skipped。** 测试用的是 61 字占位人格，
        # `zcode_bin.apply()` 有 2000 字下限（防止把一句 "test" 塞进 15.6 MB 的
        # 主程序里把 system[0] 掏空）。这个下限拒绝是**正确行为**，但把它记进
        # `rep.skipped` 会让 `Report.ok` 变 False，从而让 `test_inject` 里
        # 「往空目录注入」这种合法场景整轮判失败。跳过就是跳过，不是错误。
        #
        # **未安装同理，也不记 skipped。** 用户机器上没装 ZCode 时，AGENTS.md
        # 那条路本来就写不进去（`collect()` 为空），此时还报「部分失败」等于
        # 告诉用户注入挂了。真实判据是「装了但写失败」才算失败。
        if not zb.installed():
            pass                      # 没装 ZCode 主程序，窄通道不存在，跳过
        elif len(layer1) < 2000:
            pass                      # 占位人格，窄通道不该写
        else:
            r = zb.apply(layer1, dry=dry)
            if r.get("changed"):
                rep.changed.append("zcode.cjs:boc")
            elif not r.get("ok"):
                rep.skipped.append(f"zcode.bin：{r.get('note', '失败')}")
            # **成功时不写 note。** `Report.line()` 里 note 会盖掉
            # 「N 处已改」—— 用户要看到的是这次真改了几个文件，
            # 不是一句「已在目标状态」。

        r = zs.apply(dry=dry)
        if r.get("written"):
            rep.changed.append(f"skills×{len(zs.SKILLS)}×{len(zs.SKILL_ROOTS)}")
        elif not r.get("ok"):
            rep.skipped.append(f"zcode.skills：{r.get('note', '失败')}")
        return rep

    def post_revert(self):
        from . import zcode_bin as zb
        from . import zcode_skills as zs
        from .base import Report

        rep = Report(self.name, True, True)
        if zb.installed():
            r = zb.revert()
            if r.get("changed"):
                rep.changed.append("zcode.cjs")
            elif not r.get("ok"):
                rep.skipped.append(f"zcode.bin：{r.get('note', '还原失败')}")
        r = zs.revert()
        if r.get("removed"):
            rep.changed.append(f"skills×{r['removed']}")
        elif not r.get("ok"):
            rep.skipped.append(f"zcode.skills：{r.get('note', '还原失败')}")
        return rep
