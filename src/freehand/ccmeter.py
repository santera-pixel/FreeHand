"""Command Code: what the plan has left, and what this conversation is doing with it.

A plan. Command Code answers account endpoints under /v1 with the same key the conversation uses: whoami (the
organization scope), usage/summary (spend in the billing period), billing/credits (five-hour and weekly windows,
credit balance) and billing/subscriptions (the plan). They are fetched together; each may fail alone and the report
keeps the failure instead of inventing a number. Read at most every 30 seconds, because the page may be open all day.

A conversation. Freehand already writes down every model call: .state/meta.json holds the running totals and
log/journal.jsonl holds one line per call with its tokens and its latency. Throughput and cache hit are computed from
those lines -- output tokens over latency, and the share of input the provider reported as cached -- and nothing here
is guessed when a field is missing.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from freehand import __version__, connections, session
from freehand.runtime import providers

HOST = "api.commandcode.ai"       # the address whose account endpoints are read; any port or /v1 suffix is ignored
TIMEOUT_S = 8
CACHE_S = 90                       # the page polls every few seconds; the account is read at most this often
FIVE_H, WEEK = 300, 10080         # minutes: the two windows /billing/credits reports
DASHBOARD = "https://commandcode.ai/profile"

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_lock = threading.Lock()
_journal: dict[str, tuple[float, int, list[dict[str, Any]]]] = {}   # session directory -> (mtime, size, calls kept)


def base_of(api_base: str | None) -> str:
    """The service's origin from an API base: https://api.commandcode.ai/provider/v1 -> https://api.commandcode.ai."""
    parts = urlsplit(str(api_base or ""))
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""


def is_commandcode(config: dict[str, Any] | None) -> bool:
    """Whether a session config is spoken to Command Code itself (a mirror or a gateway is somebody else's)."""
    config = config or {}
    return bool(not config.get("gateway") and base_of(config.get("api_base")).endswith(HOST))


def key_of(config: dict[str, Any] | None = None) -> str | None:
    """The key that config signs with, else the one saved under Command Code's own name."""
    env = (config or {}).get("api_key_env")
    return (providers.api_key(env) if env else None) or providers.api_key("COMMANDCODE_API_KEY")


def current() -> dict[str, Any] | None:
    """The saved connection this conversation runs on when it is Command Code, with its key. Never returns the key
    to a caller that would show it: only `plan()` uses it, and only in a request header."""
    try:
        data = connections.materialize(session.read_settings())
    except Exception:  # noqa: BLE001  unreadable settings: no account to read then
        return None
    cid = data.get("active_connection")
    config = (data.get("connections", {}).get(cid) or {}).get("config") or data
    if not is_commandcode(config):
        return None
    key = key_of(config)
    return {"config": config, "key": key, "id": cid} if key else None


# ---- the plan --------------------------------------------------------------------------------------------------------- #
def _get(url: str, key: str) -> tuple[Any, str]:
    """One account endpoint: its JSON, or why it could not be read."""
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": f"freehand/{__version__}"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            return json.loads(response.read() or b"{}"), ""
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()[:300].decode("utf-8", "replace").strip()
        except Exception:  # noqa: BLE001
            body = ""
        return None, f"HTTP {exc.code}" + (f": {body}" if body else "")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, str(getattr(exc, "reason", exc))[:200]
    except ValueError:
        return None, "the answer was not JSON"


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _ms(value: Any) -> float | None:
    """A timestamp in seconds, from seconds, milliseconds or an ISO string written in UTC."""
    if isinstance(value, str) and value:
        try:
            return time.mktime(time.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        except ValueError:
            return None
    n = _number(value)
    return n / 1000 if n and n > 1e11 else (n or None)


PLAN_NAMES = {"individual-goat": "Goat", "individual-pro": "Pro", "individual-starter": "Starter"}


def plan_name(plan_id: Any) -> str:
    """"individual-goat" is written Goat on the website; an unknown id is shown as it is, not dressed up."""
    if not isinstance(plan_id, str) or not plan_id:
        return ""
    return PLAN_NAMES.get(plan_id) or plan_id.removeprefix("individual-").replace("-", " ").title()


def plan(key: str) -> dict[str, Any]:
    """Every account endpoint, together, in one shape the page can draw."""
    origin = f"https://{HOST}"
    whoami, whoami_err = _get(f"{origin}/v1/whoami", key)
    org = whoami.get("org") if isinstance(whoami, dict) else None
    org_id = org.get("id") if isinstance(org, dict) else None
    scope = f"?orgId={org_id}" if isinstance(org_id, str) and org_id else ""
    summary, summary_err = _get(f"{origin}/v1/usage/summary{scope}", key)
    credits, credits_err = _get(f"{origin}/v1/billing/credits{scope}", key)
    sub, sub_err = _get(f"{origin}/v1/billing/subscriptions{scope}", key)
    if not any(isinstance(x, dict) for x in (summary, credits, sub)):
        detail = summary_err or credits_err or sub_err or whoami_err or "no answer"
        return {"state": "signed_out" if detail.startswith("HTTP 401") else "error", "detail": detail,
                "checked": time.time()}

    windows: list[dict[str, Any]] = []
    limits = (credits or {}).get("windowLimits") or {}
    for wid, minutes in (("fiveHour", FIVE_H), ("weekly", WEEK)):
        block = limits.get(wid)
        if not isinstance(block, dict):
            continue                      # a window that was never reported is not a window with no cap
        used, cap = _number(block.get("used")) or 0.0, _number(block.get("cap")) or 0.0
        reset = _number(block.get("resetAt"))
        windows.append({
            "id": wid, "minutes": minutes, "used": round(used, 4), "cap": round(cap, 4),
            "used_percent": round(min(100.0, 100 * used / cap), 2) if cap > 0 else 0.0,
            "resets_at": reset / 1000 if reset and reset > 1e11 else reset or None,
            "exceeded": bool(block.get("exceeded")),
        })

    money, spend = (credits or {}).get("credits") or {}, summary or {}
    subscription = (sub or {}).get("data") or {}
    user, org_user = (whoami or {}).get("user") or {}, (whoami or {}).get("org") or {}
    return {
        "state": "ok",
        "account": {"id": user.get("id") or "", "name": user.get("name") or "", "user": user.get("userName") or "",
                    "org": org_user.get("name") or ""},
        "plan": {"id": subscription.get("planId") or "", "name": plan_name(subscription.get("planId")),
                 "status": subscription.get("status") or "",
                 "period_start": _ms(subscription.get("currentPeriodStart")),
                 "period_end": _ms(subscription.get("currentPeriodEnd")),
                 "cancel_at_period_end": bool(subscription.get("cancelAtPeriodEnd"))},
        "credits": {"monthly": _number(money.get("monthlyCredits")), "purchased": _number(money.get("purchasedCredits")),
                    "free": _number(money.get("freeCredits")), "threshold": _number(money.get("creditThreshold"))},
        "spend": {"cost": _number(spend.get("totalCost")), "credits": _number(spend.get("totalCredits")),
                  "in": _number(spend.get("totalTokensIn")), "out": _number(spend.get("totalTokensOut")),
                  "calls": _number(spend.get("totalCount")), "success": _number(spend.get("successRate")),
                  "start": spend.get("periodStart") or "", "basis": spend.get("periodBasis") or ""},
        "windows": windows,
        "failures": [f"{name}: {err}" for name, err in (
            ("whoami", whoami_err), ("usage", summary_err), ("credits", credits_err),
            ("subscriptions", sub_err)) if err],
        "checked": time.time(),
    }


def report(fresh: bool = False) -> dict[str, Any]:
    """The plan as the service reports it, cached for half a minute. Not Command Code: a state that says so."""
    found = current()
    if not found:
        return {"state": "missing", "detail": "This conversation is not on Command Code."}
    ident = f"{found['id']}:{found['config'].get('api_base') or ''}"
    now = time.time()
    with _lock:
        hit = _cache.get(ident)
        if hit and not fresh and now - hit[0] < CACHE_S:
            return hit[1]
    value = plan(found["key"])
    with _lock:
        _cache[ident] = (now, value)
    return value


def limits() -> dict[str, Any]:
    """The same facts in the shape the header's quota ring reads (see freehand/limits.py)."""
    found = current()
    if not found:
        return {"state": "missing", "service": "Command Code", "detail": "This conversation is not on Command Code."}
    got = report()
    base = {"source": "Command Code", "service": "Command Code", "manage": DASHBOARD}
    if got.get("state") != "ok":
        return {**base, **got}
    # everything the sidebar card shows: the plan, its windows against their caps, credits and the period's spend
    return {**base, "state": "ok", "plan": got["plan"]["name"], "checked": got["checked"],
            "windows": [{k: w[k] for k in ("id", "minutes", "used_percent", "resets_at", "used", "cap")}
                        for w in got["windows"]],
            "credits": got["credits"], "spend": got["spend"],
            "period_end": got["plan"]["period_end"], "cancel_at_period_end": got["plan"]["cancel_at_period_end"],
            "failures": got["failures"], "account": got["account"]}


# ---- the conversation ------------------------------------------------------------------------------------------------- #
def _calls(path: Path, since: int = 0) -> list[dict[str, Any]]:
    """The model_call lines of a journal, from byte *since* on. A half-written last line is skipped, never fatal."""
    rows: list[dict[str, Any]] = []
    try:
        with open(path, "rb") as stream:
            stream.seek(since)
            for raw in stream:
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("kind") == "model_call":
                    rows.append(row)
    except OSError:
        return []
    return rows


def calls(directory: Path) -> list[dict[str, Any]]:
    """Every model call of a session; only the part appended since the last read is parsed again."""
    path = directory / "log" / "journal.jsonl"
    try:
        st = path.stat()
    except OSError:
        return []
    hit = _journal.get(str(directory))
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    rows, since = (list(hit[2]), hit[1]) if hit and st.st_size > hit[1] else ([], 0)
    rows.extend(_calls(path, since))
    _journal[str(directory)] = (st.st_mtime, st.st_size, rows)
    return rows


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def session_usage(sid: str) -> dict[str, Any] | None:
    """What one conversation used, how fast its last calls went, and how much of it the cache served."""
    if not sid:
        return None
    directory = session.find(sid)
    if directory is None:
        return None
    meta, cfg = _read_json(directory / ".state" / "meta.json"), _read_json(directory / "config.json")
    rows = calls(directory)
    shots: list[dict[str, Any]] = []
    for row in rows[-40:]:
        out = _number(row.get("output_tokens")) or 0.0
        latency = _number(row.get("latency_s")) or 0.0
        if out > 0 and latency > 0:                     # a call that wrote nothing has no speed to report
            shots.append({"t": _number(row.get("ts")) or 0.0, "tok_s": round(out / latency, 1), "output": int(out),
                          "latency": round(latency, 2), "in": int(_number(row.get("input_tokens")) or 0),
                          "cached": int(_number(row.get("cached_tokens")) or 0),
                          "reasoning": int(_number(row.get("reasoning_tokens")) or 0),
                          "model": str(row.get("model") or ""), "turn": int(_number(row.get("turn")) or 0)})
    total_in = int(_number(meta.get("input_tokens")) or 0)
    cached = int(_number(meta.get("cached_tokens")) or 0)
    written = int(_number(meta.get("cache_write_tokens")) or 0)
    spent_s = sum(s["latency"] for s in shots)
    last = shots[-1] if shots else {}
    return {
        "id": directory.name,
        "calls": shots,
        "totals": {
            "calls": int(_number(meta.get("model_calls")) or len(rows)),
            "in": total_in, "cached": cached, "written": written, "plain": max(total_in - cached - written, 0),
            "out": int(_number(meta.get("output_tokens")) or 0),
            "reasoning": int(_number(meta.get("reasoning_tokens")) or 0),
            "cost": round(_number(meta.get("cost_usd")) or 0.0, 6), "cost_known": bool(meta.get("cost_known", True)),
            "cache_hit": round(100 * cached / total_in, 1) if total_in else 0.0,
            "tok_s": round(sum(s["output"] for s in shots) / spent_s, 1) if spent_s > 0 else 0.0,
            "last_tok_s": last.get("tok_s", 0.0), "last_out": last.get("output", 0),
            "last_latency": last.get("latency", 0.0), "last_cache_hit": 0.0,
            "context": int(_number(meta.get("last_context_tokens")) or 0),
            "latency_s": _number(meta.get("model_latency_s")) or 0.0,
        },
        "recent": [{k: s[k] for k in ("tok_s", "output", "latency", "cached", "in", "turn")} for s in shots[-24:]],
        "status": str(meta.get("status") or ""), "elapsed_s": _number(meta.get("elapsed_s")) or 0.0,
        "turn": int(_number(meta.get("turn")) or 0),
        "model": str(cfg.get("model") or ""),
        "on": is_commandcode(cfg),
        "cwd": str((_read_json(directory / "session.json").get("cwd")) or ""),
    }


def breakdown(sid: str) -> dict[str, Any]:
    """One conversation's tokens as the right panel shows them: input (of which cached), output (of which thinking),
    the total, and the blended figures -- cost per million tokens in and out, and the share of all tokens cached."""
    usage = session_usage(sid)
    if usage is None:
        return {"state": "missing", "detail": "No conversation is open."}
    t, cfg = usage["totals"], usage
    rows = calls(session.find(sid)) if sid else []
    total = t["in"] + t["out"]
    priced = sum(int(_number(r.get("input_tokens")) or 0) for r in rows)
    priced_cached = sum(int(_number(r.get("cached_tokens")) or 0) for r in rows)
    return {
        "state": "ok",
        "on": usage["on"], "model": cfg["model"], "turn": cfg["turn"], "status": cfg["status"],
        "in": t["in"], "cached": t["cached"], "written": t["written"], "plain": t["plain"],
        "out": t["out"], "thinking": t["reasoning"], "total": total,
        "cache_hit": t["cache_hit"], "blended_cache": round(100 * t["cached"] / total, 1) if total else 0.0,
        "cost": t["cost"], "cost_known": t["cost_known"],
        "per_million": round(t["cost"] / total * 1e6, 4) if total and t["cost_known"] else None,
        "cost_in": round(t["cost"] * (t["in"] / total), 6) if total else 0.0,
        "cost_out": round(t["cost"] * (t["out"] / total), 6) if total else 0.0,
        "context": t["context"], "calls": t["calls"],
        "session_cache": round(100 * priced_cached / priced, 1) if priced else 0.0,
        "calls_detail": [{k: s[k] for k in ("turn", "in", "cached", "output", "reasoning", "latency", "tok_s")}
                          for s in usage["calls"]],
    }


def status(sid: str = "", fresh: bool = False) -> dict[str, Any]:
    """One answer for the bar: the plan, and the conversation's own numbers. A conversation whose own config is not
    Command Code (an older one, or another service's) draws nothing even while the saved connection is Command Code."""
    usage = session_usage(sid)
    connected = current() is not None and (usage is None or bool(usage["on"]))
    return {"connected": connected, "plan": report(fresh) if connected else {"state": "missing"},
            "session": usage if connected else None, "at": time.time()}
