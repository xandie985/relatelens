"""Execution-accuracy scoring for Text2Cypher evaluation."""
from __future__ import annotations

import json
from math import comb
from typing import Any

from .runner import to_plain


def _key(c: Any) -> str:
    return json.dumps(c, sort_keys=True, default=str)


def rows_match(pred: list[list[Any]], gold: list[list[Any]]) -> bool:
    """Same multiset of rows, ignoring row order and column order."""
    p = [[to_plain(c) for c in r] for r in pred]
    g = [[to_plain(c) for c in r] for r in gold]
    if len(p) != len(g):
        return False
    if sorted(_key(r) for r in p) == sorted(_key(r) for r in g):
        return True
    return sorted(_key(sorted(r, key=_key)) for r in p) == sorted(_key(sorted(r, key=_key)) for r in g)


def rows_match_lenient(pred: list[list[Any]], gold: list[list[Any]]) -> bool:
    """`rows_match`, or: same row count and every gold column appears among the predicted columns
    (accepts answers that add an extra column, e.g. the value used in a comparison)."""
    if rows_match(pred, gold):
        return True
    if not gold or not pred or len(pred) != len(gold) or len(pred[0]) <= len(gold[0]):
        return False
    pcols = [sorted(_key(to_plain(r[i])) for r in pred) for i in range(len(pred[0]))]
    gcols = [sorted(_key(to_plain(r[i])) for r in gold) for i in range(len(gold[0]))]
    return all(g in pcols for g in gcols)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value for b vs c discordant pairs."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)
