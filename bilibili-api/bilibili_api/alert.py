"""Keep one open alert issue per failing job and write the owner's push: once per new error, once on recovery"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .github import GitHub, Issue

MENTION = "HengXin666"
QUIET = timedelta(hours=20)
TRACEBACK_LINES = 15
PUSH_LINES = 3
MARKER = re.compile(r"<!-- bilibili-alert sig=(\w+) -->")


@dataclass(frozen=True)
class Failure:
    title: str
    error: str
    run_url: str

    @property
    def signature(self) -> str:
        """The last line is the exception or the last error line, so frames and run noise do not change it"""
        last = "".join(self.error.splitlines()[-1:])
        return hashlib.sha1(re.sub(r"\d+", "", last).encode()).hexdigest()[:12]


@dataclass(frozen=True)
class AlertOutcome:
    issue: Issue
    notified: bool


def error_from_log(text: str) -> str:
    """The tail of the last traceback, else lines marked as errors, else the last few lines"""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    starts = [i for i, line in enumerate(lines) if line.startswith("Traceback")]
    if starts:
        return "\n".join(lines[starts[-1] :][-TRACEBACK_LINES:])
    marked = [line for line in lines if line.lstrip().startswith(("❌", "Error", "RuntimeError"))]
    return "\n".join((marked or lines[-5:])[-10:]) or "详见运行记录"


def _recently_notified(gh: GitHub, repo: str, issue: Issue, failure: Failure, now: datetime) -> bool:
    for comment in reversed(gh.last_comments(issue, repo)):
        found = MARKER.search(comment.body) if comment.by_bot else None
        if not found:
            continue
        created = datetime.fromisoformat(comment.created_at)
        return found.group(1) == failure.signature and now - created < QUIET
    return False


# Agent Notes: B 站任务失败告警
# .agents/notes/implemented/bug-fix/2026-12-12-bilibili-token-alert.md
def raise_alert(
    gh: GitHub, repo: str, label: str, failure: Failure, now: datetime | None = None, mention: str = MENTION
) -> AlertOutcome:
    now = now or datetime.now(UTC)
    gh.ensure_label(repo, label, "d73a4a", "定时任务失败告警, 恢复后自动关闭")
    issues = gh.open_issues(repo, label)
    if issues:
        issue = issues[0]
    else:
        body = f"{failure.title}\n\n每次失败追加一条评论, 任务恢复后自动关闭"
        issue = gh.create_issue(repo, failure.title, body, [label])
    if _recently_notified(gh, repo, issue, failure, now):
        return AlertOutcome(issue, notified=False)
    comment = (
        f"<!-- bilibili-alert sig={failure.signature} -->\n"
        f"@{mention} {failure.title}\n\n```\n{failure.error}\n```\n\n运行记录: {failure.run_url}"
    )
    gh.comment(repo, issue.number, comment)
    return AlertOutcome(issue, notified=True)


def resolve_alert(gh: GitHub, repo: str, label: str, run_url: str) -> list[int]:
    closed = []
    for issue in gh.open_issues(repo, label):
        gh.comment(repo, issue.number, f"已恢复, 自动关闭\n\n运行记录: {run_url}")
        gh.update_issue(repo, issue.number, state="closed", state_reason="completed")
        closed.append(issue.number)
    return closed


def push_text(failure: Failure) -> str:
    error = "\n".join(failure.error.splitlines()[-PUSH_LINES:])
    return f"❌ {failure.title}\n{error}\n{failure.run_url}\n"


def _write(path: str, text: str) -> None:
    if path:
        Path(path).write_text(text, encoding="utf-8")


def _output(**values: bool) -> None:
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as f:
            f.writelines(f"{key}={'true' if value else 'false'}\n" for key, value in values.items())


def _run_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    return f"{server}/{repo}/actions/runs/{run_id}" if run_id else "(本地运行)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="B 站任务告警 issue")
    parser.add_argument("status", choices=["failure", "success"])
    parser.add_argument("--label", required=True)
    parser.add_argument("--title", default="B 站任务失败")
    parser.add_argument("--log", default="", help="失败步骤的日志文件")
    parser.add_argument("--mail-out", default="", help="需要发邮件时把正文写到这里")
    parser.add_argument("--push-out", default="", help="需要推送给主人时把消息写到这里")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    args = parser.parse_args(argv)
    if not args.repo:
        parser.error("需要 --repo 或 GITHUB_REPOSITORY")

    gh = GitHub.from_env("GH_TOKEN")
    if args.status == "success":
        closed = resolve_alert(gh, args.repo, args.label, _run_url())
        for number in closed:
            print(f"已关闭告警 #{number}")
        if closed:
            _write(args.push_out, f"✅ {args.title.removesuffix('失败')}已恢复\n{_run_url()}\n")
        _output(recovered=bool(closed))
        return 0

    log = Path(args.log)
    text = log.read_text(encoding="utf-8", errors="replace") if args.log and log.is_file() else ""
    failure = Failure(args.title, error_from_log(text), _run_url())
    outcome = raise_alert(gh, args.repo, args.label, failure)
    print(f"告警 {outcome.issue.html_url} {'已通知' if outcome.notified else '近期已通知同样的错误, 跳过'}")
    if outcome.notified:
        _write(args.mail_out, f"{failure.error}\n\n运行记录: {failure.run_url}\n告警: {outcome.issue.html_url}\n")
        _write(args.push_out, push_text(failure))
    _output(notified=outcome.notified)
    return 0


if __name__ == "__main__":
    sys.exit(main())
