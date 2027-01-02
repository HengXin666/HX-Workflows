"""Merge hxci config layers, detect the build system and expand the job matrix."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "source_dir": ".",
    "build_system": "auto",
    "presets": [],
    "os": ["ubuntu-24.04"],
    "compilers": ["gcc"],
    "build_types": ["Release"],
    "cmake_args": "",
    "qt_version": "",
    "qt_modules": "",
    "apt_packages": "",
    "compiler_cache": "ccache",
    "headless": "offscreen",
    "test_shards": 1,
    "ctest_args": "",
    "post_build": "",
    "artifact_paths": "",
    "timeout_minutes": 60,
    "cache_max_size": "500M",
}
LIST_KEYS = {"presets", "os", "compilers", "build_types"}
CACHE_KINDS = {"ccache", "sccache", "sccache-gha", "none"}
HEADLESS_KINDS = {"offscreen", "xvfb", "none"}


class PlanError(ValueError):
    """The repository or the config does not satisfy the layout contract."""


def normalize(key: str, value: Any) -> Any:
    if key in LIST_KEYS and isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return value


def merge(layers: list[dict[str, Any]]) -> dict[str, Any]:
    """Later layers win; empty strings and unknown keys are ignored."""
    cfg = dict(DEFAULTS)
    for layer in layers:
        for key, value in layer.items():
            if key in DEFAULTS and value not in ("", None):
                cfg[key] = normalize(key, value)
    cfg["test_shards"] = max(1, int(cfg["test_shards"]))
    cfg["timeout_minutes"] = int(cfg["timeout_minutes"])
    if cfg["compiler_cache"] not in CACHE_KINDS:
        raise PlanError(f"compiler_cache 只能是 {sorted(CACHE_KINDS)}")
    if cfg["headless"] not in HEADLESS_KINDS:
        raise PlanError(f"headless 只能是 {sorted(HEADLESS_KINDS)}")
    return cfg


def detect(cfg: dict[str, Any], root: Path) -> dict[str, Any]:
    src = root / cfg["source_dir"]
    system = cfg["build_system"]
    if system == "auto":
        markers = [("cmake", "CMakeLists.txt"), ("meson", "meson.build"), ("xmake", "xmake.lua")]
        system = next((name for name, marker in markers if (src / marker).is_file()), "")
        if not system:
            raise PlanError(f"{cfg['source_dir']} 下没有 CMakeLists.txt, meson.build 或 xmake.lua")
    if cfg["presets"] and system != "cmake":
        raise PlanError("presets 只适用于 CMake")
    if cfg["presets"] and not (src / "CMakePresets.json").is_file():
        raise PlanError("给了 presets 但源码根没有 CMakePresets.json")
    if cfg["test_shards"] > 1 and system != "cmake":
        raise PlanError("测试分片只支持 ctest")
    cmake_files = [src / "CMakeLists.txt", *sorted((src / "cmake").glob("*.cmake"))]
    cmake_text = "\n".join(p.read_text(errors="ignore") for p in cmake_files if p.is_file())
    return {
        **cfg,
        "build_system": system,
        "preset_mode": bool(cfg["presets"]),
        "deps": {
            "vcpkg": (src / "vcpkg.json").is_file(),
            "conan": (src / "conanfile.txt").is_file() or (src / "conanfile.py").is_file(),
            "cpm": "CPMAddPackage" in cmake_text or (src / "cmake" / "CPM.cmake").is_file(),
        },
    }


def toolchain(os_label: str, compiler: str) -> tuple[str, str] | None:
    """C and C++ driver names, or None when the compiler does not exist on that runner."""
    family, _, version = compiler.partition("-")
    suffix = f"-{version}" if version else ""
    windows, macos = os_label.startswith("windows"), os_label.startswith("macos")
    if family == "msvc":
        return ("cl", "cl") if windows else None
    if family == "appleclang":
        return ("clang", "clang++") if macos else None
    if family == "gcc":
        return None if windows or macos else (f"gcc{suffix}", f"g++{suffix}")
    if family == "clang":
        if windows:
            return ("clang-cl", "clang-cl")
        return ("clang", "clang++") if macos else (f"clang{suffix}", f"clang++{suffix}")
    raise PlanError(f"不认识的编译器 {compiler}")


def expand(cfg: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    legs: list[dict[str, Any]] = []
    shards: list[dict[str, Any]] = []
    for os_label in cfg["os"]:
        for compiler in cfg["compilers"]:
            pair = toolchain(os_label, compiler)
            if pair is None:
                continue
            for variant in cfg["presets"] or cfg["build_types"]:
                leg = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{os_label}-{compiler}-{variant}")
                legs.append(
                    {
                        "os": os_label,
                        "compiler": compiler,
                        "variant": variant,
                        "leg": leg,
                        "cc": pair[0],
                        "cxx": pair[1],
                    }
                )
                if cfg["test_shards"] > 1:
                    shards += [{"os": os_label, "leg": leg, "shard": n} for n in range(1, cfg["test_shards"] + 1)]
    if not legs:
        raise PlanError("os 与 compilers 组合后没有可跑的矩阵项")
    return legs, shards


def plan(inputs: dict[str, Any], root: Path, target_repo: str) -> dict[str, Any]:
    layers: list[dict[str, Any]] = []
    repo_file = root / (inputs.get("source_dir") or ".") / ".hxci.json"
    if repo_file.is_file():
        layers.append(json.loads(repo_file.read_text()))
    if inputs.get("config"):
        layers.append(json.loads(inputs["config"]))
    layers.append(inputs)
    cfg = detect(merge(layers), root)
    cfg["repo_slug"] = target_repo.replace("/", "-")
    legs, shards = expand(cfg)
    return {"cfg": cfg, "matrix": {"include": legs}, "test_matrix": {"include": shards or [{"leg": "none"}]}}


def main() -> int:
    """Read INPUTS_JSON and TARGET_REPO, write cfg, matrix and test_matrix to GITHUB_OUTPUT."""
    try:
        result = plan(json.loads(os.environ["INPUTS_JSON"]), Path.cwd(), os.environ["TARGET_REPO"])
    except PlanError as err:
        print(f"::error title=hxci 布局约定::{err}")
        return 1
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.writelines(f"{key}={json.dumps(value)}\n" for key, value in result.items())
    cfg = result["cfg"]
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        summary.write(
            f"### hxci plan\n\n{cfg['build_system']}, {len(result['matrix']['include'])} 个构建项, "
            f"分片 {cfg['test_shards']}\n\n```json\n{json.dumps(cfg, indent=2, ensure_ascii=False)}\n```\n"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
