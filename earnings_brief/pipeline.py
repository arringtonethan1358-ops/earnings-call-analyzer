"""Draft, check, repair, check again."""

from __future__ import annotations

import json
from typing import Callable, Dict, List

from . import analyze
from .sources import Source
from .verify import Claim, audit, check

Ask = Callable[[str, str, dict], dict]
SCHEMAS = {
    "bottom_line": analyze.BOTTOM_LINE,
    "numbers": analyze.NUMBER,
    "changes": analyze.CHANGE,
    "questions": analyze.QUESTION,
}


def run(company: str, current: str, prior: str, sources: List[Source], ask: Ask, log=print) -> dict:
    by_id = {s.id: s for s in sources}
    log("Reading the filings and drafting the figures...")
    figures = ask(analyze.SYSTEM, analyze.figures_prompt(company, current, prior, sources), analyze.FIGURES_SCHEMA)
    claims = [Claim("B1", "bottom_line", figures["bottom_line"])]
    claims += [Claim(f"N{i}", "numbers", b) for i, b in enumerate(figures["numbers"], 1)]
    claims += [Claim(f"C{i}", "changes", b) for i, b in enumerate(figures["changes"], 1)]

    if any(s.kind == "call" for s in sources):
        log("Going through the analysts' questions...")
        asked = ask(analyze.SYSTEM, analyze.questions_prompt(company, current, sources), analyze.QUESTIONS_SCHEMA)
        claims += [Claim(f"Q{i}", "questions", b) for i, b in enumerate(asked["questions"], 1)]

    log(f"Checking {len(claims)} claims...")
    _check_all(claims, by_id, ask)
    first_failures = {c.id: list(c.problems) for c in claims if c.problems}
    if first_failures:
        log(f"{len(first_failures)} failed. Sending them back once...")
        claims = _repair(company, current, claims, sources, by_id, ask)

    kept = [c for c in claims if not c.problems]
    dropped = [c for c in claims if c.problems]
    log(f"{len(kept)} claims passed, {len(dropped)} dropped.")
    return {"claims": kept, "dropped": dropped, "first_failures": first_failures}


def _check_all(claims: List[Claim], by_id: Dict[str, Source], ask: Ask) -> None:
    for claim in claims:
        check(claim, by_id)
    audit(claims, by_id, ask)


def _repair(company: str, current: str, claims: List[Claim], sources: List[Source], by_id: Dict[str, Source], ask: Ask) -> List[Claim]:
    failed = [c for c in claims if c.problems]
    listing = "\n\n".join(
        json.dumps({"id": c.id, "section": c.section, "entry": c.body, "problems": c.problems}, ensure_ascii=False)
        for c in failed
    )
    sections = sorted({c.section for c in failed})
    schema = {
        "type": "object",
        "properties": {
            s: {
                "type": "array",
                "items": {
                    **SCHEMAS[s],
                    "properties": {"id": {"type": "string"}, **SCHEMAS[s]["properties"]},
                    "required": ["id"] + SCHEMAS[s]["required"],
                },
            }
            for s in sections
        },
        "required": sections,
        "additionalProperties": False,
    }
    task = analyze.REPAIR_TASK.format(company=company, current=current, failed=listing)
    reply = ask(analyze.SYSTEM, analyze.documents(sources) + "\n\n" + task, schema)
    fixed = {}
    for section in sections:
        for body in reply.get(section, []):
            fixed[body.pop("id", "")] = Claim("", section, body, repaired=True)
    again = []
    for claim in failed:
        new = fixed.get(claim.id)
        if new is not None and new.section == claim.section:
            claim.body, claim.repaired = new.body, True
            again.append(claim)
    _check_all(again, by_id, ask)
    return claims
