"""Send a plain-text alert mail through the shared SMTP_* settings"""

from __future__ import annotations

import argparse
import smtplib
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from send_tg_report import MailConfig, load_mail_config


def build_message(config: MailConfig, subject: str, body: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr(("HX-Workflows", config.mail_from))
    message["To"] = ", ".join(config.mail_to)
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=config.mail_from.rpartition("@")[2] or None)
    message.set_content(body)
    return message


def send_alert(subject: str, body: str) -> bool:
    config = load_mail_config()
    if config is None:
        return False
    smtp_cls = smtplib.SMTP_SSL if config.use_ssl else smtplib.SMTP
    with smtp_cls(config.host, config.port, timeout=30) as smtp:
        if config.starttls and not config.use_ssl:
            smtp.starttls()
        smtp.login(config.username, config.password)
        refused = smtp.send_message(build_message(config, subject, body))
    print(f"告警邮件已发送, 收件人 {len(config.mail_to)} 个, 被拒 {len(refused)} 个")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Send a plain-text alert mail")
    parser.add_argument("--subject", required=True)
    parser.add_argument("--body-file", required=True)
    args = parser.parse_args()
    send_alert(args.subject, Path(args.body_file).read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
