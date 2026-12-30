"""The brief as a one-page HTML file and as Markdown."""

from __future__ import annotations

from html import escape
from typing import Dict, List

from .verify import Claim

# What fits on one printed page. Everything that passed is in the Markdown version.
SHOWN = {"numbers": 6, "changes": 5, "questions": 4}
ORDER = {"not answered": 0, "partly answered": 1, "answered": 2}


def _by_section(claims: List[Claim]) -> Dict[str, List[Claim]]:
    out: Dict[str, List[Claim]] = {"bottom_line": [], "numbers": [], "changes": [], "questions": []}
    for claim in claims:
        out[claim.section].append(claim)
    return out


def _tally(questions: List[Claim]) -> str:
    count = lambda v: sum(1 for q in questions if q.body["verdict"] == v)
    return (
        f"{len(questions)} questions and follow-ups checked: {count('answered')} answered, "
        f"{count('partly answered')} partly, {count('not answered')} not."
    )


def _open_questions(questions: List[Claim]) -> List[Claim]:
    unanswered = [q for q in questions if q.body["verdict"] != "answered"]
    return sorted(unanswered, key=lambda q: ORDER[q.body["verdict"]])  # stable, so call order is kept


CSS = """
:root{--ink:#16211d;--soft:#54625c;--rule:#cfd8d3;--paper:#fff;--accent:#0a5c46;--warn:#9a3412;--wash:#f1f6f3}
@media (prefers-color-scheme:dark){:root{--ink:#e6ece9;--soft:#9fb0a8;--rule:#33413b;--paper:#121916;--accent:#6fd0ae;--warn:#f0a07a;--wash:#1a2420}}
*{box-sizing:border-box;margin:0}
body{background:var(--paper);color:var(--ink);font:13px/1.42 -apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
main{max-width:980px;margin:0 auto;padding:26px 28px}
header{display:flex;justify-content:space-between;align-items:baseline;gap:16px;flex-wrap:wrap;border-bottom:2px solid var(--ink);padding-bottom:7px}
h1{font-size:23px;letter-spacing:-.01em;line-height:1.15}
header p{color:var(--soft)}
h2{font-size:14px;margin-bottom:5px}
.lead{font-size:16px;line-height:1.42;margin:12px 0 14px;max-width:82ch;text-wrap:pretty}
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse}
th{font-weight:600;color:var(--soft);text-align:left;font-size:12px;padding:3px 10px 4px 0;border-bottom:1px solid var(--rule)}
td{padding:5px 10px 5px 0;border-bottom:1px solid var(--rule);vertical-align:top}
td:first-child{font-weight:600;min-width:120px}
.n{font-variant-numeric:tabular-nums;white-space:nowrap}
td.n strong{font-size:14px}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:26px;margin-top:16px}
.cols>section{min-width:0}
article{padding:6px 0;border-top:1px solid var(--rule)}
h3{font-size:13px;line-height:1.35}
.tag{font-weight:600;color:var(--warn)}
.miss{background:var(--wash);padding:3px 7px;margin-top:3px}
.note{color:var(--soft);margin-bottom:5px}
.src,.math{font-size:11.5px;color:var(--soft)}
.math summary{cursor:pointer;width:max-content}
.src a{color:var(--accent);text-decoration:underline;text-underline-offset:2px;text-decoration-thickness:1px}
.src a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
footer a{color:var(--accent)}
footer{margin-top:14px;padding-top:7px;border-top:2px solid var(--ink);color:var(--soft);font-size:11.5px}
@media screen and (max-width:720px){.cols{grid-template-columns:1fr}main{padding:18px 16px}th:last-child{display:none}
tr{display:grid;grid-template-columns:1fr 1fr 1fr;border-bottom:1px solid var(--rule)}td,th{border:0}td.n{white-space:normal}
th:first-child,td:first-child,td:last-child{grid-column:1/-1}th:first-child{display:none}td:first-child{padding-bottom:0}td:last-child{padding-top:0}}
@page{size:letter;margin:9mm}
@media print{:root{--ink:#16211d;--soft:#54625c;--rule:#cfd8d3;--paper:#fff;--accent:#0a5c46;--warn:#9a3412;--wash:#f1f6f3}
body{font-size:9.4px;line-height:1.32;-webkit-print-color-adjust:exact;print-color-adjust:exact}main{max-width:none;padding:0}
h1{font-size:17px}h2{font-size:11px}h3{font-size:9.8px}.lead{font-size:11.5px;margin:7px 0 8px;max-width:none}td.n strong{font-size:10.5px}
th{font-size:9px}td{padding:2.5px 8px 2.5px 0}.cols{grid-template-columns:1fr 1fr;gap:16px;margin-top:9px}article{padding:3.5px 0;break-inside:avoid}
.math,.screen{display:none}.src,footer{font-size:8.4px}footer{margin-top:7px;padding-top:4px}}
"""


def _grouped(claim: Claim) -> List[List[tuple]]:
    """Links to the same document sit together: 'Q3 release, 2, 3'."""
    groups: Dict[str, List[tuple]] = {}
    for label, url in claim.links:
        group = groups.setdefault(label, [])
        group.append((label if not group else str(len(group) + 1), url))
    return list(groups.values())


def _links_html(claim: Claim) -> str:
    link = lambda label, url: f'<a href="{escape(url, quote=True)}">{escape(label)}</a>'
    return '<span class="src">' + "; ".join(", ".join(link(*x) for x in g) for g in _grouped(claim)) + "</span>"


def _math_html(claim: Claim) -> str:
    calcs = claim.body.get("calcs") or []
    if not calcs:
        return ""
    text = "; ".join(f"{c['expression']} = {c['result']}" for c in calcs)
    return f'<details class="math"><summary>Our math</summary>{escape(text)}</details>'


def to_html(meta: dict, claims: List[Claim], full_link: str = "brief.md") -> str:
    part = _by_section(claims)
    e = escape
    lead = "".join(
        f'<p class="lead">{e(c.body["text"])} {_links_html(c)}</p>' for c in part["bottom_line"]
    )
    rows = "".join(
        f'<tr><td>{e(c.body["metric"])}</td><td class="n"><strong>{e(c.body["current"])}</strong></td>'
        f'<td class="n">{e(c.body["prior"])}</td><td class="n">{e(c.body["change"])}</td>'
        f'<td>{e(c.body["why"])} {_links_html(c)}{_math_html(c)}</td></tr>'
        for c in part["numbers"][: SHOWN["numbers"]]
    )
    changes = "".join(
        f'<article><h3>{e(c.body["title"])}</h3><p>{e(c.body["detail"])}</p>{_math_html(c)}<p>{_links_html(c)}</p></article>'
        for c in part["changes"][: SHOWN["changes"]]
    )
    questions = "".join(
        f'<article><h3>{e(c.body["firm"])}: {e(c.body["asked"])}</h3>'
        f'<p><span class="tag">{e(c.body["verdict"].capitalize())}.</span> {e(c.body["said"])}</p>'
        f'<p class="miss"><strong>Still open:</strong> {e(c.body["missing"])}</p>{_math_html(c)}<p>{_links_html(c)}</p></article>'
        for c in _open_questions(part["questions"])[: SHOWN["questions"]]
    )
    if meta["has_call"]:
        dodged = f'<p class="note">{e(_tally(part["questions"]))}</p>{questions}'
    else:
        dodged = '<p class="note">No call transcript was supplied, so this part is empty.</p>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(meta['ticker'])} {e(meta['current'])} earnings brief</title>
<style>{CSS}</style>
</head>
<body>
<main>
<header><h1>{e(meta['company'])} ({e(meta['ticker'])}), {e(meta['current'])}</h1><p>Earnings brief. Results filed {e(meta['filed'])}, compared with {e(meta['prior'])}.</p></header>
{lead}
<section><h2>Numbers that matter</h2>
<div class="scroll"><table><thead><tr><th>Measure</th><th>{e(meta['current'])}</th><th>{e(meta['prior'])}</th><th>Change</th><th>Why it matters</th></tr></thead><tbody>{rows}</tbody></table></div></section>
<div class="cols">
<section><h2>What changed since {e(meta['prior'])}</h2>{changes}</section>
<section><h2>What management didn't answer</h2>{dodged}</section>
</div>
<footer><p>{e(_footer(meta))} The most important points are shown here. <span class="screen"><a href="{e(full_link)}">The full version</a> has every question and all the workings.</span></p></footer>
</main>
</body>
</html>
"""


def _footer(meta: dict) -> str:
    dropped = meta["dropped"]
    note = f"{dropped} more failed and {'was' if dropped == 1 else 'were'} left out" if dropped else "none were left out"
    return (
        f"Written by {meta['model']} on {meta['written']}. {meta['kept']} claims passed the quote, arithmetic and "
        f"figure checks and a second model review; {note}. \"Our math\" marks figures the company did not state. "
        "Call times come from automatic captions. Not investment advice."
    )


def _links_md(claim: Claim) -> str:
    return "; ".join(", ".join(f"[{label}]({url})" for label, url in g) for g in _grouped(claim))


def _math_md(claim: Claim) -> str:
    calcs = claim.body.get("calcs") or []
    return " Our math: " + "; ".join(f"`{c['expression']} = {c['result']}`" for c in calcs) + "." if calcs else ""


def to_markdown(meta: dict, claims: List[Claim]) -> str:
    part = _by_section(claims)
    cell = lambda s: str(s).replace("|", "/")
    out = [f"# {meta['company']} ({meta['ticker']}), {meta['current']}", ""]
    out += [f"Results filed {meta['filed']}, compared with {meta['prior']}.", ""]
    for c in part["bottom_line"]:
        out += [f"**{c.body['text']}** ({_links_md(c)}){_math_md(c)}", ""]
    out += ["## Numbers that matter", "", f"| Measure | {meta['current']} | {meta['prior']} | Change | Why it matters |", "|---|---|---|---|---|"]
    for c in part["numbers"]:
        b = c.body
        out.append(
            f"| {cell(b['metric'])} | **{cell(b['current'])}** | {cell(b['prior'])} | {cell(b['change'])} "
            f"| {cell(b['why'])}{_math_md(c)} ({_links_md(c)}) |"
        )
    out += ["", f"## What changed since {meta['prior']}", ""]
    for c in part["changes"]:
        out.append(f"- **{c.body['title']}.** {c.body['detail']}{_math_md(c)} ({_links_md(c)})")
    out += ["", "## What management didn't answer", ""]
    if meta["has_call"]:
        out += [_tally(part["questions"]), ""]
        for c in _open_questions(part["questions"]):
            b = c.body
            out.append(
                f"- **{b['firm']}: {b['asked']}** {b['verdict'].capitalize()}. {b['said']} "
                f"*Still open: {b['missing']}*{_math_md(c)} ({_links_md(c)})"
            )
        good = [c for c in part["questions"] if c.body["verdict"] == "answered"]
        if good:
            out += ["", "Answered:", ""]
            out += [f"- {c.body['firm']}: {c.body['asked']} {c.body['said']} ({_links_md(c)})" for c in good]
    else:
        out.append("No call transcript was supplied, so this part is empty.")
    out += ["", "---", "", _footer(meta), ""]
    return "\n".join(out)
