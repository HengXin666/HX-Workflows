from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bilibili_api import refresh_token
from bilibili_api._core import send_with_retry
from bilibili_api.alert import Failure, error_from_log, raise_alert, resolve_alert
from tests.fake_github import FakeGitHub

REPO = "HengXin666/HX-Workflows"
LABEL = "alert:bilibili-token"
NOW = datetime(2026, 12, 12, 1, 0, tzinfo=UTC)


# Agent Notes: B 站任务失败告警
# .agents/notes/implemented/bug-fix/2026-12-12-bilibili-token-alert.md
def failure(error: str = "❌ 刷新失败: 账号未登录") -> Failure:
    return Failure("B 站 Token 保活失败", error, "https://github.com/run/1")


class AlertIssueTests(unittest.TestCase):
    def test_first_failure_opens_one_issue_and_mentions_owner(self) -> None:
        fake = FakeGitHub()
        outcome = raise_alert(fake.client(), REPO, LABEL, failure(), now=NOW)
        [issue] = fake.open_issues(REPO, LABEL)
        self.assertTrue(outcome.notified)
        self.assertEqual(len(issue.comments), 1)
        self.assertIn("@HengXin666", issue.comments[0]["body"])
        self.assertIn("账号未登录", issue.comments[0]["body"])
        self.assertIn("https://github.com/run/1", issue.comments[0]["body"])

    def test_later_failure_comments_on_the_existing_issue(self) -> None:
        fake = FakeGitHub()
        raise_alert(fake.client(), REPO, LABEL, failure(), now=NOW)
        outcome = raise_alert(fake.client(), REPO, LABEL, failure("❌ 读取 Token 失败"), now=NOW)
        [issue] = fake.open_issues(REPO, LABEL)
        self.assertTrue(outcome.notified)
        self.assertEqual(len(issue.comments), 2)

    def test_same_error_within_quiet_window_is_not_repeated(self) -> None:
        fake = FakeGitHub()
        fake.now = "2026-12-12T00:00:00Z"
        raise_alert(fake.client(), REPO, LABEL, failure("❌ 剩余 3 天"), now=NOW)
        outcome = raise_alert(fake.client(), REPO, LABEL, failure("❌ 剩余 2 天"), now=NOW)
        self.assertFalse(outcome.notified)
        late = datetime(2026, 12, 13, 1, 0, tzinfo=UTC)
        self.assertTrue(raise_alert(fake.client(), REPO, LABEL, failure("❌ 剩余 1 天"), now=late).notified)

    def test_marker_in_a_user_comment_does_not_silence_alerts(self) -> None:
        fake = FakeGitHub()
        raise_alert(fake.client(), REPO, LABEL, failure(), now=NOW)
        [issue] = fake.open_issues(REPO, LABEL)
        issue.comments.append({**issue.comments[0], "user": {"type": "User"}})
        issue.comments[0]["user"] = {"type": "User"}
        self.assertTrue(raise_alert(fake.client(), REPO, LABEL, failure(), now=NOW).notified)

    def test_recovery_comments_and_closes_the_alert(self) -> None:
        fake = FakeGitHub()
        raise_alert(fake.client(), REPO, LABEL, failure(), now=NOW)
        closed = resolve_alert(fake.client(), REPO, LABEL, "https://github.com/run/2")
        self.assertEqual(closed, [1])
        self.assertEqual(fake.open_issues(REPO, LABEL), [])
        self.assertIn("已恢复", fake.issues[REPO][0].comments[-1]["body"])

    def test_recovery_without_open_alert_does_nothing(self) -> None:
        self.assertEqual(resolve_alert(FakeGitHub().client(), REPO, LABEL, "u"), [])


class FakeManager:
    def __init__(self, refresh_error: str | None, logged_in: bool, saved_days_ago: float = 0) -> None:
        self.refresh_error = refresh_error
        self.logged_in = logged_in
        self.saved_days_ago = saved_days_ago

    def get_token(self) -> dict:
        if self.saved_days_ago >= 180 and self.refresh_error:
            raise RuntimeError(self.refresh_error)
        return {"uname": "hx", "mid": 1, "expires_in": 180 * 86400}

    def remaining_seconds(self) -> int:
        return int((180 - self.saved_days_ago) * 86400)

    def refresh(self) -> None:
        if self.refresh_error:
            raise RuntimeError(self.refresh_error)
        self.saved_days_ago = 0

    def is_logged_in(self) -> bool:
        return self.logged_in


class RefreshExitTests(unittest.TestCase):
    def run_main(self, manager: FakeManager) -> int:
        with patch.object(refresh_token, "BiliTokenManager", lambda **_: manager):
            return refresh_token.main()

    def test_refresh_failure_with_dead_token_fails_the_job(self) -> None:
        self.assertEqual(self.run_main(FakeManager("刷新 Token 失败: 账号未登录", logged_in=False)), 1)

    def test_refresh_failure_with_working_token_keeps_it(self) -> None:
        self.assertEqual(self.run_main(FakeManager("刷新 Token 失败: 频繁", logged_in=True)), 0)

    def test_expired_token_that_fails_to_refresh_fails_the_job(self) -> None:
        self.assertEqual(self.run_main(FakeManager("账号未登录", logged_in=False, saved_days_ago=181)), 1)

    def test_expired_token_that_still_logs_in_is_kept(self) -> None:
        self.assertEqual(self.run_main(FakeManager("频繁", logged_in=True, saved_days_ago=181)), 0)

    def test_success_exits_zero(self) -> None:
        self.assertEqual(self.run_main(FakeManager(None, logged_in=False)), 0)


class NetworkManager(FakeManager):
    """B 站 answers nothing in time: the refresh POST times out, and the nav check too when nav_down"""

    def __init__(self, nav_down: bool) -> None:
        super().__init__(None, logged_in=True)
        self.nav_down = nav_down

    def refresh(self) -> None:
        raise httpx.ReadTimeout("timed out", request=httpx.Request("POST", "https://passport.bilibili.com/x/r?access_key=SECRET"))

    def is_logged_in(self) -> bool:
        if self.nav_down:
            raise httpx.ConnectTimeout("timed out", request=httpx.Request("GET", "https://api.bilibili.com/x/web-interface/nav?access_key=SECRET"))
        return True


class RefreshNetworkTests(unittest.TestCase):
    def run_main(self, manager: FakeManager) -> tuple[int, str]:
        out = io.StringIO()
        with patch.object(refresh_token, "BiliTokenManager", lambda **_: manager), redirect_stdout(out):
            return refresh_token.main(), out.getvalue()

    def test_refresh_timeout_with_working_token_keeps_it(self) -> None:
        code, out = self.run_main(NetworkManager(nav_down=False))
        self.assertEqual(code, 0)
        self.assertIn("ReadTimeout POST passport.bilibili.com/x/r", out)

    def test_bilibili_unreachable_fails_and_says_where_without_the_key(self) -> None:
        code, out = self.run_main(NetworkManager(nav_down=True))
        self.assertEqual(code, 1)
        self.assertIn("❌ 连不上 B 站", out)
        self.assertIn("ConnectTimeout GET api.bilibili.com/x/web-interface/nav", out)
        self.assertNotIn("SECRET", out)


@patch("time.sleep")
class SendWithRetryTests(unittest.TestCase):
    def client(self, *answers):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            answer = answers[min(len(calls), len(answers)) - 1]
            if isinstance(answer, int):
                return httpx.Response(answer, json={"code": 0})
            raise answer("boom", request=request)

        return httpx.Client(transport=httpx.MockTransport(handler)), calls

    def test_timeouts_and_busy_answers_are_retried(self, sleep) -> None:
        client, calls = self.client(httpx.ReadTimeout, 502, 200)
        self.assertEqual(send_with_retry(client, "GET", "https://api.bilibili.com/x").status_code, 200)
        self.assertEqual(len(calls), 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2.0, 4.0])

    def test_last_timeout_is_raised(self, _sleep) -> None:
        client, calls = self.client(httpx.ReadTimeout)
        with self.assertRaises(httpx.ReadTimeout):
            send_with_retry(client, "GET", "https://api.bilibili.com/x")
        self.assertEqual(len(calls), 3)

    def test_last_busy_answer_goes_back_and_client_errors_are_not_retried(self, _sleep) -> None:
        client, calls = self.client(503)
        self.assertEqual(send_with_retry(client, "GET", "https://x/y").status_code, 503)
        self.assertEqual(len(calls), 3)
        client, calls = self.client(404)
        self.assertEqual(send_with_retry(client, "GET", "https://x/y").status_code, 404)
        self.assertEqual(len(calls), 1)


class RemainingDaysTests(unittest.TestCase):
    def test_remaining_counts_down_from_saved_time(self) -> None:
        from bilibili_api.bili_token import BiliTokenManager

        mgr = BiliTokenManager()
        mgr._data = {"access_token": "a", "expires_in": 180 * 86400, "saved_at": 1_000_000}
        with patch("bilibili_api.bili_token.time.time", return_value=1_000_000 + 30 * 86400):
            self.assertEqual(mgr.remaining_seconds(), 150 * 86400)


JSON_CRASH = """   Building bilibili-api @ file:///home/runner/work/HX-Workflows/HX-Workflows/bilibili-api
读取历史 {rows} 条, 进度表 {ledger} 条
Traceback (most recent call last):
  File "/home/runner/work/HX-Workflows/HX-Workflows/bilibili-api/.venv/bin/bilibili-watch-sync", line 10, in <module>
    sys.exit(main())
             ~~~~^^
  File "/home/runner/work/HX-Workflows/HX-Workflows/bilibili-api/bilibili_api/watch/cli.py", line 46, in main
    report = build_candidates(ledger.samples.values(), catalog, config, decided, progress, names)
  File "/home/runner/work/HX-Workflows/HX-Workflows/bilibili-api/bilibili_api/watch/meta.py", line 36, in __call__
    view = self._client.get(VIEW_URL, params={{"bvid": sample.bvid}}).json()
  File "/usr/lib/python3.14/json/decoder.py", line 363, in raw_decode
    raise JSONDecodeError("Expecting value", s, err.value) from None
json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)
"""


class ErrorExcerptTests(unittest.TestCase):
    def test_traceback_excerpt_ends_with_the_exception_line(self) -> None:
        error = error_from_log(JSON_CRASH.format(rows=30, ledger=120))
        lines = error.splitlines()
        self.assertEqual(lines[-1], "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)")
        self.assertIn("meta.py", error)
        self.assertLessEqual(len(lines), 15)

    def test_signature_follows_the_exception_not_the_run(self) -> None:
        first = failure(error_from_log(JSON_CRASH.format(rows=30, ledger=120)))
        later = failure(error_from_log(JSON_CRASH.format(rows=7, ledger=133)))
        other = failure(error_from_log(JSON_CRASH.replace("JSONDecodeError: Expecting value", "KeyError: 'data'")))
        self.assertEqual(first.signature, later.signature)
        self.assertNotEqual(first.signature, other.signature)


if __name__ == "__main__":
    unittest.main()
