from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import send_alert

ENV = {
    "SMTP_HOST": "smtp.example.test",
    "SMTP_USERNAME": "bot@example.test",
    "SMTP_PASSWORD": "secret",
    "SMTP_TO": "me@example.test",
    "SMTP_PORT": "465",
}


class SendAlertTests(unittest.TestCase):
    def test_missing_configuration_skips_delivery(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(send_alert.send_alert("subject", "body"))

    def test_alert_mail_carries_subject_body_and_delivery_headers(self) -> None:
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        smtp.send_message.return_value = {}
        with (
            patch.dict(os.environ, ENV, clear=True),
            patch.object(send_alert.smtplib, "SMTP_SSL", return_value=smtp),
        ):
            self.assertTrue(send_alert.send_alert("B 站 Token 保活失败", "账号未登录"))
        message = smtp.send_message.call_args.args[0]
        self.assertEqual(message["Subject"], "B 站 Token 保活失败")
        self.assertEqual(message["To"], "me@example.test")
        self.assertIsNotNone(message["Date"])
        self.assertIn("@example.test>", message["Message-ID"])
        self.assertIn("账号未登录", message.get_content())


if __name__ == "__main__":
    unittest.main()
