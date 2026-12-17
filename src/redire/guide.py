"""What the command line tells its user: the steps, the file formats, and what to do after each answer.

A user is usually an agent that was told to use redire and has read nothing else.
"""
import json

STEPS = """\
how it goes, for one group of requirements:

  1. Write the tests and the map, before the implementation.
         redire red --group NAME --map MAP
  2. Write the implementation. Do not change the tests.
         redire green --group NAME
     Wait with steps 3 to 5 while code or tests will still change, for another group or after a review:
     every change voids them.
  3. Someone who has not seen the tests chooses how to break it, and writes the plan.
     Start a new agent for this. Whoever wrote the tests chooses what they already catch.
         redire view --group NAME
  4. Break the implementation as planned and see whether the tests notice.
         redire run --group NAME --map MAP --plan PLAN
  5. Do what "next" in the answer says, until "ok" is true.

First time in this project: 'redire init'. File formats: 'redire red --help' and 'redire run --help'.

The records are in .git. A sandbox that protects .git has to let redire write there.
While mutate or run works, the source is broken on purpose: do not edit the project.
"""

_MAP = """\
[{"requirement": "a retry leaves one copy at the target",
  "tests": [{"suite": "main", "file": "tests/test_sync.py", "name": "test_retry_keeps_one_copy"}]}]"""

_PLAN = """\
[{"id": "M1",
  "requirement": "a retry leaves one copy at the target",
  "file": "src/sync.py",
  "find": "if exists(target):\\n        return",
  "replace": "if exists(target) and not retry:\\n        return",
  "intent": "the check is skipped on a retry, so a retry after a finished copy leaves two"}]"""

MAP_EXAMPLE, PLAN_EXAMPLE = json.loads(_MAP), json.loads(_PLAN)

MAP_HELP = f"""\
the map, with every requirement and the tests that guard it:

{_MAP}

  suite  a [suite.NAME] of redire.toml
  file   relative to the project root, with forward slashes
  name   exactly as the test report gives it; with the group name where the report has one

Keep the map and the plan where you like, also outside the project. Both are needed again later.
"""

PLAN_HELP = f"""\
the plan, with at least one change for every requirement:

{_PLAN}

  requirement  exactly as in the map
  file         relative to the project root, with forward slashes
  find         copied from the file, where it must occur exactly once
  intent       the mistake, and the input for which it gives a wrong result

Someone who has not seen the tests writes it, with the help of 'redire view'.
"""

HOW_TO_CHOOSE = [
    "Choose changes to the implementation that a good test has to notice. You have not seen the tests, on purpose: "
    "do not open, search or list the tests, the map or .git/redire. In a file that also holds tests, stop reading there.",
    "Read the requirements as they were given to you. Read 'diff'; when it is empty, read 'files'.",
    "Write at least 2 changes for every requirement, each a different kind of mistake.",
    "Each change must break the words of the requirement while common inputs still give the right result. "
    "Before you write it, name one input that goes wrong and one common input that does not.",
    "Look for: rounding and precision, units, limits, comparing only a part of the data, updating before checking, "
    "a value that means almost the same, a second call or a second item.",
    "Do not reverse a comparison, remove a whole check or change a displayed text. Almost any test notices the first two.",
    "Write them to one JSON file like 'plan_example' and change nothing else. Report its path, every id with its intent, "
    "and whether you opened a file you must not open.",
]


def _choose(group: str) -> str:
    return (f"Start a new agent that has not seen the tests. Give it the requirements word for word, a path for the plan, and: "
            f"run 'redire view --group {group}' and do what it says. Do not give it the tests, the map or this conversation. "
            "Only when you cannot start one and nobody else can do it, choose yourself, and say so in your report.")


def _open(group: str) -> str:
    return ("Whether the tests guard the requirements is still open. Any later change of a file in 'code' or 'tests' of redire.toml "
            "voids the answer, related or not. Such changes are still to come, for example another group or a review: wait. "
            "This was the last one: do it now. A workflow that names the moment decides it. "
            f"When it is time: {_choose(group)}")


def _names(rows: list[dict], key: str) -> str:
    return ", ".join(dict.fromkeys(r[key] for r in rows))


def _gaps(rows: list[dict], group: str) -> list[str]:
    """One line for each kind of gap, with the items it concerns."""
    again = f"'redire red --group {group} --map MAP --reason WHY' and 'redire run --group {group} --map MAP --plan PLAN'"
    texts = {
        "survived": ("id", "no test noticed. Add a test for that requirement, or delete the code when nothing needs it. "
                           f"Do not replace the change by one that is easier to notice. Then {again}."),
        "wrong-test": ("id", "only the test of another requirement noticed. Add a test for the requirement itself, or correct "
                             f"the requirement in the plan. Then {again}."),
        "not-run": ("id", "the changed code does not build or load. Whoever chose it writes it another way, with the same intent."),
        "timeout": ("id", "it took too long. Run it again, set a longer 'timeout' in redire.toml, or write it another way."),
        None: ("id", f"not tried on the current content. 'redire run --group {group} --map MAP --plan PLAN'."),
        "no-mutation": ("requirement", "the plan has no change for it. Whoever chooses the changes adds some."),
        "never-red": ("test", "it has never failed, so nothing proves that it can. Describe what it guards, in the words of the "
                              "requirement and without the test, to whoever chooses the changes, and have one added."),
        "map-differs": ("what", f"the records belong to another map. 'redire red --group {group} --map MAP'."),
        "no-red": ("what", f"'redire red --group {group} --map MAP' comes first."),
        "no-green": ("what", f"the current content has no passing run. 'redire green --group {group}'."),
    }
    lines = []
    for kind, (key, advice) in texts.items():
        found = [r for r in rows if (r["result"] if r["what"] == "not-caught" else r["what"]) == kind]
        if found:
            lines.append(f"{kind or 'no result'} ({_names(found, key)}): {advice}")
    return lines


def _blind(results: list[dict]) -> list[str]:
    """For the one who chose the changes, who must not hear about tests."""
    again = [r for r in results if r["result"] in ("not-run", "timeout")]
    kept = [r for r in results if r["result"] in ("survived", "wrong-test")]
    return ([f"{_names(again, 'id')}: write it another way, with the same intent, and run this again."] if again else []) + (
        [f"{_names(kept, 'id')}: not noticed. That is a finding: leave it as it is and report it."] if kept else [])


def _judged(answer: dict, group: str) -> list[str]:
    notes = {kind: [n for n in answer["notes"] if n["what"] == kind] for kind in ("caught-without-assertion", "mutations-not-checked")}
    lines = _gaps(answer["missing"], group)
    if weak := notes["caught-without-assertion"]:
        lines.append(f"{_names(weak, 'id')}: noticed by an exception, not by an assertion. Read 'message' in 'notes'. The broken "
                     "requirement caused it: accept. The changed code is invalid: have it written another way. "
                     "The test asserts nothing: add the assertion.")
    if notes["mutations-not-checked"]:
        lines.append(_open(group))
    elif answer["ok"]:
        lines.append("Report to whoever accepts the work: ok, how many changes were noticed, who chose them, and 'notes'. "
                     "This covers the requirements of the map only; run the full test suite separately.")
    return lines


def after(command: str, group: str | None, answer: dict, blind: bool = False) -> list[str]:
    """What to do next, given the answer of a command."""
    if command == "init":
        return ["Set run, format, code and tests in redire.toml; its comments explain them.",
                "List in .gitignore what a test run writes. Otherwise it counts as a change of the project.",
                "Write the tests and the map: 'redire red --help'."]
    if command == "red":
        if not answer["ok"]:
            return ["Correct the names in the map, or add a stub that only lets the tests load. Then run red again."]
        early = [t for t in answer["tests"] if t["status"] == "already-green"]
        return ([f"already-green ({_names(early, 'name')}): passed without having failed. Each has to be turned red by a change "
                 "of the plan."] if early else []) + [
            "Check in 'message' that every red test failed because the behaviour is missing.",
            f"Write the implementation, if it is not there yet. Do not change the tests. Then 'redire green --group {group}'."]
    if command == "green":
        return [_open(group)] if answer["ok"] else ["Correct the implementation, not the tests. Then run green again."]
    if command == "mutate":
        if blind:
            return _blind(answer["results"])
        return _gaps([{"what": "not-caught", **r} for r in answer["results"] if r["result"] != "killed"], group)
    if command == "run" and answer["status"] is None:
        return after("green", group, answer["green"])
    if command in ("run", "status"):
        return _judged(answer["status"] if command == "run" else answer, group)
    return []
