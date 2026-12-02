"""
스레드 전용 자동 배포.

유튜브/영상 생성과 무관하게, 구글 시트에서 Status=대기인 사연 1개를 가져와
Threads에 텍스트로 게시한다. 게시가 성공한 뒤에만 해당 행을 완료로 바꾼다.

필요 환경변수:
  GOOGLE_SHEETS_CREDENTIALS  (필수)
  THREADS_ACCESS_TOKEN       (필수)
  THREADS_USER_ID            (필수)
  SLACK_WEBHOOK_URL          (선택 - 실패 알림)

사용:
  python publish_threads.py
  python publish_threads.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import gspread
import requests
from google.oauth2.service_account import Credentials

SHEET_ID = "1AOvI5ExbZ4j_BJHZvZnWnXExCDOebjxgsiRr7SWfuDE"
SHEET_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
REQUIRED_COLUMNS = ["Status", "EP", "제목", "사연", "현실언니", "공감언니", "폭주언니", "질문"]

THREADS_API_BASE = "https://graph.threads.net/v1.0"

THREADS_MAX_CHARS = 500
KST = timezone(timedelta(hours=9))


def _force_post() -> bool:
    return (os.environ.get("FORCE") or "").strip().lower() in ("1", "true", "yes", "on")


def needed_slot(now: datetime, filled: set[str]) -> str | None:
    """다음에 채울 슬롯. 하루 최대 3개(morning/mid/late). 이미 있으면 None.

    예정: 09:30 / 18:30 / 21:30 KST. GitHub 크론이 밀리거나 같은 워크플로의
    다음 시각이 오면 21:30 회차가 빠지는 경우가 많다. 00:00–08:59 KST에는
    전날 mid → late 순으로 보정하고, 09:00부터 그날 morning을 연다.
    """
    now = now.astimezone(KST)
    today = f"{now:%Y-%m-%d}"
    yesterday = f"{(now - timedelta(days=1)):%Y-%m-%d}"
    minutes = now.hour * 60 + now.minute

    def first_open(candidates: list[str]) -> str | None:
        for slot in candidates:
            if slot not in filled:
                return slot
        return None

    if 9 * 60 <= minutes < 17 * 60 + 30:
        return first_open([f"{today}-morning"])
    if 17 * 60 + 30 <= minutes < 21 * 60:
        return first_open([f"{today}-mid"])
    if minutes >= 21 * 60:
        return first_open([f"{today}-late"])
    # 00:00–08:59: 전날 저녁 슬롯 보정 (mid 먼저, 그다음 late)
    return first_open([f"{yesterday}-mid", f"{yesterday}-late"])


def parse_threads_timestamp(ts: str) -> datetime | None:
    if not ts:
        return None
    raw = str(ts).replace("Z", "+00:00")
    if len(raw) >= 5 and raw[-5] in "+-" and raw[-3] != ":":
        raw = raw[:-2] + ":" + raw[-2:]
    try:
        return datetime.fromisoformat(raw).astimezone(KST)
    except ValueError:
        return None


def recent_post_slots(posts: list[dict]) -> set[str]:
    """게시 시각 순으로 needed_slot을 적용해, 새벽 보정 글이 mid/late로 나뉘게 한다."""
    times = []
    for post in posts or []:
        dt = parse_threads_timestamp(str(post.get("timestamp") or ""))
        if dt:
            times.append(dt)
    filled: set[str] = set()
    for dt in sorted(times):
        slot = needed_slot(dt, filled)
        if slot:
            filled.add(slot)
    return filled


def fetch_recent_posts(limit: int = 25) -> list[dict]:
    access_token = os.environ.get("THREADS_ACCESS_TOKEN")
    user_id = os.environ.get("THREADS_USER_ID")
    if not access_token or not user_id:
        raise RuntimeError("THREADS_ACCESS_TOKEN / THREADS_USER_ID 가 없습니다.")
    resp = requests.get(
        f"{THREADS_API_BASE}/{user_id}/threads",
        params={"fields": "id,timestamp,permalink", "limit": limit, "access_token": access_token},
        timeout=30,
    )
    data = resp.json() if resp.content else {}
    if resp.status_code != 200:
        raise RuntimeError(f"최근 글 조회 실패: {data}")
    return data.get("data") or []



def load_sheet() -> gspread.Worksheet:
    creds_json = os.environ.get("GOOGLE_SHEETS_CREDENTIALS")
    if not creds_json:
        raise SystemExit("GOOGLE_SHEETS_CREDENTIALS 환경변수가 필요합니다.")
    creds = Credentials.from_service_account_info(json.loads(creds_json), scopes=SHEET_SCOPES)
    return gspread.authorize(creds).open_by_key(SHEET_ID).sheet1


def find_pending_row(ws: gspread.Worksheet) -> tuple[int | None, dict | None]:
    records = ws.get_all_records()
    for i, row in enumerate(records, start=2):
        if str(row.get("Status", "")).strip() == "대기":
            return i, row
    return None, None


def validate_row(row: dict, ep_label: str) -> None:
    missing = [c for c in REQUIRED_COLUMNS if c not in row or str(row[c]).strip() == ""]
    if missing:
        raise SystemExit(f"EP.{ep_label} 행에 빈 컬럼이 있습니다: {missing}")


def assemble_post(header: str, story: str, reactions: str, question: str) -> str:
    blocks = [header]
    if story:
        blocks.append(story)
    if reactions:
        blocks.append(reactions)
    if question:
        blocks.append(question)
    return "\n\n".join(blocks)


def build_threads_text(row: dict) -> str:
    ep = str(row["EP"]).strip()
    title = str(row["제목"]).strip()
    story = str(row["사연"]).strip()
    real = str(row["현실언니"]).strip()
    empathy = str(row["공감언니"]).strip()
    rage = str(row["폭주언니"]).strip()
    question = str(row["질문"]).strip()

    header = f"EP.{ep} {title}"
    reactions = f"현실언니: {real}\n공감언니: {empathy}\n폭주언니: {rage}"

    text = assemble_post(header, story, reactions, question)
    if len(text) <= THREADS_MAX_CHARS:
        return text

    story_one_line = " ".join(story.split())
    text = assemble_post(header, story_one_line, reactions, question)
    if len(text) <= THREADS_MAX_CHARS:
        return text

    overflow = len(text) - THREADS_MAX_CHARS
    keep = len(story_one_line) - overflow - 3
    if keep >= 40:
        return assemble_post(header, story_one_line[:keep].rstrip() + "...", reactions, question)

    without_story = assemble_post(header, "", reactions, question)
    if len(without_story) <= THREADS_MAX_CHARS:
        return without_story
    return without_story[: THREADS_MAX_CHARS - 3] + "..."


def _container_ready(status: str | None) -> bool:
    return (status or "").upper() in {"FINISHED", "PUBLISHED"}


def _is_media_not_found(payload: dict) -> bool:
    err = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(err, dict):
        return False
    return err.get("code") == 24 or err.get("error_subcode") == 4279009 or (
        str(err.get("error_user_title", "")).lower() == "media not found"
    )


def _wait_for_container(creation_id: str, access_token: str, timeout_sec: int = 60) -> None:
    deadline = time.time() + timeout_sec
    last_payload: dict | None = None
    while time.time() < deadline:
        resp = requests.get(
            f"{THREADS_API_BASE}/{creation_id}",
            params={"fields": "status,error_message", "access_token": access_token},
            timeout=30,
        )
        last_payload = resp.json()
        status = str(last_payload.get("status", ""))
        if _container_ready(status):
            return
        if status.upper() in {"ERROR", "EXPIRED"}:
            raise RuntimeError(f"스레드 컨테이너 준비 실패: {last_payload}")
        time.sleep(2)
    raise RuntimeError(f"스레드 컨테이너 준비 타임아웃: {last_payload}")


def post_to_threads(text: str) -> str:
    access_token = os.environ.get("THREADS_ACCESS_TOKEN")
    user_id = os.environ.get("THREADS_USER_ID")
    if not access_token or not user_id:
        raise SystemExit("THREADS_ACCESS_TOKEN / THREADS_USER_ID 가 없습니다.")

    create_resp = requests.post(
        f"{THREADS_API_BASE}/{user_id}/threads",
        data={"media_type": "TEXT", "text": text, "access_token": access_token},
        timeout=30,
    )
    create_data = create_resp.json()
    if "id" not in create_data:
        raise RuntimeError(f"스레드 컨테이너 생성 실패: {create_data}")

    creation_id = str(create_data["id"])
    _wait_for_container(creation_id, access_token)

    last_publish: dict | None = None
    for attempt in range(1, 5):
        publish_resp = requests.post(
            f"{THREADS_API_BASE}/{user_id}/threads_publish",
            data={"creation_id": creation_id, "access_token": access_token},
            timeout=30,
        )
        publish_data = publish_resp.json()
        last_publish = publish_data
        if "id" in publish_data:
            return str(publish_data["id"])
        if _is_media_not_found(publish_data) and attempt < 4:
            time.sleep(2 * attempt)
            _wait_for_container(creation_id, access_token, timeout_sec=30)
            continue
        break

    raise RuntimeError(f"스레드 퍼블리시 실패: {last_publish}")


def mark_complete(ws: gspread.Worksheet, row_index: int) -> None:
    ws.update_cell(row_index, 1, "완료")
    ws.format(
        f"A{row_index}",
        {"backgroundColor": {"red": 0.71, "green": 0.84, "blue": 0.66}},
    )


def notify_failure(error: Exception) -> None:
    message = f":rotating_light: 스레드 자동 배포 실패 - {error}"
    print(message)
    webhook_url = os.environ.get("SLACK_WEBHOOK_URL")
    if not webhook_url:
        return
    try:
        requests.post(webhook_url, json={"text": message}, timeout=10)
    except Exception as slack_error:
        print(f"  Slack 알림 전송도 실패했습니다: {slack_error}")


def run(dry_run: bool = False) -> int:
    now = datetime.now(KST)
    force = _force_post()
    slot = None
    if not force:
        try:
            filled = recent_post_slots(fetch_recent_posts())
        except Exception as exc:
            print(f"::error::최근 글 조회에 실패해 중복 발행을 막기 위해 이번 회차를 건너뜁니다: {exc}")
            return 0
        print(f"[슬롯] 이미 채워진 슬롯: {', '.join(sorted(filled)) or '(없음)'}")
        slot = needed_slot(now, filled)
        if slot is None:
            print(f"[건너뜀] {now:%Y-%m-%d %H:%M} KST 기준으로 채울 슬롯이 없습니다. 하루 3회(morning/mid/late)를 이미 채웠거나 아직 오전 창이 아닙니다.")
            return 0
        print(f"[슬롯] 이번 회차 대상: {slot}")

    ws = load_sheet()
    row_index, row = find_pending_row(ws)
    if row is None:
        print("처리할 대기 상태 에피소드가 없습니다. 이번 회차는 건너뜁니다.")
        return 0

    ep = str(row["EP"]).strip()
    validate_row(row, ep)
    text = build_threads_text(row)
    print(f"대상: EP.{ep} {str(row['제목']).strip()}")
    print(f"글자 수: {len(text)} / {THREADS_MAX_CHARS}")
    print("--- 게시 문구 ---")
    print(text)
    print("----------------")

    if dry_run:
        print("dry-run: 스레드에 올리지 않았고, 시트도 바꾸지 않았습니다.")
        return 0

    post_id = post_to_threads(text)
    mark_complete(ws, row_index)
    print(f"스레드 게시 완료 (게시물 ID: {post_id}). 시트 EP.{ep} 를 완료로 표시했습니다.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="구글 시트 사연을 Threads에 게시합니다.")
    parser.add_argument("--dry-run", action="store_true", help="게시/시트 변경 없이 문구만 출력")
    args = parser.parse_args()
    try:
        raise SystemExit(run(dry_run=args.dry_run))
    except SystemExit:
        raise
    except Exception as e:
        notify_failure(e)
        raise SystemExit(1) from e


if __name__ == "__main__":
    main()
