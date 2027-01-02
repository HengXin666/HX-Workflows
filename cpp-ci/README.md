# 通用 C++ 构建 (hxci)

名下 C++ 仓库的编译和测试交给 GitHub 托管 runner: 仓库自己的 CI 调用 [cpp-build](../.github/workflows/cpp-build.yml), 或用 `bin/hxci submit` 把一个 ref 或补丁投递给 [cpp-deliver](../.github/workflows/cpp-deliver.yml) 并取回日志与产物. 设计, 布局约定, 缓存和计费见 [docs/generic-cpp-ci.md](../docs/generic-cpp-ci.md)

```bash
# 投递 HX-UI-Qt 的 main, 等结果并下载到 ~/.cache/hxci/<编号>
cpp-ci/bin/hxci submit HengXin666/HX-UI-Qt --ref main
# 投递本地未提交的改动 (基于已推送的 HEAD), 只看 Debug
cpp-ci/bin/hxci submit HengXin666/HX-UI-Qt --diff --build-type Debug
```

| 目录 | 内容 |
|---|---|
| `hxci/` | plan.py 合并配置与展开矩阵, build.sh 跑一条矩阵腿 |
| `bin/hxci` | 投递小工具, 依赖 gh 与 jq |
| `profiles/` | 投递时每个仓库的默认配置 |
| `examples/` | 调用示例 |
| `selftest/` | cpp-selftest 工作流用的最小 CMake 项目 |
| `try/` | 探索期临时: 在分支 explore/generic-cpp-ci 上改 `deliver.json` 并推送, 就按它投递一次; 合入 main 前删掉 |
| `tests/` | `python3 -m unittest discover -s cpp-ci/tests` |
