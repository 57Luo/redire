"""mutate: classification, restoring, interruption."""
import os
import subprocess
import time

import pytest
from conftest import BREAK_TOTAL, BREAK_VISIBLE, GOOD, MAP, TESTS


def one(project, **changes):
    code, out = project.mutate([{**BREAK_VISIBLE, **changes}])
    return code, out["results"][0]


def test_killed_names_the_test_and_the_kind(py_green):
    code, result = one(py_green)
    assert code == 0
    assert (result["result"], result["kind"]) == ("killed", "assertion")
    assert result["killed_by"] == ["test_absent_hides"]
    assert py_green.read("src/impl.py") == GOOD


def test_killed_by_an_exception_is_marked_as_error(py_green):
    code, result = one(py_green, replace="return absent.missing")
    assert (code, result["result"], result["kind"]) == (0, "killed", "error")


def test_survived_blocks_status_until_accepted(py_green):
    weak = {"find": "return not absent", "replace": "return False"}
    code, result = one(py_green, **weak)
    assert (code, result["result"]) == (1, "survived")
    py_green.mutate([{**BREAK_VISIBLE, "id": "K"}, BREAK_TOTAL])
    code, out = py_green.status()
    assert code == 1
    assert [(m["what"], m["id"]) for m in out["missing"]] == [("survivor", "M1")]
    assert py_green.run("accept", "--group", "g", "--id", "M1", "--reason", "never shown is allowed")[0] == 0
    code, out = py_green.status()
    assert (code, out["ok"], out["missing"]) == (3, False, [])
    assert "never shown is allowed" in str(out["exceptions"])


def test_survivor_cannot_be_dropped_by_reusing_its_id_or_by_new_evidence(py_green):
    one(py_green, replace="return False")
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])  # same id M1, easier to catch
    assert [m["what"] for m in py_green.status()[1]["missing"]] == ["survivor"]
    py_green.write("src/impl.py", GOOD + "\n# edited\n")
    py_green.green()
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    assert [m["what"] for m in py_green.status()[1]["missing"]] == ["survivor"]


def test_survivor_is_resolved_by_a_stronger_test(py_green):
    weak = {**BREAK_VISIBLE, "replace": "return False"}
    py_green.mutate([weak])
    py_green.write("tests/test_impl.py", TESTS + "\n\ndef test_present_shows():\n    assert visible(False) is True\n")
    grown = [{"requirement": "absent is hidden", "tests": MAP[0]["tests"] + [
        {"suite": "py", "file": "tests/test_impl.py", "name": "test_present_shows"}]}, MAP[1]]
    py_green.red(grown, "--reason", "survivor M1")
    py_green.green()
    code, out = py_green.mutate([weak, {**BREAK_VISIBLE, "id": "K"}, BREAK_TOTAL])
    assert code == 0
    assert out["results"][0]["killed_by"] == ["test_present_shows"]
    assert py_green.status()[0] == 0


def test_wrong_test_when_only_another_requirement_fails(py_green):
    code, result = one(py_green, find="return sum(items)", replace="return 0")
    assert (code, result["result"]) == (1, "wrong-test")


def test_code_that_does_not_load_is_not_a_kill(py_green):
    code, result = one(py_green, replace="return (")
    assert (code, result["result"]) == (1, "not-run")
    assert "never closed" in result["output"]


def test_timeout_is_reported_and_the_file_restored(py_green):
    py_green.write("testproof.toml", py_green.read("testproof.toml") + "timeout = 4\n")
    started = time.monotonic()
    code, result = one(py_green, replace="import time; time.sleep(120)")
    assert (code, result["result"]) == (1, "timeout")
    assert time.monotonic() - started < 60
    assert py_green.read("src/impl.py") == GOOD


def test_mutate_is_refused_without_a_current_green(py_green):
    py_green.write("src/impl.py", GOOD + "\n# edited\n")
    code, out = py_green.mutate([BREAK_VISIBLE])
    assert code == 1
    assert "green" in out["error"]


@pytest.mark.parametrize("change, problem", [
    ({"find": "return"}, "2 times"),
    ({"find": "no such text"}, "0 times"),
    ({"file": "tests/test_impl.py", "find": "is False"}, "not implementation code"),
    ({"file": "../outside.py"}, "not implementation code"),
    ({"requirement": "unknown"}, "unknown requirement"),
    ({"replace": "return not absent"}, "changes nothing"),
])
def test_invalid_plan_is_refused_before_anything_runs(py_green, change, problem):
    code, out = py_green.mutate([BREAK_TOTAL, {**BREAK_VISIBLE, **change}])
    assert code == 2
    assert problem in out["error"]
    assert "M1" in out["error"]
    assert py_green.read("src/impl.py") == GOOD


def test_wrong_whitespace_in_find_shows_the_text_of_the_file(py_green):
    code, out = py_green.mutate([{**BREAK_VISIBLE, "find": "def visible( absent):\nreturn  not absent"}])
    assert code == 2
    assert "def visible(absent):\n    return not absent" in out["error"]


def test_crlf_files_accept_plans_written_with_lf_and_keep_their_line_ends(py):
    py.red(MAP)
    crlf = GOOD.replace("\n", "\r\n")
    py.write("src/impl.py", crlf)
    py.green()
    code, result = one(py, find="def visible(absent):\n    return not absent", replace="def visible(absent):\n    return True")
    assert (code, result["result"]) == (0, "killed")
    assert py.read("src/impl.py") == crlf


def test_finished_items_are_not_run_again(py_green):
    py_green.mutate([BREAK_VISIBLE])
    code, out = py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    assert code == 0
    assert [r["reused"] for r in out["results"]] == [True, False]


def test_same_size_change_within_the_same_second_is_executed(py_green):
    """Python reuses compiled code when size and whole-second mtime are unchanged."""
    impl = py_green.root / "src/impl.py"
    ahead = int(time.time()) + 30  # any plain write in the next 30 s looks older or equal
    os.utime(impl, (ahead, ahead))
    py_green.green()
    code, result = one(py_green, find="return sum(items)", replace="return max(items)",
                       requirement="total adds")
    assert (code, result["result"]) == (0, "killed")
    assert impl.stat().st_mtime >= ahead + 2, "mutating and restoring must each move the time forward"


def start_hanging_mutation(project, first=None):
    process = subprocess.Popen(
        project.argv("mutate", "--group", "g", "--plan", project.json("plan.json", ([first] if first else []) + [
            {**BREAK_VISIBLE, "replace": "import time; time.sleep(8)"}])),
        cwd=project.root, env=project.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 30
    while "sleep(8)" not in project.read("src/impl.py"):
        assert time.monotonic() < deadline, "the mutation was never applied"
        assert process.poll() is None, "mutate ended before applying the mutation"
        time.sleep(0.05)
    return process


def test_killed_process_is_recovered(py_green):
    process = start_hanging_mutation(py_green)
    process.kill()
    process.wait(timeout=30)
    for command in (["status", "--group", "g"], ["green", "--group", "g"]):
        code, out = py_green.run(*command)
        assert code == 2
        assert "recover" in out["error"]
    assert py_green.run("recover")[0] == 0
    assert py_green.read("src/impl.py") == GOOD
    assert py_green.green()[0] == 0


def test_recover_does_not_overwrite_later_edits(py_green):
    process = start_hanging_mutation(py_green)
    process.kill()
    process.wait(timeout=30)
    py_green.write("src/impl.py", "# someone edited this\n")
    code, out = py_green.run("recover")
    assert code == 1
    assert "src/impl.py" in out["error"]
    assert py_green.read("src/impl.py") == "# someone edited this\n"


def test_second_process_is_refused_while_one_runs(py_green):
    process = start_hanging_mutation(py_green)
    try:
        code, out = py_green.run("recover")
        assert code == 2
        assert "another testproof" in out["error"]
    finally:
        process.wait(timeout=60)
    assert py_green.read("src/impl.py") == GOOD


def test_recover_with_nothing_to_restore(py):
    assert py.run("recover")[0] == 0


def test_failures_that_remain_on_the_restored_source_are_not_confirmed(py):
    """Something outside the code broke the tests, so a 'killed' proves nothing."""
    py.write("tests/test_impl.py", TESTS.replace(
        "def test_absent_hides():\n", "def test_absent_hides():\n    assert open('data.txt').read() == 'ok'\n"))
    py.write("data.txt", "ok")
    py.red(MAP)
    py.write("src/impl.py", GOOD)
    assert py.green()[0] == 0
    py.write("data.txt", "broken")
    code, out = py.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    assert code == 1
    assert out["restored"] is False
    code, out = py.status()
    assert code == 1
    assert "not-confirmed" in [m["what"] for m in out["missing"]]
    # Repairing the cause does not turn the old results into evidence: they are run again.
    py.write("data.txt", "ok")
    code, out = py.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    assert code == 0
    assert [r["reused"] for r in out["results"]] == [False, False]
    assert py.status()[0] == 0


def test_interrupted_batch_is_run_again(py_green):
    process = start_hanging_mutation(py_green, first=BREAK_TOTAL)
    process.kill()
    process.wait(timeout=30)
    py_green.run("recover")
    code, out = py_green.mutate([BREAK_TOTAL])
    assert (code, out["results"][0]["reused"]) == (0, False)


@pytest.mark.parametrize("edit", [GOOD + "\n# return not absent\n", GOOD.replace("return not absent", "return  not absent")],
                         ids=["repeated", "spaced"])
def test_survivor_stays_when_its_place_is_only_harder_to_find(py_green, edit):
    one(py_green, replace="return False")
    py_green.write("src/impl.py", edit)
    py_green.green()
    assert "survivor" in [m["what"] for m in py_green.status()[1]["missing"]]


def test_survivor_whose_code_is_gone_is_noted(py_green):
    one(py_green, replace="return False")
    py_green.write("src/impl.py", GOOD.replace("return not absent", "return absent is False"))
    py_green.green()
    code, out = py_green.status()
    assert "survivor" not in [m["what"] for m in out["missing"]]
    assert [(n["what"], n["id"]) for n in out["notes"]] == [("survivor-code-gone", "M1")]


def test_mutation_that_no_longer_runs_does_not_clear_a_survivor(py_green):
    weak = {**BREAK_VISIBLE, "replace": "return False"}
    py_green.mutate([weak])
    # The same change now meets a source that does not load.
    py_green.write("src/impl.py", GOOD + "\n# edited\n")
    py_green.green()
    py_green.write("tests/test_impl.py", TESTS.replace("from impl import total, visible",
                   "from impl import total, visible\nassert visible(False)"))
    py_green.red(MAP, "--reason", "loads only with the right code")
    py_green.green()
    assert py_green.mutate([weak])[1]["results"][0]["result"] == "not-run"
    assert "survivor" in [m["what"] for m in py_green.status()[1]["missing"]]


def test_edit_saved_after_reading_is_not_overwritten(py):
    """An editor saves between the moment the source is read and the moment it is mutated."""
    from testproof.errors import Refused
    from testproof.store import Store
    store = Store(py.root)
    py.write("src/impl.py", "NEW EDIT")
    with pytest.raises(Refused, match="src/impl.py"):
        with store.mutated("src/impl.py", GOOD.encode(), b"mutant"):
            pytest.fail("the mutation must not be applied")
    assert py.read("src/impl.py") == "NEW EDIT"
    assert not store.interrupted()


def test_link_out_of_the_project_is_not_mutated(py, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text(GOOD)
    link = py.root / "src" / "linked.py"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("this system does not allow creating symbolic links")
    py.red(MAP)
    py.write("src/impl.py", GOOD)
    py.green()
    code, out = py.mutate([{**BREAK_VISIBLE, "file": "src/linked.py"}])
    assert code == 2
    assert "outside" in out["error"]
