"""Turn a test runner's report into cases. The only place that knows report formats."""
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"


@dataclass
class Case:
    name: str
    status: str
    file: str | None = None   # path as the report gives it
    group: str | None = None  # class or module the report puts the test in
    kind: str | None = None   # assertion | error | unknown, for a failure
    message: str = ""
    target: str | None = None  # the test binary, where names are unique only within one


class Junit:
    merge_stderr = False
    unique_names = False
    _control = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")
    _assertion = re.compile(r"AssertionError|ERR_ASSERTION|DID NOT RAISE|^assert\b", re.M)
    _error = re.compile(r"\b\w*(?:Error|Exception)\b")

    def read(self, text: str) -> list[Case]:
        start = re.search(r"<\?xml|<testsuites?\b", text)
        end = max(text.rfind("</testsuites>") + 13 if "</testsuites>" in text else -1,
                  text.rfind("</testsuite>") + 12 if "</testsuite>" in text else -1)
        if not start:
            return []
        try:
            root = ET.fromstring(self._control.sub("", text[start.start():end if end > 0 else None]))
        except ET.ParseError:
            return []
        return [self._case(e) for e in root.iter("testcase")]

    def _case(self, element) -> Case:
        case = Case(element.get("name", ""), PASSED, element.get("file"), element.get("classname"))
        for tag in ("failure", "error"):
            found = element.find(tag)
            if found is not None:
                text = "\n".join(filter(None, (found.get("type"), found.get("message"), found.text)))
                case.status, case.message = FAILED, text
                case.kind = ("assertion" if self._assertion.search(text)
                             else "error" if self._error.search(text) else "unknown")
                return case
        if element.find("skipped") is not None:
            case.status = SKIPPED
        return case


class DartJson:
    merge_stderr = False
    unique_names = False

    def read(self, text: str) -> list[Case]:
        suites, tests, cases = {}, {}, []
        for line in text.split("\n"):  # not splitlines: it also splits inside texts
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "suite":
                suites[event["suite"]["id"]] = event["suite"].get("path")
            elif kind == "testStart":
                test = event["test"]
                tests[test["id"]] = Case(test["name"], SKIPPED, suites.get(test.get("suiteID")))
            elif kind == "error" and event.get("testID") in tests:
                case = tests[event["testID"]]
                case.kind = case.kind or ("assertion" if event.get("isFailure") else "error")
                case.message += f"{event.get('error', '')}\n{event.get('stackTrace', '')}"
            elif kind == "testDone" and event.get("testID") in tests and not event.get("hidden"):
                case = tests[event["testID"]]
                if not event.get("skipped"):
                    case.status = PASSED if event.get("result") == "success" else FAILED
                cases.append(case)
        return cases


class Cargo:
    merge_stderr = True  # the line naming the test binary goes to stderr
    unique_names = True  # a unit test is named by its module path within its binary, without a file
    _binary = re.compile(r"^\s+Running (unittests )?(\S+) \(")
    _test = re.compile(r"^test (.+?)(?: - should panic)? \.\.\. (ok|FAILED|ignored)")
    _section = re.compile(r"^---- (.+?)(?: - should panic)? stdout ----$")

    def read(self, text: str) -> list[Case]:
        cases, failed, current, file, target = [], {}, None, None, None
        for line in text.splitlines():
            if m := self._binary.match(line):
                file, target, failed, current = (None if m[1] else m[2]), m[2], {}, None
            elif line.startswith("   Doc-tests "):
                file, failed, current = None, {}, None
            elif m := self._test.match(line):
                case = Case(m[1], {"ok": PASSED, "FAILED": FAILED, "ignored": SKIPPED}[m[2]], file, target=target)
                cases.append(case)
                if case.status == FAILED:
                    case.kind = "unknown"
                    failed[case.name] = case
            elif m := self._section.match(line):
                current = failed.get(m[1])
            elif line == "failures:":
                current = None
            elif current is not None:
                current.message += line + "\n"
        for case in cases:
            if re.search(r"^assertion .*failed", case.message, re.M):
                case.kind = "assertion"
        return cases


READERS = {"junit": Junit(), "dart-json": DartJson(), "cargo": Cargo()}
