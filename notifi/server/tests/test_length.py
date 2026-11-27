import unittest
from uuid import uuid4

from pydantic import ValidationError

from app.models import NotificationCreateRequest


class TestLengthValidation(unittest.TestCase):
    def _make_payload(self, title: str, body: str) -> NotificationCreateRequest:
        return NotificationCreateRequest(
            device_id=uuid4(),
            title=title,
            body=body,
            mode="NORMAL",
        )

    def test_title_boundaries_and_unstripped_storage(self) -> None:
        # Empty or whitespace-only fails
        for bad in ("", "   ", "\t\n "):
            with self.assertRaises(ValidationError):
                self._make_payload(bad, "Nội dung hợp lệ")

        # 1 and 100 code points pass
        self.assertEqual(self._make_payload("a", "ok").title, "a")
        req_100 = self._make_payload("x" * 100, "ok")
        self.assertEqual(len(req_100.title), 100)

        # Leading/trailing spaces don't count toward 100 limit and are preserved in stored value
        padded_100 = "  " + ("a" * 100) + "\n"
        req_padded = self._make_payload(padded_100, "ok")
        self.assertEqual(req_padded.title, padded_100)

        # 101 code points fails
        with self.assertRaises(ValidationError):
            self._make_payload("x" * 101, "ok")

    def test_body_boundaries_and_unstripped_storage(self) -> None:
        for bad in ("", "   ", "\r\n"):
            with self.assertRaises(ValidationError):
                self._make_payload("Tiêu đề", bad)

        self.assertEqual(self._make_payload("ok", "b").body, "b")
        padded_500 = " " + ("y" * 500) + " "
        self.assertEqual(self._make_payload("ok", padded_500).body, padded_500)

        with self.assertRaises(ValidationError):
            self._make_payload("ok", "y" * 501)

    def test_unicode_emoji_and_combining_code_points(self) -> None:
        # 100 supplementary-plane emojis (each is 1 code point in Python, 2 UTF-16 units)
        emoji_100 = "😀" * 100
        self.assertEqual(self._make_payload(emoji_100, "ok").title, emoji_100)

        # 101 emojis fails
        with self.assertRaises(ValidationError):
            self._make_payload("😀" * 101, "ok")

        # 500 emojis in body passes; 501 fails
        emoji_500 = "🚀" * 500
        self.assertEqual(self._make_payload("ok", emoji_500).body, emoji_500)
        with self.assertRaises(ValidationError):
            self._make_payload("ok", "🚀" * 501)

        # Combining marks / zalgo counted by code points
        zalgo_100 = ("a\u0301\u0302\u0303" * 25)  # 4 * 25 = 100 code points
        self.assertEqual(len(zalgo_100), 100)
        self.assertEqual(self._make_payload(zalgo_100, "ok").title, zalgo_100)
        with self.assertRaises(ValidationError):
            self._make_payload(zalgo_100 + "\u0304", "ok")
