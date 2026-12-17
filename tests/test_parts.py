"""Report readers, Rust inline tests, globs and configuration."""
import re
from pathlib import Path

import pytest
from conftest import MAP
from redire import inline, project, readers

SRC = Path(__file__).resolve().parents[1] / "src" / "redire"


def test_junit_reader_ignores_text_around_the_report():
    text = 'npm banner\n<?xml version="1.0"?><testsuites><testcase name="a"/></testsuites>\ndone\n'
    assert [(c.name, c.status) for c in readers.READERS["junit"].read(text)] == [("a", "passed")]


def test_unreadable_junit_report_holds_no_test():
    assert readers.READERS["junit"].read("<testsuites><testcase name='a'") == []


def test_junit_reader_keeps_a_report_with_terminal_colours():
    text = '<testsuites><testcase name="a"><failure message="x">\x1b[31mAssertionError\x1b[0m</failure></testcase></testsuites>'
    case = readers.READERS["junit"].read(text)[0]
    assert (case.status, case.kind) == ("failed", "assertion")


def test_missing_expected_exception_counts_as_an_assertion():
    text = "<testsuites><testcase name='a'><failure>Failed: DID NOT RAISE &lt;class 'ValueError'&gt;</failure></testcase></testsuites>"
    assert readers.READERS["junit"].read(text)[0].kind == "assertion"


def test_cargo_reader_handles_should_panic_ignored_and_failure_text():
    text = ("     Running unittests src/lib.rs (target/x)\n\nrunning 3 tests\ntest a::b - should panic ... FAILED\n"
            "test c ... ignored, slow\ntest d ... ok\n\nfailures:\n\n---- a::b stdout ----\nnote: test did not panic as expected\n\n"
            "failures:\n    a::b\n\n     Running tests/it.rs (target/y)\ntest d ... FAILED\n")
    cases = readers.READERS["cargo"].read(text)
    assert [(c.name, c.status, c.file) for c in cases] == [
        ("a::b", "failed", None), ("c", "skipped", None), ("d", "passed", None), ("d", "failed", "tests/it.rs")]
    assert "did not panic" in cases[0].message


RUST = '''fn real() { let s = "#[cfg(test)] mod x { }"; let c = '{'; } // }
#[cfg(test)]
mod tests {
    // unbalanced } in a comment
    const A: &str = r#"}"}"#;
    fn f<'a>(x: &'a str) -> &'a str { x }
}
fn after() {}
#[cfg(test)]
#[path = "other_tests.rs"]
mod other;
struct S {
    #[cfg(test)]
    probe: u8,
    kept: u8,
}
'''


def test_rust_inline_tests_are_removed_and_the_rest_is_kept():
    rest = inline.without_tests("rust", RUST)
    assert "unbalanced" not in rest and "other_tests" not in rest and "probe" not in rest
    assert "fn real()" in rest and "fn after() {}" in rest and "kept: u8," in rest


def test_rust_inline_regions_cover_exactly_the_test_items():
    spans = inline.regions("rust", RUST)
    assert [RUST[a:b].splitlines()[-1].strip() for a, b in spans] == ["}", "mod other;", "probe: u8,"]


@pytest.mark.parametrize("pattern, path, expected", [
    ("src/**", "src/a/b.py", True), ("src/**", "srcs/a.py", False), ("src/*.py", "src/a/b.py", False),
    ("**/*.test.ts", "a.test.ts", True), ("**/*.test.ts", "x/y/a.test.ts", True), ("**/*.test.ts", "x/atest.ts", False),
    ("Cargo.toml", "x/Cargo.toml", False)])
def test_globs(pattern, path, expected):
    assert project.matches(path, [pattern]) is expected


@pytest.mark.parametrize("text, problem", [
    ("", "suite"),
    ("[suite.a]\nrun='x'\nformat='nope'\ncode=['a']\ntests=['b']", "format"),
    ("[suite.a]\nformat='junit'\ncode=['a']\ntests=['b']", "run"),
    ("[suite.a]\nrun='x'\nformat='junit'\ncode=['a']\ntests=['b']\ntimeot=3", "timeot"),
    ("[suite.a]\nrun='x'\nformat='junit'\ncode='a'\ntests=['b']", "code"),
])
def test_configuration_mistakes_are_named(blank, text, problem):
    blank.write("redire.toml", text)
    code, out = blank.status()
    assert code == 2
    assert problem in out["error"]


def test_missing_test_command_is_an_environment_error(py):
    from conftest import MAP
    py.write("redire.toml", re.sub(r'run = .*', 'run = "no-such-program-xyz {files}"', py.read("redire.toml")))
    code, out = py.red(MAP)
    assert code == 2
    assert "no-such-program-xyz" in out["error"]


def test_records_that_cannot_be_written_are_an_environment_error(py):
    """A sandbox may protect .git. Exit code 1 would read as 'the evidence is negative'."""
    py.write(".git/redire", "a file where the folder has to be")
    code, out = py.red(MAP)
    assert (code, out["ok"]) == (2, False)
    assert "redire" in out["error"]
    assert "Traceback" not in py.stderr


def test_init_writes_a_configuration_once(blank):
    assert blank.run("init")[0] == 0
    assert blank.status()[0] == 1, "the template must be a valid configuration"
    assert blank.run("init")[0] == 2


def test_core_names_no_language_or_framework():
    names = re.compile(r"pytest|vitest|jest|cargo|rust|dart|flutter|node|java|claude|codex|spectra|herdr", re.I)
    for path in SRC.glob("*.py"):
        if path.name not in ("readers.py", "inline.py", "template.py"):
            assert not names.search(path.read_text(encoding="utf-8")), path.name


def outcome(*cases, file="t.js", known=("t.js",), cwd=".", unique=False):
    from redire.runner import Places, Test, outcome
    places = Places(Path("C:/p") if __import__("os").name == "nt" else Path("/p"), cwd, list(known))
    return outcome(Test("s", file, "a"), list(cases), places, unique).status


@pytest.mark.parametrize("place, file, known, cwd, expected", [
    ("t.js", "t.js", ["t.js", "other/t.js"], ".", "passed"),
    ("other/t.js", "t.js", ["t.js", "other/t.js"], ".", "not-run"),
    ("elsewhere.js", "t.js", ["t.js"], ".", "not-run"),
    ("test/t.js", "web/test/t.js", ["web/test/t.js", "test/t.js"], "web", "passed"),
    ("test/t.js", "test/t.js", ["web/test/t.js", "test/t.js"], "web", "not-run"),
    ("t.js", "a/t.js", ["a/t.js"], ".", "passed"),
    ("t.js", "a/t.js", ["a/t.js", "b/t.js"], ".", "not-run"),
])
def test_place_in_the_report_decides_the_file(place, file, known, cwd, expected):
    assert outcome(readers.Case("a", "passed", file=place), file=file, known=known, cwd=cwd) == expected


def test_explicit_file_wins_over_the_group():
    assert outcome(readers.Case("a", "passed", file="elsewhere.js", group="t.js")) == "not-run"


@pytest.mark.parametrize("group, file, expected", [
    ("tests.test_a", "tests/test_a.py", "passed"), ("tests.test_a.TestX", "tests/test_a.py", "passed"),
    ("api.tests.test_a", "tests/test_a.py", "not-run"), ("test_a", "tests/test_a.py", "passed"),
    ("tests.test_ab", "tests/test_a.py", "not-run")])
def test_dotted_group_decides_the_file(group, file, expected):
    known = ["tests/test_a.py", "tests/test_ab.py", "api/tests/test_a.py"]
    known = known[:2] if group == "test_a" else known
    assert outcome(readers.Case("a", "passed", group=group), file=file, known=known) == expected


def test_unplaced_result_is_used_only_when_one_file_can_have_it():
    case = readers.Case("a", "passed", group="suite title")
    assert outcome(case) == "passed"
    assert outcome(case, known=["t.js", "u.js"]) == "not-run"
    assert outcome(case, known=["t.js", "u.js"], unique=True) == "passed"


def test_partly_skipped_parameters_are_not_a_pass_but_a_failure_counts():
    assert outcome(*(readers.Case(f"a[{i}]", "passed", group="t") for i in "01")) == "passed"
    assert outcome(readers.Case("a[0]", "passed", group="t"), readers.Case("a[1]", "skipped", group="t")) == "not-run"
    assert outcome(readers.Case("a[0]", "failed", group="t"), readers.Case("a[1]", "skipped", group="t")) == "failed"


@pytest.mark.parametrize("place", [{"file": "t.js", "group": "test"}, {"group": "t.js"}])
def test_brackets_are_part_of_the_name_where_tests_have_titles(place):
    other = readers.Case("a[legacy]", "failed", **place)
    assert outcome(readers.Case("a", "passed", **place), other) == "passed"
    assert outcome(other) == "not-run"


def test_same_unit_test_name_in_two_binaries_is_ambiguous():
    text = ("     Running unittests src/lib.rs (target/x)\ntest a ... FAILED\n"
            "     Running unittests src/main.rs (target/y)\ntest a ... ok\n")
    cases = readers.READERS["cargo"].read(text)
    assert outcome(*cases, file="src/main.rs", known=["src/main.rs", "src/lib.rs"], unique=True) == "not-run"
    assert outcome(cases[1], file="src/main.rs", known=["src/main.rs", "src/lib.rs"], unique=True) == "passed"


def test_dart_reader_keeps_events_with_a_line_separator():
    name = f"a{chr(0x2028)}b"
    text = ('{"type":"suite","suite":{"id":0,"path":"t.dart"}}\n'
            '{"type":"testStart","test":{"id":1,"name":"' + name + '","suiteID":0}}\n'
            '{"type":"testDone","testID":1,"result":"success","skipped":false,"hidden":false}\n')
    assert [(c.name, c.status) for c in readers.READERS["dart-json"].read(text)] == [(name, "passed")]


@pytest.mark.parametrize("attribute", ["tokio::test", 'tokio::test(flavor = "multi_thread")', "rstest", "test_case(1)", "wasm_bindgen_test"])
def test_rust_tests_outside_a_test_module_are_found(attribute):
    text = f"fn real() {{}}\n#[{attribute}]\nasync fn check() {{ assert!(false); }}\n"
    assert inline.without_tests("rust", text) == "fn real() {}\n\n"


def test_rust_code_excluded_from_tests_is_implementation():
    text = "#[cfg(not(test))]\nfn real() {}\n"
    assert inline.without_tests("rust", text) == text
