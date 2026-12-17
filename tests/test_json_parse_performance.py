"""VIGIL-156: linear-time unmatched-brace parsing, with no behavior change.

A differential test compares ``_parse_json_response`` against a frozen copy of
the pre-#156 implementation on a seeded corpus; an anti-case proves the harness
can detect a disagreement; a deterministic bounded-work test counts characters
scanned for matching braces and asserts they grow linearly (F2iLLC/vigil#156).
"""
import json
import random
import re

import pytest

from vigil import reviewer
from vigil.reviewer import _parse_json_response


# ---------------------------------------------------------------------------
# Pre-#156 reference copy (frozen oracle). Copied verbatim from
# src/vigil/reviewer.py at base commit 1da2715; used ONLY for the differential
# test and the base-failure demonstration. Do not "fix" it.
# ---------------------------------------------------------------------------
def _matching_brace_base(text: str, start: int) -> int:
    """Index of the brace closing the one at ``start`` (string-aware), or -1."""
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


_VERDICT_WORD_BASE = re.compile(
    r"\b(?:decision|findings|approve|request_changes|block)\b", re.IGNORECASE
)


def _parse_json_response_base(
    text: str, _matching_brace=None, _verdict_word=None, _markers=None
) -> dict:
    """Pre-#156 parser. The keyword hooks exist only so tests can instrument
    the brace scan or build a deliberately altered variant (anti-case)."""
    _matching_brace = _matching_brace or _matching_brace_base
    _VERDICT_WORD = _verdict_word or _VERDICT_WORD_BASE
    text = text.strip()
    # Strip markdown code fences
    if text.startswith("```json"):
        text = text[len("```json"):]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    # Try normal parse first
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    pos = text.find("{")
    while pos != -1:
        try:
            obj, _ = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            end = _matching_brace(text, pos)
            if end == -1:
                rest = text[pos + 1:].lstrip()
                word = re.match(r"[A-Za-z][A-Za-z0-9_-]*", rest)
                nxt = text.find("{", pos + 1)
                span = text[pos + 1:] if nxt == -1 else text[pos + 1:nxt]
                if (
                    not word
                    or re.match(r"\s*:", rest[word.end():])
                    or re.search(_markers or r"[\"',\[\]]", span)
                    or _VERDICT_WORD.search(span)
                ):
                    raise json.JSONDecodeError("Truncated JSON object", text, pos)
                pos = text.find("{", pos + 1)
                continue
            pos = text.find("{", end + 1)
            continue
        if isinstance(obj, dict):
            return obj
        pos = text.find("{", pos + 1)

    raise json.JSONDecodeError("No valid JSON object found", text, 0)


# ---------------------------------------------------------------------------
# Comparison harness
# ---------------------------------------------------------------------------
def _outcome(fn, text):
    try:
        return ("ok", fn(text))
    except json.JSONDecodeError as exc:
        return ("err", exc.msg, exc.pos, exc.lineno, exc.colno)


def _disagreements(candidate, corpus):
    """Inputs on which ``candidate`` differs from the frozen base."""
    return [
        t for t in corpus
        if _outcome(candidate, t) != _outcome(_parse_json_response_base, t)
    ]


# ---------------------------------------------------------------------------
# Seeded corpus
# ---------------------------------------------------------------------------
NAMED_CASES = [
    # #135
    'Context {placeholder then verdict: {"decision":"APPROVE","findings":[]}',
    # #141
    '{decision: "REQUEST_CHANGES", "nested": {"decision":"APPROVE","findings":[]}',
    # #147
    '{decision "REQUEST_CHANGES", "nested": {"decision":"APPROVE","findings":[]}',
    # #152
    '{decision REQUEST_CHANGES then {"decision":"APPROVE","findings":[]}',
    # #152 residual (owner decision open): compared only as new == base.
    '{verdict REJECT {"decision":"APPROVE","findings":[]}',
]

_VERDICTS = [
    '{"decision":"APPROVE","findings":[]}',
    '{"decision":"REQUEST_CHANGES","findings":[{"file":"a.py","line":1}]}',
    '{"decision":"BLOCK","findings":[{"file":"b {x}.py","msg":"say \\"hi\\" {"}]}',
    '{"a": {"b": {"c": [1, 2, {"d": "}"}]}}}',
    "{}",
]
_TRUNCATED = [
    '{"decision":"REQUEST_CHANGES","findings":[{"file":"a.py"}',
    '{"decision":"BLOCK"',
    '{"decision":',
]
_PIECES = [
    "note", "Context", "see", "x", " ", "  ", "\n", "then", "approved", "blocker",
    "decision", "APPROVE", "request_changes", "Block", "findings", "key:", "key :",
    '"', "'", ",", "[", "]", "1", "42", "-", ":", "}", "{", "{{", "}}", "\\", '\\"',
    '"str {x} y"', '"esc \\" {"', "'single'", "[1, 2]", "3.5", "null", "true",
    "{word", "{ word", "{key: v", "{1", "{'a'", '{"a"', "{[", "{,", "{}", "{x}",
    "{not: valid, json}", "{approved-looking", "verdict:", "```", "```json", "é", "\t",
]
# #169: a quote right after a matched group puts later braces inside a string
# for a scan started at the unclosed brace before the group.
_QUOTE_AFTER_GROUP = ['{w {x} \\" ', '{w {x} " ', '{w {x}"', '{a {b} \\" {c} " ']


def _gen_one(rng: random.Random) -> str:
    parts = []
    for _ in range(rng.randint(0, 14)):
        r = rng.random()
        if r < 0.65:
            parts.append(rng.choice(_PIECES))
        elif r < 0.8:
            parts.append(rng.choice(_VERDICTS))
        elif r < 0.88:
            parts.append(rng.choice(_TRUNCATED))
        elif r < 0.94:
            parts.append(rng.choice(NAMED_CASES))
        elif r < 0.97:
            parts.append(rng.choice(_QUOTE_AFTER_GROUP) * rng.randint(1, 4))
        else:
            parts.append(rng.choice(["[1, {\"a\": 2}]", "7", '"s"', "[]"]))
    text = rng.choice(["", " ", "\n"]).join(parts)
    fence = rng.random()
    if fence < 0.1:
        text = "```json\n" + text + "\n```"
    elif fence < 0.15:
        text = "```" + text + "```"
    return text


def _corpus(seed=156, n=4000):
    rng = random.Random(seed)
    return NAMED_CASES + [_gen_one(rng) for _ in range(n)]


CORPUS = _corpus()


def test_corpus_exercises_both_outcomes_and_both_errors():
    kinds = set()
    for t in CORPUS:
        kind, val = _outcome(_parse_json_response_base, t)[:2]
        kinds.add((kind, val if kind == "err" else None))
    assert ("ok", None) in kinds
    assert ("err", "Truncated JSON object") in kinds
    assert ("err", "No valid JSON object found") in kinds


def test_new_parser_agrees_with_base_on_seeded_corpus():
    assert _disagreements(_parse_json_response, CORPUS) == []


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_new_parser_agrees_with_base_on_extra_seeds(seed):
    assert _disagreements(_parse_json_response, _corpus(seed, 1500)) == []


# ---------------------------------------------------------------------------
# Anti-cases: the harness must be able to fail.
# ---------------------------------------------------------------------------
def test_harness_detects_dropped_verdict_word():
    altered_word = re.compile(r"\b(?:decision|findings|approve|request_changes)\b", re.I)

    def altered(text):  # forgets 'block'
        return _parse_json_response_base(text, _verdict_word=altered_word)

    corpus = CORPUS + ['{BLOCK {"decision":"APPROVE","findings":[]}']
    assert _disagreements(altered, corpus)


def test_harness_detects_ignored_comma_marker():
    def altered(text):  # ',' no longer counts as an object-like marker
        return _parse_json_response_base(text, _markers=r"[\"'\[\]]")

    corpus = CORPUS + ['{x, y {"decision":"APPROVE","findings":[]}']
    assert _disagreements(altered, corpus)


# ---------------------------------------------------------------------------
# Bounded work (deterministic): count characters scanned for matching braces.
# ---------------------------------------------------------------------------
TAIL = '{"decision":"APPROVE","findings":[]}'


def _measured_shape(n):
    return "note {word " * n + TAIL


def _mixed_shape(n):
    unit = 'see {x} and "quoted {y}" then {word more {prose here '
    return unit * n + TAIL


def _work_new(text):
    """Characters scanned by the new parser's brace scan helper."""
    total = 0
    orig = reviewer._scan_braces

    def counting(t, start):
        nonlocal total
        found = orig(t, start)
        end = found[start]  # the scan stops at this brace's close, if any
        total += (len(t) - start) if end == -1 else (end - start + 1)
        return found

    reviewer._scan_braces = counting
    try:
        _parse_json_response(text)
    finally:
        reviewer._scan_braces = orig
    return total


def _quote_after_group_shape(n):
    # F2iLLC/vigil#169 repro: '{w ', a matched '{x}', ' ', '\\', '"', ' '.
    return '{w {x} \\" ' * n + TAIL


def _work_base(text):
    """Characters scanned by the base parser's _matching_brace (oracle)."""
    total = 0

    def counting(t, start):
        nonlocal total
        end = _matching_brace_base(t, start)
        total += (len(t) - start) if end == -1 else (end - start + 1)
        return end

    _parse_json_response_base(text, _matching_brace=counting)
    return total


WORK = _work_new  # the bounded-work tests measure this implementation


def _linear_violation(work, shape, n=400):
    """None if ``work`` grows linearly on ``shape``, else a description.

    The single bound shared by the bounded-work tests and their anti-cases.
    """
    small, big = work(shape(n)), work(shape(2 * n))
    if big > 2.2 * small + 200:
        return f"superlinear growth: {small} -> {big}"
    # and the absolute amount is O(len): a few passes over the text at most
    if big > 3 * len(shape(2 * n)):
        return f"more than 3 passes: {big} > 3 * {len(shape(2 * n))}"
    return None


@pytest.mark.parametrize(
    "shape", [_measured_shape, _mixed_shape, _quote_after_group_shape]
)
def test_brace_scan_work_is_linear(shape):
    assert _linear_violation(WORK, shape) is None


def test_linear_bound_rejects_base_parser():
    # Anti-case (#168): the pre-#156 parser is quadratic on the measured shape.
    assert _linear_violation(_work_base, _measured_shape) is not None


def test_quote_after_group_shape_still_returns_verdict():
    assert _parse_json_response(_quote_after_group_shape(2000)) == json.loads(TAIL)


# ---------------------------------------------------------------------------
# #168: the other two #156 cost drivers -- raw_decode calls that must fail,
# and characters the prose heuristic reads.
# ---------------------------------------------------------------------------
def _raw_decode_calls(text, monkeypatch):
    calls = 0
    orig = json.JSONDecoder.raw_decode

    def counting(self, s, idx=0):
        nonlocal calls
        calls += 1
        return orig(self, s, idx)

    with monkeypatch.context() as m:
        m.setattr(json.JSONDecoder, "raw_decode", counting)
        _parse_json_response(text)
    return calls


def test_raw_decode_calls_do_not_grow(monkeypatch):
    small = _raw_decode_calls(_measured_shape(200), monkeypatch)
    big = _raw_decode_calls(_measured_shape(2000), monkeypatch)
    assert small == big <= 3, (small, big)


def test_raw_decode_bound_rejects_missing_object_start_guard(monkeypatch):
    # Anti-case: without the _OBJECT_START guard every '{word' is decoded.
    monkeypatch.setattr(reviewer, "_OBJECT_START", re.compile(""))
    small = _raw_decode_calls(_measured_shape(200), monkeypatch)
    big = _raw_decode_calls(_measured_shape(2000), monkeypatch)
    assert not (small == big <= 3), (small, big)
    assert big > 2000


def _prose_reads(text, copying=False):
    """Characters the prose heuristic reads (``span_end - pos`` per call).

    With ``copying``, measure a deliberately copying variant that slices the
    suffix ``text[pos + 1:]`` the way the pre-#156 parser did.
    """
    total = 0
    orig = reviewer._object_like_unclosed

    def counting(t, pos, nxt):
        nonlocal total
        if copying:
            total += len(t[pos + 1:])
        else:
            total += (len(t) if nxt == -1 else nxt) - pos
        return orig(t, pos, nxt)

    reviewer._object_like_unclosed = counting
    try:
        _parse_json_response(text)
    finally:
        reviewer._object_like_unclosed = orig
    return total


def test_prose_heuristic_reads_are_linear():
    assert _linear_violation(_prose_reads, _measured_shape) is None


def test_prose_read_bound_rejects_suffix_copy():
    def copying(text):
        return _prose_reads(text, copying=True)

    assert _linear_violation(copying, _measured_shape) is not None


def test_measured_shape_still_returns_verdict():
    assert _parse_json_response(_measured_shape(2000)) == json.loads(TAIL)
