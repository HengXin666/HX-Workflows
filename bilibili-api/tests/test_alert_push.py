from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bilibili_api import alert
from tests.fake_github import FakeGitHub

ENV = {"GITHUB_REPOSITORY": "HengXin666/HX-Workflows", "GITHUB_RUN_ID": "42", "GITHUB_OUTPUT": ""}
TITLE = "多平台镜像同步失败"
LOG = "同步开始\n❌ gitee/HX-AIOA: git push 超过 3600 秒\n"


class AlertPushTests(unittest.TestCase):
    """The owner's chat gets one short line per new failure and one per recovery, nothing else"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.fake = FakeGitHub()
        self.fake.now = datetime.now(UTC).isoformat()
        (self.dir / "run.log").write_text(LOG, encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_alert(self, status: str) -> str:
        out = self.dir / "push.txt"
        out.unlink(missing_ok=True)
        args = [status, "--label", "alert:mirror-sync", "--title", TITLE, "--log", str(self.dir / "run.log")]
        with (
            patch.dict(os.environ, ENV),
            patch.object(alert.GitHub, "from_env", return_value=self.fake.client()),
        ):
            alert.main([*args, "--push-out", str(out)])
        return out.read_text(encoding="utf-8") if out.exists() else ""

    def test_failure_push_names_workflow_error_and_run(self) -> None:
        text = self.run_alert("failure")
        self.assertIn(TITLE, text)
        self.assertIn("git push 超过 3600 秒", text)
        self.assertIn("https://github.com/HengXin666/HX-Workflows/actions/runs/42", text)
        self.assertLessEqual(len(text.splitlines()), 6)

    def test_same_failure_again_is_not_pushed(self) -> None:
        self.run_alert("failure")
        self.assertEqual(self.run_alert("failure"), "")

    def test_recovery_is_pushed_once(self) -> None:
        self.run_alert("failure")
        self.assertIn("已恢复", self.run_alert("success"))
        self.assertEqual(self.run_alert("success"), "")


if __name__ == "__main__":
    unittest.main()
