"""Append content_queue items (+ shorts specs) when remaining stories fall below 3 weeks."""
from __future__ import annotations

import json, os, re, sys, urllib.error, urllib.parse, urllib.request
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
from sayeon_render import ESTIMATE_RANGE, estimate_duration, validate_spec  # noqa: E402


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
        raise RuntimeError(f"Gemini HTTP {e.code}") from None
    parts = (((payload or {}).get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text") or "" for p in parts if isinstance(p, dict))
    if not text.strip():
        raise RuntimeError("Gemini returned empty text")
    return json.loads(text)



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


def make_spec(ep: int, title: str, lines: list[str], question: str) -> dict:
    # Build a duration-tuned EP.67-style spec from the story lines.
    hook_src = lines[0] if lines else title
    hook_txt = hook_src.replace("요.", "어요.").split(",")[0]
    # keep hook short with emphasis
    words = re.split(r"\s+", hook_src)
    hook_text = hook_src
    if len(hook_src) > 24:
        hook_text = hook_src[:18].rstrip() + "\n**반전**이\n있었어요."
    segs = [
        {"type": "hook", "text": hook_text, "size": 74, "spoken": hook_src if hook_src.endswith("요.") or hook_src.endswith("어요.") else hook_src + "요."},
    ]
    mid = lines[1:-1] if len(lines) > 2 else lines
    # narr, chat, narr, chat, key, chat
    if mid:
        segs.append({"type": "narr", "text": mid[0], "spoken": mid[0]})
    segs.append({
        "type": "chat", "group": "👪 단톡", "who": "상대", "avatar": "👩", "voice": "mil",
        "text": (mid[1] if len(mid) > 1 else "네가 이해해 주면 안 돼?"),
        "spoken": (mid[1] if len(mid) > 1 else "네가 이해해 주면 안 돼?"),
    })
    if len(mid) > 2:
        segs.append({"type": "narr", "text": mid[2], "spoken": mid[2]})
    segs.append({
        "type": "key", "text": "그래서 저는\n**증거**를\n남기기로 했어요.", "size": 76,
        "spoken": "그래서 저는, 증거를 남기기로 했어요.",
    })
    last = lines[-1] if lines else "그 뒤로 그 말은 없답니다."
    segs.append({
        "type": "chat", "group": "👪 단톡", "who": "나", "avatar": "👩", "voice": "me",
        "text": last, "spoken": last,
    })
    segs.append({
        "type": "question", "text": question or "여러분이라면 어떻게 하셨을까요?",
        "spoken": question or "여러분이라면 어떻게 하셨을까요?",
        "tail": 1.6,
    })
    slug_bit = re.sub(r"[^가-힣A-Za-z0-9]+", "", title)[:8] or "사연"
    spec = {
        "channel": "sayeon",
        "episode": ep,
        "slug": f"waitmybabe_EP{ep}_{slug_bit}",
        "topic": title,
        "label": f"오늘의 사연 · EP.{ep}",
        "segments": segs,
        "title": f"{title} #Shorts"[:100],
        "description": f"{title}\n\n이 이야기는 창작·각색입니다. #Shorts",
    }
    return spec


def pad_spec_duration(spec: dict) -> dict:
    lo, hi = ESTIMATE_RANGE
    filler = " 그날의 장면이 쉽게 잊히지 않았어요."
    for _ in range(24):
        dur = estimate_duration(spec)
        if lo <= dur <= hi:
            return spec
        spoken = [s for s in spec["segments"] if s.get("type") in ("narr", "chat")]
        if dur < lo:
            if spoken:
                spoken[-1]["spoken"] = (spoken[-1].get("spoken") or "") + filler
                if spoken[-1].get("type") == "narr":
                    spoken[-1]["text"] = spoken[-1]["spoken"]
            else:
                spec["segments"].insert(-1, {"type": "narr", "text": filler.strip(), "spoken": filler.strip()})
        elif spoken:
            text = spoken[-1].get("spoken") or ""
            spoken[-1]["spoken"] = text[: max(24, len(text) - 16)].rstrip(" ,.") + "."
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
            dur = estimate_duration(spec)
            lo, hi = ESTIMATE_RANGE
            if not (45.0 <= dur <= 58.0):
                print(f"skip duration {dur:.1f}s")
                continue
            rel = f"sayeon_specs/sayeon_ep{ep:03d}.json"
            rec = {
                "id": f"ep{ep:03d}",
                "title": title,
                "story_lines": lines,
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
