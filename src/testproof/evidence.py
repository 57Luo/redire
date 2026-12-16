"""The commands: record red and green, break the code on purpose, and judge the evidence."""
import difflib
import json
import sys
from pathlib import Path

from testproof import inline, runner
from testproof.errors import Refused
from testproof.project import Project, Suite, digest, git, matches
from testproof.runner import EXCERPT, Test
from testproof.store import Store

KILLED, SURVIVED, WRONG_TEST, NOT_RUN, TIMEOUT = "killed", "survived", "wrong-test", "not-run", "timeout"
# A mutation that did not run says nothing about the tests, so it needs no answer.
OPEN = (SURVIVED, WRONG_TEST, TIMEOUT)


def _load(path: str, what: str, fields: dict[str, type]) -> list[dict]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise Refused(f"the {what} cannot be read: {e}") from None
    if not isinstance(value, list) or not value:
        raise Refused(f"the {what} must be a non-empty list")
    for item in value:
        for key, kind in fields.items():
            if not isinstance(item, dict) or not isinstance(item.get(key), kind):
                raise Refused(f"the {what} needs '{key}' in every item: {json.dumps(item, ensure_ascii=False)[:200]}")
    return value


def _reason(text: str) -> str:
    if not text.strip():
        raise Refused("--reason must say why")
    return text.strip()


class Evidence:
    def __init__(self, project: Project, store: Store, group: str):
        self.project, self.store, self.group = project, store, group
        self.events = store.events(group)

    # --- records -------------------------------------------------------------------------------

    def last(self, kind: str) -> dict | None:
        return next((e for e in reversed(self.events) if e["event"] == kind), None)

    def record(self, kind: str, /, **values) -> None:
        self.store.append(self.group, {"event": kind, **values})
        self.events = self.store.events(self.group)

    def red_record(self) -> dict:
        found = self.last("red")
        if found is None:
            raise Refused(f"group '{self.group}' has no red record; run 'testproof red' first", 1)
        return found

    def tests(self, mapping: list[dict]) -> dict[str, list[Test]]:
        return {r["requirement"]: [Test(**{k: t[k] for k in ("suite", "file", "name")}) for t in r["tests"]]
                for r in mapping}

    def suites(self, mapping: list[dict]) -> list[Suite]:
        names = sorted({t["suite"] for r in mapping for t in r["tests"]})
        gone = [n for n in names if n not in self.project.suites]
        if gone:
            raise Refused(f"unknown suite: {', '.join(gone)}")
        return [self.project.suites[n] for n in names]

    def fingerprint(self, mapping: list[dict]) -> str:
        suites = self.suites(mapping)
        commands = [[s.name, s.run, s.format, s.cwd, s.env] for s in suites]
        content = [*self.project.content(suites), mapping, commands]
        return digest(json.dumps(content, sort_keys=True).encode("utf-8"))

    # --- red and green -------------------------------------------------------------------------

    def red(self, map_path: str, reason: str | None) -> tuple[int, dict]:
        mapping = self._mapping(map_path)
        suites, previous = self.suites(mapping), self.last("red")
        code, material = self.project.content(suites)
        changed = self._changed(previous["material"], material) if previous else []
        if changed and reason is None:
            raise Refused("tests changed since the last red; give --reason to record them as the new baseline", 1,
                          changed_tests=changed)
        reason = _reason(reason) if reason is not None else None
        # The earlier red belongs to the earlier tests. Any change may have emptied one of them.
        seen_red = {(t["suite"], t["file"], t["name"]) for t in previous["tests"] if t["status"] == "red"} \
            if previous and not changed else set()
        done = runner.run(self.project, [t for ts in self.tests(mapping).values() for t in ts])
        tests = []
        for test, outcome in done.outcomes.items():
            row = {**vars(test), "status": "red", "kind": outcome.kind, "message": outcome.message}
            if outcome.status == "not-run":
                row["status"] = NOT_RUN
            elif outcome.status == "passed":
                # Unchanged tests keep their red when the implementation exists by now.
                row["status"] = "red" if (test.suite, test.file, test.name) in seen_red else "already-green"
            tests.append(row)
        if any(t["status"] == NOT_RUN for t in tests):
            return 1, {"ok": False, "tests": tests, "timed_out": done.timed_out, "output": done.output,
                       "error": "some tests are not in the report: the name is wrong, or the code does not build or load"}
        self.record("red", map=mapping, material=material, tests=tests, reason=reason if changed else None,
                    changed_tests=changed, snapshot=previous["snapshot"] if previous else self.project.snapshot(code))
        return 0, {"ok": True, "tests": tests}

    def green(self) -> tuple[int, dict]:
        red = self.red_record()
        mapping = red["map"]
        changed = self._changed(red["material"], self.project.content(self.suites(mapping))[1])
        if changed:
            raise Refused("tests changed since red; restore them, or run 'testproof red' again with --reason", 1,
                          changed_tests=changed)
        mark = self.fingerprint(mapping)
        done = runner.run(self.project, [t for ts in self.tests(mapping).values() for t in ts])
        tests = [{**vars(t), **vars(o)} for t, o in done.outcomes.items()]
        ok = all(t["status"] == "passed" for t in tests)
        self.record("green", ok=ok, fingerprint=mark, seconds=done.seconds)
        return (0, {"ok": True, "tests": tests}) if ok else (
            1, {"ok": False, "tests": tests, "timed_out": done.timed_out, "output": done.output,
                "error": "not every test passed"})

    @staticmethod
    def _changed(old: dict, new: dict) -> list[str]:
        return sorted(p for p in {*old, *new} if old.get(p) != new.get(p))

    def _mapping(self, path: str) -> list[dict]:
        mapping = _load(path, "map", {"requirement": str, "tests": list})
        names = [r["requirement"] for r in mapping]
        if len(set(names)) != len(names):
            raise Refused("the map lists a requirement twice")
        suites = {s.name: s for s in self.suites(
            [{"tests": [t if isinstance(t, dict) and "suite" in t else {"suite": "?"} for t in r["tests"]]} for r in mapping])}
        files = set(self.project.files())
        for r in mapping:
            if not r["tests"]:
                raise Refused(f"requirement '{r['requirement']}' has no test")
            for t in r["tests"]:
                if not all(isinstance(t.get(k), str) and t[k] for k in ("file", "name")):
                    raise Refused(f"a test of '{r['requirement']}' needs suite, file and name")
                suite = suites[t["suite"]]
                patterns = suite.tests + (suite.code if suite.inline_tests else [])
                if t["file"] not in files or not matches(t["file"], patterns):
                    raise Refused(f"not a test file of suite '{suite.name}': {t['file']}")
        return [{"requirement": r["requirement"],
                 "tests": [{k: t[k] for k in ("suite", "file", "name")} for t in r["tests"]]} for r in mapping]

    # --- view ----------------------------------------------------------------------------------

    def view(self, context: int) -> tuple[int, dict]:
        red = self.red_record()
        suites, parts = self.suites(red["map"]), []
        now = set(self.project.content(suites)[0])
        for path in sorted(now | set(red["snapshot"])):
            kind = next((s.inline_tests for s in suites if s.inline_tests), None)
            old = git(self.project.root, "cat-file", "blob", red["snapshot"][path]) if path in red["snapshot"] else b""
            new = (self.project.root / path).read_bytes() if path in now else b""
            if b"\0" in old + new:
                continue
            old, new = (inline.without_tests(kind, b.decode("utf-8", "replace").replace("\r\n", "\n")).splitlines()
                        for b in (old, new))
            parts += difflib.unified_diff(old, new, f"a/{path}", f"b/{path}", lineterm="", n=context)
        return 0, {"requirements": [r["requirement"] for r in red["map"]], "diff": "\n".join(parts)}

    # --- mutate --------------------------------------------------------------------------------

    def _apply(self, item: dict) -> tuple[bytes, bytes]:
        """Original and changed content. Raises ValueError with the problem."""
        suite = self.project.code_suite(item["file"])
        if suite is None:
            raise ValueError(f"{item['file']} is not implementation code of any suite")
        if not (self.project.root / item["file"]).resolve().is_relative_to(self.project.root.resolve()):
            raise ValueError(f"{item['file']} is a link to a file outside the project")
        original = (self.project.root / item["file"]).read_bytes()
        find, replace = item["find"], item["replace"]
        if b"\r\n" in original:
            find, replace = (t.replace("\r\n", "\n").replace("\n", "\r\n") for t in (find, replace))
        try:
            text = original.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError(f"{item['file']} is not UTF-8 text") from None
        count = text.count(find) if find else 0
        if count != 1:
            raise ValueError(f"'find' occurs {count} times in {item['file']}, it must occur once"
                             + (self._hint(text, find) if count == 0 else ""))
        if find == replace:
            raise ValueError("the mutation changes nothing")
        start = text.index(find)
        if any(a < start + len(find) and start < b for a, b in inline.regions(suite.inline_tests, text)):
            raise ValueError("'find' is inside a test, not implementation code")
        return original, (text[:start] + replace + text[start + len(find):]).encode("utf-8")

    @staticmethod
    def _hint(text: str, find: str) -> str:
        """The text of the file that differs from 'find' only in whitespace, if there is exactly one."""
        kept = [i for i, c in enumerate(text) if not c.isspace()]
        packed, wanted = "".join(text[i] for i in kept), "".join(find.split())
        if not wanted or packed.count(wanted) != 1:
            return ""
        at = packed.index(wanted)
        found = text[kept[at]:kept[at + len(wanted) - 1] + 1].replace("\r\n", "\n")
        return f"; only the whitespace differs from this text: {found}"

    def _plan(self, path: str, requirements) -> list[dict]:
        plan = _load(path, "plan", {"id": str, "requirement": str, "file": str, "find": str, "replace": str, "intent": str})
        problems, ids = [], set()
        for item in plan:
            try:
                if item["id"] in ids:
                    raise ValueError("the id is used twice")
                ids.add(item["id"])
                if item["requirement"] not in requirements:
                    raise ValueError(f"unknown requirement '{item['requirement']}'")
                self._apply(item)
            except ValueError as e:
                problems.append(f"{item['id']}: {e}")
        if problems:
            raise Refused("the plan is refused, nothing was run. " + "; ".join(problems))
        keys = ("id", "requirement", "file", "find", "replace", "intent")
        return [{**{k: i[k] for k in keys}, "key": self._key(i)} for i in plan]

    @staticmethod
    def _key(item: dict) -> str:
        """Identity of a mutation by what it does; an id can be reused for another one."""
        return digest(json.dumps([item[k] for k in ("requirement", "file", "find", "replace")]).encode("utf-8"))

    def current_green(self) -> dict | None:
        red, green = self.last("red"), self.last("green")
        if red and green and green["ok"] and green["fingerprint"] == self.fingerprint(red["map"]):
            return green
        return None

    def mutate(self, plan_path: str) -> tuple[int, dict]:
        mapping = self.red_record()["map"]
        by_requirement = self.tests(mapping)
        plan = self._plan(plan_path, by_requirement)
        green = self.current_green()
        if green is None:
            raise Refused("there is no green record for the current content; run 'testproof green' first", 1)
        mark, everything = green["fingerprint"], [t for ts in by_requirement.values() for t in ts]
        limits = {name: max(60.0, 10 * s) for name, s in green["seconds"].items()}
        results = []
        done_before = {e["key"]: e for e in self.confirmed_mutations() if e["fingerprint"] == mark}
        if not self._confirmed(mark) or any(i["key"] not in done_before for i in plan):
            self.record("batch", fingerprint=mark)
        for number, item in enumerate(plan, 1):
            known = done_before.get(item["key"])
            if known is None:
                print(f"[{number}/{len(plan)}] {item['id']}: {item['intent']}", file=sys.stderr, flush=True)
                own = by_requirement[item["requirement"]]
                used = {t.suite for t in own}
                original, changed = self._apply(item)
                with self.store.mutated(item["file"], original, changed):
                    done = runner.run(self.project, [t for t in everything if t.suite in used], limits)
                verdict = self._classify(own, done)
                self.record("mutation", fingerprint=mark, **item, **verdict)
                results.append({"id": item["id"], "requirement": item["requirement"], **verdict, "reused": False})
            else:
                results.append({"id": item["id"], "requirement": item["requirement"], "reused": True,
                                **{k: known[k] for k in ("result", "kind", "killed_by", "message", "output", "failed")}})
        restored = self._confirm(mark, everything, limits)
        ok = restored and all(r["result"] == KILLED for r in results)
        answer = {"ok": ok, "results": results, "restored": restored}
        if not restored:
            answer["error"] = "the tests do not pass on the restored source; they are unstable, or the source changed meanwhile"
        return 0 if ok else 1, answer

    @staticmethod
    def _classify(own: list[Test], done: runner.Run) -> dict:
        failed = [t for t in own if done.outcomes[t].status == "failed"]
        verdict = {"result": SURVIVED, "kind": None, "killed_by": [t.name for t in failed], "message": "", "output": "",
                   "failed": [[t.suite, t.file, t.name] for t, o in done.outcomes.items() if o.status == "failed"]}
        if done.timed_out:
            return {**verdict, "result": TIMEOUT, "output": done.output}
        if failed:
            kinds = [done.outcomes[t].kind for t in failed]
            first = kinds.index("assertion") if "assertion" in kinds else 0
            return {**verdict, "result": KILLED, "kind": kinds[first], "message": done.outcomes[failed[first]].message}
        if any(done.outcomes[t].status == "not-run" for t in own):
            return {**verdict, "result": NOT_RUN, "output": done.output}
        others = [f"{t.name}: {o.message}" for t, o in done.outcomes.items() if o.status == "failed"]
        return {**verdict, "result": WRONG_TEST, "message": "\n".join(others)[:EXCERPT]} if others else verdict

    def _confirmed(self, mark: str) -> bool:
        """Whether the tests passed on the restored source after the last mutation."""
        for event in reversed(self.events):
            if event["event"] == "restored":
                return event["ok"] and event["fingerprint"] == mark
            if event["event"] in ("mutation", "batch"):
                return False
        return False

    def confirmed_mutations(self) -> list[dict]:
        """Mutations of the batches after which the tests passed on the restored source.

        In any other batch something else may have failed the tests, so its kills prove nothing.
        """
        confirmed, batch = [], []
        for event in self.events:
            if event["event"] == "batch":
                batch = []
            elif event["event"] == "mutation":
                batch.append(event)
            elif event["event"] == "restored":
                confirmed += batch if event["ok"] else []
                batch = []
        return confirmed

    def _confirm(self, mark: str, tests: list[Test], limits: dict) -> bool:
        if not self._confirmed(mark):
            done = runner.run(self.project, tests, limits)
            ok = all(o.status == "passed" for o in done.outcomes.values())
            same = self.fingerprint(self.red_record()["map"]) == mark
            self.record("restored", fingerprint=mark, ok=ok and same)
        return self._confirmed(mark)

    # --- decisions -----------------------------------------------------------------------------

    def uncaught(self) -> dict[str, list[dict]]:
        """Mutations the tests did not catch, by what became of them: open, accepted or gone.

        One stays open when the content changes or when it no longer runs. It ends when a
        confirmed batch catches it, when it is accepted, or when the code it changes is gone.
        """
        confirmed, left = {id(e) for e in self.confirmed_mutations()}, {}
        for event in self.events:
            if event["event"] == "mutation":
                if event["result"] in OPEN:
                    left[event["key"]] = event
                elif event["result"] == KILLED and id(event) in confirmed:
                    left.pop(event["key"], None)
        accepted = {e["key"]: e for e in self.events if e["event"] == "accept"}
        found = {"open": [], "accepted": [], "gone": []}
        for key, event in left.items():
            if not self._still_there(event):
                found["gone"].append(event)
            elif key in accepted:
                found["accepted"].append(accepted[key])
            else:
                found["open"].append(event)
        return found

    def _still_there(self, item: dict) -> bool:
        """Whether the code of a mutation exists, even if repeated or spaced differently."""
        if self.project.code_suite(item["file"]) is None:
            return False
        text = (self.project.root / item["file"]).read_text(encoding="utf-8", errors="replace")
        return "".join(item["find"].split()) in "".join(text.split())

    def accept(self, ident: str, reason: str) -> tuple[int, dict]:
        reason = _reason(reason)
        found = [e for e in self.uncaught()["open"] if e["id"] == ident]
        if not found:
            raise Refused(f"no open mutation with id '{ident}'", 1)
        for event in found:
            self.record("accept", id=ident, key=event["key"], result=event["result"], intent=event["intent"], reason=reason)
        return 0, {"ok": True, "accepted": len(found)}

    def skip(self, reason: str) -> tuple[int, dict]:
        mapping, reason = self.red_record()["map"], _reason(reason)
        self.record("skip", fingerprint=self.fingerprint(mapping), reason=reason)
        return 0, {"ok": True}

    def status(self) -> tuple[int, dict]:
        red, missing = self.last("red"), []
        if red is None:
            return 1, {"ok": False, "group": self.group, "missing": [{"what": "no-red"}],
                       "exceptions": [], "notes": []}
        green = self.current_green()
        mark = green["fingerprint"] if green else None
        skipped = [e for e in self.events if e["event"] == "skip" and e["fingerprint"] == mark] if mark else []
        if green is None:
            missing.append({"what": "no-green", "detail": "no passing green for the current content"})
        elif not skipped:
            tried = [e for e in self.confirmed_mutations() if e["fingerprint"] == mark]
            kills = [e for e in tried if e["result"] == KILLED]
            for r in red["map"]:
                if not any(k["requirement"] == r["requirement"] for k in kills):
                    missing.append({"what": "no-kill", "requirement": r["requirement"]})
            # A test has been red whichever requirement the mutation was aimed at.
            seen_red = {tuple(t) for e in tried for t in e["failed"]}
            passed_early = {(t["suite"], t["file"], t["name"]) for t in red["tests"] if t["status"] == "already-green"}
            for r in red["map"]:
                for t in r["tests"]:
                    if (t["suite"], t["file"], t["name"]) in passed_early - seen_red:
                        missing.append({"what": "never-red", "requirement": r["requirement"], "test": t["name"]})
            if not self._confirmed(mark) and any(e["event"] == "batch" and e["fingerprint"] == mark for e in self.events):
                missing.append({"what": "not-confirmed", "detail": "mutate did not finish; run it again"})
        uncaught = self.uncaught()
        for event in uncaught["open"]:
            missing.append({"what": "survivor", "id": event["id"], "result": event["result"],
                            "requirement": event["requirement"], "intent": event["intent"]})
        notes = [{"what": "tests-changed", "files": e["changed_tests"], "reason": e["reason"]}
                 for e in self.events if e["event"] == "red" and e["changed_tests"]]
        notes += [{"what": "survivor-code-gone", "id": e["id"], "intent": e["intent"]} for e in uncaught["gone"]]
        exceptions = [{"what": "accepted", "id": e["id"], "intent": e["intent"], "reason": e["reason"]}
                      for e in uncaught["accepted"]]
        exceptions += [{"what": "skipped", "reason": e["reason"]} for e in skipped]
        return 1 if missing else 3 if exceptions else 0, {
            "ok": not missing and not exceptions, "group": self.group,
            "missing": missing, "exceptions": exceptions, "notes": notes}
