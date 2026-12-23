"""Append content_queue items (+ shorts specs) when remaining stories fall below 3 weeks."""
from __future__ import annotations

import json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
QUEUE = ROOT / "content_queue" / "queue.json"
STATE = ROOT / "content_queue" / "state.json"
SPECS = ROOT / "sayeon_specs"
POSTS_PER_DAY = 3  # Threads binding rate; shorts share the same stories
THRESHOLD = POSTS_PER_DAY * 7 * 3  # 63
BANNED = ("진성", "로빈", "엄진성", "엄소연")
MODEL = os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite"
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

sys.path.insert(0, str(ROOT))
from content_queue import story_lines_from_spec  # noqa: E402
from sayeon_render import ESTIMATE_RANGE, estimate_duration, validate_spec  # noqa: E402

FILLER_MARK = "그날의 장면이 쉽게 잊히지 않았어요"
_PAD_BEATS = (
    "이번엔 그냥 넘어가면 안 될 것 같아.",
    "그 기록은 내가 이미 확인해 봤어.",
    "숫자부터 다시 맞춰 보는 게 맞겠어.",
    "변명보다 남은 증거가 먼저야.",
)


def _mask(v: str) -> None:
    if v and os.environ.get("GITHUB_ACTIONS"):
        print("::add-mask::" + v.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"))


def load() -> tuple[dict, list]:
    q = json.loads(QUEUE.read_text(encoding="utf-8"))
    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"consumed_ids": []}
    return q, st.get("consumed_ids") or []


def remaining(q: dict, consumed: list) -> int:
    c = set(consumed)
    return sum(1 for x in q.get("items") or [] if x.get("id") not in c)


def next_ep(q: dict) -> int:
    nums = []
    for x in q.get("items") or []:
        m = re.match(r"ep(\d+)$", str(x.get("id") or ""), re.I)
        if m:
            nums.append(int(m.group(1)))
    return (max(nums) if nums else 100) + 1


def gemini_json(prompt: str, key: str):
    _mask(key)
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.9, "responseMimeType": "application/json"},
    }).encode()
    url = API.format(model=MODEL)
    last_error = None
    for attempt in range(3):
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": key,
                "User-Agent": "nadoo-queue-refill",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                payload = json.loads(resp.read().decode() or "null")
        except urllib.error.HTTPError as e:
            last_error = RuntimeError(f"Gemini HTTP {e.code}")
            if e.code in {429, 503} and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            raise last_error from None
        parts = (((payload or {}).get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text") or "" for p in parts if isinstance(p, dict))
        if not text.strip():
            raise RuntimeError("Gemini returned empty text")
        return json.loads(text)
    raise last_error or RuntimeError("Gemini failed")



def build_prompt(n: int, existing: list) -> str:
    titles = [x.get("title") or "" for x in existing[-30:]]
    sample = json.dumps({k: existing[-1].get(k) for k in ("title", "story_lines", "real", "empathy", "rage", "question")}, ensure_ascii=False, indent=2)
    return f"""한국어 '언니들' 사연 {n}개를 새로 만든다. 직장·시댁·가족 갈등의 반전 사연이다.
규칙: 전부 익명. 실명 금지. 제목은 '~결말은?'으로 끝나고 호기심을 남긴다.
story_lines는 5~6문장(한 줄 한 문장). 현실·공감·폭주 언니 한 줄씩, question 한 줄.
이미 있는 제목과 겹치지 말 것: {titles}
예시: {sample}
출력 JSON: {{"items":[{{"title":"...결말은?","story_lines":["..."],"real":"...","empathy":"...","rage":"...","question":"여러분이라면 ...?"}}]}} 정확히 {n}개.
"""


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _card_text(spoken: str) -> str:
    words = _clean(spoken).replace(",", " ").split()
    if not words:
        return "**이야기**가\n있었어요.\n결말은요?"
    n = len(words)
    cuts = [0, max(1, n // 3), max(2, (2 * n) // 3), n]
    lines = []
    for i in range(3):
        chunk = words[cuts[i]:cuts[i + 1]] or [words[min(i, n - 1)]]
        lines.append(" ".join(chunk))
    mid = lines[1].split()
    token = mid[0].strip("*")
    mid[0] = f"**{token}**"
    lines[1] = " ".join(mid)
    return "\n".join(lines)


def _chat(who: str, voice: str, avatar: str, text: str) -> dict:
    spoken = _clean(text)
    return {
        "type": "chat",
        "group": "👪 단톡",
        "who": who,
        "avatar": avatar,
        "voice": voice,
        "text": spoken,
        "spoken": spoken,
    }


def make_spec(ep: int, title: str, lines: list[str], question: str) -> dict:
    # EP.67 shape: hook, narr/chat, key, more beats, closing key, question.
    # story_lines_from_spec reads hook/narr/key, so those keep the queue sentences.
    cleaned = [_clean(line) for line in lines if _clean(line)]
    if len(cleaned) < 4:
        cleaned = (cleaned + ["그날의 일은 여기까지였어요."] * 4)[:4]
    hook_src = cleaned[0]
    question = _clean(question) or "여러분이라면 어떻게 하셨을까요?"
    segs = [
        {"type": "hook", "text": _card_text(hook_src), "size": 74, "spoken": hook_src},
        {"type": "narr", "text": cleaned[1], "spoken": cleaned[1]},
        _chat("상대", "mil", "👩", "그 정도는 네가 맞춰 주면 되잖아."),
    ]
    if len(cleaned) >= 6:
        segs.extend(
            [
                {"type": "narr", "text": cleaned[2], "spoken": cleaned[2]},
                {
                    "type": "key",
                    "text": _card_text(cleaned[3]),
                    "size": 76,
                    "spoken": cleaned[3],
                },
                _chat("나", "me", "👩", "기록은 제가 이미 남겨 두었어요."),
                {"type": "narr", "text": cleaned[4], "spoken": cleaned[4]},
                _chat("어른", "fil", "👨", "증거가 있으면 그걸로 정리하자."),
                {
                    "type": "key",
                    "text": _card_text(cleaned[5]),
                    "size": 72,
                    "spoken": cleaned[5],
                },
            ]
        )
    else:
        turn = cleaned[3] if len(cleaned) > 3 else "그래서 저는, 기록을 남기기로 했어요."
        ending = cleaned[4] if len(cleaned) > 4 else cleaned[-1]
        segs.extend(
            [
                {"type": "narr", "text": cleaned[2], "spoken": cleaned[2]},
                {"type": "key", "text": _card_text(turn), "size": 76, "spoken": turn},
                _chat("나", "me", "👩", "기록은 제가 이미 남겨 두었어요."),
                {
                    "type": "key",
                    "text": _card_text(ending),
                    "size": 72,
                    "spoken": ending,
                },
            ]
        )
    segs.append(
        {
            "type": "question",
            "text": _card_text(question),
            "spoken": question,
            "tail": 1.3,
        }
    )
    slug_bit = re.sub(r"[^가-힣A-Za-z0-9]+", "", title)[:8] or "사연"
    summary = cleaned[1] if len(cleaned) > 1 else hook_src
    return {
        "channel": "sayeon",
        "episode": ep,
        "slug": f"waitmybabe_EP{ep}_{slug_bit}",
        "topic": title,
        "label": f"오늘의 사연 · EP.{ep}",
        "segments": segs,
        "disclosure": "※ 본 사연은 창작·각색된 이야기이며, AI 음성으로 제작되었습니다.",
        "title": f"{title} #Shorts"[:100],
        "description": (
            f"{summary}\n{cleaned[-1]}\n\n"
            f"{question} 댓글로 알려주세요 👇\n\n"
            "매일 저녁, 속이 뻥 뚫리는 사이다 사연이 올라옵니다.\n\n"
            "※ 본 사연은 여러 사례를 바탕으로 창작·각색된 이야기이며, "
            "등장인물은 실존 인물과 관련이 없습니다. 음성은 AI 음성(TTS)으로 제작되었습니다.\n\n"
            "#사연 #사이다사연 #사이다 #shorts"
        ),
        "tags": ["사연", "사이다사연", "사이다", "shorts", "쇼츠"],
    }


def _set_spoken(seg: dict, spoken: str) -> None:
    spoken = _clean(spoken)
    seg["spoken"] = spoken
    if seg.get("type") in {"narr", "chat"}:
        seg["text"] = spoken
    elif seg.get("type") in {"hook", "key", "question"}:
        seg["text"] = _card_text(spoken)


def _shorten(text: str) -> str:
    text = _clean(text)
    parts = re.split(r"(?<=[.요다])\s+", text)
    if len(parts) > 1:
        kept = " ".join(parts[:-1]).strip()
        if len(kept) >= 18:
            return kept
    if "," in text:
        head, _tail = text.split(",", 1)
        if len(head) >= 18:
            return head.rstrip(" ,.") + "."
    words = text.split()
    if len(words) >= 4:
        kept = " ".join(words[:-2]).rstrip(" ,.")
        if len(kept) >= 18:
            if kept[-1] not in ".요다":
                kept += "."
            return kept
    return text


def pad_spec_duration(spec: dict) -> dict:
    lo, hi = ESTIMATE_RANGE
    used_beats = 0
    for _ in range(24):
        dur = estimate_duration(spec)
        if lo <= dur <= hi:
            return spec
        narrs = [s for s in spec["segments"] if s.get("type") == "narr"]
        chats = [s for s in spec["segments"] if s.get("type") == "chat"]
        if dur < lo:
            beat = _PAD_BEATS[used_beats % len(_PAD_BEATS)]
            used_beats += 1
            target = next((s for s in reversed(chats) if beat not in (s.get("spoken") or "")), None)
            if target:
                _set_spoken(target, f"{target.get('spoken') or ''} {beat}")
            else:
                spec["segments"].insert(-1, _chat("나", "me", "👩", beat))
            continue
        # Too long: drop extra chat beats first so the six story sentences stay intact.
        if len(chats) > 1:
            for idx in range(len(spec["segments"]) - 1, -1, -1):
                if spec["segments"][idx].get("type") == "chat":
                    del spec["segments"][idx]
                    break
            continue
        question = spec["segments"][-1]
        if question.get("type") == "question" and float(question.get("tail", 1.3)) > 1.0:
            question["tail"] = 1.0
            continue
        if question.get("type") == "question" and (question.get("spoken") or "") != "여러분이라면 어떻게 하셨을까요?":
            _set_spoken(question, "여러분이라면 어떻게 하셨을까요?")
            continue
        long_chat = next((s for s in reversed(chats) if len(s.get("spoken") or "") > 12), None)
        if long_chat:
            shortened = _shorten(long_chat.get("spoken") or "")
            if shortened != (long_chat.get("spoken") or ""):
                _set_spoken(long_chat, shortened)
                continue
        long_narr = max(narrs, key=lambda s: len(s.get("spoken") or ""), default=None)
        if long_narr and len(long_narr.get("spoken") or "") > 28:
            shortened = _shorten(long_narr.get("spoken") or "")
            if shortened != (long_narr.get("spoken") or ""):
                _set_spoken(long_narr, shortened)
                continue
        break
    return spec


def validate_item(it: dict, titles: set[str]) -> str | None:
    title = (it.get("title") or "").strip()
    lines = it.get("story_lines") or []
    if not title.endswith("결말은?") and not title.endswith("결말은？"):
        return "title"
    if len(lines) < 4:
        return "story"
    blob = title + " ".join(lines) + str(it.get("real") or "") + str(it.get("empathy") or "") + str(it.get("rage") or "")
    if any(b and b in blob for b in BANNED):
        return "banned"
    if title in titles:
        return "dup"
    for k in ("real", "empathy", "rage", "question"):
        if not str(it.get(k) or "").strip():
            return k
    return None


def main() -> int:
    force = os.environ.get("FORCE", "").lower() in {"1", "true", "yes"}
    try:
        count = int(os.environ.get("COUNT") or "0")
    except ValueError:
        count = 0
    q, consumed = load()
    left = remaining(q, consumed)
    print(f"remaining stories={left} ({left / POSTS_PER_DAY:.1f} days at {POSTS_PER_DAY}/day), threshold={THRESHOLD}")
    if not force and left >= THRESHOLD:
        print("above threshold; no generation")
        return 0
    if count <= 0:
        count = POSTS_PER_DAY * 7  # one week per run
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    _mask(key)
    if not key:
        print("::error::GEMINI_API_KEY is missing")
        return 1
    added = []
    titles = {x.get("title") or "" for x in q.get("items") or []}
    ep = next_ep(q)
    want = count
    SPECS.mkdir(exist_ok=True)
    while want > 0:
        n = min(4, want)
        try:
            data = gemini_json(build_prompt(n, q["items"] + added), key)
        except Exception as e:
            print(f"::error::Gemini failed: {e}")
            break
        items = data.get("items") if isinstance(data, dict) else data
        if not isinstance(items, list):
            break
        for it in items:
            err = validate_item(it, titles)
            if err:
                print(f"skip ({err})")
                continue
            title = it["title"].strip()
            lines = [str(s).strip() for s in it["story_lines"] if str(s).strip()]
            spec = pad_spec_duration(make_spec(ep, title, lines, it.get("question") or ""))
            try:
                validate_spec(spec)
            except Exception as e:
                print(f"skip spec ({type(e).__name__})")
                continue
            blob = json.dumps(spec, ensure_ascii=False)
            if FILLER_MARK in blob:
                print("skip filler")
                continue
            dur = estimate_duration(spec)
            lo, hi = ESTIMATE_RANGE
            if not (lo <= dur <= hi):
                print(f"skip duration {dur:.1f}s")
                continue
            rel = f"sayeon_specs/sayeon_ep{ep:03d}.json"
            rec = {
                "id": f"ep{ep:03d}",
                "title": title,
                "story_lines": story_lines_from_spec(spec),
                "real": it["real"].strip(),
                "empathy": it["empathy"].strip(),
                "rage": it["rage"].strip(),
                "question": it["question"].strip(),
                "spec": rel,
            }
            (ROOT / rel).write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            q["items"].append(rec)
            added.append(rec)
            titles.add(title)
            ep += 1
        want -= n
        if not added:
            break
    if not added:
        print("::error::no items added")
        return 1
    QUEUE.write_text(json.dumps(q, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"added {len(added)} last={added[-1]['id']} remaining now {remaining(q, consumed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
