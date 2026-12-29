"""Deterministic number checking. No model is involved in anything in this file."""

from __future__ import annotations

import ast
import operator
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional

SCALES = {
    "k": 1e3, "thousand": 1e3,
    "m": 1e6, "mm": 1e6, "mn": 1e6, "million": 1e6,
    "b": 1e9, "bn": 1e9, "billion": 1e9,
    "t": 1e12, "trillion": 1e12,
}

_NUM = re.compile(
    r"(?<![A-Za-z0-9.,])(?P<cur>[$€£])?\s?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    r"(?P<suf>\s?%|\s?percent\b|\s?(?:thousand|million|billion|trillion|percentage points?|pp|bps)\b|(?:mm|mn|bn|[kKmMbBtT])\b)?"
    r"(?![A-Za-z0-9])",
    re.I,
)
# "$3.0-3.4 billion": the first figure borrows the unit of the second.
_RANGE = re.compile(
    r"([$€£]?\d[\d,.]*)\s?(?:-|to)\s?([$€£]?\d[\d,.]*\s?(?:thousand|million|billion|trillion|percent|%|mm|mn|bn|[kKmMbB]\b))",
    re.I,
)
# Figures that name things and are not claims: dates, fiscal periods, form names, exhibits.
_NAMES = re.compile(
    r"\b(?:[QH][1-4](?:[ '’]?\d{2,4})?|FY\s?\d{2,4}|(?:19|20)\d{2}|(?:10|20|6|8)-[KQF]\b|\d{1,2}:\d{2}"
    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s\d{1,2}\b"
    r"|\d{1,2}\s(?:January|February|March|April|May|June|July|August|September|October|November|December)\b)",
    re.I,
)


@dataclass(frozen=True)
class Number:
    raw: str
    value: float
    decimals: int
    scale: Optional[float]  # None when the text gives no unit, as in a table
    percent: bool

    @property
    def absolute(self) -> float:
        return self.value * (self.scale or 1.0)


def _expand_ranges(text: str) -> str:
    def sub(m: "re.Match[str]") -> str:
        unit = re.search(r"\s?[A-Za-z%]+$", m.group(2))
        return f"{m.group(1)}{unit.group(0) if unit else ''} to {m.group(2)}"

    return _RANGE.sub(sub, text)


def extract(text: str, names: bool = False) -> List[Number]:
    """Every figure in a piece of text. Dates and period labels are skipped unless names=True."""
    text = text.replace("–", "-").replace("—", "-").replace("−", "-").replace("~", "")
    if not names:
        text = _NAMES.sub(" ", text)
    out: List[Number] = []
    for m in _NUM.finditer(_expand_ranges(text)):
        digits = m.group("num").replace(",", "")
        suffix = (m.group("suf") or "").strip().lower()
        percent = suffix in ("%", "percent") or suffix.startswith("percentage point") or suffix == "pp"
        out.append(
            Number(
                raw=m.group(0).strip(),
                value=float(digits),
                decimals=len(digits.split(".")[1]) if "." in digits else 0,
                scale=None if percent else SCALES.get(suffix),
                percent=percent,
            )
        )
    return out


def matches(claim: Number, source: Number) -> bool:
    """True when the claim is the source figure, allowing for units and honest rounding."""
    if claim.percent != source.percent:
        # Tables sometimes drop the % sign, so an unmarked source may support a percent claim.
        if not (claim.percent and source.scale is None and not source.percent):
            return False
        return _rounds_to(source.value, claim.value, claim.decimals)
    if claim.percent:
        return _rounds_to(source.value, claim.value, claim.decimals)
    unit = claim.scale or 1.0
    if source.scale is not None or claim.scale is None:
        candidates: Iterable[float] = (source.absolute,)
    else:
        candidates = (source.value * s for s in (1.0, 1e3, 1e6, 1e9))
    return any(_rounds_to(c / unit, claim.value, claim.decimals) for c in candidates)


def _rounds_to(exact: float, shown: float, decimals: int) -> bool:
    return abs(exact - shown) <= 0.5 * 10 ** -decimals + 1e-9 * max(1.0, abs(exact))


def unsupported(claim_text: str, evidence: Iterable[str], results: Iterable[Number] = ()) -> List[str]:
    """Figures in the claim that appear in neither the evidence nor a checked calculation."""
    pool = [n for e in evidence for n in extract(e, names=True)] + list(results)
    return [n.raw for n in extract(claim_text) if not any(matches(n, s) for s in pool)]


_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.USub: operator.neg, ast.UAdd: operator.pos,
}


def evaluate(expression: str) -> float:
    """Arithmetic only: numbers, + - * / and brackets."""

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.operand))
        raise ValueError(f"not plain arithmetic: {expression!r}")

    if len(expression) > 300:
        raise ValueError("expression too long")
    return walk(ast.parse(expression.replace(",", "").strip(), mode="eval"))


def expression_inputs(expression: str) -> List[Number]:
    """The figures a calculation uses, so each can be traced to a source."""
    found = re.findall(r"\d+(?:\.\d+)?", expression.replace(",", ""))
    return [Number(f, float(f), len(f.split(".")[1]) if "." in f else 0, None, False) for f in found]


# Constants a calculation may use without a source: percent, annualising, unit changes.
FREE_CONSTANTS = {1.0, 2.0, 3.0, 4.0, 12.0, 100.0, 1000.0, 1000000.0}
