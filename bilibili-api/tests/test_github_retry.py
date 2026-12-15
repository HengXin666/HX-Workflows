from __future__ import annotations

import sys
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bilibili_api.github import GitHub, GitHubError

REPO = "HengXin666/HXLoLi-ANiMe"


def client(statuses: list[int | Exception], waits: list[float]) -> tuple[GitHub, list[str]]:
    """GitHub client whose server answers with statuses in order; an exception entry is a dropped connection"""
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        answer = statuses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        headers = {"Retry-After": "7"} if answer == 429 else {}
        return httpx.Response(answer, json=[] if answer == 200 else {"message": "down"}, headers=headers)

    return GitHub("t", httpx.Client(transport=httpx.MockTransport(handle)), sleep=waits.append), seen


class RetryTests(unittest.TestCase):
    def test_brief_outage_is_retried_until_it_answers(self) -> None:
        waits: list[float] = []
        gh, seen = client([503, 502, httpx.ConnectError("reset"), 200], waits)
        self.assertEqual(gh.open_issues(REPO, "anime"), [])
        self.assertEqual(len(seen), 4)
        self.assertEqual(len(waits), 3)

    def test_rate_limit_waits_as_long_as_github_asks(self) -> None:
        waits: list[float] = []
        gh, _ = client([429, 200], waits)
        gh.open_issues(REPO, "anime")
        self.assertEqual(waits, [7.0])

    def test_outage_that_outlasts_the_retries_fails(self) -> None:
        gh, seen = client([503] * 10, [])
        with self.assertRaisesRegex(GitHubError, "503"):
            gh.open_issues(REPO, "anime")
        self.assertLess(len(seen), 10)

    def test_client_errors_are_not_retried(self) -> None:
        gh, seen = client([404, 200], [])
        with self.assertRaisesRegex(GitHubError, "404"):
            gh.open_issues(REPO, "anime")
        self.assertEqual(len(seen), 1)


if __name__ == "__main__":
    unittest.main()
