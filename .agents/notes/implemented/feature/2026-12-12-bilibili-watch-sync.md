# Agent Note: B 站观看历史同步到 bgm 确认 issue

Status: implemented

Decision-ID: bilibili-watch-sync

## Code

- `bilibili-api/bilibili_api/watch/candidates.py`
- `bilibili-api/tests/watch/test_watch.py`

## Problem

用户开了 B 站大会员后番剧都在 B 站看, 大部分是 UP 主搬运, 少数是官方番剧, 博客的看番数据 (HXLoLi-ANiMe, 来自 bgm.tv) 不会跟着更新. 搬运视频的标题格式各不相同, 有片头片尾的占位, 有一集拆成几段上传, 也有多 P 合集; 播放到 80% 不等于看完, 可能 60% 正片就结束了. 匹配是模糊的, 用户要求先开 issue 确认再写 bgm.tv, 而 bgm 凭证只在 HXLoLi-ANiMe, 这个仓库不配 (HX-Workflows#18)

## Decision

HX-Workflows 只负责采集和匹配, 结果写成 HXLoLi-ANiMe 里唯一一个开启的确认 issue (标签 `flow:bili-watch`), 用户打 `state:待合入` 确认后由 ANiMe 写 bgm.tv. issue 格式按 HX-Workflows#18 的跨仓库契约

数据形状在 `watch/models.py`: `WatchSample` 是一条历史 (视频分 P 的最远进度, `progress = -1` 视为看完), `Ledger` 按 `(bvid, cid)` 只留最大进度并记录历史游标的高水位; 同一分 P 在多次运行的重叠历史页里反复出现只取最大值, 只有同一集的不同分 P 或不同上传才相加, `EpisodeCandidate` 是一集 bgm 番剧的累计观看和判定. B 站历史每个视频只保留最后看的那一 P, 所以进度表存进 `__HX-Data__` 的 `bilibili-history` 分支 (与 token 同样走 HX-Git-DB), 每 2 小时增量拉取, 只保存能解析成某一集的记录

标题解析是一张有序的正则表: 先在整串标题 (含 【】 标签, 如 `【4K超清/第10话】`) 找 `第N话/集`, `EP N`, `#N`, `N话`; 多 P 视频用分 P 名或页码 (`1-10话` 的第 10 P 是第 10 集, `全13话` 当作 `1-13话`), 单 P 的 `1-10集` 和 `全12话` 视为整季丢弃; 标题没有集数时用纯数字的分 P 名 (如 `08`); 番名去掉标签, 集数, 结尾的 `（萝莉科幻特摄片）` 一类说明和 `上/下`, `(1/3)` 等拆分标记, 有 《》 或 〖〗 时取括号内 (晓月の诗 用 `〖桃源暗鬼 第二季〗第11话`, 〖〗 包的是番名, 不像 【】 是标签). 官方番剧用 `show_title` 的集数, `出自`, `精彩` 等开头的片段丢弃. 解说, 音乐, MAD 等由 `watch/config.toml` 的关键词, 英文整词和分区标签过滤, 短于 300 秒的也丢弃; `全集`, `合集` 只拦单 P, 多 P 的 `1-11话全集` 每 P 是一集 (HX-Workflows#23)

搬运会为了躲风控改番名, 用户说 "比如《别当欧尼酱》这部番剧, 他们会为了躲避风控起名叫《不是哥们儿》... 它确实还是番剧" (HX-Workflows#23). 所以匹配顺序是: `config.toml` 的 `[aliases]` (用户可改, 番名 -> bgm id, 预置 `不是哥们儿` -> 378862 别当欧尼酱了！), 再按标题番名匹配记录和 bgm 搜索; 都不中时取视频自己的元数据 (`x/web-interface/view` 的合集名去掉 【】 标签, 简介里 【】《》〖〗 括起的名字, `x/tag/archive/tags` 的标签) 逐个按同样的规则再匹配, 规范化后不足 4 个字的只认别名, 挡掉 `战斗` 这类题材标签. 元数据每个 bvid 只取一次, 存在进度表的 `video_names`, 读取失败不缓存, 下次重试; 进度表因此改在匹配之后保存

匹配不上但像正片的上传 (解析出集数, 时长 >= `unmatched_min_seconds` 1200 秒) 放进确认 issue 末尾的 `### 未匹配` 段, 由 `<!-- bili-watch-unmatched:start/end -->` 包住, 每次整段重建; 行是 `- [ ] 未匹配 · 标题 · 第N话 时长 · BV P页 UP主`, 不带 `bili-watch sid= ep=` 注释, ANiMe 的解析 (`scripts/bili-watch/bili_watch.py` 的 `LINE`) 只认带注释的行, 勾了也不会写 bgm. 已关闭的确认 issue 里出现过的未匹配视频不再列出; 只有未匹配行时也会开 issue, 标题写成 `B 站观看确认 (0 集, N 个未匹配)`

番名先在 `ANiMeRecord.json` 的条目里匹配 (规范化后完全相同, 或较短一方至少 4 个字, 被包含且多出的部分没有中日文 (允许 `碧蓝航线 THE ANIMATION`, 挡掉 `憨豆先生` 匹配到 `憨豆先生动画版 第一季`, 也挡掉 `第二季` 这类季数差异; 只有 B 站常写的 `第一季` 允许多出来), 长度越接近越优), 没有完全相同的再查 bgm 搜索 (含别名) 并一起比较; 集数先按 bgm 的 `sort`, 找不到再按 `ep`. 同一集所有上传的观看秒数相加后除以 bgm 单集时长 (没有时用 1440 秒), 拆成几段的上传因此合成一集: >= 0.8 默认勾选, 0.4 到 0.8 列出不勾, 低于 0.4 不列; 官方番剧另外允许 B 站进度 >= 0.85 直接勾选. 已在 ANiMe `data/bili-watch/*.json` 里确认或拒绝的集不再提出; bgm 已计入的集也不提出, 用户说 "如果我那边已经更新了(比如 BGM), 你们就不需要在这里再给我标注了" (HX-Workflows#21). 计入状态每次实时读公开的 `GET /v0/users/{username}/collections/{sid}` (用户名 `heng_xin` 在 `config.toml`, 不需要凭证, 404 为未收藏), 不用 `ANiMeRecord.json` 的 `user_status`: 它最多每天更新一次, 也不看收藏状态, #112 因此列出了 bgm 上已是 看过 的番. 收藏类型为 看过 时整部跳过; 否则跳过 `sort <= ep_status - 留档已确认的集数`, 因为 `ep_status` 是看过的集数而不是看到第几集, 留档写入的集可能跳着来 (先标第 9, 10 话), 减掉后剩下的按第 1 集起连续算, 宁可多列不漏. 逐集状态要凭证, 这个仓库不配, 所以不读. 开启 issue 里的行只更新观看数字, 保留用户的勾选和 issue 里的其他文字; 已在 bgm 计入或已留档的行从 issue 里去掉; 不打 `state:待合入` 直接关闭的确认 issue 视为整份不要, 其中的集和 ANiMe 留档里的一样不再提出; issue 带 `state:待合入` 时整次跳过, 等 ANiMe 处理完

阈值和过滤词放 `config.toml`, 改阈值不用改代码. 工作流每 2 小时一次, 失败走 `bilibili-alert` 组合 Action (标签 `alert:bilibili-watch`), 写 ANiMe issue 用已有的 `HYGIENE_TOKEN`

## Alternatives considered

- 什么都不做 / 复用现有: 用户手动在 bgm.tv 点进度最可靠, 但正是用户想省掉的重复劳动; 现有 bilibili-api 只有视频, 封面, 评论, 没有历史和匹配
- 直接在 HX-Workflows 写 bgm.tv: 少一个仓库的协作, 但要在这里再配 bgm 凭证, 用户明确拒绝, 而且跳过了人工确认
- 按单条播放进度 >= 80% 判定: 实现最简单, 但搬运视频有片头片尾占位, 正片可能 60% 就结束, 一集拆成几段时每段都不够, 用户指出这条不成立
- 每次只看最新一页历史, 不存进度表: 不用写 `__HX-Data__`, 但多 P 合集的历史只留最后一 P, 前面的集会丢
- 用 B 站番剧 API 把官方番剧的 season 映射到 bgm: 官方番剧更准, 但大部分观看是搬运, 名称匹配两者都要, 先用一套
- 改名的番只靠别名表, 不取视频元数据: 少两次 B 站请求, 匹配也最可控, 但每出现一个新的避讳名都要用户先发现再手填, 而用户正是没发现才会漏; 别名表仍保留, 给元数据也认不出的情况
- 未匹配的视频只在 `--dry-run` 打印: 不碰 issue 格式, 但工作流里没人看 dry-run, 用户就不知道漏了哪些

## Consequences

确认 issue 在公开仓库里, 会露出观看的番名和 BV 号 (用户已接受). 误匹配靠用户在 issue 里取消勾选; 匹配不到的番只在 issue 的未匹配段出现一次, 靠用户补别名; 视频元数据给出的名字若恰好是另一部番的完整名称会误匹配, 靠用户取消勾选; 每个未匹配的视频第一次多两次 B 站公开 API 请求. 进度表只增不减, 每条约 300 字节; 规范化去掉了所有标点, 不同番名规范化后相同时会被当成同一部. 依赖 `ANiMeRecord.json` 的结构 (`anime_data.id/name/name_cn/episodes`) 和 bgm v0 API; 每部匹配到的番每次运行多一次公开 API 请求. 用户在 bgm 上跳着标集时, `ep_status` 当成连续前缀会把没看的前几集当成已计入, 这时那几集不会被提出
