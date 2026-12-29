"""Source documents: turning filings and call transcripts into searchable text."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import List, Optional, Tuple
from urllib.parse import quote

_BLOCKS = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "table", "ul", "ol"}
_SKIP = {"script", "style", "head", "title"}
CELL = " | "


class _FilingParser(HTMLParser):
    """Plain text from an SEC exhibit. Table rows become 'cell | cell | cell'."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: List[str] = []
        self._buf: List[str] = []
        self._row: Optional[List[str]] = None
        self._skip = 0

    def _take(self) -> str:
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._buf = []
        return text

    def _flush(self) -> None:
        text = self._take()
        if text:
            self.lines.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self._skip += 1
        elif tag == "tr":
            self._flush()
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._buf = []
        elif tag in _BLOCKS:
            if self._row is None:
                self._flush()
            else:
                self._buf.append(" ")

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in ("td", "th") and self._row is not None:
            self._row.append(self._take())
        elif tag == "tr" and self._row is not None:
            row = _join_cells(self._row)
            self._row = None
            if row:
                self.lines.append(row)
        elif tag in _BLOCKS and self._row is None:
            self._flush()

    def handle_data(self, data):
        if not self._skip:
            self._buf.append(data)

    def close(self):
        super().close()
        self._flush()


def _join_cells(cells: List[str]) -> str:
    """Filings split '$ (5.2) %' over several cells. Put each figure back together."""
    out: List[str] = []
    for cell in cells:
        cell = cell.replace("\u200b", "").strip()
        if not cell:
            continue
        if out and re.fullmatch(r"[)%\s]+", cell):
            out[-1] += cell.replace(" ", "")
        elif out and out[-1] == "$":
            out[-1] = "$" + cell
        else:
            out.append(cell)
    return CELL.join(out)


def html_to_text(html: str) -> str:
    parser = _FilingParser()
    parser.feed(html)
    parser.close()
    return "\n".join(parser.lines)


_CHARS = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "−": "-", "\u00ad": ""})


def normalize(text: str) -> str:
    """Fold typography, case, table bars and spacing so quotes can be compared."""
    return _normalize_map(text)[0]


def _normalize_map(text: str) -> Tuple[str, List[int]]:
    """Like normalize(), also returning where each kept character came from."""
    out: List[str] = []
    where: List[int] = []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch).translate(_CHARS).lower():
            if c == "|" or c.isspace() or c == "\u200b":
                c = " "
                if not out or out[-1] == " ":
                    continue
            elif c in ")%" and out and out[-1] == " ":
                out.pop()
                where.pop()
            out.append(c)
            where.append(i)
    while out and out[-1] == " ":
        out.pop()
        where.pop()
    return "".join(out), where


@dataclass
class Source:
    id: str  # short label the model cites, e.g. "Q3-LETTER"
    title: str
    url: str
    kind: str  # "filing" or "call"
    period: str  # "current" or "prior"
    text: str
    date: str = ""
    # For calls: (offset into text, seconds into the recording)
    marks: List[Tuple[int, int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._norm, self._map = _normalize_map(self.text)

    def find(self, quote_text: str) -> Optional[Tuple[int, int]]:
        """Offsets of a quote in the text, or None when it isn't there word for word."""
        needle = normalize(quote_text)
        if not needle:
            return None
        at = self._norm.find(needle)
        if at < 0:
            return None
        return self._map[at], self._map[at + len(needle) - 1] + 1

    def context(self, span: Tuple[int, int], pad: int = 500) -> str:
        return self.text[max(0, span[0] - pad) : span[1] + pad]

    def seconds_at(self, offset: int) -> Optional[int]:
        if not self.marks:
            return None
        i = bisect_right([m[0] for m in self.marks], offset) - 1
        return self.marks[max(i, 0)][1]

    def link(self, span: Tuple[int, int]) -> str:
        if self.kind == "call":
            return _with_time(self.url, self.seconds_at(span[0]))
        passage = self.text[span[0] : span[1]]
        start = " ".join(_first_words(passage))
        earlier = self._norm.find(normalize(start)) < self._norm.find(normalize(passage))
        # Row labels repeat ("Accounts receivable"), so say what comes just before this one.
        before = self.text[: span[0]].strip().split("\n")[-1].split(CELL)[-1].split()[-3:] if earlier else []
        return self.url + _text_fragment(passage, before)

    def label(self, span: Tuple[int, int]) -> str:
        if self.kind == "call":
            sec = self.seconds_at(span[0])
            return "call" if sec is None else f"call {sec // 60}:{sec % 60:02d}"
        return self.title


def _with_time(url: str, seconds: Optional[int]) -> str:
    if not url or seconds is None:
        return url
    if "youtu.be" in url or "youtube.com" in url:
        return f"{url}{'&' if '?' in url else '?'}t={seconds}"
    return f"{url}#t={seconds}"


def _first_words(passage: str) -> List[str]:
    return passage.strip().split("\n")[0].split(CELL)[0].split()[:5]


def _text_fragment(passage: str, before: List[str] = ()) -> str:
    """A #:~:text= link, so the browser scrolls to the passage and highlights it."""
    last = passage.strip().split("\n")[-1]
    head = _first_words(passage)
    tail_cell = last.split(CELL)[-1].split()
    enc = lambda words: quote(" ".join(words), safe="").replace("-", "%2D")
    lead = f"{enc(before)}-," if before else ""
    if CELL in passage or "\n" in passage or len(passage.split()) > 8:
        tail = [w for w in tail_cell[-3:] if w not in ")%"]
        if tail and enc(head) != enc(tail):
            return f"#:~:text={lead}{enc(head)},{enc(tail)}"
    return f"#:~:text={lead}{enc(head)}"


_STAMP = re.compile(r"^\s*(?:(\d+):)?(\d{1,3}):(\d{2})\b\s*(.*)$")


def parse_transcript(raw: str) -> Tuple[str, List[Tuple[int, int]]]:
    """Read a timestamped transcript.

    Accepts what you get by copying YouTube's transcript panel (time on one line,
    words on the next) as well as '12:34 words on the same line'. A transcript
    with no timestamps still works; its links just open the call at the start.
    """
    text = ""
    marks: List[Tuple[int, int]] = []
    for line in raw.splitlines():
        m = _STAMP.match(line)
        if m:
            h, mi, s, rest = m.groups()
            marks.append((len(text), int(h or 0) * 3600 + int(mi) * 60 + int(s)))
            line = rest
        line = line.strip()
        if line:
            text += line + " "
    return text, marks


_BOILERPLATE = re.compile(
    r"forward-looking statements|undertakes? no (?:duty|obligation) to update|we operate in an evolving environment"
    r"|non-GAAP financial measures (?:we use|for)|does not (?:reflect|represent) an? (?:exhaustive|offer)",
    re.I,
)


def for_prompt(src: Source) -> str:
    """Source text for the model, minus long legal paragraphs."""
    if src.kind == "call":
        out, marks = [], src.marks
        for i, (at, sec) in enumerate(marks):
            end = marks[i + 1][0] if i + 1 < len(marks) else len(src.text)
            out.append(f"[{sec // 60}:{sec % 60:02d}] {src.text[at:end].strip()}")
        return "\n".join(out) if out else src.text
    keep = [
        ln for ln in src.text.split("\n") if not (400 < len(ln) < 4000 and _BOILERPLATE.search(ln))
    ]
    return "\n".join(keep)
