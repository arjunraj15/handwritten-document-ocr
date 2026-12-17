"""Per-value confidence for VLM output, from the model's own token probabilities.

Ollama returns one log-probability per generated token. We rebuild the output bytes from the
tokens, find where each JSON string value sits in it, and take the least likely token inside
that value: one doubtful character makes the whole value doubtful.
"""
from __future__ import annotations

import math

Path = tuple  # e.g. ("rows", 2, "hours") or ("header", "job_no")


def string_spans(raw: bytes) -> dict[Path, tuple[int, int]]:
    """Byte span of every JSON string *value*, keyed by its path. Keys are not included."""
    spans: dict[Path, tuple[int, int]] = {}
    stack: list[list] = []  # each: [kind, key_or_index, expecting_key]
    i, n = 0, len(raw)
    while i < n:
        c = raw[i : i + 1]
        if c == b"{":
            stack.append(["obj", None, True])
        elif c == b"[":
            stack.append(["arr", 0, False])
        elif c in (b"}", b"]"):
            stack.pop()
        elif c == b",":
            top = stack[-1]
            if top[0] == "arr":
                top[1] += 1
            else:
                top[2] = True
        elif c == b'"':
            j = i + 1
            while j < n and raw[j : j + 1] != b'"':
                j += 2 if raw[j : j + 1] == b"\\" else 1
            top = stack[-1] if stack else None
            if top and top[0] == "obj" and top[2]:
                top[1] = raw[i + 1 : j].decode("utf-8", "replace")
                top[2] = False
            else:
                path = tuple(s[1] for s in stack)
                spans[path] = (i + 1, j)
            i = j
        i += 1
    return spans


def value_confidence(logprobs: list[dict] | None, raw: str) -> dict[Path, float]:
    """Probability of the least likely token in each string value (1.0 for empty values)."""
    if not logprobs:
        return {}
    starts, pos, chunks = [], 0, []
    for t in logprobs:
        b = bytes(t.get("bytes") or t.get("token", "").encode("utf-8"))
        starts.append((pos, pos + len(b), float(t.get("logprob", 0.0))))
        chunks.append(b)
        pos += len(b)
    rebuilt = b"".join(chunks)
    if rebuilt.strip() != raw.encode("utf-8").strip():
        return {}  # tokens do not line up with the text; fall back to the flat confidence
    out: dict[Path, float] = {}
    for path, (a, b) in string_spans(rebuilt).items():
        lps = [lp for s, e, lp in starts if s < b and e > a]
        out[path] = math.exp(min(lps)) if lps else 1.0
    return out
