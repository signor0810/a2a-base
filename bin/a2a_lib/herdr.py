"""Herdr CLI wrapper and doorbell helpers.

This module is the ONLY place in the engine that invokes the `herdr` CLI.
"""
import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

from a2a_lib.store import CFG, LOGS, STATE, atomic_write_text, get_log_run, journal, locked, now

TRUST_DETECT = re.compile("|".join(map(re.escape, CFG["trust_dialog"]["detect"])), re.I)
TRUST_ACCEPT = re.compile("|".join(map(re.escape, CFG["trust_dialog"]["accept"])), re.I)
OPTION = re.compile(r"^\s*(❯|>)?\s*(\d+\.\s*)?(Yes|No)\b", re.I)
RING_MIN_INTERVAL_S = 1.5


def herdr(*args):
    """Run one herdr command. Every call is logged to logs/ and to the run's herdr.log."""
    if os.environ.get("A2A_DRY_HERDR") == "1":
        return False, "dry-run"
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True, encoding="utf-8",
                           timeout=CFG.get("herdr_timeout_s", 30))
        rc, out = p.returncode, (p.stdout or p.stderr or "").strip()
    except FileNotFoundError:
        rc, out = 127, "herdr not found in PATH"
    except subprocess.TimeoutExpired:
        rc, out = 124, "herdr timeout"
    shown = " ".join(a if len(a) < 160 else a[:157] + "..." for a in args)
    line = f"{now()} rc={rc} herdr {shown}\n    -> {out[:240]!r}\n"
    LOGS.mkdir(exist_ok=True)
    with (LOGS / f"herdr-{datetime.now():%Y%m%d}.log").open("a", encoding="utf-8") as f:
        f.write(line)
    log_run = get_log_run()
    if log_run:
        with (log_run / "herdr.log").open("a", encoding="utf-8") as f:
            f.write(line)
    try:
        data = json.loads(out) if out else {}
    except json.JSONDecodeError:
        data = out
    return rc == 0, data


def notify(title, body):
    herdr("notification", "show", title, "--body", body, "--sound", "request")


def agent_info(target):
    ok, res = herdr("agent", "get", target)
    try:
        return res["result"]["agent"] if ok else None
    except (KeyError, TypeError):
        return None


def agent_gone(target):
    """True only when Herdr answered and said the agent does not exist (not on timeout or other errors)."""
    ok, res = herdr("agent", "get", target)
    if ok:
        return False
    return isinstance(res, dict) and (res.get("error") or {}).get("code") in ("agent_not_found", "pane_not_found")


def agent_state(target):
    info = agent_info(target)
    return info["agent_status"] if info else None


def agent_in_pane(pane):
    ok, res = herdr("agent", "list")
    if not ok:
        return None
    for ag in res["result"]["agents"]:
        if ag["pane_id"] == pane:
            return ag
    return None


def live_panes():
    """Set of live pane ids, or None when Herdr could not be asked (timeout, restart, changed JSON).
    None must never be read as "no panes": callers skip pane-gone decisions for that tick."""
    ok, res = herdr("pane", "list")
    if not ok:
        return None
    try:
        return {p["pane_id"] for p in res["result"]["panes"]}
    except (KeyError, TypeError):
        return None


def screen(pane, lines=40):
    ok, res = herdr("pane", "read", pane, "--source", "visible", "--lines", str(lines))
    return res if ok and isinstance(res, str) else ""


def accept_trust(pane):
    opts = [l for l in screen(pane).splitlines() if OPTION.match(l)]
    cur = next((i for i, l in enumerate(opts) if OPTION.match(l).group(1)), None)
    tgt = next((i for i, l in enumerate(opts) if TRUST_ACCEPT.search(l)), None)
    if cur is None or tgt is None:
        return False
    key = "down" if tgt > cur else "up"
    for _ in range(abs(tgt - cur)):
        herdr("pane", "send-keys", pane, key)
        time.sleep(0.3)
    herdr("pane", "send-keys", pane, "enter")
    return True


def wait_ready(pane, timeout_s, run=None):
    deadline, accepted, last = time.time() + timeout_s, 0, "no_agent"
    while time.time() < deadline:
        ag = agent_in_pane(pane)
        if ag:
            last = ag["agent_status"]
            if TRUST_DETECT.search(screen(pane)) and accepted < 2:
                if accept_trust(pane):
                    accepted += 1
                    if run:
                        journal(run, "[a2a] 自動接受工作區信任對話框（角色工作區預設核准）")
                    time.sleep(2)
                    continue
            if last in ("idle", "done"):
                return "ready"
            if last == "blocked":
                return "blocked"
        time.sleep(1)
    return f"timeout:{last}"


def prompt_confirmed(target, text, wait_s=8):
    ok, res = herdr("agent", "prompt", target, text)
    if not ok:
        return ok, res
    for _ in range(2):
        end = time.time() + wait_s
        while time.time() < end:
            if agent_state(target) in ("working", "blocked"):
                return True, res
            time.sleep(1)
        herdr("agent", "send-keys", target, "enter")
    st = agent_state(target)
    return st in ("working", "blocked", "done"), f"agent did not start working (state={st})"


def _resolve_pane_id(target):
    """Normalize target (pane_id or agent_name) to canonical pane_id before taking ring lock."""
    if not target:
        return None
    if ":" in str(target):
        return str(target)
    info = agent_info(target)
    return info.get("pane_id") if info else None


def _safe_pane_name(pane_id):
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(pane_id))


def _confirm_after_ring(target, initial_res, last_file, sent_stamp, wait_s=8):
    """Outside lock: verify an idle target started working; press Enter only if nobody else rang."""
    for _ in range(2):
        end = time.time() + wait_s
        while time.time() < end:
            if agent_state(target) in ("working", "blocked"):
                return True, initial_res
            time.sleep(1)
        if last_file.exists():
            try:
                if last_file.read_text(encoding="utf-8").strip() != sent_stamp:
                    return True, initial_res
            except OSError:
                pass
        herdr("agent", "send-keys", target, "enter")
    st = agent_state(target)
    return st in ("working", "blocked", "done"), f"agent did not start working (state={st})"


def ring(target, text):
    """Doorbell. Never raises on a busy ring lock: a timeout is a failed delivery (caller queues it as pending)."""
    try:
        return _ring(target, text)
    except TimeoutError as e:
        return False, f"ring lock timeout: {e}"


def _ring(target, text):
    """Doorbell with per-pane lock, 1.5s throttle inside lock, and confirmation outside lock."""
    if os.environ.get("A2A_NO_RING") == "1":
        return False, "ring disabled"
    if not target:
        return False, "no target"
    pane_id = _resolve_pane_id(target)
    if not pane_id:
        return False, "target has no live agent"

    ring_dir = STATE / "ring"
    ring_dir.mkdir(parents=True, exist_ok=True)
    ring_base = ring_dir / _safe_pane_name(pane_id)
    last_file = ring_dir / f"{_safe_pane_name(pane_id)}.last"

    st = None
    ok = False
    res = None
    sent_stamp = ""
    with locked(ring_base, timeout=30.0, stale=30.0):
        st = agent_state(target)
        if st is None:
            return False, "target has no live agent"
        if st == "blocked":
            return False, "target is blocked on a dialog"
        if last_file.exists():
            try:
                last_ts = float(last_file.read_text(encoding="utf-8").strip())
                wait = RING_MIN_INTERVAL_S - (time.time() - last_ts)
                if wait > 0:
                    time.sleep(wait)
            except (OSError, ValueError):
                pass
        ok, res = herdr("agent", "prompt", target, text)
        sent_stamp = repr(time.time())
        atomic_write_text(last_file, sent_stamp)

    if not ok:
        return False, res
    if st == "working":
        return True, res
    return _confirm_after_ring(target, res, last_file, sent_stamp)
