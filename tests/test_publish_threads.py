import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from publish_threads import THREADS_MAX_CHARS, assemble_post, build_threads_text


class BuildThreadsTextTests(unittest.TestCase):
    def test_short_story_keeps_all_sections(self):
        text = build_threads_text(
            {
                "EP": "031",
                "제목": "야근 강요",
                "사연": "오늘도 야근을 시켰어요.\n거절했더니 표정이 변했습니다.",
                "현실언니": "문자로 남기세요.",
                "공감언니": "그 표정 변화, 이미 신호예요.",
                "폭주언니": "그 회사 지금 나가도 됩니다.",
                "질문": "여러분이라면 어떻게 하겠어요?",
            }
        )
        self.assertIn("EP.031 야근 강요", text)
        self.assertIn("오늘도 야근을 시켰어요.", text)
        self.assertIn("현실언니: 문자로 남기세요.", text)
        self.assertIn("공감언니:", text)
        self.assertIn("폭주언니:", text)
        self.assertIn("여러분이라면 어떻게 하겠어요?", text)
        self.assertLessEqual(len(text), THREADS_MAX_CHARS)

    def test_long_story_is_truncated_to_limit(self):
        story = "이건 아주 긴 사연입니다. " * 80
        text = build_threads_text(
            {
                "EP": "7",
                "제목": "긴글",
                "사연": story,
                "현실언니": "짧게 자르세요.",
                "공감언니": "이해해요.",
                "폭주언니": "이제 그만.",
                "질문": "어떻게 하실래요?",
            }
        )
        self.assertLessEqual(len(text), THREADS_MAX_CHARS)
        self.assertIn("현실언니:", text)
        self.assertIn("어떻게 하실래요?", text)
        self.assertTrue(text.endswith("어떻게 하실래요?") or "어떻게 하실래요?" in text)

    def test_assemble_skips_empty_story(self):
        packed = assemble_post("EP.1 제목", "", "현실언니: 조언", "질문?")
        self.assertEqual(packed, "EP.1 제목\n\n현실언니: 조언\n\n질문?")


if __name__ == "__main__":
    unittest.main()


from datetime import datetime, timedelta, timezone

from publish_threads import needed_slot, recent_post_slots

KST = timezone(timedelta(hours=9))


def _at(day: str, hour: int, minute: int = 0) -> datetime:
    y, m, d = (int(x) for x in day.split("-"))
    return datetime(y, m, d, hour, minute, tzinfo=KST)


class SlotCatchupTests(unittest.TestCase):
    def test_morning_and_mid_and_late_windows(self):
        self.assertEqual(needed_slot(_at("2026-11-30", 9, 30), set()), "2026-11-30-morning")
        self.assertEqual(needed_slot(_at("2026-11-30", 16, 56), set()), "2026-11-30-morning")
        self.assertIsNone(needed_slot(_at("2026-11-30", 16, 56), {"2026-11-30-morning"}))
        self.assertEqual(needed_slot(_at("2026-11-30", 18, 30), set()), "2026-11-30-mid")
        self.assertEqual(needed_slot(_at("2026-11-30", 21, 30), set()), "2026-11-30-late")
        self.assertIsNone(needed_slot(_at("2026-11-30", 21, 45), {"2026-11-30-late"}))

    def test_overnight_fills_yesterday_mid_then_late(self):
        morning = {"2026-11-29-morning"}
        self.assertEqual(needed_slot(_at("2026-11-30", 3, 1), morning), "2026-11-29-mid")
        self.assertEqual(
            needed_slot(_at("2026-11-30", 5, 30), morning | {"2026-11-29-mid"}),
            "2026-11-29-late",
        )
        self.assertIsNone(
            needed_slot(
                _at("2026-11-30", 6, 0),
                morning | {"2026-11-29-mid", "2026-11-29-late"},
            )
        )

    def test_overnight_only_fills_late_if_mid_already_posted(self):
        filled = {"2026-11-29-morning", "2026-11-29-mid"}
        self.assertEqual(needed_slot(_at("2026-11-30", 4, 10), filled), "2026-11-29-late")

    def test_before_0900_does_not_open_today_morning(self):
        self.assertNotEqual(needed_slot(_at("2026-11-30", 8, 59), set()), "2026-11-30-morning")
        self.assertEqual(needed_slot(_at("2026-11-30", 9, 0), set()), "2026-11-30-morning")

    def test_recent_post_slots_assigns_overnight_catchup_as_mid_then_late(self):
        posts = [
            {"timestamp": "2026-11-29T07:56:00+00:00"},  # 16:56 KST morning
            {"timestamp": "2026-11-29T19:01:00+00:00"},  # 04:01 KST next day → mid catch-up
            {"timestamp": "2026-11-29T20:30:00+00:00"},  # 05:30 KST → late catch-up
        ]
        slots = recent_post_slots(posts)
        self.assertEqual(
            slots,
            {"2026-11-29-morning", "2026-11-29-mid", "2026-11-29-late"},
        )

    def test_recent_post_slots_does_not_double_count_single_overnight_post(self):
        posts = [
            {"timestamp": "2026-11-29T07:56:00+00:00"},
            {"timestamp": "2026-11-29T19:01:00+00:00"},
        ]
        slots = recent_post_slots(posts)
        self.assertEqual(slots, {"2026-11-29-morning", "2026-11-29-mid"})
        self.assertEqual(
            needed_slot(_at("2026-11-30", 5, 30), slots),
            "2026-11-29-late",
        )
