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

顺带修了一个排序 bug：`sorted(tags)[-1]` 是字典序，`v1.5.8` 会排在 `v1.5.14`
后面被当成「最新版」。改成按 `(major, minor, patch)` 数值比较。

## 文档

README 的自检段补了 `--all` 的用法，并说明两套判定标准的差别。

## 验证

```text
check_mirrors --all        三端 tag 集合一致，GitHub 8 tag ↔ 8 release
check_mirrors --download   三端 exe 逐字节一致
verify_release --static-only  失败 0 项
```

## 产物

```text
xiaoxiongmao-pojia-1.5.15.exe
```
