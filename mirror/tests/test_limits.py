"""Rate limits, blocked sources and per-platform slice size."""

from __future__ import annotations

import io
import time
import unittest
import urllib.error
from unittest.mock import patch

from mirror.config import parse_config
from mirror.git_ops import GitError
from mirror.http_client import JsonClient, rate_limit_wait
from mirror.run import retry, source_blocked

BASE = {
    "source": {"owner": "HengXin666"},
    "targets": [{"name": "gitlab", "provider": "gitlab", "owner": "hx", "token_env": "GITLAB_TOKEN"}],
}


class LimitsTest(unittest.TestCase):
    def test_disabled_source_is_skipped_not_retried(self) -> None:
        calls: list[int] = []

        def fetch() -> None:
            calls.append(1)
            raise GitError("git fetch 失败: remote: Access to this repository has been disabled by GitHub staff.")

        with patch("mirror.run.time.sleep"), self.assertRaises(GitError):
            retry(fetch, 3)
        self.assertEqual(len(calls), 1)
        self.assertIn("source.exclude", source_blocked("Access to this repository has been disabled by GitHub staff."))
        self.assertEqual(source_blocked("git fetch 失败: timeout"), "")

    def test_rate_limit_wait_reads_headers(self) -> None:
        self.assertEqual(rate_limit_wait({"Retry-After": "12"}, 1.0), 12.0)
        self.assertEqual(rate_limit_wait({"RateLimit-Reset": str(time.time() + 9999)}, 1.0), 90.0)
        self.assertEqual(rate_limit_wait({}, 4.0), 4.0)

    def test_429_is_retried_for_any_method(self) -> None:
        calls: list[int] = []

        def opener(request: object, timeout: int) -> io.BytesIO:
            calls.append(1)
            if len(calls) < 4:
                raise urllib.error.HTTPError("u", 429, "limited", {"Retry-After": "1"}, io.BytesIO(b""))  # type: ignore[arg-type]
            return io.BytesIO(b'{"ok": true}')

        client = JsonClient("https://example.invalid", retries=1)
        with patch("mirror.http_client.urllib.request.urlopen", opener), patch("mirror.http_client.time.sleep"):
            self.assertEqual(client.request("POST", "/x", body={}), {"ok": True})
        self.assertEqual(len(calls), 4)

    def test_target_push_step_overrides_policy(self) -> None:
        cfg = parse_config({**BASE, "targets": [{"provider": "gitee", "owner": "a", "token_env": "A", "push_step_mb": 50}]})
        self.assertEqual(cfg.targets[0].push_step_mb, 50)
        self.assertEqual(parse_config(BASE).targets[0].push_step_mb, 0)



if __name__ == "__main__":
    unittest.main()
