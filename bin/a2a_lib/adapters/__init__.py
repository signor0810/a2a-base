"""Agent adapter interface and registry."""
import json
import re
import shutil
import subprocess
from pathlib import Path

from a2a_lib.store import ASSETS_DIR, CFG, die, fill, merge_json, registry, role_pkg, roles_root, session_vars


def outside_role_pkgs():
    """Registered role packages that are not under roles_root (e.g. registered from a scratch folder)."""
    rr = roles_root().resolve()
    out = {}
    for name in registry().get("roles") or {}:
        try:
            p = role_pkg(name).resolve()
        except SystemExit:
            continue
        if not p.is_relative_to(rr):
            out[f"role:{name}"] = {"path": p.as_posix()}
    return out


def _role_pkg_dirs():
    rr = roles_root()
    pkgs = {d.resolve() for d in rr.iterdir() if d.is_dir()} if rr.is_dir() else set()
    for name in registry().get("roles") or {}:
        try:
            pkgs.add(role_pkg(name).resolve())
        except SystemExit:
            continue
    return sorted(p for p in pkgs if p.is_dir())


def pkg_deny_paths(writable=()):
    """What a worker may not touch in role packages, as concrete paths (2026-12-13).

    Write rules: every top-level entry of every package except assets/, plus each entry inside assets/
    except this run's write: true assets. Shell rules: every top-level entry except assets/, so tools and
    databases in assets/ stay usable from the shell (read-only assets are still guarded by their
    fingerprint and write rules). A blanket rule on the whole roles folder blocked them (stock facts_tool)."""
    wr = [Path(w).resolve() for w in writable]
    write, shell = [], []
    for pkg in _role_pkg_dirs():
        for c in sorted(pkg.iterdir()):
            if c.name != ASSETS_DIR:
                write.append(c)
                shell.append(c)
                continue
            if not c.is_dir():
                continue
            for a in sorted(c.iterdir()):
                ar = a.resolve()
                if any(ar == w or ar in w.parents or w in ar.parents for w in wr):
                    continue
                write.append(a)
    return write, shell


def _deny_subs(p):
    pat = Path(p).as_posix()
    drive, rest = pat.split(":", 1) if ":" in pat else ("", pat)
    return {
        "pat": pat,
        "pat_json": json.dumps(pat)[1:-1],
        "pat_native_json": json.dumps(str(Path(p)))[1:-1],
        "pat_claude": f"//{drive.lower()}/{rest.lstrip('/')}" if drive else "/" + pat,
        "pat_agy": rest,
        "pat_regex_json": json.dumps(".".join(re.escape(x) for x in rest.strip("/").split("/")))[1:-1],
    }


class AgentAdapter:
    key = ""
    DEFAULTS = {}

    def cfg(self):
        c = CFG.get("agents", {}).get(self.key)
        if not c:
            die(f"agent '{self.key}' not defined in a2a.config.yaml")
        merged = dict(self.DEFAULTS)
        merged.update(c)
        if "command_bin" not in merged:
            merged["command_bin"] = self.key
        return merged

    def capabilities(self):
        c = self.cfg()
        return {
            "tier": 1,
            "skills_dirs": list(c.get("skills_dirs") or []),
            "supports_mcp": bool(c.get("mcp")),
            "cwd_mode": c.get("cwd_mode", "ws"),
        }

    def inherit_markers(self):
        return []

    def build_env(self, profile, vars_cfg):
        return {}

    def _substitutions(self, cwd, model, perm_mode, session_id="", mcp_arg=""):
        a = self.cfg()
        ws = Path(cwd)
        native = str(ws)
        model = model or a.get("default_model")
        rr = roles_root()
        drive, rest = rr.as_posix().split(":", 1) if ":" in rr.as_posix() else ("", rr.as_posix())
        regex = ".".join(re.escape(part) for part in rest.strip("/").split("/"))
        return {
            "command_bin": a.get("command_bin", self.key),
            "session_root": str(a.get("session_root") or ""),
            "model_arg": fill(a.get("model_arg", ""), {"model": model}) if model else "",
            "perm_arg": (a.get("perm_arg") or {}).get(perm_mode, ""),
            "model": model or "",
            "ws": ws.as_posix(),
            "ws_native": native,
            "ws_native_json": json.dumps(native)[1:-1],
            "roles_root": rr.as_posix(),
            "roles_root_json": json.dumps(rr.as_posix())[1:-1],
            "roles_root_native_json": json.dumps(str(rr))[1:-1],
            "roles_root_claude": f"//{drive.lower()}/{rest.lstrip('/')}" if drive else "/" + rr.as_posix(),
            "roles_root_agy": rest,
            "roles_regex_json": json.dumps(regex)[1:-1],
            "session_id": session_id or "",
            "mcp_arg": mcp_arg or "",
        }

    def sync_native_skills(self, snap, cwd, extra=None):
        snap = Path(snap)
        ws = Path(cwd)
        srcs = (
            {p.name: p for p in (snap / "skills").iterdir() if (p / "SKILL.md").exists()}
            if (snap / "skills").exists()
            else {}
        )
        srcs.update({n: Path(p) for n, p in (extra or {}).items()})  # engine skills win over a same-named role skill
        names = sorted(srcs)
        for d in self.capabilities()["skills_dirs"]:
            target = ws / d
            target.mkdir(parents=True, exist_ok=True)
            mf = target / ".a2a_managed.json"
            old = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else []
            for n in set(old) - set(names):
                shutil.rmtree(target / n, ignore_errors=True)
            for n in names:
                src, dst = srcs[n], target / n
                shutil.copytree(src, dst, dirs_exist_ok=True)
                keep = {p.relative_to(src) for p in src.rglob("*")}
                for p in sorted(dst.rglob("*"), reverse=True):
                    if p.relative_to(dst) not in keep:
                        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
            mf.write_text(json.dumps(names), encoding="utf-8")
        return names

    def _write_session_files(self, cwd, sub):
        ws = Path(cwd)
        for rel, tmpl in (self.cfg().get("session_files") or {}).items():
            f = ws / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(fill(tmpl, sub), encoding="utf-8")

    def _format_mcp_servers(self, servers):
        return servers

    def _write_mcp(self, cwd, servers):
        spec = self.cfg().get("mcp")
        if not spec:
            return ""
        ws = Path(cwd)
        f = ws / spec["file"]
        if not servers and not f.exists():
            return ""
        body = self._format_mcp_servers(servers)
        f.parent.mkdir(parents=True, exist_ok=True)
        for rel, text in (spec.get("also") or {}).items():
            (ws / rel).parent.mkdir(parents=True, exist_ok=True)
            (ws / rel).write_text(text, encoding="utf-8")
        if spec.get("merge_key"):
            data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
            data[spec["merge_key"]] = body
        else:
            data = {"mcpServers": body}
        f.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return fill(spec.get("arg", ""), {"mcp_file": f.as_posix()}) if servers else ""

    def _add_deny(self, cwd, file, key, items):
        if not items:
            return
        f = Path(cwd) / file
        data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        node = data
        keys = key.split(".")
        for k in keys[:-1]:
            node = node.setdefault(k, {})
        lst = node.setdefault(keys[-1], [])
        for it in items:
            if it not in lst:
                lst.append(it)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _apply_asset_deny(self, cwd, assets):
        spec = self.cfg().get("asset_deny")
        ro = [a["path"] for a in (assets or {}).values() if not a.get("write") and not a.get("unresolved")]
        if not spec or not ro:
            return
        items = []
        for p in ro:
            pat = p + "/**" if Path(p).is_dir() else p
            for tmpl in spec.get("items") or [spec["item"]]:
                items.append(json.loads(fill(tmpl, _deny_subs(pat))))
        self._add_deny(cwd, spec["file"], spec["key"], items)

    def _apply_pkg_deny(self, cwd, assets):
        """Role packages are read-only while a run works (§17); see pkg_deny_paths."""
        spec = self.cfg().get("pkg_deny")
        if not spec:
            return
        writable = [a["path"] for a in (assets or {}).values() if a.get("write") and not a.get("unresolved")]
        write, shell = pkg_deny_paths(writable)
        items = []
        for p in write:
            for tmpl in spec.get("write_items") or []:
                items.append(json.loads(fill(tmpl, _deny_subs(p.as_posix() + "/**" if p.is_dir() else p.as_posix()))))
                if p.is_dir():
                    items.append(json.loads(fill(tmpl, _deny_subs(p.as_posix()))))
        for p in shell:
            for tmpl in spec.get("shell_items") or []:
                items.append(json.loads(fill(tmpl, _deny_subs(p.as_posix()))))
        self._add_deny(cwd, spec["file"], spec["key"], items)

    def prepare_workspace(self, cwd, role_snap, mcp, ro_assets, vars_cfg, perm, model=None, engine_skills=None):
        skills = self.sync_native_skills(role_snap, cwd, engine_skills)
        sub = self._substitutions(cwd, model, perm)
        self._write_session_files(cwd, sub)
        mcp_arg = self._write_mcp(cwd, mcp or {})
        self._apply_asset_deny(cwd, ro_assets)
        self._apply_pkg_deny(cwd, ro_assets)
        return {
            "cwd": Path(cwd),
            "skills": skills,
            "skills_dirs": self.capabilities()["skills_dirs"],
            "mcp_arg": mcp_arg,
            "session_id": None,
        }

    def prepare_session(self, cwd):
        return None

    def build_command(self, cfg, model, perm, ctx):
        a = self.cfg()
        sub = self._substitutions(
            ctx["cwd"],
            model,
            perm,
            session_id=ctx.get("session_id") or "",
            mcp_arg=ctx.get("mcp_arg") or "",
        )
        cmd_tmpl = fill(a["command"], {"command_bin": a.get("command_bin", self.key)})
        return " ".join(fill(cmd_tmpl, sub).split())

    def handle_startup(self, pane, herdr_mod, timeout, run=None):
        return herdr_mod.wait_ready(pane, timeout, run)

    def _session_root(self, att):
        return str(self.cfg().get("session_root") or "")

    def discover_session_id(self, att):
        """Fallback when Herdr does not report the agent's session id. Default: unknown."""
        return None

    def collect_session(self, cfg, att, out_dir):
        a = self.cfg()
        sc = a.get("session") or {}
        sid = att.get("session_id")
        if not sid or not sc:
            return None
        cwd = Path(att.get("cwd") or cfg.get("ws"))
        dest_dir = Path(out_dir)
        dest_dir.mkdir(exist_ok=True)
        v = session_vars(cwd, sid)
        v["session_root"] = self._session_root(att)
        base = f"a{att['n']}_{att['agent']}_{sid}"
        try:
            src = Path(fill(sc["copy"], v))
            if src.is_dir():
                shutil.copytree(src, dest_dir / base, dirs_exist_ok=True)
                return (dest_dir / base).as_posix()
            if src.exists():
                out = dest_dir / f"{base}{src.suffix}"
                shutil.copy2(src, out)
                for extra in ("-wal", "-shm"):
                    if Path(str(src) + extra).exists():
                        shutil.copy2(str(src) + extra, str(out) + extra)
                return out.as_posix()
            return f"not found: {src.as_posix()}"
        except OSError as e:
            return f"copy failed: {e}"

    # ---- token usage (a2a usage) ----
    def usage_source(self, att, run_dir):
        """Path of a transcript with token counts for this attempt, or None."""
        f = att.get("session_file")
        if f and Path(f).is_file():
            return Path(f)
        sc = self.cfg().get("session") or {}
        sid = att.get("session_id")
        if not sid or not sc.get("copy"):
            return None
        v = session_vars(Path(att.get("cwd") or run_dir), sid)
        v["session_root"] = self._session_root(att)
        try:
            src = Path(fill(sc["copy"], v))
        except (KeyError, ValueError):
            return None
        return src if src.is_file() else None

    # ---- quick model probe (a2a doctor --role) ----
    def probe_argv(self, model, prompt):
        """One-shot, non-interactive command that sends `prompt` with `model` and exits."""
        argv = [self.cfg()["command_bin"], "-p", prompt]
        if model:
            argv += ["--model", model]
        return argv

    def list_models(self):
        """[(id, display_name), ...] if the CLI can list models, else None."""
        return None

    def _write_slash_file(self, proj_dir, rel, body, mark):
        f = Path(proj_dir) / rel
        if f.exists() and mark not in f.read_text(encoding="utf-8", errors="replace"):
            print(f"  ! {f.as_posix()} 已存在且不是 a2a 產生的，沒有覆蓋")
            return None
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
        return f.as_posix()

    def setup_master_project(self, proj_dir, tool, slash_body=None, slash_mark=None):
        return []


def get_adapter(key):
    from a2a_lib.adapters.claude import ClaudeAdapter
    from a2a_lib.adapters.agy import AgyAdapter
    from a2a_lib.adapters.cursor import CursorAdapter
    from a2a_lib.adapters.opencode import OpenCodeAdapter

    mapping = {
        "claude": ClaudeAdapter,
        "agy": AgyAdapter,
        "cursor": CursorAdapter,
        "opencode": OpenCodeAdapter,
    }
    cls = mapping.get(key)
    if not cls:
        die(f"agent '{key}' not defined in a2a.config.yaml")
    return cls()


def all_adapters():
    return [get_adapter(k) for k in ("claude", "cursor", "opencode", "agy") if k in (CFG.get("agents") or {})]
