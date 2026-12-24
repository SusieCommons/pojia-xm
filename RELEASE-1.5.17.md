# 1.5.17

**客户端行为与 1.5.16 相同**（人格、注入逻辑、靶点表未改）。这一版把发布核对补到「校验和文件本身也对」，并处理两个凭据/可见性变化。

## 新增：校验和文件核对

`check_mirrors.py` 现在默认核对三件事：

1. 本地 `SHA256SUMS-release-<版本>.txt` 里那行 sha256 是否等于 exe 实际哈希
2. 三端挂的校验和文件是否与本地**逐字节一致**
3. 文件名列写的是不是 `xiaoxiongmao-pojia-<版本>.exe`

以前只比 exe 的哈希。用户是拿这个校验和文件去核 exe 的 —— 它写错了，核对链就断在最后一步，而且没人会发现。

```text
[校验和文件]
  本地内容: 96bb943ca06250bd…  xiaoxiongmao-pojia-1.5.16.exe  与 exe 一致
  GitHub   97 B  与本地一致
  GitLab   97 B  与本地一致
  Gitee   下载失败 HTTPError: HTTP Error 403: Forbidden（网络问题，不代表文件不对）
```

## 修复：token 失效把核对整体打断

GitHub 改密码后旧 PAT 被撤销，接口一律 401。原先把 token 直接发出去，401 就把「仓库匿名能读」这条事实也盖掉了（带坏 token 比不带还差）。现在 401 自动退回匿名重试，核对不被过期凭据拦住。

Gitee 侧的读接口现在带 `~/.xiaoxiongmao/gitee-token.txt` 的令牌；匿名读不到时，输出会提示「仓库当前是私有的：匿名打不开 release 与下载链接」。

## 验证

```text
check_version_refs.py   十个落点全等 1.5.17
check_mirrors.py        三端齐全一致（GitHub 匿名读 / GitLab token / Gitee token）
verify_release --static-only  失败 0 项
```

## 产物

```text
xiaoxiongmao-pojia-1.5.17.exe
```
