import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from earnings_brief import edgar, numbers, pipeline, render
from earnings_brief.sources import Source, html_to_text, parse_transcript
from earnings_brief.verify import Claim, check

TABLE = """<html><head><title>x</title></head><body><p>In millions</p><table>
<tr><td>Revenues</td><td></td><td>582.3</td><td></td><td>980.8</td><td></td></tr>
<tr><td>Net loss</td><td>(</td><td>(190.4</td><td>)</td><td>(37.5</td><td>)</td></tr>
<tr><td>Growth</td><td>68</td><td>%</td></tr></table>
<p>Backlog was $38.7 billion, up 3% from $37.5&nbsp;billion.</p></body></html>"""


def filing(text=None, **kw):
    fields = dict(id="Q3-RELEASE", title="Q3 release", url="https://sec.gov/a.htm", kind="filing", period="current")
    return Source(text=text or html_to_text(TABLE), **{**fields, **kw})


def claim(section="changes", evidence=(), calcs=(), **body):
    ev = [{"source": s, "quote": q} for s, q in evidence]
    return Claim("X1", section, {**body, "evidence": ev, "calcs": [dict(zip(("expression", "result", "meaning"), c)) for c in calcs]})


class Text(unittest.TestCase):
    def test_table_rows_are_rebuilt(self):
        text = html_to_text(TABLE)
        self.assertIn("Revenues | 582.3 | 980.8", text)
        self.assertIn("(190.4) | (37.5)", text)
        self.assertIn("Growth | 68%", text)

    def test_quotes_match_across_typography_but_not_across_words(self):
        s = filing("The Company’s  backlog – so far – is “large”.")
        self.assertIsNotNone(s.find("the company's backlog - so far - is \"large\""))
        self.assertIsNone(s.find("the company's backlog is large"))

    def test_table_link_highlights_the_row(self):
        s = filing("Accounts receivable | 720.3 | 4,039.9")
        self.assertTrue(s.link(s.find(s.text)).endswith("#:~:text=Accounts%20receivable,4%2C039.9"))

    def test_repeated_row_label_gets_context(self):
        s = filing("Accounts receivable | 720.3 | 4,039.9\nChanges in assets:\nAccounts receivable | (37.3) | (3,761.8)")
        link = s.link(s.find("Accounts receivable | (37.3) | (3,761.8)"))
        self.assertTrue(link.endswith("#:~:text=Changes%20in%20assets%3A-,Accounts%20receivable,%283%2C761.8%29"), link)

    def test_transcript_formats(self):
        for raw in ("0:05\nhello there\n1:02:03\nlast words", "0:05 hello there\n1:02:03 last words"):
            text, marks = parse_transcript(raw)
            call = Source("CALL", "call", "https://youtu.be/abc", "call", "current", text, marks=marks)
            self.assertEqual(call.link(call.find("last words")), "https://youtu.be/abc?t=3723")
            self.assertEqual(call.label(call.find("hello")), "call 0:05")

    def test_quote_may_span_captions(self):
        text, marks = parse_transcript("0:01\nwe expect revenue\n0:09\nof three billion")
        call = Source("CALL", "call", "https://youtu.be/abc", "call", "current", text, marks=marks)
        self.assertEqual(call.seconds_at(call.find("expect revenue of three")[0]), 1)


class Figures(unittest.TestCase):
    def ok(self, text, *evidence):
        self.assertEqual(numbers.unsupported(text, evidence), [])

    def bad(self, text, *evidence):
        self.assertNotEqual(numbers.unsupported(text, evidence), [])

    def test_units_and_rounding(self):
        self.ok("Receivables were $4.0B", "Accounts receivable | 720.3 | 4,039.9")
        self.ok("Revenue of $980.8M", "Revenues | 582.3 | 980.8")
        self.ok("Backlog of $38.7B, up 3%", "was $38.7 billion, up 3% from")
        self.ok("Guidance of $3.0-3.4B", "our $3.0-3.4 billion range")
        self.ok("Guidance of $3.0B to $3.2B", "revenue of 3 to3.2 billion compared")

    def test_wrong_figures_fail(self):
        self.bad("Receivables were $4.1B", "Accounts receivable | 720.3 | 4,039.9")
        self.bad("Backlog of $38.7M", "was $38.7 billion")
        self.bad("Up 5%", "up 3% from")
        self.bad("Margin of 47%", "about 47 billion")

    def test_dates_and_periods_are_not_figures(self):
        self.ok("In Q3 2026 and by 30 September 2026, per the 10-Q", "nothing here")

    def test_arithmetic_only(self):
        self.assertAlmostEqual(numbers.evaluate("(980.8 - 325.1) / 582.3 * 100 - 100"), 12.605, places=2)
        for nasty in ("__import__('os')", "2**9999", "a+1", "f(2)"):
            with self.assertRaises((ValueError, SyntaxError)):
                numbers.evaluate(nasty)


class Gate(unittest.TestCase):
    def problems(self, c):
        check(c, {"Q3-RELEASE": filing()})
        return c.problems

    def test_good_claim_passes_and_is_linked(self):
        c = claim(title="Revenue up", detail="Revenue rose 68% to $980.8M.",
                  evidence=[("Q3-RELEASE", "Revenues | 582.3 | 980.8")],
                  calcs=[("(980.8 - 582.3) / 582.3 * 100", "68%", "growth")])
        self.assertEqual(self.problems(c), [])
        self.assertEqual(c.links[0][0], "Q3 release")

    def test_invented_quote(self):
        self.assertTrue(self.problems(claim(detail="Fine.", evidence=[("Q3-RELEASE", "Revenues doubled")])))

    def test_unknown_source_and_no_evidence(self):
        self.assertTrue(self.problems(claim(detail="Fine.", evidence=[("Q9", "Revenues")])))
        self.assertTrue(self.problems(claim(detail="Fine.")))

    def test_wrong_arithmetic(self):
        c = claim(detail="Up 86%.", evidence=[("Q3-RELEASE", "Revenues | 582.3 | 980.8")],
                  calcs=[("(980.8 - 582.3) / 582.3 * 100", "86%", "growth")])
        self.assertTrue(any("gives 68" in p for p in self.problems(c)))

    def test_calculation_on_unsourced_input(self):
        c = claim(detail="Up 12.6%.", evidence=[("Q3-RELEASE", "Revenues | 582.3 | 980.8")],
                  calcs=[("(980.8 - 325.1) / 582.3 * 100 - 100", "12.6%", "growth without the one-off")])
        self.assertTrue(any("325.1" in p for p in self.problems(c)))


class Pipeline(unittest.TestCase):
    def test_failed_claim_is_repaired_or_dropped(self):
        row = [{"source": "Q3-RELEASE", "quote": "Revenues | 582.3 | 980.8"}]
        number = lambda cur, metric="Revenue": dict(metric=metric, current=cur, prior="$582.3M", change="n/a",
                                                    why="Size.", evidence=row, calcs=[])
        calls = []

        def ask(system, prompt, schema):
            calls.append(prompt)
            if "verdicts" in schema["properties"]:
                return {"verdicts": [{"id": i, "verdict": "supported", "reason": "ok"} for i in ("B1", "N1", "N2", "N3")]}
            if "failed checking" in prompt:
                return {"numbers": [{"id": "N2", **number("$980.8M", "Fixed")}]}
            return {"bottom_line": dict(text="Revenue was $980.8M.", evidence=row, calcs=[]),
                    "numbers": [number("$980.8M"), number("$999M"), number("$777M")], "changes": []}

        result = pipeline.run("Co", "Q3 2026", "Q2 2026", [filing()], ask, log=lambda *_: None)
        self.assertEqual([c.id for c in result["claims"]], ["B1", "N1", "N2"])
        self.assertTrue(result["claims"][2].repaired)
        self.assertEqual([c.id for c in result["dropped"]], ["N3"])

    def test_reviewer_can_reject(self):
        body = dict(text="Revenue was $980.8M.", evidence=[{"source": "Q3-RELEASE", "quote": "Revenues | 582.3 | 980.8"}], calcs=[])

        def ask(system, prompt, schema):
            if "verdicts" in schema["properties"]:
                return {"verdicts": [{"id": "B1", "verdict": "overstated", "reason": "no"}]}
            return {} if "failed checking" in prompt else {"bottom_line": body, "numbers": [], "changes": []}

        result = pipeline.run("Co", "Q3 2026", "Q2 2026", [filing()], ask, log=lambda *_: None)
        self.assertEqual(result["claims"], [])


class Layout(unittest.TestCase):
    def test_text_is_escaped(self):
        c = claim(title="<script>alert(1)</script>", detail="x")
        meta = dict(ticker="T", company="Co", current="Q3 2026", prior="Q2 2026", filed="d", has_call=False,
                    model="m", written="d", kept=1, dropped=0)
        self.assertNotIn("<script>", render.to_html(meta, [c]))


class FakeSec(unittest.TestCase):
    """The EDGAR client against a local server laid out like sec.gov."""

    def setUp(self):
        self.pages, self.agents = {}, []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                test.agents.append(self.headers["User-Agent"])
                body = test.pages.get(self.path)
                self.send_response(200 if body else 404)
                self.end_headers()
                self.wfile.write((body or "").encode())

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.saved = edgar.WWW, edgar.DATA
        edgar.WWW = edgar.DATA = f"http://127.0.0.1:{self.server.server_port}"
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        edgar.WWW, edgar.DATA = self.saved
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def company(self, rows, docs):
        keys = ("form", "filingDate", "accessionNumber", "primaryDocument", "items")
        self.pages["/files/company_tickers.json"] = json.dumps({"0": {"cik_str": 7, "ticker": "CO", "title": "Co"}})
        self.pages["/submissions/CIK0000000007.json"] = json.dumps(
            {"name": "Co", "filings": {"recent": {k: [r[i] for r in rows] for i, k in enumerate(keys)}}})
        for accession, files in docs.items():
            base = f"/Archives/edgar/data/7/{accession.replace('-', '')}"
            self.pages[f"{base}/index.json"] = json.dumps({"directory": {"item": [{"name": n} for n in files]}})
            self.pages.update({f"{base}/{n}": t for n, t in files.items()})

    def load(self):
        client = edgar.Edgar(Path(self.tmp.name), contact="Test test@example.com")
        cik = client.cik("co")
        sets = edgar.results_sets(client, cik, edgar.recent_filings(client.company(cik)))
        return [edgar.to_sources(cik, s, w) for s, w in zip(sets, ("current", "prior"))]

    @staticmethod
    def release(quarter):
        row = "<tr><td>Revenues</td><td>1.0</td><td>2.0</td></tr>"
        return f"<p>Co reports {quarter} quarter 2026 financial results</p><table>{row * 80}</table>"

    def test_foreign_filer_skips_other_6ks(self):
        note = "<p>Co appoints a director.</p>" * 90
        self.company(
            [("6-K", "2026-11-20", "1-26-3", "c.htm", ""), ("6-K", "2026-11-12", "1-26-2", "c.htm", ""), ("6-K", "2026-08-12", "1-26-1", "c.htm", "")],
            {"1-26-3": {"c.htm": "x", "ex.htm": note}, "1-26-2": {"c.htm": "x", "ex.htm": self.release("third")},
             "1-26-1": {"c.htm": "x", "ex.htm": self.release("second")}})
        now, before = self.load()
        self.assertEqual([s.id for s in now + before], ["Q3-RELEASE", "Q2-RELEASE"])
        self.assertTrue(all("@" in a for a in self.agents))

    def test_us_filer_pairs_8k_with_10q(self):
        tenq = "<p>Form 10-Q for the third quarter of 2026</p>" + "<p>Text.</p>" * 400
        self.company(
            [("10-Q", "2026-11-05", "1-26-4", "q.htm", ""), ("8-K", "2026-11-01", "1-26-3", "k.htm", "2.02,9.01"),
             ("8-K", "2026-10-01", "1-26-9", "k.htm", "5.02"), ("10-Q", "2026-08-05", "1-26-2", "q.htm", ""),
             ("8-K", "2026-08-01", "1-26-1", "k.htm", "2.02,9.01")],
            {"1-26-4": {"q.htm": tenq, "ex31.htm": "x"}, "1-26-3": {"k.htm": "x", "ex.htm": self.release("third")},
             "1-26-2": {"q.htm": tenq.replace("third", "second")}, "1-26-1": {"k.htm": "x", "ex.htm": self.release("second")}})
        now, before = self.load()
        self.assertEqual(sorted(s.id for s in now), ["Q3-10-Q", "Q3-RELEASE"])
        self.assertEqual(sorted(s.id for s in before), ["Q2-10-Q", "Q2-RELEASE"])

    def test_contact_is_required(self):
        with self.assertRaises(edgar.EdgarError):
            client = edgar.Edgar(Path(self.tmp.name))
            client.contact = ""
            client.cik("CO")


if __name__ == "__main__":
    unittest.main()
