"""Antigravity CLI (agy) adapter."""
import shutil
from datetime import datetime
from pathlib import Path

from a2a_lib.adapters import AgentAdapter


class AgyAdapter(AgentAdapter):
    key = "agy"
    DEFAULTS = {
        "command_bin": "agy",
        "command": "{command_bin} {model_arg} {perm_arg} --settings {ws}/.a2a/agy_settings.json",
        "model_arg": "--model \"{model}\"",
        "perm_arg": {"ask": "", "auto": "--dangerously-skip-permissions"},
        "skills_dirs": [".agents/skills"],
        "mcp": {
            "file": ".agents/plugins/role/mcp_config.json",
            "format": "agy",
            "also": {
                ".agents/plugins/role/plugin.json": '{"name": "role", "description": "a2a: MCP servers of the current role"}'
            },
        },
        "session": {"id_from": "herdr", "copy": "{session_root}/{session_id}.db"},
        "session_files": {
            ".a2a/agy_settings.json": '{"trustedWorkspaces": ["{ws_native_json}"], "artifactReviewPolicy": "always-proceed", "allowNonWorkspaceAccess": true, "permissions": {"deny": []}}'
        },
        "pkg_deny": {
            "file": ".a2a/agy_settings.json",
            "key": "permissions.deny",
            "write_items": ['"write_file({pat_agy})"', '"edit_file({pat_agy})"'],
            "shell_items": ['"command(regex:(?i).*{pat_regex_json}.*)"'],
        },
        "asset_deny": {
            "file": ".a2a/agy_settings.json",
            "key": "permissions.deny",
            "items": ['"write_file({pat_agy})"', '"edit_file({pat_agy})"'],
        },
    }

    def inherit_markers(self):
        return [".agents", "AGENTS.md"]

    def build_env(self, profile, vars_cfg):
        return {}

    def discover_session_id(self, att):
        """Herdr does not always report agy's conversation id (seen on 0.9.5). Find it on disk:
        a brain/<id>/ written since the attempt started whose transcript mentions the run folder
        (the BOOT prompt carries that path)."""
        root = self._session_root(att)
        cwd = att.get("cwd")
        if not root or not cwd:
            return None
        brain = Path(root).parent / "brain"
        try:
            since = datetime.fromisoformat(att["started"]).timestamp() - 60
        except (KeyError, ValueError, TypeError):
            since = 0
        needles = {cwd, cwd.replace("/", "\\\\"), cwd.replace("/", "\\")}
        hits = []
        try:
            dirs = [d for d in brain.iterdir() if d.is_dir() and d.stat().st_mtime >= since]
        except OSError:
            return None
        for d in dirs:
            f = d / ".system_generated" / "logs" / "transcript.jsonl"
            try:
                with f.open(encoding="utf-8", errors="replace") as fh:
                    head = fh.read(400_000)
            except OSError:
                continue
            if any(n in head for n in needles):
                hits.append(d.name)
        return hits[0] if len(hits) == 1 else None

    def _transcript_full(self, att):
        sid = att.get("session_id")
        if not sid:
            return None
        root = Path(self._session_root(att)).parent  # .../antigravity-cli/conversations -> .../antigravity-cli
        f = root / "brain" / sid / ".system_generated" / "logs" / "transcript_full.jsonl"
        return f if f.is_file() else None

    def collect_session(self, cfg, att, out_dir):
        res = super().collect_session(cfg, att, out_dir)
        src = self._transcript_full(att)
        if src:  # the .db has no readable token counts; keep the per-call log next to it
            try:
                Path(out_dir).mkdir(exist_ok=True)
                shutil.copy2(src, Path(out_dir) / f"a{att['n']}_agy_{att['session_id']}.transcript_full.jsonl")
            except OSError:
                pass
        return res

    def usage_source(self, att, run_dir):
        sid = att.get("session_id")
        if sid:
            c = Path(run_dir) / "sessions" / f"a{att['n']}_agy_{sid}.transcript_full.jsonl"
            if c.is_file():
                return c
        return self._transcript_full(att)

    def list_models(self):
        import subprocess
        try:
            p = subprocess.run([self.cfg()["command_bin"], "models"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        out = []
        for line in (p.stdout or "").splitlines():
            if "\t" in line:
                mid, name = line.split("\t", 1)
                out.append((mid.strip(), name.strip()))
        return out or None

    def setup_master_project(self, proj_dir, tool, slash_body=None, slash_mark=None):
        # agy has no commands/ folder: a workspace skill is invoked as /<skill-name>
        # (verified 2026-12-07; .agents/workflows/*.md is not loaded as a slash command).
        if not slash_body:
            return []
        body = slash_body.replace("---\n", "---\nname: a2a\n", 1)
        written = self._write_slash_file(proj_dir, ".agents/skills/a2a/SKILL.md", body, slash_mark)
        return [written] if written else []

    def _format_mcp_servers(self, servers):
        return {
            n: (
                {"serverUrl": sv["url"], "headers": sv.get("headers") or {}}
                if sv.get("url")
                else {k: v for k, v in sv.items() if k != "type"}
            )
            for n, sv in servers.items()
        }
