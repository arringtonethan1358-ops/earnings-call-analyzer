"""The gate between what the model wrote and what gets published.

A claim must pass, in order:
  1. every quote is in the named source, word for word;
  2. every calculation uses figures from those quotes and really gives the stated result;
  3. every figure in the claim is in a quote or a checked calculation;
  4. a second model pass, shown the full documents, agrees the claim follows.
Steps 1 to 3 are plain code. A claim that fails gets one chance to be repaired, then it is dropped.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Tuple

from . import analyze, numbers
from .sources import Source

TEXT_FIELDS = ("text", "metric", "current", "prior", "change", "why", "title", "detail", "asked", "said", "missing")


@dataclass
class Claim:
    id: str
    section: str
    body: dict
    problems: List[str] = field(default_factory=list)
    links: List[Tuple[str, str]] = field(default_factory=list)  # (label, url)
    repaired: bool = False

    @property
    def text(self) -> str:
        return " ; ".join(str(self.body.get(f) or "") for f in TEXT_FIELDS if self.body.get(f))


def check(claim: Claim, sources: Dict[str, Source]) -> None:
    """Steps 1 to 3. Fills in claim.problems and claim.links."""
    claim.problems, claim.links = [], []
    quotes: List[str] = []
    kinds = set()
    for item in claim.body.get("evidence") or []:
        source = sources.get(item.get("source", ""))
        if source is None:
            claim.problems.append(f"There is no source called {item.get('source')!r}.")
            continue
        span = source.find(item.get("quote", ""))
        if span is None:
            claim.problems.append(f"This quote is not in {source.id} word for word: {item.get('quote', '')[:160]!r}")
            continue
        quotes.append(item["quote"])
        kinds.add(source.kind)
        link = (source.label(span), source.link(span))
        if link not in claim.links:
            claim.links.append(link)
    if not claim.body.get("evidence"):
        claim.problems.append("No evidence was given.")
    if claim.section == "questions" and "call" not in kinds and not claim.problems:
        claim.problems.append("A question needs evidence from the call.")

    results: List[numbers.Number] = []
    available = [n for q in quotes for n in numbers.extract(q, names=True)]
    for calc in claim.body.get("calcs") or []:
        results += _check_calc(calc, available, claim.problems)
    missing = numbers.unsupported(claim.text, quotes, results)
    if missing:
        claim.problems.append(f"These figures are in neither the evidence nor a calculation: {', '.join(missing)}")


def _check_calc(calc: dict, available: List[numbers.Number], problems: List[str]) -> List[numbers.Number]:
    expression = calc.get("expression", "")
    try:
        exact = numbers.evaluate(expression)
    except (ValueError, SyntaxError, ZeroDivisionError) as err:
        problems.append(f"Calculation {expression!r} cannot be worked out: {err}")
        return []
    loose = [
        n.raw
        for n in numbers.expression_inputs(expression)
        if n.value not in numbers.FREE_CONSTANTS and not any(_same_input(n, a) for a in available)
    ]
    if loose:
        problems.append(f"Calculation {expression!r} uses figures that are not in the evidence: {', '.join(loose)}")
        return []
    stated = numbers.extract(calc.get("result", ""), names=True)
    # The sign is carried by the words around a figure, so compare sizes. Table units vary, so allow scale.
    scales = (1.0,) if stated and stated[0].percent else (1.0, 1e3, 1e6, 1e9)
    for shown in stated[:1]:
        if any(numbers._rounds_to(abs(exact) * s / (shown.scale or 1.0), shown.value, shown.decimals) for s in scales):
            return [shown]
    problems.append(f"Calculation {expression!r} gives {exact:.4g}, not {calc.get('result')!r}")
    return []


def _same_input(used: numbers.Number, available: numbers.Number) -> bool:
    options = [available.value] + [available.absolute / s for s in (1.0, 1e3, 1e6, 1e9)]
    return any(abs(used.value - o) <= 1e-9 * max(1.0, abs(o)) for o in options)


def _for_audit(claim: Claim, sources: Dict[str, Source]) -> str:
    body = {k: v for k, v in claim.body.items() if k not in ("evidence",)}
    parts = [f'<claim id="{claim.id}" section="{claim.section}">', json.dumps(body, ensure_ascii=False)]
    for item in claim.body["evidence"]:
        source = sources[item["source"]]
        span = source.find(item["quote"])
        parts.append(f'<evidence source="{source.id}" period="{source.period}">{item["quote"]}</evidence>')
        parts.append(f"<surrounding_text>{source.context(span)}</surrounding_text>")
    return "\n".join(parts + ["</claim>"])


def audit(claims: List[Claim], sources: Dict[str, Source], ask: Callable[[str, str, dict], dict]) -> None:
    """Step 4. Adds a problem to any claim the reviewer does not fully accept."""
    ready = [c for c in claims if not c.problems]
    if not ready:
        return
    prompt = analyze.documents(list(sources.values())) + "\n\n" + "\n\n".join(_for_audit(c, sources) for c in ready)
    reply = ask(analyze.AUDIT_SYSTEM, prompt + "\n\nReturn one verdict for every claim id.", analyze.AUDIT_SCHEMA)
    verdicts = {v["id"]: v for v in reply.get("verdicts", [])}
    for claim in ready:
        verdict = verdicts.get(claim.id)
        if verdict is None:
            claim.problems.append("The reviewer returned no verdict.")
        elif verdict["verdict"] != "supported":
            claim.problems.append(f"Reviewer: {verdict['verdict']}. {verdict['reason']}")
