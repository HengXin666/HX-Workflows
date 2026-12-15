"""Many new branches that each fit in a slice still reach the target in slice-sized pushes."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from mirror.git_ops import Git

# Rejects any push that brings in more than this many KiB, standing in for a push that never finishes in time.
HOOK = """#!/bin/sh
size=$(du -sk "$GIT_QUARANTINE_PATH" | cut -f1)
[ "$size" -le {limit} ] || {{ echo "push too large: $size KiB" >&2; exit 1; }}
"""


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


class BranchBatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_new_small_branches_are_pushed_in_batches(self) -> None:
        """
        Each branch is under the slice size but all of them together are not, as with HX-AIOA's screenshot branches
        .agents/notes/implemented/feature/2026-11-29-mirror-large-push.md
        """
        work = self.root / "src"
        work.mkdir()
        git("init", "-q", "-b", "main", cwd=work)
        commit = ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm")
        (work / "readme").write_text("x")
        git("add", ".", cwd=work)
        git(*commit, "base", cwd=work)
        for index in range(4):
            git("switch", "-q", "-c", f"shots/{index}", "main", cwd=work)
            (work / f"shot{index}.png").write_bytes(os.urandom(700 * 1024))
            git("add", ".", cwd=work)
            git(*commit, f"shot {index}", cwd=work)
        mirror = self.root / "mirror.git"
        remote = self.root / "remote.git"
        git("init", "-q", "--bare", str(remote), cwd=self.root)
        hook = remote / "hooks" / "pre-receive"
        hook.write_text(HOOK.format(limit=1200))
        hook.chmod(0o755)
        runner = Git()
        try:
            runner.fetch_mirror(mirror, str(work), None)
            changed, slices = runner.push_in_steps(mirror, str(remote), None, False, 1)
        finally:
            runner.close()
        self.assertEqual(changed, 5)
        self.assertGreaterEqual(slices, 3)
        for index in range(4):
            self.assertEqual(
                git("rev-parse", f"shots/{index}", cwd=remote).strip(),
                git("rev-parse", f"shots/{index}", cwd=work).strip(),
            )


if __name__ == "__main__":
    unittest.main()
