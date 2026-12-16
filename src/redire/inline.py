"""Find tests that share a file with the implementation. The only place that knows a language."""
import re

# cfg(test), and any attribute whose last name marks a test: test, tokio::test, rstest, test_case, ...
_RUST_ATTRIBUTE = re.compile(r"#\[\s*(?:cfg\(\s*(?:all\(\s*)?test\b"
                             r"|(?:\w+\s*::\s*)*(?:test|rstest|test_\w+|\w+_test)\s*[\](])")
_RUST_CHAR = re.compile(r"'(?:\\(?:u\{[^}]*\}|x..|.)|[^\\'])'", re.S)
_RUST_RAW = re.compile(r'(?<![A-Za-z0-9_])[bc]?r(#*)"')
_RUST_ITEM = re.compile(r"(?:pub|mod|fn|use|struct|enum|union|impl|static|const|type|trait|async|unsafe|extern|macro_rules|let)\b")


def _rust_mask(text: str) -> str:
    """The text with comments, strings and characters blanked, at unchanged offsets."""
    out, i = list(text), 0

    def blank(a, b):
        for k in range(a, min(b, len(out))):
            if out[k] != "\n":
                out[k] = " "

    while i < len(text):
        end = None
        if text.startswith("//", i):
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
        elif text.startswith("/*", i):
            depth, end = 1, i + 2
            while end < len(text) and depth:
                if text.startswith("/*", end):
                    depth, end = depth + 1, end + 2
                elif text.startswith("*/", end):
                    depth, end = depth - 1, end + 2
                else:
                    end += 1
        elif m := _RUST_RAW.match(text, i):
            close = text.find('"' + m[1], m.end())
            end = len(text) if close < 0 else close + 1 + len(m[1])
        elif text[i] == '"':
            end = i + 1
            while end < len(text) and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            end += 1
        elif text[i] == "'" and (m := _RUST_CHAR.match(text, i)):
            end = m.end()
        if end is None:
            i += 1
        else:
            blank(i, end)
            i = end
    return "".join(out)


def _closing(masked: str, start: int) -> int:
    """Offset just after the bracket that closes the one at start."""
    depth = 0
    for i in range(start, len(masked)):
        if masked[i] in "([{":
            depth += 1
        elif masked[i] in ")]}":
            depth -= 1
            if depth == 0:
                return i + 1
    return len(masked)


def _rust_regions(text: str) -> list[tuple[int, int]]:
    masked, found, at = _rust_mask(text), [], 0
    while m := _RUST_ATTRIBUTE.search(masked, at):
        i = _closing(masked, m.start() + 1)
        while True:  # further attributes of the same item
            i += len(masked[i:]) - len(masked[i:].lstrip())
            if not masked.startswith("#[", i):
                break
            i = _closing(masked, i + 1)
        stops = ";" if _RUST_ITEM.match(masked, i) else ";,"
        while i < len(masked):
            if masked[i] in "([{":
                block = masked[i] == "{"
                i = _closing(masked, i)
                if block:
                    break
            elif masked[i] in ")]}":
                break
            else:
                i += 1
                if masked[i - 1] in stops:
                    break
        found.append((m.start(), i))
        at = max(i, m.end())
    return found


INLINE = {"rust": _rust_regions}


def regions(kind: str | None, text: str) -> list[tuple[int, int]]:
    return INLINE[kind](text) if kind else []


def without_tests(kind: str | None, text: str) -> str:
    kept, at = [], 0
    for start, end in regions(kind, text):
        kept.append(text[at:start])
        at = end
    return "".join(kept) + text[at:]
