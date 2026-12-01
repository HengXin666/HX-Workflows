"""Daily sync email: which repositories are configured, which changed today, what failed, and where each copy lives.

The email goes only to the owner's mailbox, so it shows real private repository names; nothing here is written to
logs or artifacts. Styling follows the HX-UI 2 dark theme tokens, converted to hex and inlined for mail clients.
"""

from __future__ import annotations

import smtplib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr
from html import escape

from mirror.config import Config, TargetConfig
from mirror.plan import SourceRepo
from mirror.run import Outcome, RunReport

BEIJING = timezone(timedelta(hours=8))

# HX-UI 2 (next/src/styles/theme.css) dark tokens (.dark), OKLCH converted to sRGB hex; soft = 16% over card
INK = {
    "background": "#090a0c",
    "card": "#111114",
    "foreground": "#f4f5f6",
    "muted": "#1c1d20",
    "muted_fg": "#9b9ea6",
    "border": "#262729",
    "primary": "#f1f2f3",
    "primary_fg": "#111114",
    "brand": "#7989ff",
    "brand_soft": "#212539",
    "success": "#42c070",
    "success_soft": "#192d23",
    "warning": "#f5ae39",
    "warning_soft": "#352b1a",
    "destructive": "#fc5855",
    "destructive_soft": "#361d1e",
}
# Single quotes only: these go inside style="..." attributes, where a double quote ends the attribute
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', Roboto, sans-serif"
MONO = "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
PROVIDER_LABELS = {
    "gitlab": "GitLab",
    "gitee": "Gitee",
    "codeberg": "Codeberg",
    "forgejo": "Forgejo",
    "gitea": "Gitea",
    "cnb": "CNB",
}


@dataclass(frozen=True)
class MailConfig:
    host: str
    port: int
    username: str
    password: str
    mail_from: str
    mail_to: tuple[str, ...]
    use_ssl: bool
    starttls: bool


@dataclass(frozen=True)
class Email:
    subject: str
    html: str
    text: str


@dataclass(frozen=True)
class SendReply:
    status: str
    refused: dict[str, str]


def _flag(raw: str, default: bool) -> bool:
    if not raw:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def load_mail_config(env: Mapping[str, str], mail_to_env: str = "MIRROR_MAIL_TO") -> MailConfig | None:
    """Same SMTP_* secrets as emall; mail_to_env picks a different mailbox for mirror reports."""
    host = env.get("SMTP_HOST", "").strip()
    username = env.get("SMTP_USERNAME", "").strip()
    password = env.get("SMTP_PASSWORD", "")
    recipients = env.get(mail_to_env, "").strip() or env.get("SMTP_TO", "").strip()
    mail_to = tuple(item.strip() for item in recipients.replace(";", ",").split(",") if item.strip())
    if not host or not username or not password or not mail_to:
        return None
    port = int(env.get("SMTP_PORT", "").strip() or "465")
    use_ssl = _flag(env.get("SMTP_USE_SSL", ""), port == 465)
    return MailConfig(
        host=host,
        port=port,
        username=username,
        password=password,
        mail_from=env.get("SMTP_FROM", "").strip() or username,
        mail_to=mail_to,
        use_ssl=use_ssl,
        starttls=_flag(env.get("SMTP_STARTTLS", ""), not use_ssl),
    )


def notable_skip(item: Outcome) -> bool:
    """A skip the owner should hear about (size cap, out of time), unlike one their own include / exclude asked for."""
    return bool(item.skipped) and "include / exclude" not in item.skipped


def should_send(mode: str, report: RunReport) -> bool:
    if mode == "never":
        return False
    if mode == "failure":
        return report.failed or any(item.warnings or notable_skip(item) for item in report.outcomes)
    return True


def owner_url(target: TargetConfig) -> str:
    return f"{target.base_url}/{target.owner}"


def repo_url(target: TargetConfig, name: str) -> str:
    return f"{target.base_url}/{target.owner}/{name}"


def _status(item: Outcome) -> str:
    if item.error:
        return "failed"
    if item.skipped:
        return "skipped"
    if item.warnings:
        return "warning"
    return "ok"


def _overall(report: RunReport) -> tuple[str, str]:
    failed = sum(1 for item in report.outcomes if item.error)
    if report.source_error:
        return "failed", "同步没有运行"
    if failed or report.target_problems_failed:
        problems = failed + sum(1 for text in report.target_problems.values() if not text.startswith("跳过"))
        return "failed", f"{problems} 项失败"
    if any(item.warnings for item in report.outcomes):
        return "warning", "完成, 有提醒"
    return "ok", "全部成功"


def _badge(kind: str, text: str) -> str:
    colors = {
        "ok": (INK["success_soft"], INK["success"]),
        "warning": (INK["warning_soft"], INK["warning"]),
        "failed": (INK["destructive_soft"], INK["destructive"]),
        "skipped": (INK["muted"], INK["muted_fg"]),
        "brand": (INK["brand_soft"], INK["brand"]),
    }
    background, color = colors.get(kind, colors["skipped"])
    return (
        f'<span style="display:inline-block;padding:1px 7px;border-radius:999px;background:{background};'
        f'color:{color};font-size:11px;line-height:17px;font-weight:500;white-space:nowrap;vertical-align:1px;">{escape(text)}</span>'
    )


def _link(url: str, text: str, mono: bool = False, muted: bool = False) -> str:
    family = f"font-family:{MONO};" if mono else ""
    color = INK["muted_fg"] if muted else INK["foreground"]
    return (
        f'<a href="{escape(url, quote=True)}" style="color:{color};text-decoration:none;word-break:break-all;{family}">'
        f"{escape(text)}</a>"
    )


def _dot(kind: str) -> str:
    color = {"ok": INK["success"], "warning": INK["warning"], "failed": INK["destructive"], "brand": INK["brand"]}.get(
        kind, INK["muted_fg"]
    )
    return (
        f'<span style="display:inline-block;width:7px;height:7px;border-radius:999px;background:{color};'
        'margin-right:7px;vertical-align:1px;"></span>'
    )


def _card(title: str, body: str, aside: str = "") -> str:
    side = f'<span style="float:right;color:{INK["muted_fg"]};font-size:12px;font-weight:400;">{aside}</span>' if aside else ""
    return (
        f'<tr><td style="padding:0 0 12px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="background:{INK["card"]};border:1px solid {INK["border"]};border-radius:12px;">'
        f'<tr><td style="padding:14px 16px 4px;font-size:14px;font-weight:600;color:{INK["foreground"]};">{side}'
        f"{escape(title)}</td></tr>"
        f'<tr><td style="padding:4px 16px 14px;">{body}</td></tr></table></td></tr>'
    )


def _empty(text: str) -> str:
    return f'<div style="padding:4px 0;color:{INK["muted_fg"]};font-size:13px;">{escape(text)}</div>'


def _stat(label: str, value: int, kind: str) -> str:
    color = {"failed": INK["destructive"], "warning": INK["warning"], "brand": INK["brand"]}.get(kind, INK["foreground"])
    return (
        f'<td width="25%" align="center" style="padding:10px 2px;"><div style="font-size:20px;line-height:24px;'
        f'font-weight:600;color:{color};">{value}</div><div style="margin-top:2px;color:{INK["muted_fg"]};font-size:11px;'
        f'white-space:nowrap;">{escape(label)}</div></td>'
    )


def _rows(lines: list[str], divided: bool = True) -> str:
    """Stacked rows with hairline dividers; one cell each so long names wrap instead of widening the mail."""
    cells = []
    for index, content in enumerate(lines):
        line = f"border-top:1px solid {INK['border']};" if divided and index else ""
        cells.append(f'<tr><td style="padding:9px 0;{line}font-size:13px;line-height:20px;">{content}</td></tr>')
    return '<table role="presentation" width="100%" cellpadding="0" cellspacing="0">' + "".join(cells) + "</table>"


def _chip(url: str, text: str, kind: str) -> str:
    """A mirror link as a small pill coloured by that platform's outcome."""
    colors = {
        "ok": (INK["muted"], INK["foreground"]),
        "brand": (INK["brand_soft"], INK["brand"]),
        "warning": (INK["warning_soft"], INK["warning"]),
        "failed": (INK["destructive_soft"], INK["destructive"]),
    }
    background, color = colors.get(kind, (INK["muted"], INK["muted_fg"]))
    return (
        f'<a href="{escape(url, quote=True)}" style="display:inline-block;margin:4px 6px 0 0;padding:2px 9px;'
        f'border-radius:999px;background:{background};color:{color};font-size:12px;line-height:18px;'
        f'text-decoration:none;white-space:nowrap;">{escape(text)}</a>'
    )


def _detail(text: str) -> str:
    return (
        f'<div style="margin-top:6px;padding:7px 9px;border-radius:8px;background:{INK["muted"]};font-family:{MONO};'
        f'font-size:11.5px;line-height:17px;color:{INK["muted_fg"]};word-break:break-all;">{escape(text)}</div>'
    )


def _matrix(header: list[str], rows: list[tuple[str, list[str], bool]]) -> str:
    """Repository by platform grid: a name column that wraps, then one fixed narrow column of dots per platform."""
    head = "".join(
        f'<td width="40" align="center" style="padding:0 0 6px;font-size:10.5px;color:{INK["muted_fg"]};">{escape(h)}</td>'
        for h in header
    )
    body = []
    for name, dots, marked in rows:
        tint = f"background:{INK['brand_soft']};" if marked else ""
        cells = "".join(f'<td width="40" align="center" style="padding:5px 0;{tint}">{dot}</td>' for dot in dots)
        body.append(
            f'<tr><td style="padding:5px 6px;{tint}font-size:12.5px;line-height:18px;word-break:break-word;">{name}</td>{cells}</tr>'
        )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="table-layout:fixed;">'
        f'<tr><td style="padding:0 0 6px 6px;font-size:10.5px;color:{INK["muted_fg"]};">仓库</td>{head}</tr>'
        + "".join(body)
        + "</table>"
    )


def _private_mark(private: bool) -> str:
    return f'<span style="color:{INK["muted_fg"]};font-size:11px;margin-left:6px;">私有</span>' if private else ""


def _actions_text(items: list[Outcome]) -> str:
    seen: list[str] = []
    for item in items:
        for action in item.actions:
            if not action.startswith("推送: 已是最新") and action not in seen:
                seen.append(action)
    return ", ".join(seen) or "已是最新"


def render_email(config: Config, report: RunReport, run_url: str = "", now: datetime | None = None) -> Email:
    """
    Render the daily sync email from an unmasked report
    .agents/notes/implemented/feature/2026-11-28-mirror-email-report.md
    """
    when = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    day = when.strftime("%Y-%m-%d")
    targets = {target.name: target for target in config.targets}
    by_repo: dict[str, list[Outcome]] = {}
    for item in report.outcomes:
        by_repo.setdefault(item.repo, []).append(item)
    repos = report.repos or [SourceRepo(name, private=items[0].private) for name, items in sorted(by_repo.items())]
    changed = [repo for repo in repos if any(item.changed for item in by_repo.get(repo.name, []))]
    failed = [item for item in report.outcomes if item.error]
    warned = [item for item in report.outcomes if (item.warnings or notable_skip(item)) and not item.error]
    kind, verdict = _overall(report)
    source_url = f"{config.source.base_url}/{config.source.owner}"
    dry = " (试跑, 未写入)" if report.dry_run else ""
    live = [t for t in config.targets if t.name not in report.target_problems]
    muted = INK["muted_fg"]

    def label(target: TargetConfig) -> str:
        return PROVIDER_LABELS.get(target.provider, target.name)

    def chip_kind(item: Outcome) -> str:
        status = _status(item)
        return "brand" if status == "ok" and item.changed else status

    sections = []

    if report.source_error or failed or warned:
        # One row per repository and message, so a repo failing the same way everywhere reads once.
        groups: dict[tuple[str, str], list[Outcome]] = {}
        for item in failed + warned:
            detail = (item.error or "; ".join(item.warnings) or item.skipped)[:300]
            groups.setdefault((item.repo, detail), []).append(item)
        rows = []
        if report.source_error:
            rows.append(f'{_dot("failed")}<b style="font-weight:600;">GitHub</b>{_detail(report.source_error)}')
        for (repo_name, detail), items in groups.items():
            chips = "".join(
                _chip(repo_url(targets[i.target], i.target_repo), label(targets[i.target]), "failed" if i.error else "warning")
                for i in items
                if i.target in targets
            )
            worst = "failed" if any(i.error for i in items) else "warning"
            rows.append(f'{_dot(worst)}<b style="font-weight:600;">{escape(repo_name)}</b><div>{chips}</div>{_detail(detail)}')
        sections.append(_card("失败与提醒", _rows(rows), str(len(rows))))

    if changed:
        rows = []
        for repo in changed:
            items = [i for i in by_repo.get(repo.name, []) if i.target in targets and not i.skipped]
            chips = "".join(
                _chip(
                    repo_url(targets[i.target], i.target_repo),
                    label(targets[i.target]) + (f" +{i.updated_refs}" if i.updated_refs else ""),
                    chip_kind(i),
                )
                for i in items
            )
            rows.append(f'{_link(f"{source_url}/{repo.name}", repo.name)}{_private_mark(repo.private)}<div>{chips}</div>')
        sections.append(_card(f"今日同步 · {len(changed)} 个仓库有更新", _rows(rows), "+N 为推送的分支/标签数"))
    else:
        sections.append(_card("今日同步", _empty("今天没有仓库有新的提交、标签或设置变化, 各平台都已是最新.")))

    platform_rows = []
    for target in config.targets:
        location = _link(owner_url(target), f"{label(target)} · {target.owner}")
        problem = report.target_problems.get(target.name, "")
        if problem:
            kind_ = "skipped" if problem.startswith("跳过") else "failed"
            text = problem.removeprefix("跳过: ")
            platform_rows.append(f'{location} {_badge(kind_, "跳过" if kind_ == "skipped" else "失败")}'
                                 f'<div style="color:{muted};font-size:12px;">{escape(text)}</div>')
            continue
        items = [item for item in report.outcomes if item.target == target.name and not item.skipped]
        done = sum(1 for item in items if _status(item) == "ok")
        news = sum(1 for item in items if item.changed)
        bad = sum(1 for item in items if item.error)
        meta = f"{done}/{len(items)} 完成 · {news} 个有更新" + (f" · {bad} 个失败" if bad else "")
        platform_rows.append(f'{_dot("failed" if bad else "ok")}{location}<div style="color:{muted};font-size:12px;">{meta}</div>')
    sections.append(_card("各平台", _rows(platform_rows)))

    grid = []
    for repo in repos:
        outcome = {item.target: item for item in by_repo.get(repo.name, [])}
        dots = []
        for target in live:
            item = outcome.get(target.name)
            if item is None or item.skipped:
                dots.append(f'<span style="color:{muted};font-size:11px;">–</span>')
                continue
            dot = _dot(chip_kind(item)).replace("margin-right:7px;", "")
            dots.append(f'<a href="{escape(repo_url(target, item.target_repo), quote=True)}" style="text-decoration:none;">{dot}</a>')
        name = _link(f"{source_url}/{repo.name}", repo.name) + _private_mark(repo.private)
        grid.append((name, dots, any(item.changed or item.error for item in outcome.values())))
    excluded = len(report.skipped_repos)
    legend = (
        f'<div style="margin-top:10px;color:{muted};font-size:11.5px;line-height:18px;">'
        + "".join(f'<span style="margin-right:12px;white-space:nowrap;">{_dot(k)}{t}</span>' for k, t in (("ok", "已是最新"), ("brand", "有更新"), ("failed", "失败")))
        + "<br>点圆点打开该平台的镜像"
        + (f"<br>另有 {excluded} 个仓库按配置规则不同步" if excluded else "")
        + "</div>"
    )
    sections.append(_card(f"已配置的仓库 · {len(repos)} 个", _matrix([label(t) for t in live], grid) + legend))

    button = (
        f'<a href="{escape(run_url, quote=True)}" style="display:block;padding:11px 16px;border-radius:10px;text-align:center;'
        f'background:{INK["primary"]};color:{INK["primary_fg"]};font-size:14px;font-weight:600;text-decoration:none;">查看本次运行</a>'
        if run_url
        else ""
    )
    fail_count = len(failed) + (1 if report.source_error else 0)
    stats = (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{INK["card"]};'
        f'border:1px solid {INK["border"]};border-radius:12px;"><tr>'
        + _stat("已配置", len(repos), "")
        + _stat("今日更新", len(changed), "brand")
        + _stat("失败", fail_count, "failed" if fail_count else "")
        + _stat("提醒", len(warned), "warning" if warned else "")
        + "</tr></table>"
    )
    accent = {"ok": INK["success"], "warning": INK["warning"]}.get(kind, INK["destructive"])
    platforms = " · ".join(label(t) for t in live) or "无可用平台"
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><meta name="supported-color-schemes" content="dark">
<title>{escape(day)} 镜像同步</title>
<style>:root{{color-scheme:dark;}} a{{color:inherit;}}
@media (max-width:480px){{.wrap{{padding:12px 10px !important;}} .hero{{font-size:20px !important;}}}}</style></head>
<body style="margin:0;padding:0;background:{INK["background"]};font-family:{FONT};color:{INK["foreground"]};-webkit-text-size-adjust:100%;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="{INK["background"]}" style="background:{INK["background"]};">
<tr><td class="wrap" align="center" style="padding:24px 14px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;font-family:{FONT};">
<tr><td style="padding:0 0 12px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0"
  style="background:{INK["card"]};border:1px solid {INK["border"]};border-top:3px solid {accent};border-radius:12px;">
<tr><td style="padding:16px 16px 14px;">
  <div style="font-size:12px;color:{muted};">{_dot("brand")}HX-Workflows · 多平台镜像同步</div>
  <div class="hero" style="margin-top:8px;font-size:22px;line-height:30px;font-weight:700;color:{INK["foreground"]};">{escape(day)} 同步报告{escape(dry)}</div>
  <div style="margin-top:8px;">{_badge(kind, verdict)}</div>
  <div style="margin-top:10px;font-size:12px;line-height:18px;color:{muted};">{_link(source_url, f"GitHub · {config.source.owner}", muted=True)} → {escape(platforms)}</div>
</td></tr></table></td></tr>
<tr><td style="padding:0 0 12px;">{stats}</td></tr>
{"".join(sections)}
<tr><td style="padding:4px 0 0;">{button}
  <div style="margin-top:12px;font-size:11px;line-height:17px;color:{muted};text-align:center;">
    含私有仓库名, 只发到你配置的邮箱, 不会出现在公开的运行日志里<br>生成于 {escape(when.strftime("%Y-%m-%d %H:%M"))} (北京时间)</div>
</td></tr>
</table></td></tr></table></body></html>"""

    lines = [f"{day} 多平台镜像同步{dry}: {verdict}", f"来源: {source_url}", "", "目标平台:"]
    for target in config.targets:
        lines.append(f"- {target.name}: {owner_url(target)} {report.target_problems.get(target.name, '正常')}")
    if report.source_error:
        lines += ["", f"错误: {report.source_error}"]
    if failed or warned:
        lines += ["", "失败与提醒:"]
        lines += [f"- {item.repo} @ {item.target}: {item.error or '; '.join(item.warnings) or item.skipped}" for item in failed + warned]
    lines += ["", f"今日有更新 ({len(changed)}):"]
    for repo in changed:
        links = [repo_url(targets[i.target], i.target_repo) for i in by_repo.get(repo.name, []) if i.target in targets and not i.skipped]
        lines.append(f"- {repo.name}: {' '.join(links)}")
    lines += ["", f"已配置的仓库 ({len(repos)}): " + ", ".join(repo.name for repo in repos)]
    if run_url:
        lines += ["", f"运行记录: {run_url}"]

    subject = f"[镜像同步] {day} {'✅' if kind == 'ok' else '⚠️' if kind == 'warning' else '❌'} {verdict} · 已配置 {len(repos)} 个, 今日更新 {len(changed)} 个{dry}"
    return Email(subject=subject, html=html, text="\n".join(lines))


def send_email(
    mail: MailConfig,
    email: Email,
    smtp_factory: Callable[..., smtplib.SMTP] | None = None,
) -> SendReply:
    """
    Send with the headers receiving servers check (Date, Message-ID, a named From); without them QQ / Gmail / Outlook
    may accept the message over SMTP and then drop it or file it as spam
    """
    message = EmailMessage()
    name, address = parseaddr(mail.mail_from)
    domain = (address or mail.username).rpartition("@")[2] or None
    message["Subject"] = email.subject
    message["From"] = formataddr((name or "HX 镜像同步", address or mail.mail_from))
    message["To"] = ", ".join(mail.mail_to)
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = make_msgid("hx-mirror", domain=domain)
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    factory = smtp_factory or (smtplib.SMTP_SSL if mail.use_ssl else smtplib.SMTP)
    with factory(mail.host, mail.port, timeout=30) as smtp:
        if mail.starttls and not mail.use_ssl:
            smtp.starttls()
        smtp.login(mail.username, mail.password)
        refused = smtp.send_message(message) or {}
        try:
            status = str(smtp.noop()[0])
        except (smtplib.SMTPException, AttributeError, TypeError, IndexError):
            status = "250"
    return SendReply(status=status[:120], refused={key: str(value[0]) for key, value in refused.items()})
