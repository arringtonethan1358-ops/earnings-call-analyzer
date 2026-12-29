"""Finding and downloading a company's last two sets of results from SEC EDGAR."""

from __future__ import annotations

import gzip
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

from .sources import Source, html_to_text

DATA = "https://data.sec.gov"
WWW = "https://www.sec.gov"
RESULTS = re.compile(
    r"(?:first|second|third|fourth)[ -]quarter|(?:three|six|nine|twelve) months ended|full[ -]year (?:19|20)\d\d results", re.I
)


class EdgarError(RuntimeError):
    pass


@dataclass
class Filing:
    form: str
    filed: str
    accession: str
    primary: str
    items: str = ""

    @property
    def day(self) -> date:
        return date.fromisoformat(self.filed)


class Edgar:
    """Small EDGAR client. Everything it downloads is kept in the cache folder."""

    def __init__(self, cache: Path, contact: Optional[str] = None, offline: bool = False) -> None:
        self.cache = cache
        self.offline = offline
        self.contact = contact or os.environ.get("SEC_CONTACT", "")
        self._last = 0.0

    def _get(self, url: str, saved: Path, fresh: bool = False) -> bytes:
        if saved.exists() and not fresh:
            return saved.read_bytes()
        if self.offline:
            raise EdgarError(f"Not in the cache: {url}")
        if not self.contact:
            raise EdgarError(
                "The SEC asks scripts to say who is running them. Set it once, for example:\n"
                '  export SEC_CONTACT="Your Name you@example.com"'
            )
        time.sleep(max(0.0, 0.15 - (time.time() - self._last)))  # SEC limit: 10 requests a second
        self._last = time.time()
        request = urllib.request.Request(
            url, headers={"User-Agent": self.contact, "Accept-Encoding": "gzip"}
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
        except urllib.error.HTTPError as err:
            raise EdgarError(f"SEC returned {err.code} for {url}") from err
        except urllib.error.URLError as err:
            raise EdgarError(f"Could not reach {url}: {err.reason}") from err
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_bytes(body)
        return body

    def cik(self, ticker: str) -> int:
        body = self._get(f"{WWW}/files/company_tickers.json", self.cache / "company_tickers.json")
        for row in json.loads(body).values():
            if row["ticker"].upper() == ticker.upper():
                return int(row["cik_str"])
        raise EdgarError(f"No SEC registrant has the ticker {ticker}")

    def company(self, cik: int, fresh: bool = True) -> dict:
        saved = self.cache / str(cik) / "submissions.json"
        return json.loads(self._get(f"{DATA}/submissions/CIK{cik:010d}.json", saved, fresh))

    def exhibits(self, cik: int, filing: Filing) -> Dict[str, str]:
        """{file name: text} for the readable documents in a filing."""
        folder = filing.accession.replace("-", "")
        base = f"{WWW}/Archives/edgar/data/{cik}/{folder}"
        local = self.cache / str(cik) / folder
        if self.offline and not (local / "index.json").exists():
            return {}  # never downloaded, so it can't be part of an offline run
        listing = json.loads(self._get(f"{base}/index.json", local / "index.json"))
        names = [i["name"] for i in listing["directory"]["item"]]
        names = [n for n in names if n.lower().endswith((".htm", ".html")) and "index" not in n.lower()]
        names = [n for n in names if not re.fullmatch(r"R\d+\.html?", n)]
        docs = {}
        for name in names:
            if filing.form in ("10-Q", "10-K") and name != filing.primary:
                continue
            if name == filing.primary and filing.form in ("6-K", "8-K"):
                continue  # only a cover page
            body = self._get(f"{base}/{name}", local / name)
            docs[name] = html_to_text(body.decode("utf-8", errors="replace"))
        return docs


def recent_filings(company: dict) -> List[Filing]:
    r = company["filings"]["recent"]
    rows = zip(r["form"], r["filingDate"], r["accessionNumber"], r["primaryDocument"], r.get("items", [""] * len(r["form"])))
    return [Filing(*row) for row in rows]


def results_sets(edgar: Edgar, cik: int, filings: List[Filing], wanted: int = 2) -> List[Dict[Filing, Dict[str, str]]]:
    """The latest sets of results, newest first.

    US companies: the 8-K that carries results (item 2.02) plus the 10-Q or 10-K that follows.
    Foreign companies: every 6-K filed on a day when one of them reports a quarter.
    """
    sets: List[Dict] = []
    if any(f.form in ("10-Q", "10-K") for f in filings):
        for eight in (f for f in filings if f.form == "8-K" and "2.02" in f.items):
            group = [eight]
            later = [f for f in filings if f.form in ("10-Q", "10-K") and -3 <= (f.day - eight.day).days <= 45]
            group += sorted(later, key=lambda f: f.day)[:1]
            sets.append({_key(f): edgar.exhibits(cik, f) for f in group})
            if len(sets) == wanted:
                break
        return sets
    days = sorted({f.filed for f in filings if f.form == "6-K"}, reverse=True)
    for day in days[:40]:
        group = {_key(f): edgar.exhibits(cik, f) for f in filings if f.form == "6-K" and f.filed == day}
        opening = "\n".join(t[:3000] for docs in group.values() for t in docs.values())
        tables = any(t.count(" | ") > 100 for docs in group.values() for t in docs.values())
        if RESULTS.search(opening) and tables:
            sets.append(group)
        if len(sets) == wanted:
            break
    return sets


def _key(f: Filing):
    return (f.form, f.filed, f.accession)


_KINDS = [
    ("RELEASE", "Earnings release", re.compile(r"\b(?:reports|announces|reported)\b.{0,80}\b(?:quarter|results)", re.I)),
    ("LETTER", "Shareholder letter", re.compile(r"letter to shareholders|shareholder letter", re.I)),
    ("MDA", "Operating review", re.compile(r"operating and financial review|management's discussion", re.I)),
    ("STATEMENTS", "Financial statements", re.compile(r"notes to (?:the )?(?:unaudited )?(?:condensed )?consolidated|balance sheets", re.I)),
]


def period_label(texts: List[str]) -> str:
    """'Q3 2026' from the documents themselves, since fiscal years differ."""
    joined = "\n".join(t[:4000] for t in texts)
    words = {"first": 1, "second": 2, "third": 3, "fourth": 4}
    m = re.search(r"(first|second|third|fourth)[ -]quarter(?: of)?(?: fiscal(?: year)?)? ((?:20)\d\d)", joined, re.I)
    if m:
        return f"Q{words[m.group(1).lower()]} {m.group(2)}"
    m = re.search(r"\bQ([1-4])\s?(?:FY)?\s?'?((?:20)?\d\d)\b", joined)
    if m:
        year = m.group(2)
        return f"Q{m.group(1)} {year if len(year) == 4 else '20' + year}"
    return "Latest"


def to_sources(cik: int, group: Dict, which: str) -> List[Source]:
    """Give each exhibit a short id the model can cite."""
    label = period_label([t for docs in group.values() for t in docs.values()])
    quarter = label.split()[0].upper()
    used: Dict[str, int] = {}
    out: List[Source] = []
    for (form, filed, accession), docs in sorted(group.items(), key=lambda kv: kv[0][2]):
        for name, text in docs.items():
            if len(text) < 1500:
                continue
            if form in ("10-Q", "10-K"):
                kind, title = form, f"Form {form}"
            else:
                head = text[:2500].replace("’", "'")
                # A release says so in its headline; it may also mention the letter further down.
                kind, title = next(
                    ((k, t) for k, t, rx in _KINDS if rx.search(head[:400] if k == "RELEASE" else head)),
                    ("EXHIBIT", "Exhibit"),
                )
            used[kind] = used.get(kind, 0) + 1
            suffix = str(used[kind]) if used[kind] > 1 else ""
            url = f"{WWW}/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{name}"
            out.append(Source(f"{quarter}-{kind}{suffix}", f"{quarter} {title.lower()}", url, "filing", which, text, filed))
    return out
