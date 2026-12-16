"""The configured project: its suites, its files and their content hashes."""
import hashlib
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from testproof import inline
from testproof.errors import Refused
from testproof.readers import READERS

CONFIG = "testproof.toml"


@dataclass(frozen=True)
class Suite:
    name: str
    run: str
    format: str
    code: list[str]
    tests: list[str]
    cwd: str = "."
    inline_tests: str | None = None
    timeout: float | None = None
    env: dict[str, str] = field(default_factory=dict)


@lru_cache(maxsize=None)
def _glob(pattern: str) -> re.Pattern:
    parts = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    return re.compile("".join(parts.get(p) or re.escape(p) for p in re.split(r"(\*\*/|\*\*|\*|\?)", pattern) if p))


def matches(path: str, patterns) -> bool:
    return any(_glob(p).fullmatch(path) for p in patterns)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git(cwd, *args: str, data: bytes | None = None) -> bytes:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, input=data, capture_output=True, timeout=120)
    except FileNotFoundError:
        raise Refused("git is not installed") from None
    if done.returncode != 0:
        raise Refused(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def find_root(cwd: Path) -> Path:
    return Path(git(cwd, "rev-parse", "--show-toplevel").decode("utf-8").strip())


def _suite(name: str, table) -> Suite:
    where = f"{CONFIG}: suite '{name}'"
    if not isinstance(table, dict):
        raise Refused(f"{where} must be a table")
    unknown = set(table) - {f for f in Suite.__dataclass_fields__ if f != "name"}
    if unknown:
        raise Refused(f"{where} has unknown keys: {', '.join(sorted(unknown))}")
    for key in ("run", "format"):
        if not isinstance(table.get(key), str) or not table[key].strip():
            raise Refused(f"{where} needs '{key}' as text")
    for key in ("code", "tests"):
        value = table.get(key)
        if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
            raise Refused(f"{where} needs '{key}' as a list of globs")
    if table["format"] not in READERS:
        raise Refused(f"{where}: format must be one of {', '.join(READERS)}")
    if table.get("inline_tests") not in (None, *inline.INLINE):
        raise Refused(f"{where}: inline_tests must be one of {', '.join(inline.INLINE)}")
    if not isinstance(table.get("timeout", 1), (int, float)) or table.get("timeout", 1) <= 0:
        raise Refused(f"{where}: timeout must be a positive number of seconds")
    env = table.get("env", {})
    if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
        raise Refused(f"{where}: env must be a table of text values")
    return Suite(name=name, **table)


class Project:
    def __init__(self, root: Path):
        self.root = root
        try:
            config = tomllib.loads((root / CONFIG).read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            raise Refused(f"no {CONFIG} in {root}; run 'testproof init'") from None
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise Refused(f"{CONFIG} cannot be read: {e}") from None
        suites = config.get("suite")
        if not isinstance(suites, dict) or not suites:
            raise Refused(f"{CONFIG} defines no [suite.<name>]")
        self.suites = {name: _suite(name, table) for name, table in suites.items()}

    def files(self) -> list[str]:
        listed = git(self.root, "ls-files", "-co", "--exclude-standard", "-z").decode("utf-8")
        return sorted(p for p in set(listed.split("\0")) if p and (self.root / p).is_file())

    def test_files(self, suite: Suite) -> list[str]:
        return [p for p in self.files() if matches(p, suite.tests)]

    def code_suite(self, path: str, suites: list[Suite]) -> Suite | None:
        """The one of these suites for which the path is implementation code, or None."""
        if path not in self.files() or any(matches(path, s.tests) for s in self.suites.values()):
            return None
        return next((s for s in suites if matches(path, s.code)), None)

    def content(self, suites: list[Suite]) -> tuple[dict[str, str], dict[str, str]]:
        """Hashes of the implementation files and of the test material, by path."""
        code, tests = {}, {}
        for path in self.files():
            data = None
            for suite in suites:
                is_test = matches(path, suite.tests)
                if not is_test and not matches(path, suite.code):
                    continue
                data = data if data is not None else (self.root / path).read_bytes()
                if is_test:
                    tests[path] = digest(data)
                    continue
                code[path] = digest(data)
                if suite.inline_tests:
                    text = data.decode("utf-8", "replace")
                    own = [text[a:b] for a, b in inline.regions(suite.inline_tests, text)]
                    if own:
                        tests[path] = digest("\0".join(own).encode("utf-8"))
        return code, tests

    def snapshot(self, paths) -> dict[str, str]:
        """Store the files as git blobs, so that a later view can show what changed."""
        paths = sorted(paths)
        if not paths:
            return {}
        out = git(self.root, "hash-object", "-w", "--stdin-paths", data="\n".join(paths).encode("utf-8"))
        return dict(zip(paths, out.decode().split()))
