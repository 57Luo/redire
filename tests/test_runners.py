"""The same scenario through each supported test runner.

Every runner must give the same answers: killed, survived, wrong-test and not-run.
"""
import shutil
import subprocess

import pytest
from conftest import tool

DART_CONFIG = """
[suite.s]
run = "dart test {files} --reporter json"
format = "dart-json"
code = ["lib/**"]
tests = ["test/**"]
"""
CARGO_CONFIG = """
[suite.s]
run = "cargo test --offline --no-fail-fast -- --exact {names}"
format = "cargo"
code = ["src/**", "Cargo.toml"]
tests = ["tests/**"]
inline_tests = "rust"
"""
NODE_CONFIG = """
[suite.s]
run = "node --test --test-reporter=junit {files}"
format = "junit"
code = ["src/**"]
tests = ["test/**"]
"""
VITEST_CONFIG = """
[suite.s]
run = "npx vitest run {files} --reporter=junit --outputFile={report}"
format = "junit"
code = ["src/**"]
tests = ["test/**"]
"""
JS_STUB = "export const visible = (a) => { throw new Error('todo'); };\nexport const total = (x) => { throw new Error('todo'); };\n"
JS_GOOD = "export const visible = (a) => !a;\nexport const total = (x) => x.reduce((p, c) => p + c, 0);\n"


def dart(p, tmp):
    tool("dart")
    p.write("testproof.toml", DART_CONFIG)
    p.write("pubspec.yaml", "name: sample\nenvironment:\n  sdk: '>=3.0.0 <4.0.0'\ndev_dependencies:\n  test: any\n")
    p.write(".gitignore", ".dart_tool/\n")
    p.write("lib/impl.dart", "bool visible(bool a) => throw UnimplementedError();\nint total(List<int> x) => throw UnimplementedError();\n")
    p.write("test/impl_test.dart", "import 'package:sample/impl.dart';\nimport 'package:test/test.dart';\n\nvoid main() {\n"
            "  test('absent hides', () => expect(visible(true), isFalse));\n"
            "  group('total', () => test('adds', () => expect(total([1, 2]), 3)));\n}\n")
    subprocess.run([shutil.which("dart"), "pub", "get"], cwd=p.root, check=True, capture_output=True, timeout=180)
    return dict(code="lib/impl.dart", file="test/impl_test.dart", names=("absent hides", "total adds"),
                good="bool visible(bool a) => !a;\nint total(List<int> x) => x.fold(0, (p, c) => p + c);\n",
                hide=("=> !a", "=> true"), never=("=> !a", "=> false"), other=("p + c", "p"), broken=("=> !a", "=> (")) 


def cargo(p, tmp):
    tool("cargo")
    p.write("testproof.toml", CARGO_CONFIG)
    p.write("Cargo.toml", "[package]\nname = 'sample'\nversion = '0.1.0'\nedition = '2021'\n")
    p.write(".gitignore", "target/\nCargo.lock\n")
    inline = ("\n#[cfg(test)]\nmod tests {\n    use super::*;\n    #[test]\n    fn absent_hides() {\n"
              "        assert!(!visible(true), \"must hide {{\");\n    }\n    #[test]\n    fn total_adds() {\n"
              "        assert_eq!(total(&[1, 2]), 3);\n    }\n}\n")
    p.write("src/lib.rs", "pub fn visible(_a: bool) -> bool { todo!() }\npub fn total(_x: &[i32]) -> i32 { todo!() }\n" + inline)
    return dict(code="src/lib.rs", file="src/lib.rs", names=("tests::absent_hides", "tests::total_adds"),
                good="pub fn visible(a: bool) -> bool { !a }\npub fn total(x: &[i32]) -> i32 { x.iter().sum() }\n" + inline,
                hide=("{ !a }", "{ let _ = a; true }"), never=("{ !a }", "{ let _ = a; false }"),
                other=("x.iter().sum()", "x.len() as i32"), broken=("{ !a }", "{ b }"))


def js(p, config, header):
    p.write("testproof.toml", config)
    p.write(".gitignore", "node_modules/\n")
    p.write("src/impl.js", JS_STUB)
    p.write("test/impl.test.js", header + "import { visible, total } from '../src/impl.js';\n"
            "test('absent hides', () => { assert.equal(visible(true), false); });\n"
            "test('total adds', () => { assert.equal(total([1, 2]), 3); });\n")
    return dict(code="src/impl.js", file="test/impl.test.js", names=("absent hides", "total adds"), good=JS_GOOD,
                hide=("=> !a", "=> true"), never=("=> !a", "=> false"), other=("p + c", "p"), broken=("=> !a", "=> ("))


def node(p, tmp):
    tool("node")
    p.write("package.json", '{"type": "module"}')
    return js(p, NODE_CONFIG, "import test from 'node:test';\nimport assert from 'node:assert';\n")


@pytest.fixture(scope="session")
def vitest_modules(tmp_path_factory):
    npm = tool("npm")
    home = tmp_path_factory.mktemp("vitest")
    (home / "package.json").write_text('{"type": "module", "devDependencies": {"vitest": "^4"}}')
    done = subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=home, capture_output=True, text=True, timeout=280)
    if done.returncode != 0:
        pytest.skip(f"vitest could not be installed: {done.stderr[-300:]}")
    return home


def vitest(p, home):
    for item in ("package.json", "package-lock.json"):
        shutil.copy(home / item, p.root / item)
    shutil.copytree(home / "node_modules", p.root / "node_modules", symlinks=True)
    return js(p, VITEST_CONFIG, "import { test, assert } from 'vitest';\n")


@pytest.mark.parametrize("build", [dart, cargo, node, vitest], ids=lambda f: f.__name__)
def test_runner_gives_the_same_answers(build, blank, request):
    s = build(blank, request.getfixturevalue("vitest_modules") if build is vitest else None)
    mapping = [{"requirement": r, "tests": [{"suite": "s", "file": s["file"], "name": n}]}
               for r, n in zip(("hidden", "adds"), s["names"])]
    code, out = blank.red(mapping)
    assert code == 0, out
    assert [t["status"] for t in out["tests"]] == ["red", "red"]

    stub = blank.read(s["code"])
    blank.write(s["code"], s["good"])
    code, out = blank.green()
    assert code == 0, out

    diff = blank.run("view", "--group", "g")[1]["diff"]
    assert "+" in diff
    assert "absent" not in diff, "view must not show the tests"

    def item(id, pair, requirement="hidden"):
        return {"id": id, "requirement": requirement, "file": s["code"], "find": pair[0], "replace": pair[1], "intent": id}

    code, out = blank.mutate([item("hide", s["hide"]), item("never", s["never"]), item("other", s["other"]),
                              item("broken", s["broken"]), item("adds", s["other"], "adds")])
    assert {r["id"]: r["result"] for r in out["results"]} == {
        "hide": "killed", "never": "survived", "other": "wrong-test", "broken": "not-run", "adds": "killed"}
    assert out["restored"] is True
    assert blank.read(s["code"]) == s["good"]

    # A source that does not build is refused as red evidence as well.
    blank.write(s["code"], stub + "\n((((")
    assert blank.run("red", "--group", "h", "--map", blank.json("map.json", mapping))[0] == 1


def test_two_suites_in_one_repository(blank):
    from conftest import GOOD, PY_CONFIG, STUB, TESTS
    tool("node")
    blank.write("api/src/impl.py", STUB)
    blank.write("api/tests/test_impl.py", TESTS)
    blank.write("web/package.json", '{"type": "module"}')
    blank.write("web/src/impl.js", JS_STUB)
    blank.write("web/test/impl.test.js", "import test from 'node:test';\nimport assert from 'node:assert';\n"
                "import { visible } from '../src/impl.js';\ntest('absent hides', () => { assert.equal(visible(true), false); });\n")
    api = PY_CONFIG.replace("[suite.py]", '[suite.py]\ncwd = "api"').replace('"src/**"', '"api/src/**"').replace('"tests/**"', '"api/tests/**"')
    web = NODE_CONFIG.replace("[suite.s]", '[suite.s]\ncwd = "web"').replace('"src/**"', '"web/src/**"').replace('"test/**"', '"web/test/**"')
    blank.write("testproof.toml", api + web)
    mapping = [{"requirement": "hidden", "tests": [
        {"suite": "py", "file": "api/tests/test_impl.py", "name": "test_absent_hides"},
        {"suite": "s", "file": "web/test/impl.test.js", "name": "absent hides"}]}]
    assert [t["status"] for t in blank.red(mapping)[1]["tests"]] == ["red", "red"]
    blank.write("api/src/impl.py", GOOD)
    blank.write("web/src/impl.js", JS_GOOD)
    assert blank.green()[0] == 0
    code, out = blank.mutate([
        {"id": "A", "requirement": "hidden", "file": "api/src/impl.py", "find": "not absent", "replace": "True", "intent": "a"},
        {"id": "W", "requirement": "hidden", "file": "web/src/impl.js", "find": "=> !a", "replace": "=> true", "intent": "w"}])
    assert code == 0
    assert [r["killed_by"] for r in out["results"]] == [["test_absent_hides"], ["absent hides"]]
    assert blank.status()[0] == 0
