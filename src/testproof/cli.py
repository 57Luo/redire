"""Command line. Every command prints one JSON object.

Exit codes: 0 yes, 1 no, 2 usage or environment, 3 status holds only with exceptions a person must judge.
"""
import argparse
import json
import sys
from pathlib import Path

from testproof.errors import Refused
from testproof.evidence import Evidence
from testproof.project import CONFIG, Project, find_root
from testproof.store import Store
from testproof.template import TEMPLATE


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(f"{message} (see '{self.prog} --help')")


def parser() -> Parser:
    p = Parser(prog="testproof", description=__doc__)
    p.add_argument("-C", dest="cwd", default=".", help="run as if started in this directory")
    sub = p.add_subparsers(dest="command", required=True, parser_class=Parser)

    def add(name, text, group=True):
        c = sub.add_parser(name, help=text, description=text)
        if group:
            c.add_argument("--group", required=True, help="name of a set of requirements that is checked together")
        return c

    add("init", f"write a {CONFIG} to start from", group=False)
    red = add("red", "record that the tests fail before the implementation exists")
    red.add_argument("--map", required=True, help="JSON file: requirement to tests")
    red.add_argument("--reason", help="why the tests changed since the last red of this group")
    add("green", "check that the tests pass and were not changed since red")
    view = add("view", "show what changed in the implementation since red, without any test")
    view.add_argument("--context", type=int, default=10, help="unchanged lines around a change (default 10)")
    mutate = add("mutate", "break the code as planned, one change at a time, and see whether the tests notice")
    mutate.add_argument("--plan", required=True, help="JSON file: the changes to try")
    accept = add("accept", "answer a mutation that was not caught: the requirement allows it")
    accept.add_argument("--id", required=True)
    accept.add_argument("--reason", required=True)
    add("skip", "this group needs no mutation, for example a pure rename").add_argument("--reason", required=True)
    add("status", "is the evidence complete for the current content?")
    add("recover", "restore the source after an interrupted mutate", group=False)
    return p


def execute(args) -> tuple[int, dict]:
    root = find_root(Path(args.cwd))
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
        return evidence.status() if args.command == "status" else evidence.view(args.context)
    with store.lock():
        store.refuse_if_interrupted()
        evidence = Evidence(project, store, args.group)
        return {
            "red": lambda: evidence.red(args.map, args.reason),
            "green": evidence.green,
            "mutate": lambda: evidence.mutate(args.plan),
            "accept": lambda: evidence.accept(args.id, args.reason),
            "skip": lambda: evidence.skip(args.reason),
        }[args.command]()


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        code, answer = execute(parser().parse_args())
    except Refused as e:
        code, answer = e.code, {"ok": False, "error": str(e), **e.details}
    print(json.dumps(answer, ensure_ascii=False, indent=2))
    sys.exit(code)
