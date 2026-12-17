TEMPLATE = """\
# redire configuration. All paths are relative to this file and use forward slashes.
#
# run     the command that runs the tests. It is not passed to a shell, so no && and no pipes. Placeholders:
#           {files}   the test files of the group, relative to cwd
#           {names}   the test names of the group
#           {report}  path of the report file. Without it, standard output is the report.
# format  junit | dart-json | cargo
# code    globs of the implementation; tests: globs of the tests. A file in both is a test.
#         Evidence expires only when a file in one of them changes. So list in code as well: shared code the
#         tests use, a script of your own that starts the tests, lock files, the configuration of the test runner.
# Optional: cwd, env = { NAME = "value" }, timeout = seconds, inline_tests = "rust"
#
# A repository can have several suites, for example [suite.api] and [suite.web].
# What a test run writes has to be in .gitignore, or it counts as a change of the project.

[suite.main]
run = "python -m pytest {files} --junitxml={report}"
format = "junit"
code = ["src/**"]
tests = ["tests/**"]

# Vitest:   run = "npx vitest run {files} --reporter=junit --outputFile={report}"   format = "junit"
# Node:     run = "node --test --test-reporter=junit {files}"                       format = "junit"
# Dart:     run = "dart test {files} --reporter json"                               format = "dart-json"
# Cargo:    run = "cargo test --no-fail-fast -- --exact {names}"                    format = "cargo"
#           inline_tests = "rust" when tests share a file with the implementation
#           With both lib.rs and main.rs, one suite for each: --lib and --bin.
# Other runners that write JUnit XML work the same way. When you produce that XML yourself, give the <failure> of
# a failed assertion type="AssertionError"; otherwise redire cannot tell it from a crash.
"""
