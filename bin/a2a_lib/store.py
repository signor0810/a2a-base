"""Core storage, config, locking, atomic writes, registry, role metadata, team lookup, and run helpers."""
import contextlib
import ctypes
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml

BIN_DIR = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ.get("A2A_ROOT") or BIN_DIR.parent)
CFG = yaml.safe_load((ROOT / "a2a.config.yaml").read_text(encoding="utf-8"))
REGISTRY = ROOT / "registry.yaml"
ENGINE_SKILLS = ROOT / "skills"          # engine-provided skills (C: the a2a caller manual)
STATE = ROOT / "state"
LOGS = ROOT / "logs"
CLI = (BIN_DIR / "a2a.py").as_posix()
# Interpreter written into BOOT.md for workers: vars.python if set, else the one running a2a now.
# (A bare "python3" breaks on machines whose system python lacks PyYAML or is too old.)
PY = Path(str((CFG.get("vars") or {}).get("python") or sys.executable)).as_posix()
TOOL = f"{PY} {CLI}"


def default_local_dir(*parts):
    """Fallback for unset path keys: D:/... on the Windows dev box (old behaviour), ~/a2a/... elsewhere."""
    base = Path("D:/") if os.name == "nt" else Path.home() / "a2a"
    return (base.joinpath(*parts)).as_posix()

REPLY_STATUS = {
    "result": "done",
    "question": "waiting_caller",
    "progress": "working",
    "needs_human": "needs_human",
    "failed": "failed",
}
SEND_TYPES = ["task", "answer", "feedback"]
ACTIVE = {"starting", "working", "waiting_caller", "waiting_child", "needs_human", "stalled"}
TEAM_FILE = "a2a_team.yaml"
ASSETS_DIR = "assets"

_log_run = None
_HOST = socket.gethostname()


def get_log_run():
    return _log_run


def set_log_run(run):
    global _log_run
    _log_run = run


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def die(msg, code=2):
    print(f"a2a: {msg}", file=sys.stderr)
    sys.exit(code)


def fill(template, sub):
    return re.sub(r"\{(\w+)\}", lambda m: str(sub.get(m.group(1), m.group(0))), template)


def _pid_alive(pid):
    """Cross-platform process liveness check without using os.kill(pid, 0) on Windows."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        ERROR_INVALID_PARAMETER = 87
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            if err == ERROR_ACCESS_DENIED:
                return True
            if err == ERROR_INVALID_PARAMETER:
                return False
            return True
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


@contextlib.contextmanager
def locked(path, timeout=3.0, stale=10.0):
    """Acquire <path>.lock via O_CREAT|O_EXCL with Windows-safe stale lock recovery."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(str(target) + ".lock")
    deadline = time.monotonic() + timeout
    token = os.urandom(8).hex()  # release only a lock that is still ours (it may have been taken over as stale)
    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                payload = json.dumps({"pid": os.getpid(), "host": _HOST, "ts": time.time(), "token": token}).encode("utf-8")
                os.write(fd, payload)
            finally:
                os.close(fd)
            break
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)
            continue
        except FileExistsError:
            is_stale = False
            try:
                st = lock_path.stat()
                age = time.time() - st.st_mtime
                if age > stale:
                    raw = lock_path.read_text(encoding="utf-8")
                    try:
                        info = json.loads(raw)
                    except (json.JSONDecodeError, ValueError):
                        info = None
                    if not isinstance(info, dict):
                        is_stale = True
                    else:
                        if info.get("host") == _HOST:
                            is_stale = not _pid_alive(info.get("pid"))
                        else:  # another machine on shared storage: its pid cannot be checked here
                            is_stale = age > max(stale * 30, 300)
            except FileNotFoundError:
                continue
            except OSError:
                pass
            if is_stale:
                stale_tmp = lock_path.with_name(f"{lock_path.name}.stale.{os.getpid()}.{os.urandom(3).hex()}")
                try:
                    os.replace(lock_path, stale_tmp)
                    stale_tmp.unlink(missing_ok=True)
                    continue
                except OSError:
                    pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out waiting for lock: {lock_path}")
            time.sleep(0.02)
    try:
        yield
    finally:
        for attempt in range(5):
            try:
                try:
                    mine = json.loads(lock_path.read_text(encoding="utf-8")).get("token") == token
                except (OSError, ValueError, AttributeError):
                    mine = True  # unreadable/missing: old behaviour (missing_ok covers a gone file)
                if mine:
                    lock_path.unlink(missing_ok=True)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02)


def atomic_write_text(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.tmp.{os.getpid()}.{os.urandom(3).hex()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        for attempt in range(3):
            try:
                os.replace(tmp, p)
                return
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.05)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def atomic_write_json(path, data):
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def write_json(path, data):
    atomic_write_json(path, data)


def load_meta(run):
    f = Path(run) / "meta.json"
    if not f.exists():
        die(f"not a run directory: {run}")
    for attempt in range(5):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.02)


def _save_meta(run, meta):
    meta["updated"] = now()
    atomic_write_json(Path(run) / "meta.json", meta)


def update_meta(run, fn):
    """Read-modify-write meta.json under per-run lock. Never do slow I/O inside fn."""
    run = Path(run)
    with locked(run / "meta.json"):
        meta = load_meta(run)
        fn(meta)
        _save_meta(run, meta)
        return meta


def init_meta(run, meta, initial_msg=None):
    """Initialize a brand-new run's meta.json (and optional task message) atomically under lock."""
    run = Path(run)
    with locked(run / "meta.json"):
        if initial_msg is not None:
            direction, mtype, body, delivered = initial_msg
            add_message_locked(run, meta, direction, mtype, body, delivered=delivered)
        _save_meta(run, meta)
        return meta


def journal(run, line):
    f = Path(run) / "journal.md"
    sep = "" if not f.exists() or f.read_text(encoding="utf-8").endswith("\n") else "\n"
    with f.open("a", encoding="utf-8") as fh:
        fh.write(f"{sep}- {now()} {line}\n")


def body_from(a):
    if getattr(a, "file", None):
        return Path(a.file).read_text(encoding="utf-8")
    if getattr(a, "text", None):
        return a.text
    die("give --text or --file")


def registry():
    return yaml.safe_load(REGISTRY.read_text(encoding="utf-8")) or {}


def roles_root():
    return (REGISTRY.parent / registry().get("roles_root", "../roles")).resolve()


def role_pkg(role):
    """Path of a role package. The engine knows roles only through registry.yaml."""
    rel = (registry().get("roles") or {}).get(role)
    if not rel:
        die(f"role '{role}' is not registered in {REGISTRY.name} (create one with: a2a new-role {role})")
    return (REGISTRY.parent / rel).resolve()


def role_cfg(role):
    f = role_pkg(role) / "role.yaml"
    if not f.exists():
        die(f"role package of '{role}' has no role.yaml: {f}")
    return yaml.safe_load(f.read_text(encoding="utf-8"))


def register_role(name, dest):
    rel = os.path.relpath(dest, REGISTRY.parent).replace(os.sep, "/") if dest.drive == REGISTRY.parent.drive else ""
    if not rel or rel.startswith(".."):
        rel = dest.as_posix()
    with locked(REGISTRY):
        with REGISTRY.open("a", encoding="utf-8") as f:
            f.write(f"  {name}: {rel}\n")
    return rel


def git(pkg, *args):
    p = subprocess.run(["git", "-C", str(pkg), *args], capture_output=True, text=True, encoding="utf-8")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def pkg_state(pkg):
    """(short sha or None, porcelain status text) of a role package repo."""
    rc, sha = git(pkg, "rev-parse", "--short", "HEAD")
    _, st = git(pkg, "status", "--porcelain")
    return (sha.strip() if rc == 0 else None), st.strip()


def parse_var_args(raw_list):
    """Parse repeatable `--var NAME=VALUE` CLI arguments into {name: val}."""
    out = {}
    for item in (raw_list or []):
        if "=" not in item:
            die(f"invalid --var {item!r}: expected NAME=VALUE", 2)
        k, v = item.split("=", 1)
        k = k.strip()
        if not k:
            die(f"invalid --var {item!r}: empty variable name", 2)
        out[k] = None if v == "null" else v
    return out


def resolve_role_vars(role_name, rc, call_overrides=None, strict=True):
    """Resolve role vars across 3 tiers: call (--var) > machine (role_vars.<role>/vars) > role default.
    Supports both dict (`{name: default}`) and legacy list (`[name, ...]`).
    Returns (resolved_dict, missing_keys) where resolved_dict maps name -> {"value": ..., "source": ...}.
    """
    call_ov = dict(call_overrides or {})
    raw = (rc or {}).get("vars")
    role_machine = (CFG.get("role_vars") or {}).get(role_name) or {}
    global_machine = CFG.get("vars") or {}

    if raw is None:
        declared = {}
        is_list = False
    elif isinstance(raw, dict):
        declared = raw
        is_list = False
    elif isinstance(raw, list):
        declared = {k: None for k in raw}
        is_list = True
    else:
        die(f"invalid vars format in role '{role_name}' role.yaml: expected mapping or list", 2)

    unknown = [k for k in call_ov if k not in declared]
    if unknown:
        die(f"var(s) not declared in role '{role_name}' role.yaml: {unknown}", 2)

    resolved = {}
    missing = []
    if is_list:
        for k in raw:
            if k in call_ov:
                resolved[k] = {"value": call_ov[k], "source": "call"}
            elif k in role_machine:
                resolved[k] = {"value": role_machine[k], "source": "machine"}
            elif k in global_machine:
                resolved[k] = {"value": global_machine[k], "source": "machine"}
            else:
                missing.append(k)
        if missing and strict:
            die(f"role '{role_name}' missing required machine var(s): {missing}", 2)
    else:
        for k, default_val in declared.items():
            if k in call_ov:
                resolved[k] = {"value": call_ov[k], "source": "call"}
            elif k in role_machine:
                resolved[k] = {"value": role_machine[k], "source": "machine"}
            else:
                resolved[k] = {"value": default_val, "source": "role default"}
    return resolved, missing


def is_missing_path_var(val):
    """Return True only when val is a non-empty filesystem path string that does not exist."""
    if not isinstance(val, str):
        return False
    s = val.strip()
    if not s:
        return False
    if "/" not in s and "\\" not in s and ":" not in s:
        return False
    return not Path(s).exists()


def role_assets(rc, pkg):
    """role.yaml `assets:` -> {name: {path, desc, write}}."""
    merged_vars = dict(CFG.get("vars") or {})
    if isinstance((rc or {}).get("vars"), dict):
        for k, v in rc["vars"].items():
            if v is not None:
                merged_vars.setdefault(k, v)
    rm_vars = (CFG.get("role_vars") or {}).get((rc or {}).get("name"), {}) or {}
    for k, v in rm_vars.items():
        if v is not None:
            merged_vars[k] = v
    out = {}
    for name, spec in (rc.get("assets") or {}).items():
        spec = {"path": spec} if isinstance(spec, str) else dict(spec or {})
        path = fill(str(spec.get("path", "")), {k: str(v) for k, v in merged_vars.items()})
        if path and not Path(path).is_absolute():
            path = (Path(pkg) / path).as_posix()
        out[name] = {
            "path": Path(path).as_posix(),
            "desc": (spec.get("desc") or "").strip(),
            "write": bool(spec.get("write", False)),
            "unresolved": bool(re.search(r"\{\w+\}", path)),
        }
    return out


def asset_fingerprint(path):
    p = Path(path)
    if not p.exists():
        return "missing"
    if p.is_file():
        st = p.stat()
        return f"file:{st.st_size}:{int(st.st_mtime)}"
    if (p / ".git").exists():
        sha, dirty = pkg_state(p)
        return f"git:{sha}" + ("-dirty" if dirty else "")
    n = size = newest = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                st = os.stat(os.path.join(root, f))
            except OSError:
                continue
            n, size, newest = n + 1, size + st.st_size, max(newest, int(st.st_mtime))
    return f"dir:{n}:{size}:{newest}"


def role_model(rt, agent_key, explicit=None):
    if explicit is not None:
        return explicit
    for c in [rt.get("default") or {}] + list(rt.get("fallbacks") or []):
        if c.get("agent") == agent_key:
            return c.get("model")
    return None


def role_ws(role, override=None):
    ws = override or role_cfg(role).get("workspace") or f"{CFG['workspace_fallback']}/{role}_temp"
    return Path(ws).resolve()


def role_mcp(snap):
    rc = yaml.safe_load((snap / "role.yaml").read_text(encoding="utf-8"))
    cfg = (rc.get("mcp") or {}).get("config")
    if not cfg:
        return {}
    text = fill(
        (snap / cfg).read_text(encoding="utf-8"),
        {k: json.dumps(str(v))[1:-1] for k, v in (CFG.get("vars") or {}).items()},
    )
    return json.loads(text).get("mcpServers") or {}


def run_label(agent_key, model):
    m = model or CFG["agents"].get(agent_key, {}).get("default_model") or "default"
    return re.sub(r"[^A-Za-z0-9._-]+", "-", f"{agent_key}-{m}").strip("-")


def index_add(rec):
    STATE.mkdir(exist_ok=True)
    p = STATE / "runs.jsonl"
    with locked(p):
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def append_ws_index(ws, rec):
    p = Path(ws) / "_index.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with locked(p):
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def read_jsonl(f):
    """Rows of a JSONL file. A torn line (crash mid-write) is skipped with a note on stderr, never fatal."""
    f = Path(f)
    if not f.exists():
        return []
    out = []
    for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            print(f"[a2a] skipped unreadable line {i} of {f.as_posix()}", file=sys.stderr)
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def all_runs():
    seen = {}
    for row in read_jsonl(STATE / "runs.jsonl"):
        p = row.get("path")
        if p and p not in seen and (Path(p) / "meta.json").exists():
            seen[p] = None  # dict keeps insertion order with O(1) membership
    return [Path(p) for p in seen]


def _active_cache_file():
    return STATE / "active_runs.json"


def _read_active_cache():
    f = _active_cache_file()
    if not f.exists():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("runs"), list):
            return data
    except (json.JSONDecodeError, OSError):
        pass
    return None


def reindex_active_runs():
    """Rebuild state/active_runs.json from runs.jsonl using each run's meta.json status."""
    STATE.mkdir(exist_ok=True)
    active = []
    for r in all_runs():
        try:
            if load_meta(r).get("status") != "closed":
                active.append(r.as_posix())
        except Exception:
            continue
    data = {"runs": active, "last_reindex_ts": time.time()}
    f = _active_cache_file()
    with locked(f):
        atomic_write_json(f, data)
    return [Path(p) for p in active]


def active_run_paths():
    data = _read_active_cache()
    if data is None:
        return reindex_active_runs()
    return [Path(p) for p in data["runs"] if (Path(p) / "meta.json").exists()]


def active_runs_add(run):
    STATE.mkdir(exist_ok=True)
    p = Path(run).resolve().as_posix()
    f = _active_cache_file()
    with locked(f):
        data = _read_active_cache() or {"runs": [], "last_reindex_ts": time.time()}
        if p not in data["runs"]:
            data["runs"].append(p)
        atomic_write_json(f, data)


def active_runs_remove(run):
    STATE.mkdir(exist_ok=True)
    p = Path(run).resolve().as_posix()
    f = _active_cache_file()
    with locked(f):
        data = _read_active_cache()
        if data is None:
            return
        data["runs"] = [x for x in data["runs"] if x != p]
        atomic_write_json(f, data)


def active_cache_age_s():
    data = _read_active_cache()
    if not data or not isinstance(data.get("last_reindex_ts"), (int, float)):
        return float("inf")
    return time.time() - data["last_reindex_ts"]


def resolve_run(arg):
    if arg:
        p = Path(arg)
        if p.is_dir():
            return p.resolve()
        # Check active runs cache first, then fall back to all_runs()
        checked = set()
        for r in active_run_paths():
            checked.add(r.as_posix())
            if r.name == arg or load_meta(r)["run_id"] == arg:
                return r
        hits = [r for r in all_runs() if r.as_posix() not in checked and (r.name == arg or load_meta(r)["run_id"] == arg)]
        if len(hits) == 1:
            return hits[0]
        die(f"run not found: {arg}")
    env = os.environ.get("A2A_RUN_DIR")
    if env:
        return Path(env).resolve()
    die("no run: pass --run or set A2A_RUN_DIR")


def _pane_runs_file():
    return STATE / "pane_runs.json"


def get_pane_run(pane_id):
    if not pane_id:
        return None
    f = _pane_runs_file()
    if not f.exists():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        p_str = data.get(pane_id) if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError):
        return None
    if not p_str:
        return None
    p = Path(p_str)
    if not (p / "meta.json").exists():
        return None
    try:
        if load_meta(p).get("status") == "closed":
            return None
    except OSError:
        return None
    return p


def set_pane_run(pane_id, run_dir):
    if not pane_id:
        return
    STATE.mkdir(exist_ok=True)
    f = _pane_runs_file()
    with locked(f):
        try:
            data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        except (json.JSONDecodeError, OSError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data[pane_id] = Path(run_dir).resolve().as_posix()
        atomic_write_json(f, data)


def clear_pane_run(pane_id):
    if not pane_id:
        return
    f = _pane_runs_file()
    if not f.exists():
        return
    with locked(f):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        if isinstance(data, dict) and pane_id in data:
            data.pop(pane_id, None)
            atomic_write_json(f, data)


def my_run(a):
    r = getattr(a, "run", None) or getattr(a, "from_run", None) or os.environ.get("A2A_RUN_DIR")
    if r:
        return Path(r).resolve()
    return get_pane_run(os.environ.get("HERDR_PANE_ID"))


def add_message_locked(run, meta, direction, mtype, body, delivered=None):
    """Create message file and append to messages.jsonl while caller holds meta.json lock."""
    run = Path(run)
    (run / "msgs").mkdir(exist_ok=True)
    meta["msg_seq"] = seq = meta.get("msg_seq", 0) + 1
    path = run / "msgs" / f"{seq:03d}-{mtype}.md"
    path.write_text(body, encoding="utf-8")
    sender = {"down": meta["caller"]["role"] or "caller", "up": meta["role"], "sys": "a2a"}[direction]
    receiver = meta["role"] if direction == "down" else (meta["caller"]["role"] or "caller")
    rec = {
        "seq": seq,
        "ts": now(),
        "dir": direction,
        "from": sender,
        "to": receiver,
        "type": mtype,
        "file": path.relative_to(run).as_posix(),
        "delivered": delivered,
    }
    with (run / "messages.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path, rec


def read_index(run):
    return read_jsonl(Path(run) / "messages.jsonl")


def find_team(start=None):
    env = os.environ.get("A2A_TEAM")
    if env:
        p = Path(env).resolve()
        return p if p.exists() else die(f"A2A_TEAM points to a missing file: {p}")
    d = Path(start or Path.cwd()).resolve()
    for x in [d, *d.parents]:
        if (x / TEAM_FILE).exists():
            return x / TEAM_FILE
    return None


def load_team(path):
    t = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    t["roles"] = list(t.get("roles") or [])
    t["overrides"] = t.get("overrides") or {}
    return t


def master_tool():
    return (CFG.get("master_tool") or TOOL).strip()


def merge_json(f, path, items):
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    node = data
    for k in path[:-1]:
        node = node.setdefault(k, {})
    if isinstance(items, dict):
        node.setdefault(path[-1], {}).update(items)
    else:
        lst = node.setdefault(path[-1], [])
        lst += [i for i in items if i not in lst]
    f.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(f, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def session_vars(ws, session_id):
    native = str(ws)
    return {
        "session_id": session_id or "",
        "cwd_slug": re.sub(r"[^A-Za-z0-9]", "-", native),
        "cwd_md5": hashlib.md5(native.encode("utf-8")).hexdigest(),
        "stamp": datetime.now().strftime("%Y%m%d%H%M%S") + secrets.token_hex(3),
    }


def last_activity(run):
    run = Path(run)
    files = [run / "journal.md", run / "messages.jsonl"] + [p for p in (run / "work").rglob("*") if p.is_file()]
    return max((p.stat().st_mtime for p in files if p.exists()), default=0)


def record_master_pane(proj_dir=None):
    """Persist current HERDR_PANE_ID to <project>/.a2a/master_pane.json so external `a2a notify` knows who to ring."""
    pane = os.environ.get("HERDR_PANE_ID")
    if not pane:
        return None
    if proj_dir is None:
        tf = find_team()
        if not tf:
            return None
        proj_dir = tf.parent
    f = Path(proj_dir) / ".a2a" / "master_pane.json"
    with locked(f):
        atomic_write_json(f, {"pane": pane, "updated": now()})
    return f


def read_master_pane(proj_dir):
    f = Path(proj_dir) / ".a2a" / "master_pane.json"
    if not f.exists():
        return None
    try:
        return (json.loads(f.read_text(encoding="utf-8")) or {}).get("pane")
    except (json.JSONDecodeError, OSError):
        return None


def register_notify_project(proj_dir):
    STATE.mkdir(exist_ok=True)
    p = Path(proj_dir).resolve().as_posix()
    f = STATE / "notify_projects.json"
    with locked(f):
        try:
            items = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
        except (json.JSONDecodeError, OSError):
            items = []
        if not isinstance(items, list):
            items = []
        if p not in items:
            items.append(p)
            atomic_write_json(f, items)


def list_notify_projects():
    f = STATE / "notify_projects.json"
    if not f.exists():
        return []
    try:
        items = json.loads(f.read_text(encoding="utf-8"))
        return [Path(p) for p in items if Path(p).exists()] if isinstance(items, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def read_events(proj_dir):
    return read_jsonl(Path(proj_dir) / ".a2a" / "events" / "index.jsonl")


def write_events(proj_dir, events):
    f = Path(proj_dir) / ".a2a" / "events" / "index.jsonl"
    text = "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + ("\n" if events else "")
    atomic_write_text(f, text)


def scan_ancestors(path, markers):
    """Return list of (ancestor_dir, marker_name) from path upward, stopping before user home / drive root."""
    hits = []
    cur = Path(path).resolve()
    home = Path.home().resolve()
    for anc in [cur, *cur.parents]:
        if anc == anc.parent or anc == home:
            break
        for m in markers:
            try:
                if (anc / m).exists():
                    hits.append((anc, m))
            except OSError:
                continue
    return hits


def parse_front_matter(text):
    """Parse line-1 YAML front matter (`---` ... `---`). Returns (dict|None, body_text)."""
    norm = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.split("\n")
    if not lines or lines[0].rstrip() != "---":
        return None, norm
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].rstrip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise ValueError("front matter unclosed (started at line 1)")
    yaml_src = "\n".join(lines[1:end_idx])
    try:
        data = yaml.safe_load(yaml_src)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        line_info = f" at line {mark.line + 2}" if mark is not None else ""
        raise ValueError(f"invalid front matter YAML{line_info}: {e}")
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError(f"front matter must be a YAML mapping, got {type(data).__name__}")
    return data, "\n".join(lines[end_idx + 1:])





GUIDE_STAMP = "<!-- a2a-guide-source sha256:"


def guide_source_hash(team_path):
    """Hash of what A2A.md is generated from: the team file + role.yaml of every team role."""
    import hashlib
    h = hashlib.sha256(Path(team_path).read_bytes())
    t = load_team(team_path)
    reg = registry().get("roles") or {}
    for r in sorted(t["roles"]):
        f = (REGISTRY.parent / reg[r] / "role.yaml") if r in reg else None
        h.update(("|" + r + "|").encode())
        if f and f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def guide_stale(team_path):
    """None if A2A.md is current (or absent); else a one-line hint."""
    g = Path(team_path).parent / "A2A.md"
    if not g.exists():
        return None
    first = g.read_text(encoding="utf-8", errors="replace").splitlines()[0] if g.stat().st_size else ""
    if first.startswith(GUIDE_STAMP) and first[len(GUIDE_STAMP):].split(" ", 1)[0] == guide_source_hash(team_path):
        return None
    return f"A2A.md is older than {Path(team_path).name} / role.yaml: run `{master_tool()} team check --write-guide`"


def can_dispatch(rc):
    """True unless the role is a one-way worker (can_call: [])."""
    return not ("can_call" in (rc or {}) and (rc or {}).get("can_call") == [])


def engine_skills(rc):
    """Engine-held skills injected at launch: {name: source dir}. Only roles that may call others get `a2a`."""
    src = ENGINE_SKILLS / "a2a"
    return {"a2a": src} if can_dispatch(rc) and (src / "SKILL.md").exists() else {}
