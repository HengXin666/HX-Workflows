"""Minimal GitHub REST client for issues, labels and repository files"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

API = "https://api.github.com"
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
ATTEMPTS = 4
MAX_WAIT = 60.0


class GitHubError(RuntimeError):
    pass


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    body: str
    labels: frozenset[str]
    comments: int
    html_url: str

    @classmethod
    def parse(cls, raw: dict[str, Any]) -> Issue:
        return cls(
            number=raw["number"],
            title=raw.get("title") or "",
            body=raw.get("body") or "",
            labels=frozenset(label["name"] for label in raw.get("labels", [])),
            comments=raw.get("comments", 0),
            html_url=raw.get("html_url", ""),
        )


@dataclass(frozen=True)
class Comment:
    body: str
    created_at: str
    by_bot: bool


def _wait(resp: httpx.Response, attempt: int) -> float:
    try:
        return min(float(resp.headers.get("Retry-After", "")), MAX_WAIT)
    except ValueError:
        return 2.0 * 2**attempt


class GitHub:
    def __init__(
        self, token: str, client: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self._client = client or httpx.Client(timeout=30)
        self._sleep = sleep
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "HengXin666/HX-Workflows",
        }

    @classmethod
    def from_env(cls, name: str) -> GitHub:
        token = os.environ.get(name, "").strip()
        if not token:
            raise GitHubError(f"环境变量 {name} 未设置")
        return cls(token)

    def _send(self, method: str, path: str, headers: dict[str, str] | None = None, **kwargs: Any) -> httpx.Response:
        """Rate limits, 5xx and dropped connections are retried with backoff; the last answer goes to the caller"""
        for attempt in range(ATTEMPTS):
            try:
                resp = self._client.request(method, f"{API}{path}", headers=headers or self._headers, **kwargs)
            except httpx.TransportError as error:
                if attempt == ATTEMPTS - 1:
                    raise GitHubError(f"{method} {path} 连不上: {error}") from error
                self._sleep(2.0 * 2**attempt)
                continue
            if attempt == ATTEMPTS - 1 or resp.status_code not in RETRY_STATUS:
                break
            self._sleep(_wait(resp, attempt))
        return resp

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        resp = self._send(method, path, **kwargs)
        if resp.status_code >= 400:
            raise GitHubError(f"{method} {path} -> {resp.status_code}: {resp.text[:300]}")
        return resp

    def open_issues(self, repo: str, label: str) -> list[Issue]:
        params = {"state": "open", "labels": label, "per_page": 100}
        raw = self._request("GET", f"/repos/{repo}/issues", params=params).json()
        return [Issue.parse(item) for item in raw if "pull_request" not in item]

    def closed_issues(self, repo: str, label: str) -> list[Issue]:
        params = {"state": "closed", "labels": label, "per_page": 100}
        raw = self._request("GET", f"/repos/{repo}/issues", params=params).json()
        return [Issue.parse(item) for item in raw if "pull_request" not in item]

    def create_issue(self, repo: str, title: str, body: str, labels: list[str]) -> Issue:
        payload = {"title": title, "body": body, "labels": labels}
        return Issue.parse(self._request("POST", f"/repos/{repo}/issues", json=payload).json())

    def update_issue(self, repo: str, number: int, **fields: Any) -> Issue:
        return Issue.parse(self._request("PATCH", f"/repos/{repo}/issues/{number}", json=fields).json())

    def comment(self, repo: str, number: int, body: str) -> None:
        self._request("POST", f"/repos/{repo}/issues/{number}/comments", json={"body": body})

    def last_comments(self, issue: Issue, repo: str) -> list[Comment]:
        """Comments on the last page, oldest first; enough to find the newest bot comment"""
        if issue.comments == 0:
            return []
        page = math.ceil(issue.comments / 100)
        params = {"per_page": 100, "page": page}
        raw = self._request("GET", f"/repos/{repo}/issues/{issue.number}/comments", params=params).json()
        return [
            Comment(item.get("body") or "", item.get("created_at", ""), (item.get("user") or {}).get("type") == "Bot")
            for item in raw
        ]

    def ensure_label(self, repo: str, name: str, color: str, description: str) -> None:
        payload = {"name": name, "color": color, "description": description}
        resp = self._send("POST", f"/repos/{repo}/labels", json=payload)
        if resp.status_code not in (201, 422):
            raise GitHubError(f"创建标签 {name} 失败: {resp.status_code} {resp.text[:200]}")

    def list_dir(self, repo: str, path: str) -> list[str]:
        """File paths directly under path, empty when the directory does not exist"""
        resp = self._send("GET", f"/repos/{repo}/contents/{path}")
        if resp.status_code == 404:
            return []
        if resp.status_code >= 400:
            raise GitHubError(f"GET contents/{path} -> {resp.status_code}: {resp.text[:300]}")
        return [item["path"] for item in resp.json() if item.get("type") == "file"]

    def read_json(self, repo: str, path: str) -> Any:
        headers = {**self._headers, "Accept": "application/vnd.github.raw+json"}
        resp = self._send("GET", f"/repos/{repo}/contents/{path}", headers=headers)
        if resp.status_code >= 400:
            raise GitHubError(f"GET contents/{path} -> {resp.status_code}: {resp.text[:300]}")
        return resp.json()
