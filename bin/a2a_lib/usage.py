"""Token usage from agent session transcripts (a2a usage; recorded into meta.json at close).

Supported sources (2026-12-07):
  claude   : Claude Code transcript .jsonl  — assistant lines carry message.usage
  agy      : brain/<conversation>/.system_generated/logs/transcript_full.jsonl — PLANNER_RESPONSE lines
  opencode : `opencode session export` JSON — messages[].info.tokens
  cursor   : no token data in its chat store → reported as unsupported
Field meaning (same across agents):
  input        new input tokens not served from cache (claude: input_tokens; agy: input_tokens)
  cache_create tokens written to cache (claude; opencode cache.write). agy does not report it -> None, shown as "—"
               (V5: never 0, so "not reported" is not mistaken for "zero")
  cache_read   tokens read from cache
  output       generated tokens (agy/opencode include thinking)
  peak_context largest single-call context = input + cache_create + cache_read
A total that mixes agents (a retry on another CLI) carries mixed_agents=True; compare per agent, not that total.
"""
import json
from pathlib import Path

FIELDS = ("calls", "input", "cache_create", "cache_read", "output")


def empty():
    return {"calls": 0, "input": 0, "cache_create": 0, "cache_read": 0, "output": 0, "peak_context": 0, "models": []}


def _add_call(s, model, inp, cc, cr, out):
    s["calls"] += 1
    s["input"] += inp
    s["cache_create"] += cc
    s["cache_read"] += cr
    s["output"] += out
    s["peak_context"] = max(s["peak_context"], inp + cc + cr)
    if model and model not in s["models"]:
        s["models"].append(model)


def _iter_jsonl(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue


def parse_claude(path):
    s, seen = empty(), set()
    for d in _iter_jsonl(path):
        if d.get("type") != "assistant":
            continue
        msg = d.get("message") or {}
        u = msg.get("usage")
        if not u:
            continue
        key = (msg.get("id"), d.get("requestId"))
        if key != (None, None):
            if key in seen:  # Claude Code writes one line per content block, all with the same usage
                continue
            seen.add(key)
        if msg.get("model") == "<synthetic>":
            continue
        _add_call(s, msg.get("model"), u.get("input_tokens") or 0, u.get("cache_creation_input_tokens") or 0,
                  u.get("cache_read_input_tokens") or 0, u.get("output_tokens") or 0)
    return s


def parse_agy(path):
    s = empty()
    for d in _iter_jsonl(path):
        if d.get("type") != "PLANNER_RESPONSE" or "input_tokens" not in d:
            continue
        _add_call(s, d.get("model"), d.get("input_tokens") or 0, 0, d.get("cache_read_tokens") or 0,
                  d.get("output_tokens") or 0)
    s["cache_create"] = None  # agy has no cache-write count
    s["not_reported"] = ["cache_create"]
    return s


def parse_opencode(path):
    s = empty()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
    except ValueError:
        return s
    for m in data.get("messages") or []:
        info = m.get("info") or m
        t = info.get("tokens")
        if info.get("role") != "assistant" or not t:
            continue
        c = t.get("cache") or {}
        _add_call(s, info.get("modelID"), t.get("input") or 0, c.get("write") or 0, c.get("read") or 0,
                  (t.get("output") or 0) + (t.get("reasoning") or 0))
    return s


def detect(path):
    p = Path(path)
    if p.suffix == ".json":
        return "opencode"
    for d in _iter_jsonl(p):
        if d.get("type") == "PLANNER_RESPONSE" or "step_index" in d:
            return "agy"
        if d.get("type") in ("assistant", "user", "summary") or "sessionId" in d:
            return "claude"
    return None


PARSERS = {"claude": parse_claude, "agy": parse_agy, "opencode": parse_opencode}


def parse_file(path, kind=None):
    kind = kind or detect(path)
    if kind not in PARSERS:
        return None, kind
    s = PARSERS[kind](path)
    s["source"] = Path(path).as_posix()
    s["kind"] = kind
    return s, kind


def merge(a, b):
    out = dict(a)
    for k in FIELDS:
        va, vb = a.get(k), b.get(k)
        out[k] = None if va is None and vb is None else (va or 0) + (vb or 0)
    nr = list(dict.fromkeys((a.get("not_reported") or []) + (b.get("not_reported") or [])))
    if nr:
        out["not_reported"] = nr  # some part of this sum did not report these fields
    out["peak_context"] = max(a.get("peak_context", 0), b.get("peak_context", 0))
    out["models"] = list(dict.fromkeys((a.get("models") or []) + (b.get("models") or [])))
    return out


def attempt_source(att, run_dir):
    """Best transcript for one attempt: the collected copy in <run>/sessions, else the agent's live file."""
    from a2a_lib.adapters import get_adapter
    try:
        ad = get_adapter(att["agent"])
    except SystemExit:
        return None
    return ad.usage_source(att, Path(run_dir))


def run_usage(run_dir, meta):
    """{'total': {...}, 'attempts': [...]} for a worker run; None for runs without an agent session."""
    atts = []
    total = None
    for att in meta.get("attempts") or []:
        row = {"n": att.get("n"), "agent": att.get("agent"), "model": att.get("model")}
        src = attempt_source(att, run_dir)
        if not src:
            row["status"] = "unsupported" if att.get("agent") == "cursor" else "no transcript"
        else:
            s, kind = parse_file(src, att.get("agent") if att.get("agent") in PARSERS else None)
            if s is None:
                row["status"] = f"cannot parse ({kind})"
            else:
                row.update(s)
                row["status"] = "ok"
                total = merge(total, s) if total else {k: v for k, v in s.items() if k not in ("kind", "source")}
        atts.append(row)
    if not atts:
        return None
    agents = sorted({x["agent"] for x in atts if x.get("status") == "ok" and x.get("agent")})
    if total is not None and len(agents) > 1:
        total["mixed_agents"] = True  # token meaning differs per CLI: compare attempts, not this sum
        total["agents"] = agents
    return {"total": total, "attempts": atts}


def _n(s, k, w):
    v = s.get(k)
    if v is None:
        return f"{'—':>{w}}"
    star = "*" if k in (s.get("not_reported") or []) else ""
    return f"{format(v, ',') + star:>{w}}"


def fmt_row(label, s):
    if not s:
        return f"{label:<44} —"
    tail = "  (mixed agents)" if s.get("mixed_agents") else ""
    return (f"{label:<44} {s['calls']:>5} {_n(s, 'input', 10)} {_n(s, 'cache_create', 10)} {_n(s, 'cache_read', 12)} "
            f"{_n(s, 'output', 9)} {s['peak_context']:>9,}{tail}")


LEGEND = "— = not reported by that CLI; * = partial sum (some rows did not report it); (mixed agents) = do not compare this total"


HEADER = f"{'':<44} {'calls':>5} {'input':>10} {'cache_cr':>10} {'cache_read':>12} {'output':>9} {'peak_ctx':>9}"
