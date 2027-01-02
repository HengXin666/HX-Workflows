"""Config merging, layout detection and matrix expansion of cpp-ci/hxci/plan.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hxci.plan import PlanError, merge, plan, toolchain


class PlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def write(self, rel: str, text: str = "") -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_cmake_defaults(self) -> None:
        self.write("CMakeLists.txt", "project(x)\n")
        result = plan({"presets": "", "os": ""}, self.root, "o/r")
        self.assertEqual(result["cfg"]["build_system"], "cmake")
        self.assertEqual([leg["leg"] for leg in result["matrix"]["include"]], ["ubuntu-24.04-gcc-Release"])
        self.assertEqual(result["test_matrix"]["include"], [{"leg": "none"}])
        self.assertEqual(result["cfg"]["repo_slug"], "o-r")

    def test_layers_later_wins_and_empty_is_ignored(self) -> None:
        self.write("CMakeLists.txt")
        self.write(".hxci.json", json.dumps({"qt_version": "6.5.0", "compilers": "clang"}))
        inputs = {"config": json.dumps({"qt_version": "6.8.3"}), "compilers": "", "build_types": "Debug"}
        cfg = plan(inputs, self.root, "o/r")["cfg"]
        self.assertEqual(cfg["qt_version"], "6.8.3")
        self.assertEqual(cfg["compilers"], ["clang"])
        self.assertEqual(cfg["build_types"], ["Debug"])

    def test_matrix_skips_impossible_pairs_and_shards(self) -> None:
        self.write("CMakeLists.txt")
        inputs = {
            "os": "ubuntu-24.04,windows-latest,macos-15",
            "compilers": "gcc-14,msvc,appleclang",
            "test_shards": "3",
        }
        result = plan(inputs, self.root, "o/r")
        legs = {(leg["os"], leg["cxx"]) for leg in result["matrix"]["include"]}
        self.assertEqual(legs, {("ubuntu-24.04", "g++-14"), ("windows-latest", "cl"), ("macos-15", "clang++")})
        self.assertEqual(len(result["test_matrix"]["include"]), 9)

    def test_deps_detection(self) -> None:
        self.write("CMakeLists.txt", "include(cmake/CPM.cmake)\nCPMAddPackage(fmt)\n")
        self.write("vcpkg.json", "{}")
        deps = plan({}, self.root, "o/r")["cfg"]["deps"]
        self.assertEqual(deps, {"vcpkg": True, "conan": False, "cpm": True})

    def test_meson_and_xmake(self) -> None:
        self.write("sub/meson.build")
        self.assertEqual(plan({"source_dir": "sub"}, self.root, "o/r")["cfg"]["build_system"], "meson")
        self.write("x/xmake.lua")
        self.assertEqual(plan({"source_dir": "x"}, self.root, "o/r")["cfg"]["build_system"], "xmake")

    def test_rejects_missing_layout(self) -> None:
        with self.assertRaisesRegex(PlanError, "CMakeLists.txt"):
            plan({}, self.root, "o/r")

    def test_rejects_presets_without_presets_file(self) -> None:
        self.write("CMakeLists.txt")
        with self.assertRaisesRegex(PlanError, "CMakePresets.json"):
            plan({"presets": "debug"}, self.root, "o/r")

    def test_rejects_shards_outside_cmake(self) -> None:
        self.write("meson.build")
        with self.assertRaisesRegex(PlanError, "ctest"):
            plan({"test_shards": "2"}, self.root, "o/r")

    def test_rejects_unknown_values(self) -> None:
        with self.assertRaises(PlanError):
            merge([{"compiler_cache": "distcc"}])
        with self.assertRaises(PlanError):
            toolchain("ubuntu-24.04", "icc")

    def test_empty_matrix_is_an_error(self) -> None:
        self.write("CMakeLists.txt")
        with self.assertRaisesRegex(PlanError, "矩阵"):
            plan({"os": "windows-latest", "compilers": "gcc"}, self.root, "o/r")


if __name__ == "__main__":
    unittest.main()
