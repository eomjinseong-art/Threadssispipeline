"""Weekly token health for this repo's secrets. Never print token values."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
WARN_DAYS = 14
DEBUG_URL = "https://graph.threads.net/debug_token"
YT_TOKEN = "https://oauth2.googleapis.com/token"
ISSUE_TITLE = "[token-health] token needs attention"


def _mask(value: str) -> None:
    if value and os.environ.get("GITHUB_ACTIONS"):
        esc = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::add-mask::{esc}")


def _http_json(method: str, url: str, data: bytes | None = None, headers: dict | None = None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "null")
    except urllib.error.HTTPError as e:
        raw = e.read() if e.fp else b""
        try:
            return e.code, json.loads(raw.decode() or "null")
        except Exception:
            return e.code, None
    except Exception as e:
        return 0, {"_client_error": type(e).__name__}


def check_threads(token: str, now: datetime, warn_days: int = WARN_DAYS) -> str | None:
    q = urllib.parse.urlencode({"input_token": token, "access_token": token})
    status, payload = _http_json("GET", f"{DEBUG_URL}?{q}")
    if not isinstance(payload, dict):
        return f"Threads debug_token failed (HTTP {status})."
    err = payload.get("error")
    if isinstance(err, dict):
        typ = err.get("type") or "error"
        code = err.get("code")
        return f"Threads debug_token error type={typ} code={code} (HTTP {status})."
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return f"Threads debug_token returned no data (HTTP {status})."
    if data.get("is_valid") is False:
        return "Threads token is not valid."
    exp = data.get("expires_at")
    if not isinstance(exp, (int, float)) or exp <= 0:
        print("ok: Threads token valid (expiry not reported)")
        return None
    expires = datetime.fromtimestamp(int(exp), KST)
    days = (expires - now).total_seconds() / 86400
    print(f"ok: Threads expires {expires:%Y-%m-%d %H:%M} KST ({days:.1f} days)")
    if days < 0:
        return f"Threads token expired at {expires:%Y-%m-%d %H:%M} KST."
    if days < warn_days:
        return (
            f"Threads token expires {expires:%Y-%m-%d %H:%M} KST "
            f"({days:.1f} days left, threshold {warn_days})."
        )
    return None


def client_from_json(raw: str) -> tuple[str, str]:
    data = json.loads(raw)
    obj = data.get("installed") or data.get("web") or data
    if not isinstance(obj, dict):
        return "", ""
    return (obj.get("client_id") or "").strip(), (obj.get("client_secret") or "").strip()


def check_youtube(client_id: str, client_secret: str, refresh_token: str) -> str | None:
    body = urllib.parse.urlencode(
        {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
        }
    ).encode()
    status, payload = _http_json(
        "POST",
        YT_TOKEN,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    if isinstance(payload, dict):
        access = payload.get("access_token")
        if isinstance(access, str) and access:
            _mask(access)
        if access and status and 200 <= status < 300:
            print("ok: YouTube refresh exchange succeeded")
            return None
        err = payload.get("error") or "unknown"
        safe = "".join(ch for ch in str(err) if ch.isalnum() or ch in "_-")[:80] or "unknown"
        return f"YouTube token endpoint failed (HTTP {status}, error={safe})."
    return f"YouTube token endpoint failed (HTTP {status})."


def _sync_issue(body: str | None) -> None:
    if os.environ.get("DRY") or not os.environ.get("GITHUB_REPOSITORY"):
        return
    try:
        out = subprocess.run(
            ["gh", "issue", "list", "--label", "token-health", "--state", "open",
             "--limit", "20", "--json", "number,title"],
            check=True, capture_output=True, text=True,
        ).stdout
        open_issues = {i["title"]: i["number"] for i in json.loads(out)}
    except Exception as e:
        print(f"warn: could not list issues ({type(e).__name__})")
        return
    num = open_issues.get(ISSUE_TITLE)
    if body:
        subprocess.run(["gh", "label", "create", "token-health", "--force", "--color", "d73a4a"],
                       capture_output=True)
        if num:
            subprocess.run(["gh", "issue", "comment", str(num), "--body", body], check=False)
        else:
            subprocess.run(["gh", "issue", "create", "--label", "token-health",
                            "--title", ISSUE_TITLE, "--body", body], check=False)
    elif num:
        subprocess.run(["gh", "issue", "close", str(num), "--comment",
                        "Resolved (token health check passed)."], check=False)


def main() -> int:
    problems: list[str] = []
    now = datetime.now(KST)

    threads = (os.environ.get("THREADS_ACCESS_TOKEN") or "").strip()
    _mask(threads)
    if not threads:
        problems.append("THREADS_ACCESS_TOKEN secret is empty.")
    else:
        msg = check_threads(threads, now)
        if msg:
            problems.append(msg)

    client_raw = (os.environ.get("YOUTUBE_CLIENT_SECRET_JSON") or "").strip()
    refresh = (os.environ.get("YOUTUBE_REFRESH_TOKEN") or "").strip()
    token_json = (os.environ.get("YOUTUBE_TOKEN_JSON") or "").strip()
    _mask(client_raw)
    _mask(refresh)
    _mask(token_json)
    if token_json and not refresh:
        try:
            data = json.loads(token_json)
            refresh = (data.get("refresh_token") or "").strip()
            _mask(refresh)
        except Exception:
            problems.append("YOUTUBE_TOKEN_JSON is not valid JSON.")
    if client_raw or refresh:
        if not client_raw or not refresh:
            problems.append("YouTube check needs both YOUTUBE_CLIENT_SECRET_JSON and a refresh token.")
        else:
            try:
                client_id, client_secret = client_from_json(client_raw)
            except Exception:
                client_id, client_secret = "", ""
            _mask(client_id)
            _mask(client_secret)
            if not client_id or not client_secret:
                problems.append("YOUTUBE_CLIENT_SECRET_JSON is missing client_id or client_secret.")
            else:
                msg = check_youtube(client_id, client_secret, refresh)
                if msg:
                    problems.append(msg)
    else:
        print("skip: no YouTube secrets set")

    if problems:
        body = "\n".join(f"- {p}" for p in problems)
        for p in problems:
            print(f"::error::{p}")
        _sync_issue(body)
        return 1
    _sync_issue(None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
