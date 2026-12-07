# 1.5.15

**客户端行为与 1.5.14 相同**（人格、注入逻辑、靶点表未改）。这一版给发布核对工具补了「全量巡检」：不再只能看当前版本，而是一次把三端所有版本的关系摊开。

## 新增：`check_mirrors.py --all`

```bash
python tools/check_mirrors.py --all
```

输出三段，按仓库角色分别判：

- **GitHub（主仓）**：tag 与 release 必须一一对应。缺一个算失败 —— 1.5.6 那次就是只有 tag 没有 release，从 Releases 页面往回翻会看到断档。
- **GitLab / Gitee（镜像）**：tag 必须全（clone 得下来），发行版只保证最新版。镜像不补历史发行版是正常的，列出来但不判失败。
- **跨端**：三端 tag 集合取并集，谁缺谁标出来。

实测输出：

```text
[GitHub]  tag 8  release 8
  tag 无 release: 无
  最新发行版 v1.5.14: 2 个资产 [...]
[GitLab]  tag 8  release 2
  tag 无 release: ['v1.3.7', ...] （镜像不补历史发行版，正常）
[Gitee]  tag 8  release 2
  最新发行版 v1.5.14: 4 个资产 [...]
[跨端]
  GitHub / GitLab / Gitee 缺 tag: 无
结论: 三端 tag 集合一致；GitHub tag↔release 一一对应
```

顺带修了三个问题：

**版本号字典序** —— `sorted(tags)[-1]` 把 `v1.5.8` 排在 `v1.5.14` 后面，
「最新发行版」永远报错。改成按 `(major, minor, patch)` 数值比较。

**接口抖动被当成结论** —— GitLab 公开接口会间歇返回 429。实测连跑两次，
一次 `tag 9 / release 0`，一次全对。原来取不到就返回空列表，`--all` 直接报
「缺 9 个 tag」。现在取数层重试三次，仍失败就整轮不下结论，打印
「接口没取到数据，本轮不判」，退出码 2 —— 故障和结论分开。

**下载校验把整轮拖到十分钟** —— 匿名下 GitLab Package Registry 实测 291 秒
（Gitee 同一个文件 8.8 秒）。而 GitHub 的 asset 带 `digest`、GitLab 的
package_files 带 `file_sha256`，都是服务端算好的 sha256，等价于把文件下下来。
改成：GitHub / GitLab 用服务端哈希，只有 Gitee 真下载。整轮从 600 秒以上
降到 16 秒。

## 文档

README 的自检段补了 `--all` 的用法，并说明两套判定标准的差别。

## 验证

```text
check_mirrors --all        三端 tag 集合一致，GitHub 9 tag ↔ 9 release（连跑三次稳定）
check_mirrors --download   三端 sha256 全为 01ca244e…，16 秒（GitHub digest / GitLab file_sha256 / Gitee 实下）
verify_release --static-only  失败 0 项
```

## 产物

```text
xiaoxiongmao-pojia-1.5.15.exe
```
