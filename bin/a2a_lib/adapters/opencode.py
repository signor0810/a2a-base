"""OpenCode CLI adapter."""
import subprocess
from pathlib import Path

from a2a_lib.adapters import AgentAdapter
from a2a_lib.store import default_local_dir
from a2a_lib.store import fill, merge_json, session_vars


class OpenCodeAdapter(AgentAdapter):
    key = "opencode"
    DEFAULTS = {
        "command_bin": "opencode",
        "command": "{command_bin} -s {session_id} {perm_arg}",
        "default_model": "opencode/big-pickle",
        "perm_arg": {"ask": "", "auto": "--auto"},
        "skills_dirs": [".opencode/skills"],
        "mcp": {"file": "opencode.json", "format": "opencode", "merge_key": "mcp"},
        "session": {
            "id_from": "generate",
            "id_format": "ses_a2a{stamp}",
            "export": "{command_bin} session export {session_id}",
        },
        "session_files": {
            "opencode.json": '{"$schema": "https://opencode.ai/config.json", "model": "{model}", "permissions": []}'
        },
        "pkg_deny": {"file": "opencode.json", "key": "permissions",
                     "write_items": ['{"action": "edit", "resource": "{pat}", "effect": "deny"}']},
        "asset_deny": {
            "file": "opencode.json",
            "key": "permissions",
            "item": '{"action": "edit", "resource": "{pat}", "effect": "deny"}',
        },
    }

    def probe_argv(self, model, prompt):
        argv = [self.cfg()["command_bin"], "run"]
        model = model or self.cfg().get("default_model")
        if model:
            argv += ["-m", model]
        return argv + [prompt]

    def list_models(self):
        try:
            p = subprocess.run([self.cfg()["command_bin"], "models"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        out = [(l.strip(), l.strip()) for l in (p.stdout or "").splitlines() if "/" in l and " " not in l.strip()]
        return out or None

    def inherit_markers(self):
        return [".opencode", ".claude", ".agents", "opencode.json", "AGENTS.md"]

    def build_env(self, profile, vars_cfg):
        if profile == "minimal":
            p = (vars_cfg or {}).get("minimal_opencode_dir") or default_local_dir("a2a_profiles", "minimal", "opencode")
            return {"OPENCODE_CONFIG_DIR": Path(str(p)).as_posix()}
        return {}

    def _format_mcp_servers(self, servers):
        conv = {}
        for n, sv in servers.items():
            if sv.get("url"):
                conv[n] = {"type": "remote", "url": sv["url"], "headers": sv.get("headers") or {}}
            else:
                conv[n] = {
                    "type": "local",
                    "command": [sv["command"]] + list(sv.get("args") or []),
                    "environment": sv.get("env") or {},
                }
        return {"servers": conv}

    def prepare_session(self, cwd):
        sc = self.cfg().get("session") or {}
        if sc.get("id_from") != "generate":
            return None
        return fill(sc.get("id_format", "a2a{stamp}"), session_vars(cwd, None))

    def collect_session(self, cfg, att, out_dir):
        a = self.cfg()
        sc = a.get("session") or {}
        sid = att.get("session_id")
        if not sid or not sc:
            return None
        cwd = str(att.get("cwd") or cfg.get("ws"))
        dest_dir = Path(out_dir)
        dest_dir.mkdir(exist_ok=True)
        v = session_vars(Path(cwd), sid)
        v["command_bin"] = a.get("command_bin", self.key)
        base = f"a{att['n']}_{att['agent']}_{sid}"
        if sc.get("export"):
            try:
                p = subprocess.run(
                    fill(sc["export"], v),
                    shell=True,
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                )
                if p.returncode != 0 or not p.stdout.strip():
                    return f"export failed: {(p.stderr or '')[:200]}"
                out = dest_dir / f"{base}.json"
                out.write_text(p.stdout, encoding="utf-8")
                return out.as_posix()
            except OSError as e:
                return f"copy failed: {e}"
        return super().collect_session(cfg, att, out_dir)

    def setup_master_project(self, proj_dir, tool, slash_body=None, slash_mark=None):
        out = []
        if slash_body:
            written = self._write_slash_file(proj_dir, ".opencode/commands/a2a.md", slash_body, slash_mark)
            if written:
                out.append(written)
        oc_json = Path(proj_dir) / "opencode.json"
        merge_json(oc_json, ["permissions"], [{"action": "shell", "resource": f"{tool} *", "effect": "allow"}])
        out.append(f"{oc_json.as_posix()}（shell 放行 `{tool} *`）")
        return out
