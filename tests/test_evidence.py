"""red, green and status: what counts as evidence and when it expires."""
import re

from conftest import BREAK_TOTAL, BREAK_VISIBLE, GOOD, MAP, STUB, TESTS


def names(missing):
    return {m["what"] for m in missing}


def test_red_records_a_failing_test_with_its_reason(py):
    code, out = py.red(MAP)
    assert code == 0
    assert [t["status"] for t in out["tests"]] == ["red", "red"]
    assert "NotImplementedError" in out["tests"][0]["message"]


def test_red_marks_a_test_that_passes_before_the_implementation(py):
    py.write("src/impl.py", GOOD.replace("return sum(items)", "raise NotImplementedError"))
    code, out = py.red(MAP)
    assert code == 0
    assert [t["status"] for t in out["tests"]] == ["already-green", "red"]


def test_red_is_refused_when_the_tests_cannot_load(py):
    py.write("src/impl.py", "def visible(absent:\n")
    code, out = py.red(MAP)
    assert code == 1
    assert [t["status"] for t in out["tests"]] == ["not-run", "not-run"]
    assert "never closed" in out["output"]
    assert py.green()[0] == 1, "a refused red must leave no record that green accepts"


def test_red_is_refused_for_a_test_name_that_does_not_exist(py):
    wrong = [{"requirement": "r", "tests": [{"suite": "py", "file": "tests/test_impl.py", "name": "test_nope"}]}]
    code, out = py.red(wrong)
    assert code == 1
    assert out["tests"][0]["status"] == "not-run"


def test_a_skipped_test_is_not_evidence(py):
    py.write("tests/test_impl.py", TESTS.replace("def test_absent", "import pytest\n\n\n@pytest.mark.skip\ndef test_absent"))
    code, out = py.red(MAP)
    assert code == 1
    assert out["tests"][0]["status"] == "not-run"


def test_same_test_name_in_another_file_is_not_mistaken_for_the_expected_one(py):
    # Without this option pytest stops at the file that does not load and never reports the other one.
    py.write("redire.toml", py.read("redire.toml").replace("{files}", "--continue-on-collection-errors tests"))
    py.write("tests/test_other.py", "def test_absent_hides():\n    assert False\n")
    py.write("src/impl.py", GOOD)
    code, out = py.red(MAP)
    assert code == 0
    assert out["tests"][0]["status"] == "already-green"
    # The expected file no longer loads; the other file still reports the same name.
    py.write("src/impl.py", "def broken(:\n")
    code, out = py.run("red", "--group", "h", "--map", py.json("map.json", MAP))
    assert code == 1
    assert out["tests"][0]["status"] == "not-run"


def test_parametrized_test_fails_when_one_case_fails(py):
    py.write("tests/test_impl.py", "import pytest\nfrom impl import total, visible\n\n\n"
             "@pytest.mark.parametrize('a', [False, True])\ndef test_absent_hides(a):\n    assert visible(a) is (not a)\n\n\n"
             "def test_total_adds():\n    assert total([1, 2]) == 3\n")
    py.write("src/impl.py", GOOD.replace("return not absent", "return True"))
    code, out = py.red(MAP)
    assert code == 0
    assert [t["status"] for t in out["tests"]] == ["red", "already-green"]


def test_green_needs_a_red_record(py):
    py.write("src/impl.py", GOOD)
    code, out = py.green()
    assert code == 1
    assert "red" in out["error"]


def test_green_fails_while_a_test_fails(py):
    py.red(MAP)
    py.write("src/impl.py", GOOD.replace("sum(items)", "0"))
    code, out = py.green()
    assert code == 1
    assert [t["status"] for t in out["tests"]] == ["passed", "failed"]


def test_green_is_refused_when_a_test_file_changed_after_red(py):
    py.red(MAP)
    py.write("src/impl.py", GOOD)
    py.write("tests/test_impl.py", TESTS.replace("is False", "is not None"))
    code, out = py.green()
    assert code == 1
    assert out["changed_tests"] == ["tests/test_impl.py"]


def test_green_is_refused_when_shared_test_setup_was_added_after_red(py):
    py.red(MAP)
    py.write("src/impl.py", GOOD)
    py.write("tests/conftest.py", "")
    code, out = py.green()
    assert code == 1
    assert out["changed_tests"] == ["tests/conftest.py"]


def test_changed_tests_need_a_reason_and_lose_their_earlier_red(py_green):
    py_green.write("tests/test_impl.py", TESTS + "\n\ndef test_empty_total():\n    assert total([]) == 0\n")
    grown = [MAP[0], {"requirement": "total adds", "tests": MAP[1]["tests"] + [
        {"suite": "py", "file": "tests/test_impl.py", "name": "test_empty_total"}]}]
    assert py_green.red(grown)[0] == 1
    code, out = py_green.red(grown, "--reason", "covers the empty list")
    assert code == 0
    assert [t["status"] for t in out["tests"]] == ["already-green"] * 3
    assert py_green.green()[0] == 0
    assert "covers the empty list" in str(py_green.status()[1]["notes"])


def test_status_of_an_unknown_group_is_not_ok(py):
    code, out = py.status()
    assert (code, out["ok"], names(out["missing"])) == (1, False, {"no-red"})


def test_status_is_ok_when_every_item_of_the_plan_is_caught(py_green):
    assert names(py_green.status()[1]["missing"]) == {"not-caught"}
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    assert py_green.status() == (0, {"ok": True, "group": "g", "missing": [], "notes": []})


def test_status_lists_what_was_caught_without_an_assertion(py_green):
    """An exception may only mean that the changed code is invalid, so whoever accepts must see it."""
    crash = {**BREAK_VISIBLE, "replace": "raise ValueError('boom')", "intent": "crashes"}
    py_green.mutate([crash, BREAK_TOTAL])
    code, out = py_green.status()
    assert (code, out["missing"]) == (0, [])
    [note] = out["notes"]
    assert "ValueError: boom" in note.pop("message")
    assert note == {"what": "caught-without-assertion", "id": "M1", "requirement": "absent is hidden",
                    "intent": "crashes", "kind": "error"}


def test_status_shows_a_syntax_error_caught_without_an_assertion(py):
    """Code loaded inside the test fails that test, so the report cannot tell it from a caught mistake."""
    py.write("tests/test_impl.py", "def test_absent_hides():\n    from impl import visible\n    assert visible(True) is False\n")
    assert py.red(MAP[:1])[0] == 0
    py.write("src/impl.py", GOOD)
    assert py.green()[0] == 0
    py.mutate([{**BREAK_VISIBLE, "replace": "return (", "intent": "does not parse"}])
    [note] = py.status()[1]["notes"]
    assert (note["what"], note["id"], note["kind"]) == ("caught-without-assertion", "M1", "error")
    assert "SyntaxError" in note["message"]


def test_status_lists_an_unknown_failure_as_caught_without_an_assertion(py):
    """Not every report says how a test failed; that must not read as an assertion."""
    py.write("tests/test_impl.py", "import pytest\nfrom impl import visible\n\n\n"
             "def test_absent_hides():\n    if visible(True):\n        pytest.fail('shown')\n")
    assert py.red(MAP[:1])[0] == 0
    py.write("src/impl.py", GOOD)
    assert py.green()[0] == 0
    py.mutate([BREAK_VISIBLE])
    assert [(n["what"], n["id"], n["kind"]) for n in py.status()[1]["notes"]] == [("caught-without-assertion", "M1", "unknown")]


def test_status_lists_changed_tests_and_items_caught_without_an_assertion_together(py_green):
    py_green.write("tests/test_impl.py", TESTS + "\n# edited\n")
    assert py_green.red(MAP, "--reason", "adds a comment")[0] == 0
    assert py_green.green()[0] == 0
    py_green.mutate([{**BREAK_VISIBLE, "replace": "raise ValueError('boom')"}, BREAK_TOTAL])
    assert names(py_green.status()[1]["notes"]) == {"tests-changed", "caught-without-assertion"}


def test_status_does_not_list_a_wrong_test_as_caught_without_an_assertion(py_green):
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL, {**BREAK_TOTAL, "id": "X", "requirement": "absent is hidden"}])
    code, out = py_green.status()
    assert (code, out["notes"]) == (1, [])
    assert [(m["what"], m["id"], m["result"]) for m in out["missing"]] == [("not-caught", "X", "wrong-test")]


def without_plan(project, mapping=MAP):
    return project.run("status", "--group", "g", "--map", project.json("judged-map.json", mapping))


def test_status_without_a_plan_accepts_red_and_green_and_says_what_it_left_out(py_green):
    """Someone who forgot --plan must not take this for an answer about the mutations."""
    assert without_plan(py_green) == (0, {
        "ok": True, "group": "g", "missing": [], "notes": [{"what": "mutations-not-checked", "detail": "no --plan was given"}]})


def test_status_without_a_plan_names_a_missing_red_and_green(py):
    assert [m["what"] for m in without_plan(py)[1]["missing"]] == ["no-red"]
    assert py.red(MAP)[0] == 0
    code, out = without_plan(py)
    assert (code, [m["what"] for m in out["missing"]]) == (1, ["no-green"])
    assert names(out["notes"]) == {"mutations-not-checked"}
    assert [m["what"] for m in without_plan(py, MAP[:1])[1]["missing"]] == ["map-differs"]


def test_status_without_a_plan_does_not_accept_green_of_earlier_content(py_green):
    py_green.write("src/impl.py", GOOD + "\n# edited\n")
    code, out = without_plan(py_green)
    assert (code, [m["what"] for m in out["missing"]]) == (1, ["no-green"])


def test_status_without_a_plan_names_a_test_that_was_never_red(py):
    """A test written for existing code has to be proven by a mutation, so a plan is needed."""
    py.write("src/impl.py", GOOD.replace("return sum(items)", "raise NotImplementedError"))
    assert py.red(MAP)[0] == 0
    py.write("src/impl.py", GOOD)
    assert py.green()[0] == 0
    code, out = without_plan(py)
    assert (code, out["missing"]) == (
        1, [{"what": "never-red", "requirement": "absent is hidden", "test": "test_absent_hides"}])
    py.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    assert py.status()[0] == 0


def test_status_with_a_plan_never_says_that_the_mutations_were_not_checked(py_green):
    code, out = py_green.status([BREAK_VISIBLE, BREAK_TOTAL])
    assert (code, names(out["missing"]), out["notes"]) == (1, {"not-caught"}, [])


def test_an_empty_plan_is_not_the_same_as_no_plan(py_green):
    code, out = py_green.run("status", "--group", "g", "--map", py_green.json("m.json", MAP), "--plan", py_green.json("p.json", []))
    assert code == 2
    assert "non-empty" in out["error"]


def test_status_needs_a_caught_item_for_every_requirement(py_green):
    py_green.mutate([BREAK_VISIBLE])
    code, out = py_green.status()
    assert code == 1
    assert out["missing"] == [{"what": "no-mutation", "requirement": "total adds"}]


def test_status_names_the_item_of_the_plan_that_was_never_run(py_green):
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    extra = {**BREAK_TOTAL, "id": "M3", "replace": "return 0"}
    code, out = py_green.status(plan=[BREAK_VISIBLE, BREAK_TOTAL, extra])
    assert code == 1
    assert [(m["what"], m["id"], m["result"]) for m in out["missing"]] == [("not-caught", "M3", None)]


def test_status_judges_the_given_map_and_not_the_recorded_one(py):
    """The verifier holds the map; a smaller one recorded by someone else must not pass."""
    py.red([MAP[0]])
    py.write("src/impl.py", GOOD)
    py.green()
    py.mutate([BREAK_VISIBLE])
    assert py.status()[0] == 0
    code, out = py.status(mapping=MAP, plan=[BREAK_VISIBLE, BREAK_TOTAL])
    assert (code, names(out["missing"])) == (1, {"map-differs"})


def test_status_refuses_a_plan_that_does_not_fit_the_current_code(py_green):
    """An equivalent rewrite does not answer the question; the plan has to be updated."""
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    py_green.write("src/impl.py", GOOD.replace("return not absent", "return (not absent)"))
    py_green.green()
    code, out = py_green.status()
    assert code == 1
    assert "M1" in out["error"]


def test_status_expires_when_the_implementation_changes(py_green):
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    assert py_green.status()[0] == 0
    py_green.write("src/impl.py", GOOD + "\n# edited\n")
    code, out = py_green.status()
    assert code == 1
    assert "no-green" in names(out["missing"])


def test_status_survives_a_change_outside_code_and_tests(py_green):
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    py_green.write("docs/notes.md", "hello")
    assert py_green.status()[0] == 0


def test_already_green_test_needs_to_turn_red_itself(py):
    two = [{"requirement": "absent is hidden", "tests": MAP[0]["tests"] + [
        {"suite": "py", "file": "tests/test_impl.py", "name": "test_is_bool"}]}]
    py.write("tests/test_impl.py", TESTS + "\n\ndef test_is_bool():\n    assert visible is not None\n")
    assert [t["status"] for t in py.red(two)[1]["tests"]] == ["red", "already-green"]
    py.write("src/impl.py", GOOD)
    py.green()
    assert py.mutate([BREAK_VISIBLE])[1]["results"][0]["result"] == "killed"
    code, out = py.status()
    assert code == 1
    assert [(m["what"], m["test"]) for m in out["missing"]] == [("never-red", "test_is_bool")]


def test_red_caused_by_another_requirements_mutation_counts(py):
    py.write("tests/test_impl.py", TESTS + "\n\ndef test_present_shows():\n    assert visible(False) is True\n")
    py.write("src/impl.py", GOOD.replace("return not absent", "return True").replace("sum(items)", "None"))
    mapping = [MAP[0], {"requirement": "total adds", "tests": MAP[1]["tests"] + [
        {"suite": "py", "file": "tests/test_impl.py", "name": "test_present_shows"}]}]
    assert [t["status"] for t in py.red(mapping)[1]["tests"]] == ["red", "red", "already-green"]
    py.write("src/impl.py", GOOD)
    py.green()
    py.mutate([BREAK_TOTAL, BREAK_VISIBLE])
    assert names(py.status()[1]["missing"]) == {"never-red"}
    py.mutate([BREAK_TOTAL, {**BREAK_VISIBLE, "replace": "return absent"}])
    assert py.status()[0] == 0


def test_emptied_test_does_not_inherit_the_earlier_red(py_green):
    """Once the implementation exists, only a mutation can show that a changed test still fails."""
    py_green.write("tests/test_impl.py", TESTS.replace("assert total([1, 2]) == 3", "pass"))
    both = [{"requirement": "r", "tests": MAP[0]["tests"] + MAP[1]["tests"]}]
    code, out = py_green.red(both, "--reason", "edit")
    assert [t["status"] for t in out["tests"]] == ["already-green", "already-green"]
    py_green.green()
    py_green.mutate([{**BREAK_VISIBLE, "requirement": "r"}])
    code, out = py_green.status()
    assert code == 1
    assert [(m["what"], m["test"]) for m in out["missing"]] == [("never-red", "test_total_adds")]


def test_red_is_kept_when_only_the_map_changes(py_green):
    code, out = py_green.red([MAP[0]])
    assert (code, out["tests"][0]["status"]) == (0, "red")


def test_records_of_an_older_rule_set_are_not_used(py_green):
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    assert py_green.status()[0] == 0
    records = next((py_green.root / ".git" / "redire" / "groups").glob("*.jsonl"))
    text = records.read_text(encoding="utf-8")
    assert '"rules": ' in text
    records.write_text(re.sub(r'"rules": \d+', '"rules": 0', text), encoding="utf-8")
    assert names(py_green.status()[1]["missing"]) == {"no-red"}
    records.write_text(re.sub(r'"rules": \d+, ', "", text), encoding="utf-8")
    assert names(py_green.status()[1]["missing"]) == {"no-red"}


def test_view_shows_the_implementation_change_and_no_test(py):
    py.red(MAP)
    py.write("src/impl.py", GOOD)
    py.write("src/extra.py", "NEW = 1\n")
    code, out = py.run("view", "--group", "g")
    assert code == 0
    assert "+    return not absent" in out["diff"]
    assert "-    raise NotImplementedError" in out["diff"]
    assert "+NEW = 1" in out["diff"]
    assert "test_absent_hides" not in str(out)
    assert out["requirements"] == ["absent is hidden", "total adds"]


def test_green_from_before_the_latest_red_is_not_used(py_green):
    """Another version's red must not complete the evidence of this one."""
    emptied = TESTS.replace("assert total([1, 2]) == 3", "pass")
    both = [{"requirement": "r", "tests": MAP[0]["tests"] + MAP[1]["tests"]}]
    plan = [{**BREAK_VISIBLE, "requirement": "r"}]
    py_green.write("tests/test_impl.py", emptied)
    py_green.red(both, "--reason", "a")
    py_green.green()
    py_green.mutate(plan)
    assert names(py_green.status()[1]["missing"]) == {"never-red"}
    # Record a red for the full tests on the unfinished source, then come back.
    py_green.write("tests/test_impl.py", TESTS)
    py_green.write("src/impl.py", STUB)
    assert [t["status"] for t in py_green.red(both, "--reason", "b")[1]["tests"]] == ["red", "red"]
    py_green.write("tests/test_impl.py", emptied)
    py_green.write("src/impl.py", GOOD)
    assert py_green.green()[0] == 1
    code, out = py_green.status()
    assert (code, names(out["missing"])) == (1, {"no-green"})


def test_red_by_a_mutation_outside_the_judged_plan_does_not_count(py):
    py.write("src/impl.py", GOOD)
    one = [{"requirement": "r", "tests": MAP[0]["tests"] + MAP[1]["tests"]}]
    visible, total = ({**m, "requirement": "r"} for m in (BREAK_VISIBLE, BREAK_TOTAL))
    py.red(one)
    py.green()
    py.mutate([visible, total])
    assert py.status()[0] == 0
    code, out = py.status(plan=[visible])
    assert (code, [(m["what"], m["test"]) for m in out["missing"]]) == (1, [("never-red", "test_total_adds")])


def test_line_separator_in_the_plan_does_not_break_the_records(py_green):
    py_green.mutate([{**BREAK_VISIBLE, "intent": f"first{chr(0x2028)}second"}, BREAK_TOTAL])
    assert py_green.status()[0] == 0


def test_status_refuses_a_malformed_map(py_green):
    py_green.mutate([BREAK_VISIBLE, BREAK_TOTAL])
    code, out = py_green.status(mapping=[{**MAP[0], "tests": MAP[0]["tests"] + ["missing"]}, MAP[1]])
    assert code == 2
    assert "absent is hidden" in out["error"]
