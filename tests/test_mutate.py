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


def test_survivor_blocks_status_until_a_stronger_test_catches_it(py_green):
    weak = {**BREAK_VISIBLE, "id": "W", "replace": "return False"}
    plan = [weak, BREAK_VISIBLE, BREAK_TOTAL]
    code, out = py_green.mutate(plan)
    assert (code, out["results"][0]["result"]) == (1, "survived")
    assert [(m["what"], m["id"], m["result"]) for m in py_green.status()[1]["missing"]] == [("not-caught", "W", "survived")]

    stronger = [{"requirement": "absent is hidden", "tests": MAP[0]["tests"] + [
        {"suite": "py", "file": "tests/test_impl.py", "name": "test_present_shows"}]}, MAP[1]]
    py_green.write("tests/test_impl.py", TESTS + "\n\ndef test_present_shows():\n    assert visible(False) is True\n")
    py_green.red(stronger, "--reason", "survivor W")
    py_green.green()
    code, out = py_green.mutate(plan)
    assert out["results"][0]["killed_by"] == ["test_present_shows"]
    assert (code, py_green.status()[0]) == (0, 0)

    # Back to the weaker tests: what the stronger ones caught proves nothing about these.
    py_green.write("tests/test_impl.py", TESTS)
    py_green.red(MAP, "--reason", "revert")
    py_green.green()
    py_green.mutate(plan)
    code, out = py_green.status()
    assert (code, [m["id"] for m in out["missing"]]) == (1, ["W"])


def test_wrong_test_when_only_another_requirement_fails(py_green):
    code, result = one(py_green, find="return sum(items)", replace="return 0")
    assert (code, result["result"]) == (1, "wrong-test")


def test_code_that_does_not_load_is_not_a_kill(py_green):
    code, result = one(py_green, replace="return (")
    assert (code, result["result"]) == (1, "not-run")
    assert "never closed" in result["output"]


def test_timeout_is_reported_and_the_file_restored(py_green):
    py_green.write("redire.toml", py_green.read("redire.toml") + "timeout = 4\n")
    started = time.monotonic()
    code, result = one(py_green, replace="import time; time.sleep(120)")
    assert (code, result["result"]) == (1, "timeout")
    assert time.monotonic() - started < 60
    assert py_green.read("src/impl.py") == GOOD


def test_only_a_caught_item_is_reused(py_green):
    """A timeout can be caused by the machine, so running it again must be possible."""
    config = py_green.read("redire.toml")
    slow = {**BREAK_VISIBLE, "replace": "import os, time; time.sleep(60 * os.path.exists('slow'))"}
    py_green.write("slow", "")
    py_green.write("redire.toml", config + "timeout = 4\n")
    assert one(py_green, **slow)[1]["result"] == "timeout"
    (py_green.root / "slow").unlink()
    code, result = one(py_green, **slow)
    assert (code, result["result"], result["reused"]) == (0, "killed", False)
    assert one(py_green, **slow)[1]["reused"] is True


def test_survivor_is_tried_again(py_green):
    """Something outside the fingerprint can decide whether a test notices."""
    weak = {**BREAK_VISIBLE, "replace": "import os; return os.path.exists('flag')"}
    assert one(py_green, **weak)[1]["result"] == "survived"
    py_green.write("flag", "")
    code, result = one(py_green, **weak)
    assert (code, result["result"], result["reused"]) == (0, "killed", False)


def test_target_outside_the_mapped_suites_is_refused(py_green):
    """Its content is not part of the fingerprint, so a later change would go unnoticed."""
    py_green.write("other/lib.py", "V = 1\n")
    py_green.write("redire.toml", py_green.read("redire.toml") +
                   '\n[suite.other]\nrun = "x"\nformat = "junit"\ncode = ["other/**"]\ntests = ["other/tests/**"]\n')
    code, out = py_green.mutate([{**BREAK_VISIBLE, "file": "other/lib.py", "find": "V = 1", "replace": "V = 2"}])
    assert code == 2
    assert "not implementation code" in out["error"]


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
    for command in (["view", "--group", "g"], ["green", "--group", "g"]):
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
        assert "another redire" in out["error"]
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
    assert "no-green" in [m["what"] for m in out["missing"]], "the tests fail on the unchanged source"
    # Repairing the cause does not turn the old results into evidence: they are run again.
    py.write("data.txt", "ok")
    assert py.green()[0] == 0
    assert [m["what"] for m in py.status()[1]["missing"]] == ["not-caught", "not-caught"]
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


def test_edit_saved_after_reading_is_not_overwritten(py):
    """An editor saves between the moment the source is read and the moment it is mutated."""
    from redire.errors import Refused
    from redire.store import Store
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


def test_file_with_a_second_hard_link_is_not_mutated(py_green, tmp_path):
    (tmp_path / "copy.py").hardlink_to(py_green.root / "src/impl.py")
    code, out = py_green.mutate([BREAK_VISIBLE])
    assert code == 2
    assert "hard link" in out["error"]


def test_blind_output_shows_results_without_the_tests(py_green):
    """Whoever chooses the faults reads this output and must not learn what the tests assert."""
    plan = [BREAK_VISIBLE, {**BREAK_VISIBLE, "id": "W", "find": "return sum(items)", "replace": "return 0"},
            {**BREAK_VISIBLE, "id": "S", "replace": "return False"}]
    py_green.plan = plan
    code, out = py_green.run("mutate", "--group", "g", "--plan", py_green.json("plan.json", plan), "--blind")
    assert code == 1
    assert [(r["id"], r["result"]) for r in out["results"]] == [("M1", "killed"), ("W", "wrong-test"), ("S", "survived")]
    assert out["restored"] is True
    for secret in ("test_absent_hides", "test_total_adds", "test_impl", "assert"):
        assert secret not in str(out)
    # The record stays complete for the one who judges.
    assert py_green.mutate([BREAK_VISIBLE])[1]["results"][0]["killed_by"] == ["test_absent_hides"]


def test_blind_output_explains_why_nothing_ran(py_green):
    plan = [{**BREAK_VISIBLE, "replace": "return ("}]
    code, out = py_green.run("mutate", "--group", "g", "--plan", py_green.json("plan.json", plan), "--blind")
    assert out["results"][0]["result"] == "not-run"
    assert "never closed" in out["results"][0]["output"]


def mutation_order(project, since=0):
    return [e["id"] for e in project.records()[since:] if e["event"] == "mutation"]


def test_item_that_was_not_caught_last_time_runs_first(py_green):
    """After a test was added, the first result must answer whether it helped."""
    weak = {**BREAK_VISIBLE, "id": "W", "replace": "return False"}
    plan = [BREAK_VISIBLE, BREAK_TOTAL, weak]
    assert [r["result"] for r in py_green.mutate(plan)[1]["results"]] == ["killed", "killed", "survived"]
    assert mutation_order(py_green) == ["M1", "M2", "W"]
    stronger = [{"requirement": "absent is hidden", "tests": MAP[0]["tests"] + [
        {"suite": "py", "file": "tests/test_impl.py", "name": "test_present_shows"}]}, MAP[1]]
    py_green.write("tests/test_impl.py", TESTS + "\n\ndef test_present_shows():\n    assert visible(False) is True\n")
    assert py_green.red(stronger, "--reason", "survivor W")[0] == 0
    assert py_green.green()[0] == 0
    since = len(py_green.records())
    code, out = py_green.mutate(plan)
    assert code == 0
    assert mutation_order(py_green, since) == ["W", "M1", "M2"]
    assert [(r["id"], r["requirement"], r["killed_by"]) for r in out["results"]] == [
        ("M1", "absent is hidden", ["test_absent_hides"]), ("M2", "total adds", ["test_total_adds"]),
        ("W", "absent is hidden", ["test_present_shows"])]


def test_result_of_an_interrupted_batch_still_decides_the_order(py_green):
    """It is no evidence, but it tells which item is most likely to fail again."""
    weak = {**BREAK_VISIBLE, "id": "W", "replace": "return False"}
    process = start_hanging_mutation(py_green, first=weak)
    process.kill()
    process.wait(timeout=30)
    assert py_green.run("recover")[0] == 0
    since = len(py_green.records())
    py_green.mutate([BREAK_VISIBLE, weak])
    assert mutation_order(py_green, since) == ["W", "M1"]


def test_progress_shows_each_result_at_once_and_no_test(py_green):
    plan = [BREAK_VISIBLE, {**BREAK_VISIBLE, "id": "W", "find": "return sum(items)", "replace": "return 0"},
            {**BREAK_VISIBLE, "id": "S", "replace": "return False"}]
    py_green.run("mutate", "--group", "g", "--plan", py_green.json("plan.json", plan), "--blind")
    shown = [py_green.stderr.index(text) for text in (
        "M1: absence ignored", "M1: killed", "W: absence ignored", "W: wrong-test", "S: absence ignored", "S: survived")]
    assert shown == sorted(shown)
    for secret in ("test_absent_hides", "test_total_adds", "test_impl", "assert"):
        assert secret not in py_green.stderr
