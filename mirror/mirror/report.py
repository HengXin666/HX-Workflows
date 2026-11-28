"""Render a run as Markdown (Actions job summary) and JSON (artifact)."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, replace
from html import escape
from pathlib import Path

from mirror.run import Outcome, RunReport


def masked_name(name: str) -> str:
    return "私有仓库-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:6]


def mask_report(report: RunReport) -> RunReport:
    """The workflow runs in a public repository, so private repository names never reach logs or artifacts."""
    names = sorted(report.private_repos, key=len, reverse=True)
    if not names:
        return report
    pattern = re.compile("|".join(re.escape(name) for name in names))

    def hide(text: str) -> str:
        return pattern.sub(lambda match: masked_name(match.group(0)), text)

    def hide_outcome(item: Outcome) -> Outcome:
        return replace(
            item,
            repo=hide(item.repo) if item.private else item.repo,
            target_repo=hide(item.target_repo) if item.private else item.target_repo,
            error=hide(item.error),
            actions=[hide(text) for text in item.actions],
            warnings=[hide(text) for text in item.warnings],
            notices=[hide(text) for text in item.notices],
        )

    return replace(
        report,
        outcomes=[hide_outcome(item) for item in report.outcomes],
        repos=[replace(repo, name=masked_name(repo.name), description="") if repo.private else repo for repo in report.repos],
        skipped_repos={(masked_name(k) if k in report.private_repos else k): v for k, v in report.skipped_repos.items()},
        target_problems={k: hide(v) for k, v in report.target_problems.items()},
        source_error=hide(report.source_error),
        private_repos=set(),
    )


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _status(item: Outcome) -> str:
    if item.error:
        return "❌ 失败"
    if item.skipped:
        return "⏭️ 跳过"
    if item.warnings:
        return "⚠️ 完成"
    return "✅ 完成"


def _icon(item: Outcome) -> str:
    if item.error:
        return "❌"
    if item.skipped:
        return "⏭️"
    if item.warnings:
        return "⚠️"
    return "🆕" if item.changed else "✅"


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _width(text))


def _duration(seconds: float) -> str:
    if seconds < 60:
        return ""
    minutes = int(seconds // 60)
    return f"{minutes // 60}h{minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def _note(item: Outcome) -> str:
    parts = [item.error or item.skipped] if item.error or item.skipped else [*item.actions, *item.warnings]
    parts += item.notices
    took = _duration(item.seconds)
    if took and not item.skipped:
        parts.append(f"耗时 {took}")
    text = ", ".join(part for part in parts if part) or "已是最新"
    return text if len(text) <= 160 else text[:157] + "..."


def _tree(root: str, items: list[Outcome]) -> list[str]:
    """A folder tree in a text block: one platform owner as the root, one mirrored repository per branch."""
    width = max((_width(item.target_repo) for item in items), default=0)
    lines = ["```text", root]
    for index, item in enumerate(items):
        branch = "└──" if index == len(items) - 1 else "├──"
        lines.append(f"{branch} {_icon(item)} {_pad(item.target_repo, width)}  {_note(item)}".rstrip())
    lines.append("```")
    return lines


def render_markdown(report: RunReport, owners: dict[str, str] | None = None) -> str:
    """
    Job summary: a per-platform table, then failures and every platform as folder trees (failures expanded)
    """
    owners = owners or {}
    failed = [item for item in report.outcomes if item.error]
    if report.source_error:
        verdict = "❌ 同步没有运行"
    elif failed or report.target_problems_failed:
        verdict = f"❌ {len(failed) + sum(1 for p in report.target_problems.values() if not p.startswith('跳过'))} 项失败"
    elif any(item.warnings for item in report.outcomes):
        verdict = "⚠️ 完成, 有提醒"
    else:
        verdict = "✅ 全部成功"
    lines = [f"## 多平台镜像同步 · {verdict}" + (" (试跑, 未写入)" if report.dry_run else ""), ""]
    if report.source_error:
        lines += [f"> **{report.source_error}**", ""]
    repos = len({item.repo for item in report.outcomes})
    changed = len({item.repo for item in report.outcomes if item.changed})
    lines += [f"{repos} 个仓库, 其中 {changed} 个今天有更新. 私有仓库名已替换为哈希, 真名见同步邮件.", ""]

    by_target: dict[str, list[Outcome]] = {}
    for item in report.outcomes:
        by_target.setdefault(item.target, []).append(item)
    names = sorted(set(by_target) | set(report.target_problems))
    if names:
        lines += ["| 平台 | 账号 | ✅ 完成 | 🆕 有更新 | ❌ 失败 | ⏭️ 跳过 | 说明 |", "| --- | --- | ---: | ---: | ---: | ---: | --- |"]
        for name in names:
            items = by_target.get(name, [])
            problem = report.target_problems.get(name, "")
            done = sum(1 for item in items if not item.error and not item.skipped)
            fresh = sum(1 for item in items if item.changed and not item.error)
            bad = sum(1 for item in items if item.error)
            skip = sum(1 for item in items if item.skipped)
            lines.append(f"| **{name}** | {_cell(owners.get(name, ''))} | {done} | {fresh} | {bad} | {skip} | {_cell(problem)} |")
        lines.append("")

    def key(item: Outcome) -> tuple[bool, str]:
        return (not item.error, item.target_repo.lower())

    if failed:
        lines += ["### ❌ 失败", ""]
        for name in names:
            items = sorted((item for item in by_target.get(name, []) if item.error), key=key)
            if items:
                lines += _tree(f"{owners.get(name, name)}/  ({name})", items) + [""]

    if by_target:
        lines += ["### 各平台明细", "", "🆕 今天有更新 · ✅ 已是最新 · ⚠️ 需要手动处理 · ⏭️ 跳过 · ❌ 失败", ""]
        for name in names:
            items = sorted(by_target.get(name, []), key=key)
            if not items:
                continue
            bad = sum(1 for item in items if item.error)
            ok = sum(1 for item in items if not item.error and not item.skipped)
            fresh = sum(1 for item in items if item.changed and not item.error)
            summary = f"<b>{escape(name)}</b> · {escape(owners.get(name, ''))} · {ok}/{len(items)} 完成"
            summary += f" · {fresh} 个有更新" if fresh else ""
            summary += f" · {bad} 个失败" if bad else ""
            lines += [f"<details{' open' if bad else ''}><summary>{summary}</summary>", ""]
            lines += _tree(f"{owners.get(name, name)}/", items)
            lines += ["", "</details>", ""]

    if report.skipped_repos:
        lines += [f"<details><summary>未同步的源仓库 ({len(report.skipped_repos)})</summary>", ""]
        lines += [f"- `{name}`: {reason}" for name, reason in sorted(report.skipped_repos.items(), key=lambda kv: kv[0].lower())]
        lines += ["", "</details>", ""]
    return "\n".join(lines)


def write_reports(
    report: RunReport,
    output: Path,
    summary_file: str | None,
    reveal_private: bool = False,
    owners: dict[str, str] | None = None,
) -> None:
    if not reveal_private:
        report = mask_report(report)
    output.mkdir(parents=True, exist_ok=True)
    markdown = render_markdown(report, owners)
    (output / "report.md").write_text(markdown, encoding="utf-8")
    payload = {
        "dry_run": report.dry_run,
        "failed": report.failed,
        "source_error": report.source_error,
        "target_problems": report.target_problems,
        "skipped_repos": report.skipped_repos,
        "outcomes": [asdict(item) for item in report.outcomes],
    }
    (output / "report.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")
