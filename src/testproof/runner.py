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


def _same(a: str, b: str) -> bool:
    return a.casefold() == b.casefold() if os.name == "nt" else a == b


def _names_file(case: Case, path: str) -> bool:
    """Whether the report places the case in the file. path is relative to the suite's cwd."""
    for place in filter(None, (case.file, case.group)):
        place = place.replace("\\", "/")
        if _same(place, path) or _same(place[-len(path) - 1:], "/" + path):
            return True
    if case.group and not case.file:
        dotted = str(PurePosixPath(path).with_suffix("")).replace("/", ".")
        return f".{case.group}.".find(f".{dotted}.") >= 0
    return False


def _has_name(case: Case, name: str) -> bool:
    if case.name == name or case.name.startswith(name + "["):
        return True
    dotted = name.replace("::", ".")
    if "." not in dotted or not case.group:
        return False
    full = f"{case.group}.{case.name}"
    return full.endswith("." + dotted) or f".{dotted}[" in full


def _outcome(test: Test, cases: list[Case], path: str, others: list[str]) -> Outcome:
    named = [c for c in cases if _has_name(c, test.name)]
    found = [c for c in named if _names_file(c, path)]
    if not found:
        # Some reports do not say where a test is. Never take one that is known to be elsewhere.
        found = [c for c in named if not c.file and not any(_names_file(c, o) for o in others)]
    for case in found:
        if case.status == FAILED:
            return Outcome("failed", case.kind, case.message.strip()[:EXCERPT])
    if not found or any(c.status == SKIPPED for c in found):
        return Outcome("not-run", message="skipped, at least in part" if found else "not in the report")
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
    base = suite.cwd.strip("./")

    def relative(path: str) -> str:
        return path[len(base) + 1:] if base and path.startswith(base + "/") else path

    known = {relative(p) for p in project.test_files(suite)}
    for test in tests:
        path = relative(test.file)
        result.outcomes[test] = _outcome(test, cases, path, sorted(known - {path}))
