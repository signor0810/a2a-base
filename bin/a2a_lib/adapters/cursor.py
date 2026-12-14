"""Cursor CLI adapter."""
import re
import subprocess
from pathlib import Path

from a2a_lib.adapters import AgentAdapter
from a2a_lib.store import default_local_dir
from a2a_lib.store import fill, merge_json


class CursorAdapter(AgentAdapter):
    key = "cursor"
    DEFAULTS = {
        "command_bin": "cursor-agent",
        "command": "{command_bin} --trust --resume {session_id} {model_arg} {perm_arg} {mcp_arg}",
        "model_arg": "--model {model}",
        "perm_arg": {"ask": "", "auto": "--force"},
        "skills_dirs": [".cursor/skills"],
        "mcp": {"file": ".cursor/mcp.json", "format": "mcpServers", "arg": "--approve-mcps"},
        "session": {
            "id_from": "precreate",
            "precreate": "{command_bin} create-chat",
            "copy": "{session_root}/{cwd_md5}/{session_id}",
        },
        "session_files": {
            ".cursor/cli.json": '{"permissions": {"allow": [], "deny": []}}'
        },
        "pkg_deny": {"file": ".cursor/cli.json", "key": "permissions.deny", "write_items": ['"Write({pat})"']},
        "asset_deny": {
            "file": ".cursor/cli.json",
            "key": "permissions.deny",
            "item": '"Write({pat})"',
        },
    }

    def probe_argv(self, model, prompt):
        argv = [self.cfg()["command_bin"], "-p", "--trust", prompt]
        if model:
            argv += ["--model", model]
        return argv

    def list_models(self):
        try:
            p = subprocess.run([self.cfg()["command_bin"], "models"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        out = []
        for line in (p.stdout or "").splitlines():
            m = re.match(r"^(\S+) - (.+?)(?:\s+\(.*\))?$", line.strip())
            if m:
                out.append((m.group(1), m.group(2)))
        return out or None

    def inherit_markers(self):
        return [".cursor", ".claude", ".agents", "AGENTS.md"]

    def build_env(self, profile, vars_cfg):
        if profile == "minimal":
            p = (vars_cfg or {}).get("minimal_cursor_dir") or default_local_dir("a2a_profiles", "minimal", "cursor")
            return {"CURSOR_CONFIG_DIR": Path(str(p)).as_posix()}
        return {}

    def prepare_session(self, cwd):
        a = self.cfg()
        sc = a.get("session") or {}
        if sc.get("id_from") != "precreate":
            return None
        cmd = fill(sc["precreate"], {"command_bin": a.get("command_bin", self.key)})
        p = subprocess.run(
            cmd,
            shell=True,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        ids = re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", p.stdout or "")
        return ids[-1] if ids else None

    def setup_master_project(self, proj_dir, tool, slash_body=None, slash_mark=None):
        out = []
        if slash_body:
            written = self._write_slash_file(proj_dir, ".cursor/commands/a2a.md", slash_body, slash_mark)
            if written:
                out.append(written)
        base = tool.split()[0]
        if Path(base).stem.lower() in ("python", "python3", "py"):
            print(
                f"  ! Cursor 只能用指令名稱放行，`{base}` 會放行所有 python，所以沒加。"
                "要免核准：把 a2a 放上 PATH（bin/a2a.cmd 或 csh alias），在 a2a.config.yaml 設 master_tool: a2a，再重跑 team check --write-guide"
            )
        else:
            cli_json = Path(proj_dir) / ".cursor" / "cli.json"
            merge_json(cli_json, ["permissions", "allow"], [f"Shell({Path(base).name})"])
            merge_json(cli_json, ["permissions", "deny"], [])
            out.append(f"{cli_json.as_posix()}（allow Shell({Path(base).name})）")
        return out
