# 通用 C++ 构建流水线 (hxci)

名下任意 C++ 仓库把编译和测试交给 GitHub 托管 runner 跑, 不再占主人本机或 Agent 的 2 核容器. 两个入口共用一条可复用工作流:

- 调用: 仓库自己的 CI 用 `uses: HengXin666/HX-Workflows/.github/workflows/cpp-build.yml@main`, 分钟和缓存记在调用方仓库
- 投递: Agent 或人用 `cpp-ci/bin/hxci submit <owner/repo> --ref <ref> | --diff | --patch <file>` 触发本仓库的 `cpp-deliver.yml`, 等结果并取回日志, JUnit 和产物

![架构](./generic-cpp-ci.svg)

状态: 探索原型, 在分支 `explore/generic-cpp-ci` 上, 未进 main. 2027-01-02 在 GitHub 上跑通自测矩阵和 HX-UI-Qt 试投递 (临时推送触发, 已撤掉), 实测见 "实测" 一节; 进 main 之前 `workflow_dispatch` 不可用, 所以 `hxci submit` 要等合入

## 文件

| 路径 | 作用 |
|---|---|
| `.github/workflows/cpp-build.yml` | 可复用工作流 (`workflow_call`): plan, build 矩阵, 可选 test 分片, summary |
| `.github/workflows/cpp-deliver.yml` | 投递入口 (`workflow_dispatch`): 校验目标是公开仓库, 合并仓库档案, 调 cpp-build |
| `.github/workflows/cpp-selftest.yml` | 改 cpp-ci 时用 `cpp-ci/selftest` 跑矩阵, preset, sccache 和分片 |
| `cpp-ci/hxci/plan.py` | 合并配置层, 识别构建系统与依赖管理器, 展开矩阵; 纯函数, 有单测 |
| `cpp-ci/hxci/build.sh` | 一条矩阵腿的 configure, build, test; 也负责分片测试 |
| `cpp-ci/bin/hxci` | 投递小工具: `gh workflow run` + `gh run watch` + `gh run download` |
| `cpp-ci/profiles/<owner>/<repo>.json` | 投递时用的仓库档案, 相当于该仓库的默认配置 |
| `cpp-ci/examples/hx-ui-qt-ci.yml` | HX-UI-Qt 的调用示例 |
| `cpp-ci/tests/test_plan.py` | plan.py 的单测: `python3 -m unittest discover -s cpp-ci/tests` |

## 布局约定

仓库满足下面任意一种就能接入, 不需要改任何构建脚本:

1. CMake: 源码根 (默认仓库根, 可用 `source_dir` 指到子目录) 有 `CMakeLists.txt`
   - 不用 preset 时 hxci 执行 `cmake -S . -B build/hxci-<leg> -G Ninja -DCMAKE_BUILD_TYPE=<type>`, 所以项目要尊重 `CMAKE_BUILD_TYPE`, 不能强制 in-source 构建
   - 用 preset 时源码根要有 `CMakePresets.json`, `presets` 里的每个名字是一个 configure preset; 有同名 build preset 和 test preset 就用它们, 没有就从 configure 输出读出 binaryDir 直接 `cmake --build` 和 `ctest --test-dir`. 暂不解析 `include` 进来的 preset 文件
   - 测试用 `enable_testing()` + `add_test()` 注册在顶层能看到的位置, `ctest` 能发现; 需要无显示环境的测试自己设 `QT_QPA_PLATFORM=offscreen` 或交给 `headless`
2. Meson: 源码根有 `meson.build`, 测试用 `test()` 注册; hxci 执行 `meson setup/compile/test`, RelWithDebInfo 映射为 debugoptimized
3. xmake: 源码根有 `xmake.lua`; `xmake test` 需要 xmake 2.8.5 以上

可选约定:

- `.hxci.json` 放在源码根, 写这个仓库的默认配置 (键同下表), 调用方和投递都会读到
- `vcpkg.json` 出现就走 vcpkg manifest 模式, `conanfile.txt` / `conanfile.py` 出现就先 `conan install`, `CPMAddPackage` 或 `cmake/CPM.cmake` 出现就打开 CPM 源码缓存
- 工具链文件通过环境变量 `CMAKE_TOOLCHAIN_FILE` 给出 (CMake 3.21 起读取), preset 里显式写了 toolchainFile 时以 preset 为准

## 配置

四层合并, 后面的覆盖前面的, 空字符串视为没给: 内置默认值 < 源码根 `.hxci.json` < `config` 输入 (投递时是仓库档案加 `--set`) < 调用方显式写的输入

| 键 | 默认 | 说明 |
|---|---|---|
| `source_dir` | `.` | 源码根, 相对仓库根 |
| `build_system` | `auto` | `cmake` / `meson` / `xmake`, auto 依次找 CMakeLists.txt, meson.build, xmake.lua |
| `presets` | 空 | 逗号分隔; 非空时按 preset 组矩阵, 忽略 `build_types` |
| `os` | `ubuntu-24.04` | runner 标签, 逗号分隔 |
| `compilers` | `gcc` | `gcc`, `gcc-14`, `clang`, `clang-18`, `msvc`, `appleclang`; 与 os 不匹配的组合自动跳过 (gcc 不上 Windows 和 macOS, msvc 只上 Windows, Windows 上的 clang 是 clang-cl) |
| `build_types` | `Release` | 逗号分隔 |
| `cmake_args` | 空 | 追加到 configure |
| `qt_version` | 空 | 非空时用 jurplel/install-qt-action 装 Qt 并缓存 |
| `qt_modules` | 空 | Qt 附加模块 |
| `apt_packages` | 空 | Linux 额外包 |
| `compiler_cache` | `ccache` | `ccache` / `sccache` (本地目录 + actions/cache) / `sccache-gha` (GHA 缓存后端) / `none` |
| `cache_max_size` | `500M` | 每条腿编译缓存上限 |
| `headless` | `offscreen` | `offscreen` 导出 `QT_QPA_PLATFORM=offscreen`; `xvfb` 装 Xvfb, 测试包在 `xvfb-run` 里, 并把包装脚本的路径放进 `$HXCI_DISPLAY` (不加引号当命令前缀用); `none` 不处理 |
| `test_shards` | `1` | 大于 1 时构建树上传, 每条腿再开 N 个 test 任务按 `ctest -I k,,N` 分片; 仅 CMake, 仅 Linux/macOS |
| `ctest_args` | 空 | 追加到 ctest, 如 `-L fast` 或 `--repeat until-pass:2` |
| `post_build` | 空 | 测试后在源码根跑的 bash, 可用 `HXCI_BUILD_DIR`, `HXCI_ARTIFACTS_DIR`, `HXCI_DISPLAY`, `HXCI_COMPILER`, `HXCI_VARIANT`, `HXCI_LEG` |
| `artifact_paths` | 空 | 额外上传的路径, 每行一个, 相对仓库根 |
| `timeout_minutes` | `60` | 每个构建和测试任务的超时 |

只能由调用方给的输入: `repository`, `ref`, `patch` (gzip 后 base64, 纯 base64 也行), `patch_url`, `config`, `hxci_ref` (cpp-ci 脚本从本仓库哪个 ref 取, 应与 `uses:` 的 `@ref` 一致), secret `checkout_token` (读私有仓库时)

## 输出

| 产物 | 内容 |
|---|---|
| `hxci-logs-<leg>` | `configure.log`, `build.log`, `test.log`, `junit.xml` (ctest `--output-junit`), `post-build.log`, `cache-stats.txt` |
| `hxci-out-<leg>` | `$HXCI_ARTIFACTS_DIR` 下的文件 (截图等) 和 `artifact_paths` |
| `hxci-logs-<leg>-shard<k>` | 分片测试的日志与 JUnit |
| `hxci-tree-<leg>` | 分片时的构建树, 保留 1 天 |
| `hxci-summary` | `summary.json`: 总结论与各任务结果 |

工作流输出 `conclusion` 为 `success` 或 `failure`. `<leg>` 是 `<os>-<compiler>-<type 或 preset>`, 如 `ubuntu-24.04-gcc-Release`

`hxci submit` 默认等运行结束, 把所有产物下载到 `$XDG_CACHE_HOME/hxci/<投递编号>/`, 另存 `failed.log` (`gh run view --log-failed`), 打印结论和 JUnit 失败数, 退出码跟随运行结论

## 缓存策略

| 缓存 | 机制 | key | restore-keys |
|---|---|---|---|
| 编译缓存 | ccache 或 sccache, 目录 `.hxci/ccache`, `CCACHE_BASEDIR` 设为工作区使路径无关, `CCACHE_COMPILERCHECK=content`; `actions/cache/restore` + `actions/cache/save`, 失败的构建也保存 | `hxci-cc-<工具>-<repo>-<leg>-<run_id>-<attempt>` | `hxci-cc-<工具>-<repo>-<leg>-`, 再退到 `hxci-cc-<工具>-<repo>-<os>-<compiler>-` |
| Qt | jurplel/install-qt-action `cache: true` | `hxci-qt-<runner.os>` 前缀 + 版本, arch, 模块 | 由 action 处理 |
| vcpkg | 二进制缓存 `VCPKG_BINARY_SOURCES=files,<temp>/vcpkg-bin` | `hxci-vcpkg-<os>-<compiler>-<hash(vcpkg.json, vcpkg-configuration.json)>` | `hxci-vcpkg-<os>-<compiler>-` |
| Conan | `~/.conan2/p` | `hxci-conan-<leg>-<hash(conanfile)>` | `hxci-conan-<leg>-` |
| CPM | `CPM_SOURCE_CACHE=.hxci/cpm` | `hxci-cpm-<repo>-<hash(CMakeLists.txt, *.cmake)>` | `hxci-cpm-<repo>-` |

- 编译缓存每次运行都存一份新条目, restore 用前缀取最近的, 这样同一分支连续提交能吃到上一次的结果; 代价是条目多, 靠 10 GB 上限的 LRU 和 7 天未访问淘汰. HX-UI-Qt 两条腿约 2 × 300 MB 编译缓存加约 1 GB Qt, 离上限很远
- 缓存作用域: PR 上存的只有这个 PR 能读, 默认分支上存的所有分支都能读; 所以先让 main 跑一次, PR 就能命中
- 调用模式的缓存在调用方仓库; 投递模式的缓存都在 HX-Workflows, 所以 key 里带目标仓库名, 多个仓库共用这里的 10 GB
- `sccache-gha` 不用 actions/cache 整包, 每个对象一条缓存记录, 适合并行腿多, 缓存大的仓库; 缺点是条目数爆炸, 在 Actions 缓存页面不好管
- FetchContent 的下载在构建目录里, 不缓存; 需要的仓库改用 CPM 或设 `FETCHCONTENT_BASE_DIR` 到 `.hxci/cpm`

## 矩阵, 分片与并发

- plan 任务先跑 (约 10 秒), 产出 `cfg` 和 `matrix`; build 任务按 `os × compiler × (build_type 或 preset)` 展开, `fail-fast: false`, 一条腿失败不取消其他腿
- 每条腿内 ctest 用 `--parallel $(nproc)`; 测试很多或很慢时开 `test_shards`, 构建树 tar 后上传, N 个 test 任务各跑 `ctest -I k,,N` (第 k 个起每隔 N 个), 结果各自上传 JUnit
- 可复用工作流本身不设 concurrency, 避免和调用方的组名冲突; 调用方按 PR 号或 ref 设组并 `cancel-in-progress: true` (见示例). 投递按 `repo + ref + lane` 分组: 给 `--lane` 时同车道新投递取消旧的, 不给时每次投递独立, 多个 Agent 互不取消

## 安全

- 本仓库公开, 投递的日志, Summary 和产物谁都能看, 所以 `cpp-deliver` 先用 `gh api` 确认目标是公开仓库, 私有仓库直接拒绝, 请在私有仓库自己的工作流里调用 cpp-build (日志留在私有仓库)
- 投递只有对本仓库有写权限的人能触发 (`workflow_dispatch` 的要求), 补丁和 `post_build` 因此视为可信输入
- 所有任务 `permissions: contents: read`, 检出 `persist-credentials: false`, 构建步骤拿不到任何 secret
- 投递在 main 上运行, 它存的编译缓存对本仓库所有分支可见; 缓存 key 都以 `hxci-` 开头, 只被 hxci 自己读, 不影响其他工作流

## 预期速度

下面是估算, 没有实测. 参照: HX-UI-Qt 现有单任务 CI (不带编译缓存, Qt 已缓存) 最近 20 次运行多在 4 分 17 秒到 7 分 2 秒之间

| 场景 | 估算 |
|---|---|
| plan + runner 排队 | 10 到 30 秒 |
| Qt 6.8 缓存命中 | 20 到 40 秒, 不命中 2 到 3 分钟 |
| HX-UI-Qt 冷构建 (公开仓库 4 vCPU) | 与现在相当, 4 到 6 分钟 |
| HX-UI-Qt 热构建, 只改少量文件 | 编译大多命中 ccache, 总时长预计 2 到 3 分钟; moc, qmlcachegen 和链接不走 ccache, 是主要剩余开销 |
| 私有仓库 2 vCPU | 编译阶段约慢一倍 |

加腿不加总时长 (并行), 但公开仓库按账号同时最多 20 个任务 (Free), macOS 最多 5 个

## 实测

2027-01-02, 公开仓库 ubuntu-24.04 托管 runner (4 vCPU), HX-UI-Qt main (33463f8), gcc Release, 含 33 个 ctest 和 84 张 gallery 截图

| 运行 | 缓存状态 | 整次运行 | 构建任务 | 配置+构建+测试 | Qt | 截图 | ccache 命中 |
|---|---|---|---|---|---|---|---|
| [53272320501](https://github.com/HengXin666/HX-Workflows/actions/runs/53272320501) | 编译缓存冷, Qt 缓存热 | 5 分 54 秒 | 301 秒 | 198 秒 | 24 秒 | 54 秒 | 0 / 229 |
| [53273071033](https://github.com/HengXin666/HX-Workflows/actions/runs/53273071033) | 都热, 源码未变 | 3 分 2 秒 | 151 秒 | 35 秒 | 29 秒 | 55 秒 | 224 / 229 (97.8%) |

- 对照: HX-UI-Qt 自己的 ci.yml 不带编译缓存, 近几次 4 到 7 分钟; 主人本机 -j12 完整构建加 ctest 约 6 分钟
- 热运行里截图 (xvfb 下渲染 84 张) 成了最大的一块, 其次是 Qt 和 apt; 改动少量文件时编译部分接近热运行
- Qt 缓存 key 含 runner 内核版本, 首次成功运行后才存 (失败的运行不存), 缓存热时约 25 秒, 冷时约 50 秒
- 自测 (3 个源文件) 冷热都约 2 分钟, 全是 runner 开销; 热运行每条腿 3 / 3 命中

## 计费

2027-01-02 对照 GitHub 文档 ([runner 规格](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), [Actions 计费](https://docs.github.com/en/billing/concepts/product-billing/github-actions), [单价](https://docs.github.com/en/billing/reference/actions-runner-pricing)):

- 公开仓库用标准托管 runner 免费且不限量, Linux 为 4 vCPU / 16 GB
- 私有仓库的 Linux 标准 runner 为 2 vCPU / 8 GB, 从仓库所有者 (个人或组织) 每月的包含额度里扣: Free 和组织 Free 为 12 美元, Pro 和 Team 为 18 美元; 按 Linux 2 核 0.006 美元每分钟约合 2000 和 3000 分钟, Windows 0.010, macOS 0.062, 每个任务向上取整到整分钟
- 扣费的是仓库所有者, 不是触发的人; 所以投递模式下公开目标仓库永远免费, 私有仓库自调用时扣自己的额度
- 自托管 runner 不计分钟费
- Actions 缓存每个仓库默认 10 GB, 超出按 LRU 淘汰 (也可付费扩容), 7 天未访问的条目删除; 产物存储 Free 500 MB, Pro 1 GB (私有仓库才计), `hxci-tree-*` 只留 1 天

## 接入步骤

- 调用: 照 `cpp-ci/examples/hx-ui-qt-ci.yml` 写一个工作流, 改 `with:` 里的键; 想固定版本时 `uses:` 和 `hxci_ref` 同时写一个标签或提交
- 投递: 在 `cpp-ci/profiles/<owner>/<repo>.json` 写这个仓库的默认配置 (或在目标仓库放 `.hxci.json`), 然后 `hxci submit owner/repo --ref <已推送的 ref>`; 本地改动用 `--diff` (未跟踪文件先 `git add -N`), 补丁压缩后超过 60000 字符时改推分支或用 `--patch-url`

## 待定

- 仓库可见性: 投递入口只接受公开仓库; 私有仓库要么各自调用 cpp-build, 要么另建一个私有的 HX-CI 仓库承接私有投递 (日志不外泄, 分钟从账号额度扣)
- 组织: 把仓库迁到组织下可以用组织级 secret, 共享 runner 组和组织级缓存策略; 个人账号也能用, 只是私有分钟额度同样是 12 或 18 美元
- 自托管 runner: 主人的 32 核机器注册成 runner (标签如 `self-hosted, linux, x64, hx-32c`), `os` 填这个标签即可, 编译缓存可以直接放本地磁盘不走 actions/cache; 代价是要常驻进程, 会占用主人本机, 公开仓库接自托管 runner 有被 fork PR 执行任意代码的风险, 只能限定 `workflow_dispatch` 和受信分支
- sccache 后端: 现在默认 ccache + actions/cache; 可选 sccache 本地目录, sccache GHA 后端, 或放到 S3 / R2 / WebDAV 桶做跨仓库共享 (需要存一个 secret, 公开仓库的 PR 不能读写它)
- 是否把 `cpp-ci/tests` 接进 `scripts/verify.sh` 和 Verify 工作流 (scripts 目录受 agent-notes 守护, 接入时补 note)
