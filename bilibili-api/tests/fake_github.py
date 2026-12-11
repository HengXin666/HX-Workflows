"""In-memory GitHub REST server for tests, served through httpx.MockTransport"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from bilibili_api.github import GitHub


@dataclass
class FakeIssue:
    number: int
    title: str
    body: str
    labels: list[str]
    state: str = "open"
    comments: list[dict[str, str]] = field(default_factory=list)

    def to_json(self, repo: str) -> dict[str, Any]:
        return {
            "number": self.number,
            "title": self.title,
            "body": self.body,
            "state": self.state,
            "labels": [{"name": name} for name in self.labels],
            "comments": len(self.comments),
            "html_url": f"https://github.com/{repo}/issues/{self.number}",
        }


class FakeGitHub:
    def __init__(self) -> None:
        self.issues: dict[str, list[FakeIssue]] = {}
        self.labels: dict[str, set[str]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.now = "2026-12-12T00:00:00Z"

    def client(self) -> GitHub:
        return GitHub("test-token", httpx.Client(transport=httpx.MockTransport(self._handle)))

    def add_issue(self, repo: str, title: str, body: str, labels: list[str]) -> FakeIssue:
        issues = self.issues.setdefault(repo, [])
        issue = FakeIssue(len(issues) + 1, title, body, list(labels))
        issues.append(issue)
        return issue

    def open_issues(self, repo: str, label: str) -> list[FakeIssue]:
        return [i for i in self.issues.get(repo, []) if i.state == "open" and label in i.labels]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/(.*)", path)
        assert m, path
        repo, rest = m.groups()
        if rest == "labels" and request.method == "POST":
            known = self.labels.setdefault(repo, set())
            if body["name"] in known:
                return httpx.Response(422, json={})
            known.add(body["name"])
            return httpx.Response(201, json=body)
        if rest == "issues" and request.method == "GET":
            label, state = request.url.params["labels"], request.url.params["state"]
            found = [i for i in self.issues.get(repo, []) if i.state == state and label in i.labels]
            return httpx.Response(200, json=[i.to_json(repo) for i in found])
        if rest == "issues" and request.method == "POST":
            issue = self.add_issue(repo, body["title"], body["body"], body.get("labels", []))
            return httpx.Response(201, json=issue.to_json(repo))
        if m2 := re.fullmatch(r"issues/(\d+)(/comments)?", rest):
            issue = self.issues[repo][int(m2.group(1)) - 1]
            if m2.group(2) and request.method == "POST":
                issue.comments.append({"body": body["body"], "created_at": self.now, "user": {"type": "Bot"}})
                return httpx.Response(201, json={})
            if m2.group(2):
                page = int(request.url.params.get("page", "1"))
                return httpx.Response(200, json=issue.comments[(page - 1) * 100 : page * 100])
            for key in ("title", "body", "state"):
                if key in body:
                    setattr(issue, key, body[key])
            return httpx.Response(200, json=issue.to_json(repo))
        if rest.startswith("contents/") and request.method == "GET":
            target = rest.removeprefix("contents/")
            files = self.files.get(repo, {})
            if target in files:
                return httpx.Response(200, json=files[target])
            listing = [{"path": p, "type": "file"} for p in files if p.rpartition("/")[0] == target]
            return httpx.Response(200, json=listing) if listing else httpx.Response(404, json={})
        raise AssertionError(f"unexpected {request.method} {path}")
