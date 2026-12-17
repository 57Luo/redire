"""Sample projects driven through the real command line, with their real test runners."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


class Project:
    def __init__(self, root: Path):
        self.root = root
        self.mapping, self.plan = MAP, [BREAK_VISIBLE, BREAK_TOTAL]
        root.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True, timeout=30)
        self.write(".gitignore", "__pycache__/\n")

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))

    def read(self, path: str) -> str:
        return (self.root / path).read_bytes().decode("utf-8")

    def json(self, name: str, value) -> str:
        # Kept in .git so that the input files are not part of the project.
        target = self.root / ".git" / name
        target.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return str(target)

    def env(self) -> dict:
        return {**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}

    def argv(self, *args: str) -> list[str]:
        return [sys.executable, "-m", "redire", *args]

    def run(self, *args: str):
        done = subprocess.run(self.argv(*args), cwd=self.root, env=self.env(), capture_output=True,
                              text=True, encoding="utf-8", timeout=280)
        self.stderr = done.stderr
        assert done.stdout.strip(), f"no output, exit {done.returncode}: {done.stderr}"
        answer = json.loads(done.stdout)
        # Some shells replace the exit code, so the answer must carry it too.
        assert answer.pop("exit_code") == done.returncode
        self.next = answer.pop("next", [])
        return done.returncode, answer

    def red(self, mapping, *extra):
        self.mapping = mapping
        return self.run("red", "--group", "g", "--map", self.json("map.json", mapping), *extra)

    def green(self):
        return self.run("green", "--group", "g")

    def mutate(self, plan):
        self.plan = plan
        return self.run("mutate", "--group", "g", "--plan", self.json("plan.json", plan))

    def verify(self, plan=None, mapping=None):
        """'redire run', by default with the map and the plan that were used last."""
        self.plan = plan or self.plan
        return self.run("run", "--group", "g", "--map", self.json("run-map.json", mapping or self.mapping),
                        "--plan", self.json("plan.json", self.plan))

    def records(self) -> list[dict]:
        path = self.root / ".git" / "redire" / "groups" / "g.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line] if path.exists() else []

    def status(self, plan=None, mapping=None):
        """By default, judge the map and the plan that were used last."""
        return self.run("status", "--group", "g", "--map", self.json("judged-map.json", mapping or self.mapping),
                        "--plan", self.json("judged-plan.json", plan or self.plan))


PY = Path(sys.executable).as_posix()

PY_CONFIG = f"""
[suite.py]
run = "'{PY}' -m pytest -q -p no:cacheprovider {{files}} --junitxml={{report}}"
format = "junit"
code = ["src/**"]
tests = ["tests/**"]
env = {{ PYTHONPATH = "src" }}
"""

STUB = "def visible(absent):\n    raise NotImplementedError\n\n\ndef total(items):\n    raise NotImplementedError\n"
GOOD = "def visible(absent):\n    return not absent\n\n\ndef total(items):\n    return sum(items)\n"
TESTS = (
    "from impl import total, visible\n\n\n"
    "def test_absent_hides():\n    assert visible(True) is False\n\n\n"
    "def test_total_adds():\n    assert total([1, 2]) == 3\n"
)
MAP = [
    {"requirement": "absent is hidden",
     "tests": [{"suite": "py", "file": "tests/test_impl.py", "name": "test_absent_hides"}]},
    {"requirement": "total adds",
     "tests": [{"suite": "py", "file": "tests/test_impl.py", "name": "test_total_adds"}]},
]
BREAK_VISIBLE = {"id": "M1", "requirement": "absent is hidden", "file": "src/impl.py",
                 "find": "return not absent", "replace": "return True", "intent": "absence ignored"}
BREAK_TOTAL = {"id": "M2", "requirement": "total adds", "file": "src/impl.py",
               "find": "return sum(items)", "replace": "return len(items)", "intent": "counts instead of adding"}


@pytest.fixture
def blank(tmp_path):
    return Project(tmp_path / "p")


@pytest.fixture
def py(blank):
    """A Python project whose implementation does not exist yet."""
    blank.write("redire.toml", PY_CONFIG)
    blank.write("src/impl.py", STUB)
    blank.write("tests/test_impl.py", TESTS)
    return blank


@pytest.fixture
def py_green(py):
    """The same project after red, implementation and green."""
    assert py.red(MAP)[0] == 0
    py.write("src/impl.py", GOOD)
    assert py.green()[0] == 0
    return py


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        pytest.skip(f"{name} is not installed")
    return found
