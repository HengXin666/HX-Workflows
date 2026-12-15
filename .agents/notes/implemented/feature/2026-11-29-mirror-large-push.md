# Agent Note: 镜像同步的大仓库推送与失败处理

Status: implemented

Decision-ID: mirror-large-push

## Code

- `mirror/mirror/git_ops.py`
- `mirror/tests/test_mirror.py`

## Problem

2026-11-28 的一次运行跑了 4 小时 28 分钟, 10 项失败里 6 项是 `git push 超过 1800 秒`: HXLoLi (约 3.9 GB) 推 Gitee 和 CNB, HXLoLi-ANiMe (约 950 MB)、HXLoLi-Music、HX-Jungle、HX-Ass-Skill (240 到 310 MB) 推 Gitee. 原因有四个: 一次推全部历史, 慢的平台 (Gitee 从美国 runner 只有一两百 KB/s) 必然超时; 超时后同样的推送又重试 3 次, 一个仓库白耗 2 小时; `subprocess.run` 超时只杀 git 本身, `git-remote-https` 子进程变成孤儿继续占带宽 (日志末尾清理了几十个); 超时作废后什么都没留下, 下次从零开始. 另外 Gitee 免费版单仓库上限 500 MB、单次推送上限 500 MB (help.gitee.com/account/usage-quota), 3.9 GB 的仓库无论推多久都放不进去

2026-12-12 起每天失败在同一项: Gitee 上 HX-AIOA 落后约 182 MB, 几乎都是新的截图分支, 每个 5 到 42 MB, 单个都不到 50 MB 不触发分段, 最后一次推全部超过 3600 秒被杀, 全有或全无, 第二天从头再来 (HX-Workflows#30)

2026-11-29 到 12-01 的定时运行仍然每次失败, 原因换成三个: GitLab `GET /projects/:id` 每分钟限额被 4 并发打满, 返回 429, 旧重试只等 1, 2, 4 秒, 15 个仓库失败; serv00-login 被 GitHub 禁用, 每次拉取失败并重试 3 次; HXLoLi-Music (约 390 MB) 推 Gitee 时 200 MB 一段超过 `git_timeout` 3600 秒

## Decision

git 放进独立进程组运行并带看门狗: 超过 `git_timeout`、连续 `stall_timeout` 秒没有进度输出 (推送和拉取都加 `--progress`)、或整次运行的时间预算用完时杀掉整个进程组. HTTP 层另加 `http.lowSpeedLimit`/`lowSpeedTime`, 低于 1 KiB/s 持续一分钟就由 git 自己放弃

源仓库超过 `push_step_mb` (默认 200) 时按历史分段推送: 先 `ls-remote` 看目标上每个分支在哪, 用 `rev-list --disk-usage` 估算剩余历史的大小, 沿第一父提交切成约 200 MB 一段逐段推到同名分支; 落后的分支再按目标缺的大小累计分批, 每批约一段大, 一次推一批 (单个分支超过一段的单独一批), 最后照常推全部分支和标签. 推上去的段永久留在目标上, 所以被时间预算或超时打断后, 下次运行从断点继续. 小仓库仍一次推完, 只有超时 (不是网络错误) 时改为分段; 超时不再按网络错误重试

`targets[].max_repo_mb` 写平台单仓库上限, Gitee 默认 500, 超过的仓库直接跳过并在报告和邮件里提醒, 不建仓也不推送. 仓库按大小从大到小排队, 大的先开始, 小的填满其余并发. 工作流传 `--time-budget 320`: 到点后不再开始新仓库、停掉进行中的推送 (记为「时间用完, 下次继续」, 不算失败), 照常写报告和发邮件; 同步步骤另设 345 分钟超时作为保险

429 表示请求没被处理, 任何方法都可重试: 按 `Retry-After` 或 `RateLimit-Reset` 等待 (至少指数退避, 最多 90 秒), 最多 6 次, 不占普通错误的重试次数. 拉取报 GitHub 禁用 (`disabled by GitHub staff` 或 `Repository access blocked`) 时不重试, 记为跳过并提示申诉或写进 `source.exclude`, 不算失败. `targets[].push_step_mb` 覆盖 `policy.push_step_mb`, Gitee 设 50, 让每段在超时前推完

## Alternatives considered

- 什么都不做 / 复用现有: 只把 `git_timeout` 调大不用写代码, 但 Gitee 的容量上限推多久都过不去, 3.9 GB 在一两百 KB/s 下要好几个小时, 会把整个任务拖到 6 小时上限被杀, 连邮件都发不出
- 429 时降低并发: 能少触发限额, 但所有平台一起变慢, 等待限额重置更直接
- 把被禁用的仓库写进 `source.exclude`: 不用写代码, 但每个新被禁的仓库都要人改配置, 恢复后还要记得删
- 改用 SSH 推送: 能绕过 Gitee HTTP 的 500 MB 单次上限, 但每个平台都要额外配部署密钥和 known_hosts, 容量上限和慢速问题照旧
- 每个落后的分支单独推一次: 不用估算大小, 但 HX-AIOA 一次就有 60 多个落后分支, 每次推送对 Gitee 都有握手和 ref 广告的固定开销
- 浅推送 / 只推最新提交: 快, 但镜像失去历史, 也违背「历史完整」的备份目标
- 用 `http.postBuffer` 调到 500 MB: Gitee 文档的建议, 但每个推送都会占 500 MB 内存, 4 个仓库并发乘 3 个平台会撑爆 runner, 分段后每次推送本就小于上限
- 把大仓库拆成单独的工作流或自托管 runner: 能突破 6 小时, 但多一套配置和机器, 分段推送已经能跨多次运行完成

## Consequences

第一次推大仓库可能要连续几天的运行才推完, 期间报告里会显示「时间用完, 下次继续」或分段数. 分段只沿每个分支的第一父历史切, 单个超大提交 (例如一次加入 1 GB 文件) 仍是一整段. 超过 Gitee 上限的仓库在 Gitee 上不会有镜像, 要么开会员调大 `max_repo_mb`, 要么瘦身仓库. 看门狗以进度输出判断卡死, 服务器在收完数据后长时间无输出处理时可能被误判, 届时调大 `stall_timeout`
