"""earnings-brief TICKER"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import llm, pipeline, render
from .edgar import Edgar, EdgarError, recent_filings, results_sets, to_sources
from .sources import Source, parse_transcript
from .verify import Claim


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="earnings-brief",
        description="One-page earnings brief from SEC filings and a call transcript, with every claim checked and linked.",
    )
    p.add_argument("ticker", nargs="?")
    p.add_argument("--transcript", type=Path, help="text file of the call, timestamps optional")
    p.add_argument("--call-url", default="", help="link to the recording, used for the timestamp links")
    p.add_argument("--out", type=Path, help="output folder (default: briefs/TICKER)")
    p.add_argument("--model", default="", help="model name for whichever backend is in use")
    p.add_argument("--cik", type=int, help="SEC company number, if the ticker lookup fails")
    p.add_argument("--cache", type=Path, default=Path("cache"), help="where downloads are kept")
    p.add_argument("--offline", action="store_true", help="use only what is already in the cache")
    p.add_argument("--sources-only", action="store_true", help="fetch and list the documents, then stop")
    p.add_argument("--redraw", type=Path, metavar="AUDIT", help="rebuild the pages from an audit.json, without a model")
    p.add_argument("--full-link", default="brief.md", metavar="URL", help="where the page's \"full version\" link goes, if you host it")
    args = p.parse_args(argv)
    if not args.ticker and not args.redraw:
        p.error("give a ticker")
    try:
        return _redraw(args) if args.redraw else _run(args)
    except (EdgarError, llm.ModelError, OSError) as err:
        print(f"Error: {err}", file=sys.stderr)
        return 1


def _run(args) -> int:
    ticker = args.ticker.upper()
    edgar = Edgar(args.cache, offline=args.offline)
    cik = args.cik or edgar.cik(ticker)
    company = edgar.company(cik, fresh=not args.offline)
    sets = results_sets(edgar, cik, recent_filings(company))
    if len(sets) < 2:
        raise EdgarError(f"Found {len(sets)} set(s) of results for {ticker}; two are needed to compare quarters.")
    now, before = to_sources(cik, sets[0], "current"), to_sources(cik, sets[1], "prior")
    current, prior = (_label(s) for s in (sets[0], sets[1]))
    sources = now + before
    if args.transcript:
        text, marks = parse_transcript(args.transcript.read_text(encoding="utf-8"))
        sources.append(Source("CALL", f"{current} earnings call", args.call_url, "call", "current", text, now[0].date, marks))
    for s in sources:
        print(f"  {s.id:16} {s.date}  {len(s.text):>8,} characters  {s.url}")
    if args.sources_only:
        return 0

    ask = lambda system, prompt, schema: llm.ask(system, prompt, schema, args.model)
    result = pipeline.run(company["name"], current, prior, sources, ask)
    meta = {
        "ticker": ticker, "company": company["name"], "current": current, "prior": prior,
        "filed": now[0].date, "has_call": bool(args.transcript), "model": llm.describe(args.model),
        "written": date.today().isoformat(), "kept": len(result["claims"]), "dropped": len(result["dropped"]),
    }
    out = args.out or Path("briefs") / ticker
    _write_pages(out, meta, result["claims"], args.full_link)
    # Holds word-for-word quotes from the sources, so it stays out of git (see .gitignore).
    (out / "audit.json").write_text(json.dumps(_audit_log(meta, result), indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {out / 'brief.html'}, {out / 'brief.md'} and {out / 'audit.json'}")
    return 0


def _write_pages(out: Path, meta: dict, claims, full_link: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "brief.html").write_text(render.to_html(meta, claims, full_link), encoding="utf-8")
    (out / "brief.md").write_text(render.to_markdown(meta, claims), encoding="utf-8")


def _redraw(args) -> int:
    log = json.loads(args.redraw.read_text(encoding="utf-8"))
    claims = [Claim(r["id"], r["section"], r, links=[tuple(x) for x in r["links"]]) for r in log["kept"]]
    out = args.out or args.redraw.parent
    _write_pages(out, log["meta"], claims, args.full_link)
    print(f"Wrote {out / 'brief.html'} and {out / 'brief.md'}")
    return 0


def _label(group) -> str:
    from .edgar import period_label

    return period_label([t for docs in group.values() for t in docs.values()])


def _audit_log(meta: dict, result: dict) -> dict:
    row = lambda c: {
        "id": c.id, "section": c.section, "repaired": c.repaired, "problems": c.problems, "links": c.links, **c.body
    }
    return {
        "meta": meta,
        "kept": [row(c) for c in result["claims"]],
        "dropped": [row(c) for c in result["dropped"]],
        "failed_first_check": result["first_failures"],
    }
