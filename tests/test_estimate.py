"""mutate and run say how long they would take and stop before a run that is too long."""
import json

import pytest
from conftest import BREAK_TOTAL, BREAK_VISIBLE, GOOD, MAP, PY_CONFIG, TESTS


def pretend_green_took(project, **seconds):
    """Change the recorded duration, so that no test has to be slow."""
    path = project.root / ".git" / "redire" / "groups" / "g.jsonl"
    events = project.records()
    for event in events:
        if event["event"] == "green":
            event["seconds"] = seconds
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")


def mutate(project, plan, *extra):
    return project.run("mutate", "--group", "g", "--plan", project.json("plan.json", plan), *extra)


def run(project, plan, *extra):
    return project.run("run", "--group", "g", "--map", project.json("map.json", MAP),
                       "--plan", project.json("plan.json", plan), *extra)


@pytest.mark.parametrize("command", [mutate, run])
def test_long_plan_is_refused_before_any_mutation_runs(py_green, command):
    """Two items and the check of the restored source: 3 runs of 301 s are just over 15 minutes."""
    pretend_green_took(py_green, py=301)
    before = py_green.records()
    code, out = command(py_green, [BREAK_VISIBLE, BREAK_TOTAL])
    assert (code, out["ok"]) == (1, False)
    assert (out["estimated_minutes"], out["mutations"], out["seconds_per_run"]) == (15.1, 2, {"py": 301})
    assert "--max-minutes" in out["error"]
    assert py_green.records() == before
    assert py_green.read("src/impl.py") == GOOD


def test_plan_of_exactly_the_limit_runs(py_green):
    pretend_green_took(py_green, py=300)
    assert mutate(py_green, [BREAK_VISIBLE, BREAK_TOTAL])[0] == 0


@pytest.mark.parametrize("command", [mutate, run])
def test_higher_limit_lets_a_long_plan_run(py_green, command):
    pretend_green_took(py_green, py=1000)
    assert command(py_green, [BREAK_VISIBLE, BREAK_TOTAL], "--max-minutes", "49")[0] == 1
    assert command(py_green, [BREAK_VISIBLE, BREAK_TOTAL], "--max-minutes", "50")[0] == 0


def test_reused_items_take_no_time(py_green):
    assert mutate(py_green, [BREAK_VISIBLE])[0] == 0
    pretend_green_took(py_green, py=1000)
    plan = [BREAK_VISIBLE, BREAK_TOTAL]
    assert mutate(py_green, plan)[1]["mutations"] == 1
    assert mutate(py_green, plan, "--max-minutes", "34")[0] == 0
    # Everything is reused now, so nothing runs and no limit applies.
    assert mutate(py_green, plan, "--max-minutes", "0")[0] == 0


def test_item_takes_only_the_time_of_the_suites_of_its_requirement(py):
    """The check of the restored source runs every suite of the map."""
    second = PY_CONFIG.replace("[suite.py]", "[suite.slow]").replace('"tests/**"', '"slow/**"')
    py.write("redire.toml", PY_CONFIG + second)
    py.write("slow/test_slow.py", TESTS)
    mapping = [MAP[0], {"requirement": "total adds",
                        "tests": [{"suite": "slow", "file": "slow/test_slow.py", "name": "test_total_adds"}]}]
    assert py.red(mapping)[0] == 0
    py.write("src/impl.py", GOOD)
    assert py.green()[0] == 0
    pretend_green_took(py, py=60, slow=600)
    code, out = mutate(py, [BREAK_VISIBLE], "--max-minutes", "11")
    assert (code, out["estimated_minutes"]) == (1, 12.0)
    assert mutate(py, [BREAK_VISIBLE], "--max-minutes", "12")[0] == 0
