<p align="center">
  <img src="docs/assets/banner.svg" alt="HX-Workflows" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/GitHub_Actions-11_条流水线-8250df?style=flat-square&logo=githubactions&logoColor=white">
  <img src="https://img.shields.io/badge/Python-uv-3776ab?style=flat-square&logo=python&logoColor=white">
  <img src="https://img.shields.io/badge/镜像-GitLab_·_Gitee_·_CNB_·_Codeberg-ff88ff?style=flat-square">
  <a href="./LICENSE"><img src="https://img.shields.io/github/license/HengXin666/HX-Workflows?style=flat-square&color=58c4ff"></a>
</p>

<p align="center"><b>一个仓库的 Actions, 打理名下所有仓库.</b><br>备份到四个平台 · 清理多余分支和过期 Skill · 统一仓库规矩 · 编排 TG 任务 · 续期 B 站令牌</p>

---

## 能做什么

| 子项目 | 做什么 | 流水线 |
|---|---|---|
| [多平台镜像同步](./mirror/README.md) | 名下仓库 (含私有) 每天镜像到 GitLab / Gitee / CNB / Codeberg, 大仓库分段推, 结果发一封手机友好的邮件 | [mirror-sync](./.github/workflows/mirror-sync.yml) |
| [仓库卫生](./hygiene/README.md) | 扫出已合入的多余分支和版本落后的 Skill, 写进审阅单, 勾选后才动手 | [scan](./.github/workflows/hygiene-scan.yml) · [apply](./.github/workflows/hygiene-apply.yml) |
| [仓库治理](./governance/README.md) | 每周统一合并设置, Issue 表单, PR 模板, 标签和提交规范, 按仓库开治理 PR | [scan](./.github/workflows/governance-scan.yml) · [apply](./.github/workflows/governance-apply.yml) |
| [TG 任务编排器](./tg/README.md) | 本地 Web 用蓝图编排 Telegram 执行流, 一键应用到 Actions | [tg-orchestrator](./.github/workflows/tg-orchestrator.yml) |
| [Bilibili API](./bilibili-api/README.md) | B 站 OAuth 令牌每天自动刷新, 其他服务随时读取 | [token-refresh](./.github/workflows/bilibili-token-refresh.yml) |
| [邮件组件](./emall/README.md) | 各流水线共用的 SMTP 发信与 HTML 报告 | - |
| [通用 C++ 构建](./cpp-ci/README.md) | 名下 C++ 仓库 (CMake / Meson / xmake) 调用或投递一个 ref / 补丁, 在托管 runner 上矩阵编译测试, 编译缓存复用, 取回日志与产物 (探索中) | [cpp-build](./.github/workflows/cpp-build.yml) · [cpp-deliver](./.github/workflows/cpp-deliver.yml) |

## 失败告警

定时工作流 (镜像同步, TG 编排, B 站保活与观看同步, 仓库治理扫描) 失败时, [failure-alert](./.github/actions/failure-alert/action.yml) 推一条到 HX-AIOA 的通知群 "HX 通知" (群号 100011, https://aioa.woa.qzz.io/#/chat/100011): 工作流, 错误摘要, 运行链接. 同样的错误 20 小时内只推一次, 恢复后再推一条 "已恢复". 推送用 repo secret `AIOA_KEY` (在群 100011 里生成的仅推送群密钥, 密钥绑定这个群, 推送不写群号), 没配或推送失败时改发邮件. 以后换成群设置里的推送机器人, 见 HengXin666/HX-AIOA#718. 每个工作流在本仓库保留一个 `alert:*` 告警 issue 记状态, 恢复后自动关闭

## 仓库卫生

[![仓库卫生](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FHengXin666%2FHX-Workflows%2Fmain%2Fhygiene%2Fbadges%2Fsummary.json)](https://github.com/HengXin666/HX-Workflows/issues?q=is%3Aissue+is%3Aopen+label%3Ahygiene-report)
[![可删分支](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FHengXin666%2FHX-Workflows%2Fmain%2Fhygiene%2Fbadges%2Fbranches.json)](https://github.com/HengXin666/HX-Workflows/issues?q=is%3Aissue+is%3Aopen+label%3Ahygiene-report)
[![过期 Skill](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FHengXin666%2FHX-Workflows%2Fmain%2Fhygiene%2Fbadges%2Fskills.json)](https://github.com/HengXin666/HX-Workflows/issues?q=is%3Aissue+is%3Aopen+label%3Ahygiene-report)

状态卡片源文件: [summary.svg](./hygiene/badges/summary.svg) · [branches.svg](./hygiene/badges/branches.svg) · [skills.svg](./hygiene/badges/skills.svg). 待处理: [卫生审阅单](https://github.com/HengXin666/HX-Workflows/issues?q=is%3Aissue+is%3Aopen+label%3Ahygiene-report) · [治理审阅单](https://github.com/HengXin666/HX-Workflows/issues?q=is%3Aissue+is%3Aopen+label%3Agovernance-report)

<details>
<summary><b>文档</b></summary>

- TG: [任务编排器](./tg/README.md) · [tg-signer](./tg/docs/TG_SIGNER.md) · [本地 tg-signer](./tg/docs/LOCAL_TG_SIGNER.md) · [本地二维码登录](./tg/docs/LOCAL_QR_LOGIN.md) · [本地 Web](./tg/docs/LOCAL_WEB.md) · [Telegram 参数](./tg/docs/TELEGRAM_KEYS.md) · [TG 配置](./tg/docs/CONFIGURE.md)
- [Bilibili API](./bilibili-api/README.md) · [邮件发送组件](./emall/README.md) · [仓库卫生](./hygiene/README.md) · [仓库治理](./governance/README.md) · [多平台镜像同步](./mirror/README.md)

</details>

<details>
<summary><b>配置入口</b></summary>

- TG: [任务配置](./tg/config/tasks.yml) · [任务配置示例](./tg/config/tasks.example.yml) · [签到配置](./tg/config/signins.yml)
- [仓库卫生配置](./hygiene/config.yml) · [仓库治理配置](./governance/config.yml) · [镜像同步配置](./mirror/config.yml)

</details>

## 许可证

[LICENSE](./LICENSE)
