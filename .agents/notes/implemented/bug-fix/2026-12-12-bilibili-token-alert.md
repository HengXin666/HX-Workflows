# Agent Note: B 站任务失败告警

Status: implemented

Decision-ID: bilibili-token-alert

## Code

- `bilibili-api/bilibili_api/alert.py`
- `bilibili-api/tests/test_alert.py`

## Problem

`B站 Token 每日保活` 在 B 站返回 `账号未登录` 时打印 "保留现有 token" 后以 0 退出, job 一直是绿的, token 失效没人知道 (HX-Workflows#17). 打印的剩余天数直接用 `expires_in`, 那是写入时的值, 永远显示 180 天; `BiliTokenManager._should_refresh` 也用它判断, 所以自动刷新从不触发

## Decision

刷新失败时用现有 token 调 `x/web-interface/nav`, code 不是 0 就以 1 退出; 剩余时间按 `saved_at + expires_in - now` 推算, 自动刷新也按它判断

失败告警做成组合 Action `.github/actions/failure-alert`, 所有定时工作流共用 (B站 Token 保活, B站观看同步, 多平台镜像同步, TG Orchestrator, 仓库治理扫描, 每个一个 `alert:<工作流>` 标签): 失败时在本仓库保证只有一个带任务标签 (如 `alert:bilibili-token`) 的开启 issue, 没有就新建, 然后追加一条 @HengXin666 的评论 (错误行和运行链接; 日志里有 Python traceback 时取最后一个 traceback 的末尾 15 行, 含异常那一行, HX-Workflows#26), 再用 `emall/send_alert.py` 发一封纯文本邮件; 成功时如有开启的告警 issue, 评论已恢复并关闭. 同样的错误 (最后一行, 即异常或最后一条错误行, 去掉数字后哈希相同) 20 小时内只通知一次, 只认 bot 自己评论里的标记, 避免每 2 小时一次的任务刷屏. issue 用工作流自带的 `GITHUB_TOKEN`, 邮件沿用 `SMTP_*`

告警 issue 的评论 @ 和邮件都没被主人注意到, 镜像同步每天失败也没有任何告警 (HX-Workflows#31), 所以主通道改成 HX-AIOA 的通知群: 需要通知时 (新错误或恢复) `bilibili-alert --push-out` 写一条三五行的消息 (标题, 错误最后 3 行, 运行链接; 恢复是一行 "已恢复" 加链接), Action 装钉死版本并校验 sha256 的 hxaioa, 用 repo secret `AIOA_KEY` (通知群的仅推送群密钥) `hxaioa send` 到该群. 服务地址默认 `https://aioa.woa.qzz.io`, 可用 `AIOA_SERVER` 覆盖. 必须走 hxaioa, 服务在 Cloudflare 后面, 手写 curl 过不了人机验证. 没配 `AIOA_KEY` 或推送失败时才发原来的邮件. 去重和恢复仍以告警 issue 为状态, 不另存

GitHub 调用放在 `bilibili-api/bilibili_api/github.py` 的小客户端里, 观看同步发确认 issue 时复用. 客户端对 429, 5xx 和连接错误退避重试 (2, 4, 8 秒, 有 `Retry-After` 按它, 最多 60 秒), 4 次都失败才报错; GitHub 一次瞬时 503 曾让观看同步整次失败并开告警 (HX-Workflows#28, #29). POST 重试在 GitHub 已受理却回 5xx 时可能多一条评论, 比整次失败好

保活遇到网络错误 (超时, 连不上) 和刷新被拒同样处理: 刷新 POST 不重试 (超时时 B 站可能已换过 token), 改用 nav 检查现有 token, 仍能登录就保留并以 0 退出; nav 是 GET, 用 `bilibili_api/_core.py` 的 `send_with_retry` 重试; 连 nav 也连不上才以 1 退出, 输出 `❌ 连不上 B 站` 加异常, 方法和不带查询串的主机路径, 不再是一段裸 traceback (HX-Workflows 观看同步 ReadTimeout 排查时一起扫出). 工作流设 `PYTHONUNBUFFERED=1`, 日志按时间落下

## Alternatives considered

- 告警推到 Telegram (TG Orchestrator 已有 bot): 现成, 但主人要求告警统一进自己的 HX-AIOA
- HX-AIOA 的 `/api/v1/hooks/github` webhook 入口: 不用装命令行, 但主人要求推送走 hxaioa 和仅推送接法, 群密钥在 App 里可见可吊销

- 什么都不做 / 复用现有: 继续打印 "保留现有 token" 并返回 0 最省事, 但这正是 token 失效两周没人发现的原因
- 只让 job 变红, 靠 GitHub 的失败通知: 改动最小, 但通知会混在其他仓库的邮件里, 用户要求在 issue 里 @ 他并发邮件
- 每次失败新开一个 issue: 实现更简单, 但用户明确只要一个开启的 issue, 增量评论
- 用第三方发信 Action: 少写 SMTP 代码, 但要在 YAML 里拼正文, 也无法单测; emall 已是共享发信组件

## Consequences

token 失效后保活任务每天红一次, issue 每 20 小时最多多一条评论和一封邮件, 用户重新扫码后下一次成功运行自动关闭 issue. 告警 issue 需要工作流有 `issues: write` 权限. `emall/send_alert.py` 从 `send_tg_report.py` 导入 `load_mail_config`, 两者共享同一套 SMTP 配置
