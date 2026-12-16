TEMPLATE = """\
# testproof configuration. All paths are relative to this file and use forward slashes.
#
# run     the command that runs the tests. It is not passed to a shell. Placeholders:
#           {files}   the test files of the group, relative to cwd
#           {names}   the test names of the group
#           {report}  path of the report file. Without it, standard output is the report.
# format  junit | dart-json | cargo
# code    globs of the implementation; tests: globs of the tests. A file in both is a test.
# Optional: cwd, env = { NAME = "value" }, timeout = seconds, inline_tests = "rust"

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
"""
