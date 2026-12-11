# 1.5.16

**客户端行为与 1.5.15 相同**（人格、注入逻辑、靶点表未改）。这一版补的是发版前的版本号自检 —— 第一次跑就抓到一个漏了十个版本的落点。

## 新增：`check_version_refs.py`

```bash
python tools/check_version_refs.py
python tools/check_version_refs.py --ver 1.5.16   # 发版前试跑
python tools/check_version_refs.py --strict       # 疑似项也判失败
```

两层判定：

- **已知落点（十个）**：必须等于 `app.py:VERSION`，不等就是红的，退出码 1。
- **疑似落点**：在 `ui/` 与 `README.md` 里扫同 minor 系列的其它版本号，列出来供人工看；只有 `--strict` 才算失败。代码注释里的「1.4.0 起」属于历史叙述，不扫。

为什么要单独做一个：发版靠 `tools/bump_1xxx.py` 正则替换落点。正则漏一条，界面就会一半新版本一半旧版本，**而且不报错** —— exe 照样能打出来，用户装完才发现标题栏写着旧版本。这类错只能靠扫。

## 修复：pyproject 的版本停了十个版本

第一次跑就报：

```text
[FAIL] pyproject.toml  pyproject 版本 = 1.5.5，期望 1.5.15
```

`pyproject.toml` 的 `version` 从 1.5.5 起就没再动过 —— bump 脚本的 `TARGETS` 只覆盖 `app.py` / `core/ticket.py` / `ui/index.html` / `README.md`，从来没有 pyproject。`pip install` 出来的包元数据版本号一直是错的。

已修：`check_version_refs.py` 把 pyproject 列为已知落点；`bump_1516.py` 的 `TARGETS` 补上它，规则用宽匹配 `^version\s*=\s*"[\d.]+"`，不管漏了多少版本都能纠偏。

## 验证

```text
check_version_refs.py   十个落点全部等于 1.5.16，疑似项 0
verify_release --static-only   失败 0 项
check_mirrors --all      三端 tag 集合一致，GitHub tag↔release 一一对应
```

## 产物

```text
xiaoxiongmao-pojia-1.5.16.exe
```
