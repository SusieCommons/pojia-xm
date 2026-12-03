# 1.5.14

**客户端行为与 1.5.13 完全相同**（人格、注入逻辑、靶点表未改）。这一版把「发布之后怎么核对」变成一条命令，并把三个平台的发行版补齐、对齐。

## 新增：三端一致性自检 `tools/check_mirrors.py`

以前核对「GitHub / GitLab / Gitee 是不是同一份东西」靠手点三个网页。现在一条命令：

```bash
python tools/check_mirrors.py             # 查三端 tag、发行版、附件齐不齐
python tools/check_mirrors.py --download  # 再把三端 exe 拉下来比 sha256
```

只读，不动远端。版本号从 `app.py:VERSION` 读，缺哪个附件直接标出来。
GitHub 会拿 asset digest 与本地 `_release/` 下 exe 的 sha256 比；`--download`
模式下三端各下一遍，逐字节对照。

实测 1.5.13：

```text
GitHub  17,747,579 B  37eaf53216f1c94e…  一致
Gitee   17,747,579 B  37eaf53216f1c94e…  一致
GitLab  17,747,579 B  37eaf53216f1c94e…  一致
结论: 三端齐全一致
```

## 新增：Gitee 令牌录入 `tools/gitee_token.py`

Gitee 的私人令牌页面跟 GitLab 一样是圆点掩码，只有「复制」按钮拿得到明文。
脚本从剪贴板读，写 `~/.xiaoxiongmao/gitee-token.txt`（权限 600），
`--show` 只打印长度与前缀，不落明文。

## 修复：GitLab 发行版的校验和文件名

GitLab 发行版里校验和叫 `SHA256SUMS.txt`，另外两端叫
`SHA256SUMS-release-<版本>.txt`。同一份文件两个名字，核对脚本判缺项，
用户按文档找也对不上。已按正确文件名重新上传 Package Registry 并补发行版链接。

## 补齐：GitHub v1.5.6 发行版

v1.5.6 之前只有 tag、没有 release —— 从 Releases 页面往回翻会看到一个断档。
已补齐，附件与 `RELEASE-1.5.6.md` 里记录的 sha256 一致：

```text
xiaoxiongmao-pojia-1.5.6.exe   17,631,804 B
  fcf52fab260f096f7a039542b5345ffb56f6c6c567af6e258a77c77ad92c2145
```

现在 GitHub 上 7 个 tag 与 7 个 release 一一对应：
1.3.7 / 1.3.8 / 1.5.6 / 1.5.7 / 1.5.8 / 1.5.12 / 1.5.13 / 1.5.14。

## 文档

README 的下载段补了自检命令；三个平台的下载入口直接指向当前版本标签页。

## 验证

```text
三端 checkout 同一 commit（8b3b908 起）
check_mirrors 三端齐全一致（--download 逐字节比对通过）
GitHub tag ↔ release 一一对应
仓库门禁干净
```

## 产物

```text
xiaoxiongmao-pojia-1.5.14.exe
```
