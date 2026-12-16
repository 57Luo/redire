"""Run one suite's command and find the expected tests in its report."""
import os
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from testproof.errors import Refused
from testproof.project import Project, Suite
from testproof.readers import FAILED, READERS, SKIPPED, Case

DEFAULT_LIMIT = 1800.0
EXCERPT = 2000


@dataclass(frozen=True)
class Test:
    suite: str
    file: str
    name: str


@dataclass
class Outcome:
    status: str  # passed | failed | not-run
    kind: str | None = None
    message: str = ""


@dataclass
class Run:
    outcomes: dict[Test, Outcome] = field(default_factory=dict)
    timed_out: bool = False
    seconds: dict[str, float] = field(default_factory=dict)
    output: str = ""


def _command(suite: Suite, cwd: Path, root: Path, tests: list[Test], report: Path) -> list[str]:
    values = {
        "{files}": sorted({Path(os.path.relpath(root / t.file, cwd)).as_posix() for t in tests}),
        "{names}": sorted({t.name for t in tests}),
    }
    args = []
    for token in shlex.split(suite.run):
        args += values[token] if token in values else [token.replace("{report}", str(report))]
    path = {**os.environ, **suite.env}.get("PATH")
    program = shutil.which(args[0], path=path)
    if program is None:
        raise Refused(f"suite '{suite.name}': program not found: {args[0]}")
    return [program, *args[1:]]


def _stop_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, timeout=30)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.kill()
    process.wait(timeout=30)


class Places:
    """Find the test file that a report means. Paths are relative to the project root.

    A report names a file relative to the suite's cwd, to the root, or to some directory
    in between, and sometimes only as a dotted module name. A place that fits no known
    file, or several, is never taken for the expected one.
    """

    UNKNOWN = ""

    def __init__(self, root: Path, cwd: str, known: list[str], ran: list[str] | None = None):
        self.root, self.known, self.ran = root, known, known if ran is None else ran
        base = PurePosixPath(cwd.replace("\\", "/")).as_posix()
        self.base = "" if base == "." else base + "/"

    def of(self, case: Case) -> str | None:
        """The file, UNKNOWN for a place that identifies no single file, None for no place at all."""
        if case.file:
            return self._path(case.file)
        if not case.group:
            return None
        return self._path(case.group) if self._is_path(case.group) else self._dotted(case.group)

    def _is_path(self, place: str) -> bool:
        return PurePosixPath(place).suffix in {PurePosixPath(f).suffix for f in self.known}

    def in_module(self, case: Case, path: str) -> bool:
        """Whether the report puts the case in this file's module: its tests are functions, not titles."""
        return bool(case.group) and not self._is_path(case.group) and self._dotted(case.group) == path

    def _path(self, place: str) -> str:
        if os.path.isabs(place):
            try:
                place = Path(place).resolve().relative_to(self.root.resolve()).as_posix()
            except ValueError:
                return self.UNKNOWN
            return self._one(lambda f: self._fold(f) == self._fold(place))
        place = self._fold(os.path.normpath(place).replace("\\", "/"))
        return (self._one(lambda f: self._fold(f) == self._fold(self.base) + place)
                or self._one(lambda f: self._fold(f) == place)
                or self._one(lambda f: self._fold(f).endswith("/" + place)))

    def _dotted(self, group: str) -> str | None:
        def fits(name: str) -> bool:
            return f"{group}.".startswith(name + ".")

        def module(path: str) -> str:
            return str(PurePosixPath(path).with_suffix("")).replace("/", ".")

        local = {f: module(f[len(self.base):]) for f in self.known if f.startswith(self.base)}
        full = {f: module(f) for f in self.known}
        for names in (local, full):
            found = [f for f, name in names.items() if fits(name)]
            if found:
                return found[0] if len(found) == 1 else self.UNKNOWN
        found = [f for f, name in full.items()
                 if any(fits(name[i + 1:]) for i, c in enumerate(name) if c == ".")]
        return None if not found else found[0] if len(found) == 1 else self.UNKNOWN

    def _one(self, test) -> str:
        found = [f for f in self.known if test(f)]
        return found[0] if len(found) == 1 else self.UNKNOWN

    @staticmethod
    def _fold(path: str) -> str:
        return path.casefold() if os.name == "nt" else path


def _has_name(case: Case, name: str) -> bool:
    dotted = name.replace("::", ".")
    return case.name == name or bool(case.group) and "." in dotted and f"{case.group}.{case.name}".endswith("." + dotted)


def _parameters_of(case: Case, name: str) -> bool:
    """Whether the case is one set of parameters, 'name[...]', of the test."""
    return "[" in case.name and _has_name(Case(case.name.partition("[")[0], case.status, group=case.group), name)


def outcome(test: Test, cases: list[Case], places: Places, unique_names: bool) -> Outcome:
    # In a title the brackets are part of the name, so 'a[x]' is another test than 'a'.
    named = [(c, places.of(c)) for c in cases if _has_name(c, test.name)
             or _parameters_of(c, test.name) and places.in_module(c, test.file)]
    found = [c for c, place in named if place == test.file]
    if not found and (unique_names or set(places.ran) == {test.file}):
        found = [c for c, place in named if place is None]
        if len({c.target for c in found}) > 1:
            return Outcome("not-run", message="several test binaries have this name; use one suite for each")
    for case in found:
        if case.status == FAILED:
            return Outcome("failed", case.kind, case.message.strip()[:EXCERPT])
    if any(c.status == SKIPPED for c in found):
        return Outcome("not-run", message="skipped, at least in part")
    if not found:
        return Outcome("not-run", message="the report has this name, but not clearly for this file" if named
                       else "not in the report")
    return Outcome("passed")


def run(project: Project, tests: list[Test], limits: dict[str, float] | None = None) -> Run:
    result = Run()
    for name in sorted({t.suite for t in tests}):
        suite = project.suites[name]
        _run_suite(project, suite, [t for t in tests if t.suite == name],
                   suite.timeout or (limits or {}).get(name, DEFAULT_LIMIT), result)
    return result


def _run_suite(project: Project, suite: Suite, tests: list[Test], limit: float, result: Run) -> None:
    cwd = (project.root / suite.cwd).resolve()
    if not cwd.is_dir():
        raise Refused(f"suite '{suite.name}': cwd does not exist: {suite.cwd}")
    reader = READERS[suite.format]
    with tempfile.TemporaryDirectory(prefix="testproof-", ignore_cleanup_errors=True) as scratch:
        report, out, err = (Path(scratch) / n for n in ("report", "out", "err"))
        args = _command(suite, cwd, project.root, tests, report)
        started, timed_out = time.monotonic(), False
        # Output goes to files: a pipe would stay open while an orphaned grandchild holds it.
        with out.open("wb") as o, err.open("wb") as e:
            process = subprocess.Popen(args, cwd=cwd, env={**os.environ, **suite.env}, stdin=subprocess.DEVNULL,
                                       stdout=o, stderr=o if reader.merge_stderr else e,
                                       start_new_session=os.name != "nt")
            try:
                process.wait(timeout=limit)
            except subprocess.TimeoutExpired:
                timed_out = True
                _stop_tree(process)
            except BaseException:
                _stop_tree(process)
                raise
        result.seconds[suite.name] = round(time.monotonic() - started, 3)
        stdout, stderr = (p.read_text(encoding="utf-8", errors="replace") for p in (out, err))
        if "{report}" in suite.run:
            text = report.read_text(encoding="utf-8", errors="replace") if report.is_file() else ""
        else:
            text = stdout
    result.timed_out |= timed_out
    result.output += (stdout + stderr)[-EXCERPT:]
    cases = [] if timed_out else reader.read(text)
    mapped = sorted({t.file for t in tests})
    known = sorted({*project.test_files(suite), *mapped})
    places = Places(project.root, suite.cwd, known, mapped if "{files}" in suite.run else known)
    for test in tests:
        result.outcomes[test] = outcome(test, cases, places, reader.unique_names)
