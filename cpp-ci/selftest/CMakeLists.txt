# cpp-build 自测用的最小 CMake 项目: 一个库, 四个 ctest 用例, 用来验证矩阵, 缓存与分片
cmake_minimum_required(VERSION 3.21)
project(HxciSelftest LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(hxci_selftest STATIC add.cpp)
add_executable(hxci_selftest_check check.cpp)
target_link_libraries(hxci_selftest_check PRIVATE hxci_selftest)

enable_testing()
foreach(n 1 2 3 4)
    add_test(NAME add_${n} COMMAND hxci_selftest_check ${n})
endforeach()
