"""Whoever is told to use redire meets only the command line, so it has to say what to do."""
import json
import subprocess

from conftest import BREAK_TOTAL, BREAK_VISIBLE, GOOD, MAP, STUB, TESTS


def help_of(project, *command):
    done = subprocess.run(project.argv(*command, "--help"), cwd=project.root, env=project.env(), capture_output=True,
                          text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0
    return done.stdout


def example_in(text):
    """The JSON list that a help text shows."""
    return json.JSONDecoder().raw_decode(text[text.index("[{"):])[0]


def text(project):
    return "\n".join(project.next)


def test_help_gives_the_order_of_the_steps(blank):
    shown = help_of(blank)
    steps = [shown.index(f"redire {c} --group") for c in ("red", "green", "view", "run")]
    assert steps == sorted(steps)
    assert "redire init" in shown


def test_the_map_in_the_help_is_accepted(py):
    mapping = example_in(help_of(py, "red"))
    mapping[0]["tests"][0].update(suite="py", file="tests/test_impl.py", name="test_absent_hides")
    assert py.red(mapping)[0] == 0


def test_the_plan_in_the_help_is_accepted(py_green):
    for command in ("mutate", "run", "status"):
        [item] = example_in(help_of(py_green, command))
        assert set(item) == set(BREAK_VISIBLE)
    item.update({k: BREAK_VISIBLE[k] for k in ("requirement", "file", "find", "replace")})
    assert py_green.mutate([item])[0] == 0


def test_a_malformed_file_is_answered_with_an_example(py_green):
    assert example_in(json.dumps(py_green.red([{"requirement": "r"}])[1]["example"]))[0]["tests"][0]["suite"]
    assert py_green.red([{"requirement": "r", "tests": [{"file": "f"}]}])[1]["example"][0]["tests"][0]["name"]
    assert set(py_green.mutate([{"id": "M1"}])[1]["example"][0]) == set(BREAK_VISIBLE)


def test_after_red_come_the_implementation_and_green_only(py):
    """Breaking the code after every group would be repeated, because the next group voids it."""
    assert py.red(MAP)[0] == 0
    assert "implementation" in text(py)
    assert "redire green --group g" in text(py)
    assert "redire view" not in text(py)
    assert "already" not in text(py)


def test_after_green_the_mutations_may_wait(py_green):
    assert py_green.green()[0] == 0
    # The reader decides when, so the text names the fact that decides it and both cases.
    for part in ("voids", "wait", "do it now"):
        assert part in text(py_green)
    assert "redire view --group g" in text(py_green)


def test_after_red_tests_that_passed_already_are_pointed_out(py):
    py.write("src/impl.py", GOOD)
    assert py.red(MAP)[0] == 0
    assert "already-green" in text(py)


def test_view_tells_how_to_choose_without_showing_the_tests(py):
    py.write("src/impl.py", GOOD)
    assert py.red(MAP)[0] == 0
    code, out = py.run("view", "--group", "g")
    assert out["diff"] == "", "the implementation is older than red"
    assert out["files"] == ["src/impl.py"], "so the files to read have to be named"
    assert set(out["plan_example"][0]) == set(BREAK_VISIBLE)
    assert any("at least 2" in line for line in out["how_to_choose"])
    for secret in ("test_absent_hides", "test_total_adds", "test_impl"):
        assert secret not in json.dumps([out, py.next])


def test_a_survivor_is_answered_with_a_new_test_not_with_another_plan(py_green):
    py_green.verify([{**BREAK_VISIBLE, "id": "W", "replace": "return False"}, BREAK_TOTAL])
    assert "W" in text(py_green)
    assert "redire red --group g --map" in text(py_green)
    assert "--reason" in text(py_green)


def test_each_kind_of_gap_names_its_items(py_green):
    py_green.verify([BREAK_VISIBLE, {**BREAK_TOTAL, "id": "X", "requirement": "absent is hidden"},
                     {**BREAK_VISIBLE, "id": "N", "replace": "return ("}])
    lines = {key: [n for n in py_green.next if n.startswith(key)] for key in ("wrong-test", "not-run", "no-mutation")}
    assert "X" in lines["wrong-test"][0]
    assert "N" in lines["not-run"][0]
    assert "total adds" in lines["no-mutation"][0]


def test_the_one_who_chose_is_not_told_to_write_tests(py_green):
    plan = [{**BREAK_VISIBLE, "id": "W", "replace": "return False"}]
    py_green.run("mutate", "--group", "g", "--plan", py_green.json("plan.json", plan), "--blind")
    assert "W" in text(py_green)
    assert "--reason" not in text(py_green)
    for secret in ("test_absent_hides", "test_total_adds", "test_impl"):
        assert secret not in text(py_green)


def test_complete_evidence_asks_only_for_the_report(py_green):
    assert py_green.verify()[0] == 0
    assert len(py_green.next) == 1
    assert "report" in py_green.next[0].lower()


def test_a_kill_without_an_assertion_has_to_be_read(py_green):
    assert py_green.verify([{**BREAK_VISIBLE, "replace": "raise ValueError('boom')"}, BREAK_TOTAL])[0] == 0
    assert any("M1" in line and "message" in line for line in py_green.next)


def test_status_without_a_plan_says_what_is_left(py_green):
    py_green.run("status", "--group", "g", "--map", py_green.json("m.json", MAP))
    assert "do it now" in text(py_green)
    assert "redire view --group g" in text(py_green)


def test_failing_implementation_is_not_answered_with_changed_tests(py):
    assert py.red(MAP)[0] == 0
    py.write("src/impl.py", STUB)
    py.write("tests/test_impl.py", TESTS)
    assert py.green()[0] == 1
    assert "not the tests" in text(py)


def test_init_says_what_to_set(blank):
    assert blank.run("init")[0] == 0
    assert "redire red --help" in text(blank)
