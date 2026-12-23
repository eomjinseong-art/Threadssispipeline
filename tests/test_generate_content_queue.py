"""Queue refill must emit EP.67 specs that stay aligned with queue story_lines."""

import json
import unittest
from pathlib import Path

from content_queue import story_lines_from_spec
from generate_content_queue import FILLER_MARK, make_spec, pad_spec_duration
from sayeon_render import ESTIMATE_RANGE, estimate_duration, validate_spec

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_LINES = [
    "제 연차 신청서가, 결재선에서 자꾸 멈췄어요.",
    "팀장은 급한 건이라며, 제 휴가를 미루라고만 했어요.",
    "공유 캘린더에는 제 휴가 대신, 팀장의 출장 일정이 박혀 있었어요.",
    "그래서 저는, HR 부서에 직접 그 일정의 승인 파일을 열어 보았어요.",
    "팀장은 제주도 워케이션을 제 연차로 올려 둔 거였어요.",
    "팀장은 사과 대신, 휴가 복귀 후 부서 이동을 통보받았답니다.",
]


class GenerateContentQueueSpecTests(unittest.TestCase):
    def test_make_spec_keeps_story_lines_and_ep67_shape(self):
        spec = pad_spec_duration(
            make_spec(177, "연차 신청서에 팀장 서명만 누락된 월요일, 결말은?", SAMPLE_LINES, "여러분이라면 HR 부서에 바로 신고하셨을까요?")
        )
        validate_spec(spec)
        self.assertGreaterEqual(len(spec["segments"]), 8)
        self.assertEqual(spec["segments"][0]["type"], "hook")
        self.assertEqual(spec["segments"][-1]["type"], "question")
        self.assertIn("chat", [s["type"] for s in spec["segments"]])
        self.assertIn("key", [s["type"] for s in spec["segments"]])
        self.assertEqual(story_lines_from_spec(spec), SAMPLE_LINES)
        self.assertNotIn(FILLER_MARK, json.dumps(spec, ensure_ascii=False))
        self.assertNotIn("**반전**이", spec["segments"][0]["text"])
        lo, hi = ESTIMATE_RANGE
        est = estimate_duration(spec)
        self.assertGreaterEqual(est, lo, est)
        self.assertLessEqual(est, hi, est)

    def test_short_story_is_padded_without_repeating_one_filler_sentence(self):
        lines = [
            "훅이 짧아요.",
            "둘째도 짧아요.",
            "셋째도 짧아요.",
            "그래서 저는 증거를 남겼어요.",
            "반전이 드러났어요.",
            "그 뒤로 조용하답니다.",
        ]
        spec = pad_spec_duration(make_spec(202, "짧은 사연, 결말은?", lines, "여러분이라면 어떻게 하셨을까요?"))
        blob = json.dumps(spec, ensure_ascii=False)
        self.assertNotIn(FILLER_MARK, blob)
        self.assertEqual(story_lines_from_spec(spec), lines)
        lo, hi = ESTIMATE_RANGE
        est = estimate_duration(spec)
        self.assertGreaterEqual(est, lo, est)
        self.assertLessEqual(est, hi, est)

    def test_rebuilt_refill_specs_match_queue_and_avoid_filler(self):
        queue = json.loads((ROOT / "content_queue" / "queue.json").read_text(encoding="utf-8"))
        found = 0
        for item in queue["items"]:
            ep = int(item["id"][2:])
            if ep < 177:
                continue
            found += 1
            spec = json.loads((ROOT / item["spec"]).read_text(encoding="utf-8"))
            validate_spec(spec)
            self.assertGreaterEqual(len(spec["segments"]), 8, item["id"])
            self.assertEqual(item["story_lines"], story_lines_from_spec(spec), item["id"])
            self.assertNotIn(FILLER_MARK, json.dumps(spec, ensure_ascii=False), item["id"])
            lo, hi = ESTIMATE_RANGE
            est = estimate_duration(spec)
            self.assertGreaterEqual(est, lo, item["id"])
            self.assertLessEqual(est, hi, item["id"])
        self.assertGreaterEqual(found, 3)


class EdgeTtsWrapperTests(unittest.TestCase):
    def test_wrapper_imports_cli_on_edge_tts_74_layout(self):
        text = (ROOT / "tools" / "edge-tts-fixed").read_text(encoding="utf-8")
        self.assertIn("from edge_tts.util import main", text)
        self.assertIn("from edge_tts.cli import main", text)
        ns = {}
        exec(compile(text.split("URLS", 1)[0], "edge-tts-fixed", "exec"), ns)
        self.assertTrue(callable(ns["main"]))


if __name__ == "__main__":
    unittest.main()
