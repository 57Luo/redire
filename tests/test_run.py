"""run: green, mutate and status in one command, with the same verdict."""
import pytest
from conftest import BREAK_TOTAL, BREAK_VISIBLE, GOOD, MAP, TESTS
from test_mutate import start_hanging_mutation

WEAK = {**BREAK_VISIBLE, "id": "W", "replace": "return False", "intent": "everything is hidden"}


@pytest.fixture
def py_done(py):
    """After red and the implementation, before green."""
    assert py.red(MAP)[0] == 0
    py.write("src/impl.py", GOOD)
    return py


def whats(answer):
    return [m["what"] for m in answer["status"]["missing"]]


def test_one_command_gives_the_whole_verdict(py_done):
    code, out = py_done.verify()
    assert (code, out["ok"], out["group"]) == (0, True, "g")
    assert [t["status"] for t in out["green"]["tests"]] == ["passed", "passed"]
    assert [(r["id"], r["result"]) for r in out["mutate"]["results"]] == [("M1", "killed"), ("M2", "killed")]
    assert out["mutate"]["restored"] is True
    assert py_done.status() == (0, out["status"])
    assert py_done.read("src/impl.py") == GOOD


def test_input_files_are_relative_to_the_directory_given_with_C(py):
    """-C promises to act as if started there; '../.git' exists only as seen from src."""
    files = ("--map", "../.git/map.json", "--plan", "../.git/plan.json")
    py.json("map.json", MAP)
    py.json("plan.json", [BREAK_VISIBLE, BREAK_TOTAL])
    assert py.run("-C", "src", "red", "--group", "g", *files[:2])[0] == 0
    py.write("src/impl.py", GOOD)
    assert py.run("-C", "src", "run", "--group", "g", *files)[0] == 0
    # An absolute path stays what it is.
    assert py.run("-C", "src", "status", "--group", "g", "--map", py.json("map.json", MAP), *files[2:])[0] == 0


def test_second_run_reuses_everything(py_done):
    assert py_done.verify()[0] == 0
    before = py_done.records()
    code, out = py_done.verify()
    assert code == 0
    assert out["green"] == {"ok": True, "reused": True}
    assert [r["reused"] for r in out["mutate"]["results"]] == [True, True]
    assert py_done.records() == before


def test_green_of_earlier_content_is_not_reused(py_done):
    assert py_done.verify()[0] == 0
    py_done.write("src/impl.py", GOOD + "\n# edited\n")
    code, out = py_done.verify()
    assert code == 0
    assert [t["status"] for t in out["green"]["tests"]] == ["passed", "passed"]
    assert [r["reused"] for r in out["mutate"]["results"]] == [False, False]


def test_without_red_nothing_runs(py):
    py.write("src/impl.py", GOOD)
    code, out = py.verify()
    assert code == 1
    assert "no red record" in out["error"]
    assert py.records() == []


@pytest.mark.parametrize("mapping", [
    pytest.param(MAP[:1], id="fewer requirements"),
    pytest.param([MAP[0], {**MAP[1], "tests": MAP[0]["tests"]}], id="same requirements, other tests"),
])
def test_another_map_than_the_recorded_one_is_refused_before_anything_runs(py_done, mapping):
    before = py_done.records()
    code, out = py_done.verify([BREAK_VISIBLE], mapping=mapping)
    assert (code, out["ok"]) == (1, False)
    assert "another map" in out["error"]
    assert py_done.records() == before


def test_malformed_map_is_a_usage_error(py_done):
    before = py_done.records()
    code, out = py_done.verify(mapping={"requirement": "not a list"})
    assert code == 2
    assert "the map must be" in out["error"]
    assert py_done.records() == before


def test_plan_that_does_not_fit_is_refused_before_anything_runs(py_done):
    before = py_done.records()
    code, out = py_done.verify([BREAK_TOTAL, {**BREAK_VISIBLE, "find": "no such text"}])
    assert code == 2
    assert "M1: 'find' occurs 0 times" in out["error"]
    assert py_done.records() == before


def test_failing_implementation_is_not_mutated(py_done):
    wrong = GOOD.replace("return sum(items)", "return sum(items) + 1")
    py_done.write("src/impl.py", wrong)
    code, out = py_done.verify()
    assert (code, out["ok"], out["green"]["ok"]) == (1, False, False)
    assert [t["status"] for t in out["green"]["tests"]] == ["passed", "failed"]
    assert (out["mutate"], out["status"]) == (None, None)
    assert "mutation" not in [e["event"] for e in py_done.records()]
    assert py_done.read("src/impl.py") == wrong


def test_tests_changed_since_red_are_refused(py_done):
    """Only a person can say why a test changed, so run must not record a new red by itself."""
    py_done.write("tests/test_impl.py", TESTS + "\n# edited\n")
    before = py_done.records()
    code, out = py_done.verify()
    assert code == 1
    assert out["changed_tests"] == ["tests/test_impl.py"]
    assert py_done.records() == before


def test_survivor_does_not_stop_the_other_items(py_done):
    code, out = py_done.verify([WEAK, BREAK_VISIBLE, BREAK_TOTAL])
    assert (code, out["ok"]) == (1, False)
    assert [(r["id"], r["result"]) for r in out["mutate"]["results"]] == [
        ("W", "survived"), ("M1", "killed"), ("M2", "killed")]
    assert [(m["what"], m["id"]) for m in out["status"]["missing"]] == [("not-caught", "W")]
    assert py_done.status() == (1, out["status"])


def test_requirement_without_a_mutation_is_missing(py_done):
    """mutate alone is satisfied here; only status knows every requirement."""
    code, out = py_done.verify([BREAK_VISIBLE])
    assert (code, out["ok"], out["mutate"]["ok"]) == (1, False, True)
    assert {"what": "no-mutation", "requirement": "total adds"} in out["status"]["missing"]


def test_failure_on_the_restored_source_is_not_accepted(py):
    """Something outside the code broke the tests after green, so a 'killed' proves nothing."""
    py.write("tests/test_impl.py", TESTS.replace(
        "def test_absent_hides():\n", "def test_absent_hides():\n    assert open('data.txt').read() == 'ok'\n"))
    py.write("data.txt", "ok")
    assert py.red(MAP)[0] == 0
    py.write("src/impl.py", GOOD)
    assert py.green()[0] == 0
    py.write("data.txt", "broken")
    code, out = py.verify()
    assert (code, out["ok"]) == (1, False)
    assert out["mutate"]["restored"] is False
    assert "no-green" in whats(out)


def test_interrupted_mutate_must_be_recovered_first(py_green):
    process = start_hanging_mutation(py_green)
    process.kill()
    process.wait(timeout=30)
    before = py_green.records()
    code, out = py_green.verify([BREAK_VISIBLE, BREAK_TOTAL])
    assert code == 2
    assert "run 'redire recover'" in out["error"]
    assert py_green.records() == before
