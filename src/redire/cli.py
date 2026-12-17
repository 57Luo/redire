"""Command line. Every command prints one JSON object.

Exit codes: 0 yes, 1 no, 2 usage or environment. The JSON repeats it as exit_code.
"""
import argparse
import json
import sys
from pathlib import Path

from redire import guide
from redire.errors import Refused
from redire.evidence import Evidence
from redire.project import CONFIG, Project, find_root
from redire.store import Store
from redire.template import TEMPLATE


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(f"{message} (see '{self.prog} --help')")


def parser() -> Parser:
    p = Parser(prog="redire", description=__doc__, epilog=guide.STEPS, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-C", dest="cwd", default=".", help="run as if started in this directory")
    sub = p.add_subparsers(dest="command", required=True, parser_class=Parser)

    def add(name, text, group=True, more=None):
        c = sub.add_parser(name, help=text, description=text, epilog=more,
                           formatter_class=argparse.RawDescriptionHelpFormatter)
        if group:
            c.add_argument("--group", required=True, help="name of a set of requirements that is checked together")
        return c

    add("init", f"write a {CONFIG} to start from", group=False)
    red = add("red", "record that the tests fail before the implementation exists", more=guide.MAP_HELP)
    red.add_argument("--map", required=True, help="JSON file: requirement to tests")
    red.add_argument("--reason", help="why the tests changed since the last red of this group")
    add("green", "check that the tests pass and were not changed since red")
    view = add("view", "for whoever chooses how to break the implementation: how to choose, and what changed since red")
    view.add_argument("--context", type=int, default=10, help="unchanged lines around a change (default 10)")
    mutate = add("mutate", "break the code as planned, one change at a time, and see whether the tests notice",
                 more=guide.PLAN_HELP)
    mutate.add_argument("--plan", required=True, help="JSON file: the changes to try")
    mutate.add_argument("--blind", action="store_true",
                        help="leave test names and messages out of the output, for a reader who must not know the tests")
    status = add("status", "is every planned change caught by the mapped tests, on the current content?",
                 more=guide.PLAN_HELP)
    status.add_argument("--map", required=True, help="JSON file: the requirements and tests to judge")
    status.add_argument("--plan", help="JSON file: the changes that must be caught; without it, only red and green are judged")
    run = add("run", "green, mutate and status in a row, stopping before any test when the input is wrong",
              more=guide.PLAN_HELP)
    run.add_argument("--map", required=True, help="JSON file: the map that was recorded by red")
    run.add_argument("--plan", required=True, help="JSON file: the changes that must be caught")
    for command in (mutate, run):
        command.add_argument("--max-minutes", type=int, default=15,
                             help="refuse to start when the mutations would take longer (default 15)")
    add("recover", "restore the source after an interrupted mutate", group=False)
    return p


def execute(args) -> tuple[int, dict]:
    root = find_root(Path(args.cwd))
    for name in ("map", "plan"):
        if getattr(args, name, None):
            setattr(args, name, str(Path(args.cwd, getattr(args, name))))
    if args.command == "init":
        if (root / CONFIG).exists():
            raise Refused(f"{CONFIG} already exists")
        (root / CONFIG).write_text(TEMPLATE, encoding="utf-8", newline="\n")
        return 0, {"ok": True, "wrote": str(root / CONFIG)}
    store = Store(root)
    if args.command == "recover":
        with store.lock():
            return 0, {"ok": True, "restored": store.restore()}
    store.refuse_if_interrupted()
    project = Project(root)
    if args.command in ("status", "view"):
        evidence = Evidence(project, store, args.group)
        return evidence.status(args.map, args.plan) if args.command == "status" else evidence.view(args.context)
    with store.lock():
        store.refuse_if_interrupted()
        evidence = Evidence(project, store, args.group)
        return {
            "red": lambda: evidence.red(args.map, args.reason),
            "green": evidence.green,
            "mutate": lambda: evidence.mutate(args.plan, args.blind, max_minutes=args.max_minutes),
            "run": lambda: evidence.run(args.map, args.plan, max_minutes=args.max_minutes),
        }[args.command]()


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        args = parser().parse_args()
        code, answer = execute(args)
        if steps := guide.after(args.command, getattr(args, "group", None), answer, getattr(args, "blind", False)):
            answer = {"next": steps, **answer}
    except Refused as e:
        code, answer = e.code, {"ok": False, "error": str(e), **e.details}
    except OSError as e:  # e.g. a sandbox that protects .git; exit code 1 would mean negative evidence
        code, answer = 2, {"ok": False, "error": f"a file or folder cannot be used: {e}"}
    # PowerShell turns every failure into exit code 1 when it runs a command with -Command.
    print(json.dumps({**answer, "exit_code": code}, ensure_ascii=False, indent=2))
    sys.exit(code)
