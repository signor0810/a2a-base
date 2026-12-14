#!/usr/bin/env python3
"""a2a — Herdr-based agent-to-agent CLI thin entrypoint."""
import argparse
import sys
from pathlib import Path

_BIN = str(Path(__file__).resolve().parent)
if _BIN not in sys.path:
    sys.path.insert(0, _BIN)

from a2a_lib.evolve import cmd_new_role
from a2a_lib.admin import (  # noqa: E402
    cmd_prune,
    cmd_doctor, cmd_history, cmd_usage, cmd_install_role, cmd_roles, cmd_setup, cmd_team,
)
from a2a_lib.protocol import (  # noqa: E402
    cmd_ack, cmd_adopt, cmd_call, cmd_close, cmd_inbox, cmd_list, cmd_note, cmd_notify, cmd_reply, cmd_retry,
    cmd_save_eval, cmd_send, cmd_status, cmd_watch,
)
from a2a_lib.budget import cmd_budget, cmd_verify  # noqa: E402
from a2a_lib.store import REPLY_STATUS, SEND_TYPES  # noqa: E402


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="a2a", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def body(p):
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--text")
        g.add_argument("--file")

    p = sub.add_parser("call", help="start a new run of ROLE in a new pane")
    p.add_argument("role")
    body(p)
    p.add_argument("--agent", help="override runtime.default.agent")
    p.add_argument("--model", help="override runtime.default.model")
    p.add_argument("--workspace", help="override the role workspace")
    p.add_argument("--direction", choices=["right", "down"])
    p.add_argument("--from-run", help="caller's own run dir (workers); omitted = the top-level pane (no role)")
    p.add_argument("--var", action="append", default=[], metavar="NAME=VALUE", help="override a declared role var (repeatable)")
    p.add_argument("--no-launch", action="store_true")
    p.add_argument("--budget", action="append", default=[], metavar="KEY=VALUE",
                   help="root only: max_children / max_tree_runs / max_tree_wall_s (e.g. 3d); 0 = unlimited")
    p.set_defaults(fn=cmd_call)

    p = sub.add_parser("send", help="caller -> callee: task / answer / feedback")
    p.add_argument("target")
    p.add_argument("--type", required=True, choices=SEND_TYPES)
    body(p)
    p.set_defaults(fn=cmd_send)

    p = sub.add_parser("close", help="accept/reject, save transcript, close pane")
    p.add_argument("target")
    p.add_argument("--verdict", required=True, choices=["accepted", "rejected", "abandoned"])
    p.add_argument("--keep-pane", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--recursive", action="store_true", help="first close every open descendant as abandoned")
    p.add_argument("--no-verify", action="store_true", help="accept without running role.yaml verify:")
    p.add_argument("--save-eval", action="store_true", help="accepted only: copy task/result to <role>/evals/cases/")
    p.set_defaults(fn=cmd_close)

    p = sub.add_parser("verify", help="run the role's verify: checks against a run (also done by close --verdict accepted)")
    p.add_argument("target")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("save-eval", help="copy an accepted run's task/result to <role>/evals/cases/ (not committed)")
    p.add_argument("target")
    p.set_defaults(fn=cmd_save_eval)

    p = sub.add_parser("budget", help="show or change the budget of the call tree a run belongs to")
    p.add_argument("target", help="any run in the tree (the root's budget is used)")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="e.g. max_tree_runs=60, max_tree_wall_s=4d")
    p.set_defaults(fn=cmd_budget)

    p = sub.add_parser("retry", help="new attempt with a fallback or a given agent/model")
    p.add_argument("target")
    p.add_argument("--fallback", action="store_true")
    p.add_argument("--agent")
    p.add_argument("--model")
    p.add_argument("--direction", choices=["right", "down"])
    p.set_defaults(fn=cmd_retry)

    p = sub.add_parser("adopt", help="re-attach an orphan run to the current pane")
    p.add_argument("target")
    p.set_defaults(fn=cmd_adopt)

    p = sub.add_parser("reply", help="callee -> caller")
    p.add_argument("--type", required=True, choices=list(REPLY_STATUS))
    body(p)
    p.add_argument("--reason", choices=["task", "runtime"], default="task", help="for --type failed")
    p.add_argument("--ring", action="store_true", help="ring the caller even for progress")
    p.add_argument("--run")
    p.set_defaults(fn=cmd_reply)

    p = sub.add_parser("note", help="append one line to journal.md")
    p.add_argument("text")
    p.add_argument("--run")
    p.set_defaults(fn=cmd_note)

    p = sub.add_parser("inbox", help="unacked messages addressed to me")
    p.add_argument("--run", help="my run (workers); omitted = the top-level pane")
    p.add_argument("--all", action="store_true", help="top-level: include runs started from other panes")
    p.set_defaults(fn=cmd_inbox)

    p = sub.add_parser("ack", help="mark messages of a run (or project notify events) as processed")
    p.add_argument("target", nargs="?", help="run id/folder whose messages you processed (default: --run / my run), "
                   "event:<id>, or a bare message number (= --seq on my run)")
    p.add_argument("--seq", type=int, help="processed up to this message number (default: all)")
    p.add_argument("--run", help="my run (workers)")
    p.add_argument("--events", action="store_true", help="ack all unacked project notify events")
    p.set_defaults(fn=cmd_ack)

    p = sub.add_parser("notify", help="external event doorbell -> <project>/.a2a/events/ + ring")
    p.add_argument("--project", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--text", required=True)
    p.add_argument("--file")
    p.add_argument("--pane")
    p.set_defaults(fn=cmd_notify)

    p = sub.add_parser("status", help="show one run")
    p.add_argument("target", nargs="?")
    p.add_argument("--last", type=int, default=5)
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("list", help="all runs as a call tree")
    p.add_argument("--active", action="store_true")
    p.set_defaults(fn=cmd_list)

    p = sub.add_parser("watch", help="re-deliver doorbells, detect stuck/orphan runs")
    p.add_argument("--once", action="store_true")
    p.add_argument("--interval", type=int)
    p.set_defaults(fn=cmd_watch)

    p = sub.add_parser("new-role", help="copy a registered role (default: intern) into a new role package and register it")
    p.add_argument("name")
    p.add_argument("--from", dest="from_role", help="role to copy (default: intern)")
    p.add_argument("--at", help="package location (default: <roles_root>/<name>)")
    p.set_defaults(fn=cmd_new_role)

    p = sub.add_parser("history", help="review table of one role's runs")
    p.add_argument("role")
    p.add_argument("--all", action="store_true", help="include runs from before history was recorded")
    p.set_defaults(fn=cmd_history)

    p = sub.add_parser("roles", help="list registered role packages")
    p.set_defaults(fn=cmd_roles)

    p = sub.add_parser("install-role", help="clone a role package (git URL or local repo) into roles_root and register it")
    p.add_argument("source")
    p.add_argument("--name", help="role name (default: last part of the source)")
    p.add_argument("--ref", help="tag / branch / commit to check out")
    p.set_defaults(fn=cmd_install_role)

    p = sub.add_parser("team", help="project team: init a2a_team.yaml in a project folder, or check it")
    p.add_argument("action", nargs="?", choices=["init", "check"], default="check")
    p.add_argument("--roles", help="init: comma-separated role names")
    p.add_argument("--project", help="init: project name (default: folder name)")
    p.add_argument("--dir", help="project folder (default: cwd / nearest parent with a2a_team.yaml)")
    p.add_argument("--force", action="store_true", help="init: overwrite an existing team file")
    p.add_argument("--write-guide", action="store_true", help="check: rewrite A2A.md and the /a2a command files for the top-level pane")
    p.set_defaults(fn=cmd_team)

    p = sub.add_parser("setup", help="pre-flight a role: workspace + one agent start")
    p.add_argument("role")
    p.add_argument("--agent")
    p.add_argument("--model")
    p.add_argument("--keep-pane", action="store_true")
    p.set_defaults(fn=cmd_setup)

    p = sub.add_parser("usage", help="token usage per run / role / agent+model (from session transcripts)")
    p.add_argument("target", nargs="?", help="run id or run dir (omit = summary of all roles)")
    p.add_argument("--role", help="summary of one role")
    p.add_argument("--since", help="only runs created at/after this ISO date, e.g. 2026-12-06")
    p.add_argument("--file", help="read any transcript (e.g. your own top-level Claude session .jsonl)")
    p.add_argument("--kind", choices=["claude", "agy", "opencode"], help="with --file: transcript format (auto-detected)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_usage)

    p = sub.add_parser("doctor", help="diagnostics, cache reindex, workspace cleanup")
    p.add_argument("--reindex", action="store_true", help="rebuild state/active_runs.json from runs.jsonl + meta.json")
    p.add_argument("--clean-ws", nargs="?", const=None, default=False, metavar="ROLE", help="archive residual settings in <role>_temp root to _legacy/")
    p.add_argument("--agent", help="run a minimal diagnostic run for an agent")
    p.add_argument("--cwd-mode", choices=["run", "ws"], help="override cwd_mode for --agent diagnostic")
    p.add_argument("--profile", choices=["default", "minimal"], help="override profile for --agent diagnostic")
    p.add_argument("--role", help="quick model test: send one prompt with the role's agent/model (no pane, no run)")
    p.add_argument("--fallbacks", action="store_true", help="with --role: also test runtime.fallbacks")
    p.add_argument("--model", help="with --role: test this model instead of the role's")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("prune", help="delete closed runs and herdr logs older than --days (dry run unless --yes)")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--role", help="only runs of this role")
    p.add_argument("--yes", action="store_true", help="really delete (cannot be undone)")
    p.set_defaults(fn=cmd_prune)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
