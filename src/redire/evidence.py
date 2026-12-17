"""The commands: record red and green, break the code on purpose, and judge the evidence."""
import difflib
import json
import math
import sys
from pathlib import Path

from redire import guide, inline, runner
from redire.errors import Refused
from redire.project import Project, Suite, digest, git, matches
from redire.runner import EXCERPT, Test
from redire.store import Store

KILLED, SURVIVED, WRONG_TEST, NOT_RUN, TIMEOUT = "killed", "survived", "wrong-test", "not-run", "timeout"


def _load(path: str, what: str, fields: dict[str, type]) -> list[dict]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise Refused(f"the {what} cannot be read: {e}") from None
    example = guide.MAP_EXAMPLE if what == "map" else guide.PLAN_EXAMPLE
    if not isinstance(value, list) or not value:
        raise Refused(f"the {what} must be a non-empty list", example=example)
    for item in value:
        for key, kind in fields.items():
            if not isinstance(item, dict) or not isinstance(item.get(key), kind):
                raise Refused(f"the {what} needs '{key}' in every item: {json.dumps(item, ensure_ascii=False)[:200]}",
                              example=example)
    return value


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
            raise Refused(f"group '{self.group}' has no red record; run 'redire red' first", 1)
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
        if reason is not None and not reason.strip():
            raise Refused("--reason must say why")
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
        self.record("red", map=mapping, material=material, tests=tests, reason=reason.strip() if changed else None,
                    changed_tests=changed, snapshot=previous["snapshot"] if previous else self.project.snapshot(code))
        return 0, {"ok": True, "tests": tests}

    def green(self) -> tuple[int, dict]:
        red = self.red_record()
        mapping = red["map"]
        changed = self._changed(red["material"], self.project.content(self.suites(mapping))[1])
        if changed:
            raise Refused("tests changed since red; restore them, or run 'redire red' again with --reason", 1,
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
        mapping = self._read_map(path)
        names = [r["requirement"] for r in mapping]
        if len(set(names)) != len(names):
            raise Refused("the map lists a requirement twice")
        suites, files = {s.name: s for s in self.suites(mapping)}, set(self.project.files())
        for r in mapping:
            if not r["tests"]:
                raise Refused(f"requirement '{r['requirement']}' has no test")
            for t in r["tests"]:
                suite = suites[t["suite"]]
                patterns = suite.tests + (suite.code if suite.inline_tests else [])
                if t["file"] not in files or not matches(t["file"], patterns):
                    raise Refused(f"not a test file of suite '{suite.name}': {t['file']}")
        return mapping

    def _read_map(self, path: str) -> list[dict]:
        return self._rows(_load(path, "map", {"requirement": str, "tests": list}))

    @staticmethod
    def _rows(mapping: list[dict]) -> list[dict]:
        """The map without extra keys, so that two maps can be compared."""
        for r in mapping:
            for t in r["tests"]:
                if not isinstance(t, dict) or not all(isinstance(t.get(k), str) and t[k] for k in ("suite", "file", "name")):
                    raise Refused(f"a test of '{r['requirement']}' needs suite, file and name", example=guide.MAP_EXAMPLE)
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
        return 0, {"how_to_choose": guide.HOW_TO_CHOOSE, "plan_example": guide.PLAN_EXAMPLE,
                   "requirements": [r["requirement"] for r in red["map"]], "files": sorted(now), "diff": "\n".join(parts)}

    # --- mutate --------------------------------------------------------------------------------

    def _apply(self, item: dict) -> tuple[bytes, bytes]:
        """Original and changed content. Raises ValueError with the problem."""
        # Only the mapped suites are in the fingerprint. Another file could change unnoticed later.
        suite = self.project.code_suite(item["file"], self.suites(self.red_record()["map"]))
        if suite is None:
            raise ValueError(f"{item['file']} is not implementation code of a suite in the map")
        path = self.project.root / item["file"]
        if not path.resolve().is_relative_to(self.project.root.resolve()):
            raise ValueError(f"{item['file']} is a link to a file outside the project")
        if path.stat().st_nlink > 1:
            raise ValueError(f"{item['file']} has another hard link, whose content would change as well")
        original = path.read_bytes()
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

    def _plan(self, path: str, requirements, code: int = 2) -> list[dict]:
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
            raise Refused("the plan does not fit the current code, nothing was run. " + "; ".join(problems), code)
        keys = ("id", "requirement", "file", "find", "replace", "intent")
        return [{**{k: i[k] for k in keys}, "key": self._key(i)} for i in plan]

    @staticmethod
    def _key(item: dict) -> str:
        """Identity of a mutation by what it does; an id can be reused for another one."""
        return digest(json.dumps([item[k] for k in ("requirement", "file", "find", "replace")]).encode("utf-8"))

    def current_green(self) -> dict | None:
        """The green record of the current content, unless the tests failed on it since.

        A green from before the latest red is not used: that red may belong to other tests,
        and green is the step that compares them.
        """
        red = self.last("red")
        if red is None:
            return None
        mark = self.fingerprint(red["map"])
        since = self.events[self.events.index(red):]
        runs = [e for e in since if e["event"] in ("green", "restored") and e["fingerprint"] == mark]
        greens = [e for e in runs if e["event"] == "green"]
        return greens[-1] if greens and runs[-1]["ok"] else None

    def results(self, mark: str) -> dict[str, dict]:
        """The latest result of every mutation on this content, by what the mutation does.

        Only batches after which the tests passed on the restored source count. In any other
        batch something else may have failed the tests, so its kills prove nothing.
        """
        latest, batch = {}, []
        for event in self.events:
            if event["event"] == "batch":
                batch = []
            elif event["event"] == "mutation" and event["fingerprint"] == mark:
                batch.append(event)
            elif event["event"] == "restored":
                if event["ok"]:
                    latest.update({e["key"]: e for e in batch})
                batch = []
        return latest

    @staticmethod
    def _refuse_if_too_long(suites: list[set[str]], seconds: dict[str, float], max_minutes: int) -> None:
        """'suites' holds the suites that each mutation to run needs."""
        # The check of the restored source runs every suite once more.
        total = sum(seconds[s] for used in suites for s in used) + sum(seconds.values())
        if total > 60 * max_minutes:
            minutes = math.ceil(total / 6) / 10
            raise Refused(f"{len(suites)} mutations would take about {minutes} minutes, more than {max_minutes}; nothing was "
                          f"mutated. Use fewer, or accept the time with --max-minutes {math.ceil(minutes)}", 1,
                          estimated_minutes=minutes, mutations=len(suites), seconds_per_run=seconds)

    def mutate(self, plan_path: str, blind: bool = False, *, max_minutes: int) -> tuple[int, dict]:
        mapping = self.red_record()["map"]
        by_requirement = self.tests(mapping)
        plan = self._plan(plan_path, by_requirement)
        green = self.current_green()
        if green is None:
            raise Refused("there is no green record for the current content; run 'redire green' first", 1)
        mark, everything = green["fingerprint"], [t for ts in by_requirement.values() for t in ts]
        limits = {name: max(60.0, 10 * s) for name, s in green["seconds"].items()}
        results = []
        # What was not caught last time, in a void batch too, runs first: it decides soonest whether a new test helps.
        last = {e["key"]: e["result"] for e in self.events if e["event"] == "mutation"}
        order = sorted(plan, key=lambda i: last.get(i["key"], KILLED) == KILLED)
        # Only a kill is reused. Any other result may have passed by now, so it is tried again.
        caught = {key: e for key, e in self.results(mark).items() if e["result"] == KILLED}
        to_run = [{t.suite for t in by_requirement[i["requirement"]]} for i in plan if i["key"] not in caught]
        if to_run:
            self._refuse_if_too_long(to_run, green["seconds"], max_minutes)
            self.record("batch", fingerprint=mark)
        for number, item in enumerate(order, 1):
            known = caught.get(item["key"])
            if known is None:
                print(f"[{number}/{len(plan)}] {item['id']}: {item['intent']}", file=sys.stderr, flush=True)
                own = by_requirement[item["requirement"]]
                used = {t.suite for t in own}
                original, changed = self._apply(item)
                with self.store.mutated(item["file"], original, changed):
                    done = runner.run(self.project, [t for t in everything if t.suite in used], limits)
                verdict = self._classify(own, done)
                self.record("mutation", fingerprint=mark, **item, **verdict)
                print(f"[{number}/{len(plan)}] {item['id']}: {verdict['result']}", file=sys.stderr, flush=True)
                results.append({"id": item["id"], "requirement": item["requirement"], **verdict, "reused": False})
            else:
                results.append({"id": item["id"], "requirement": item["requirement"], "reused": True,
                                **{k: known[k] for k in ("result", "kind", "killed_by", "message", "output", "failed")}})
        place = {item["id"]: n for n, item in enumerate(plan)}
        results.sort(key=lambda r: place[r["id"]])
        restored = all(r["reused"] for r in results) or self._confirm(mark, everything, limits)
        ok = restored and all(r["result"] == KILLED for r in results)
        if blind:  # the records keep everything; output is kept only where it explains why nothing ran
            shown = ("id", "requirement", "result", "reused")
            results = [{k: r[k] for k in (*shown, "output") if k in shown or r["result"] == NOT_RUN} for r in results]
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

    def _confirm(self, mark: str, tests: list[Test], limits: dict) -> bool:
        done = runner.run(self.project, tests, limits)
        passed = all(o.status == "passed" for o in done.outcomes.values())
        ok = passed and self.fingerprint(self.red_record()["map"]) == mark
        self.record("restored", fingerprint=mark, ok=ok)
        return ok

    # --- status --------------------------------------------------------------------------------

    def status(self, map_path: str, plan_path: str | None) -> tuple[int, dict]:
        """Is every item of this plan caught, by the tests of this map, on the current content?

        Both files come from whoever asks. Nothing is inferred from what was planned earlier.
        Without a plan, only red and green are judged, and the answer says so.
        """
        mapping = self._read_map(map_path)
        red, missing = self.last("red"), []
        green, weak = self.current_green(), []
        if red is None:
            missing.append({"what": "no-red", "detail": "run 'redire red' first"})
        elif red["map"] != mapping:
            missing.append({"what": "map-differs", "detail": "the recorded evidence belongs to another map; run 'redire red' with this one"})
        elif green is None:
            missing.append({"what": "no-green", "detail": "no passing run for the current content"})
        else:
            results = self.results(green["fingerprint"])
            plan = [] if plan_path is None else self._plan(plan_path, [r["requirement"] for r in mapping], code=1)
            for item in plan:
                found = results.get(item["key"])
                if found is None or found["result"] != KILLED:
                    missing.append({"what": "not-caught", "id": item["id"], "requirement": item["requirement"],
                                    "intent": item["intent"], "result": found["result"] if found else None})
                elif found["kind"] != "assertion":
                    # Invalid code that is loaded inside a test fails it as well; a person must tell the two apart.
                    weak.append({"what": "caught-without-assertion", "id": item["id"], "requirement": item["requirement"],
                                 "intent": item["intent"], "kind": found["kind"], "message": found["message"]})
            planned = {i["requirement"] for i in plan}
            missing += [{"what": "no-mutation", "requirement": r["requirement"]}
                        for r in mapping if plan_path is not None and r["requirement"] not in planned]
            # A test has been red whichever requirement the mutation was aimed at.
            seen_red = {tuple(t) for i in plan if i["key"] in results for t in results[i["key"]]["failed"]}
            seen_red |= {(t["suite"], t["file"], t["name"]) for t in red["tests"] if t["status"] == "red"}
            missing += [{"what": "never-red", "requirement": r["requirement"], "test": t["name"]}
                        for r in mapping for t in r["tests"] if (t["suite"], t["file"], t["name"]) not in seen_red]
        notes = [{"what": "tests-changed", "files": e["changed_tests"], "reason": e["reason"]}
                 for e in self.events if e["event"] == "red" and e["changed_tests"]] + weak
        if plan_path is None:
            notes.append({"what": "mutations-not-checked", "detail": "no --plan was given"})
        return 1 if missing else 0, {"ok": not missing, "group": self.group, "missing": missing, "notes": notes}

    # --- run -----------------------------------------------------------------------------------

    def run(self, map_path: str, plan_path: str, *, max_minutes: int) -> tuple[int, dict]:
        """green, mutate and status in a row. Wrong input is refused before any test runs."""
        mapping = self._read_map(map_path)
        if self.red_record()["map"] != mapping:
            raise Refused("the red record belongs to another map; run 'redire red' with this one", 1)
        self._plan(plan_path, [r["requirement"] for r in mapping])
        answer = {"ok": False, "group": self.group, "green": {"ok": True, "reused": True}, "mutate": None, "status": None}
        if self.current_green() is None:
            code, answer["green"] = self.green()
            if code:
                return code, answer
        answer["mutate"] = self.mutate(plan_path, max_minutes=max_minutes)[1]
        code, answer["status"] = self.status(map_path, plan_path)
        return code, {**answer, "ok": answer["status"]["ok"]}
