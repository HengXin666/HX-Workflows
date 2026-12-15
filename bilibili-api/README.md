# bilibili-api — 本地初始化指南

## 概述

B站 OAuth Token 存储在 `__HX-Data__` 仓库的 `bilibili-token` 分支中, 通过 HX-Git-DB 读写。
GitHub Actions 每天自动刷新, 其他服务随时读取。

## 前置条件

- Python 3.12+
- `uv` 已安装
- 安装了 B站 App 的手机(用于扫码)
- GitHub Personal Access Token(需要有 `__HX-Data__` 的 `contents: write` 权限)

## 一键初始化

```bash
cd bilibili-api
uv sync
uv run python upload_token.py
```

脚本会自动:
1. 获取 TV 端二维码 → 终端显示
2. 你用 B站 App 扫码确认
3. 保存 token 到本地 `~/.bilibili_downloader/cookie.json`
4. 通过 HX-Git-DB 上传到 `__HX-Data__` 的 `bilibili-token` 分支

一气呵成, 无需其他仓库配合。

## 配置 GitHub Actions Secret

在运行工作流的仓库的 **Settings → Secrets and variables → Actions** 中添加:

| Secret 名 | 值 | 说明 |
|-----------|-----|------|
| `HX_DATA_PAT` | `github_pat_xxxx` | 有 `__HX-Data__` 写权限的 PAT |

## 验证

```bash
uv run python -c "
from token import BiliTokenManager
mgr = BiliTokenManager()
t = mgr.get_token()
print(f'✅ {t[\"uname\"]} (UID: {t[\"mid\"]}) — 剩余 {t[\"expires_in\"]/86400:.1f} 天')
"
```

## 模块速览

```python
from bilibili_api.token import BiliTokenManager
from bilibili_api.api import BiliAPI
from bilibili_api.video import download_video
from bilibili_api.cover import download_cover
from bilibili_api.comment import get_top_comments

# Token: 自动从 HX-Git-DB 读取, 不足 7 天自动刷新
mgr = BiliTokenManager()
api = BiliAPI(mgr)

# 封面
download_cover("BV1xx411c7mD", token_mgr=mgr, quality="high")

# 1080P 视频
download_video("BV1xx411c7mD", token_mgr=mgr, quality=80)

# Top 10 评论
comments = get_top_comments("BV1xx411c7mD", count=10, token_mgr=mgr)
for c in comments:
    print(f"[{c['like']}👍] {c['uname']}: {c['content']}")
```

## 目录结构

```
bilibili-api/
├── __init__.py        # 公开 API
├── pyproject.toml     # uv 依赖
├── _core.py           # 基础设施(签名/HTTP)
├── token.py           # Token 管理(HX-Git-DB)
├── api.py             # B站 API 封装
├── video.py           # 视频下载
├── cover.py           # 封面下载
├── comment.py         # 评论
├── refresh_token.py   # CI 每日刷新
└── upload_token.py    # 一键初始化(扫码+上传)
```

## Token 生命周期

```
  upload_token.py                 refresh_token.py
  (一键扫码+上传)                  (CI 每日保活)
       │                               │
       ▼                               ▼
  ┌─────────────────────────────────────────┐
  │          HX-Git-DB (bilibili-token)     │
  └─────────────────────────────────────────┘
       │               │               │
       ▼               ▼               ▼
    视频下载         封面下载         评论获取
```

保活失败 (刷新失败且现有 token 调 `nav` 不再是 code 0) 时 job 以 1 退出, 组合 Action `.github/actions/failure-alert` 在本仓库保持一个 `alert:bilibili-token` issue, 追加评论 @ 用户, 推一条到 HX-AIOA 通知群 (没配 `AIOA_KEY` 或推送失败时发邮件); 下次成功后自动关闭并推一条已恢复. 同样的错误 20 小时内只通知一次

## 观看历史同步 (bilibili-watch-sync)

把 B 站观看历史里的番剧集数整理成 [HXLoLi-ANiMe](https://github.com/HengXin666/HXLoLi-ANiMe) 里的确认 issue, 用户核对勾选后打 `state:待合入` 标签, 由 ANiMe 写入 bgm.tv. 这个仓库不持有 bgm 凭证

```
B 站历史 ──▶ 进度表 (__HX-Data__ 的 bilibili-history 分支, 按 bvid+cid 取最大进度)
                │
                ▼
     标题解析 (番名 + 集数) ──▶ ANiMeRecord.json / bgm 搜索 ──▶ bgm 单集
                                                                   │
                                                                   ▼
     同一集的观看秒数相加 / 正片时长 ──▶ ANiMe 确认 issue (flow:bili-watch)
```

- 判定: >= 0.8 默认勾选, 0.4 到 0.8 列出不勾, 低于 0.4 不列; 官方番剧 B 站进度 >= 0.85 也勾选. 阈值和过滤词在 `bilibili_api/watch/config.toml`
- 能识别: `【4K超清/第10话】番名`, `番名 第8话`, `EP 3`, `#3`, `1-10话` 多 P 的第 N P, 标题没集数时的纯数字分 P 名, `上/下`, `(1/3)` 拆分上传会合成一集
- 不会提出: 解说, 合集, 音乐, MAD, 片段, 短于 5 分钟的视频; ANiMe `data/bili-watch/*.json` 里已确认或拒绝的集; bgm 记录里已看到的集数以内的集
- 已在开启 issue 里的行只更新观看数字, 不改勾选和 issue 里的其他文字; issue 带 `state:待合入` 时整次跳过; 不打标签直接关闭 issue 视为整份不要, 其中的集不再提出

本地预览 (不写 issue, 不保存进度, 会列出匹配不到的番; 需要已登录的 `gh`):

```bash
cd bilibili-api
GITHUB_TOKEN=$(gh auth token) ANIME_GITHUB_TOKEN=$(gh auth token) uv run bilibili-watch-sync --dry-run
```

CI: `.github/workflows/bilibili-watch-sync.yml` 每 2 小时一次, 用已有的 `HX_DATA_PAT` (进度表) 和 `HYGIENE_TOKEN` (ANiMe issue); 失败时同样走 `failure-alert`, 标签 `alert:bilibili-watch`
