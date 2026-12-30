# Earnings call analyzer

Give it a ticker and a call transcript. It reads the company's last two sets of SEC results and writes a one-page brief: which numbers matter, what changed since last quarter, and which analyst questions management didn't answer. Every claim links to the exact passage in the filing or the exact second of the call.

[![One-page brief on Nebius, Q3 2026](examples/NBIS-2026-Q3/brief.png)](https://arringtonethan1358-ops.github.io/earnings-call-analyzer/)

**[Open the live brief](https://arringtonethan1358-ops.github.io/earnings-call-analyzer/)** on Nebius, Q3 2026. Also as a [one-page PDF](examples/NBIS-2026-Q3/brief.pdf) or the [full version](examples/NBIS-2026-Q3/brief.md) with every question and all the workings.

The company's headline was revenue up 68% on the prior quarter. The brief leads with the $325.1M of that revenue the filing calls non-recurring, and shows growth of 13% to 32% without it.

## How to run it

You need Python 3.9 or later and [Claude Code](https://claude.com/claude-code), signed in. There is nothing else to install.

```bash
export SEC_CONTACT="Your Name you@example.com"   # the SEC asks scripts to identify themselves
python3 -m earnings_brief NBIS --transcript call.txt --call-url https://youtu.be/CX9fS7Sdj_w
open briefs/NBIS/brief.html
```

For the transcript, open the call on YouTube, choose **Show transcript**, and paste it into a text file. Timestamps are picked up automatically. Without a transcript you still get the numbers and the changes.

To use another model, point it at any OpenAI-compatible endpoint:

```bash
export LLM_BASE_URL=https://your-provider/v1 LLM_API_KEY=... LLM_MODEL=...
```

## How it keeps the model honest

Language models write convincing figures that aren't in the source. So nothing the model writes is published until it passes four checks:

1. **Quote.** Each claim must come with word-for-word quotes, and the code must find each one in the named document.
2. **Arithmetic.** Each calculation is redone in code, using only figures from those quotes.
3. **Figures.** Every number in the claim must appear in a quote or in a checked calculation. Units and rounding are handled, so $4.0B matches 4,039.9 in a table in millions.
4. **Review.** A second model pass sees the claim, its quotes and the full documents, and rejects anything overstated.

A claim that fails is sent back once with the reason. If it fails again, it is dropped, and the footer says how many were. The first three checks are plain code in [`verify.py`](earnings_brief/verify.py) and [`numbers.py`](earnings_brief/numbers.py), with [tests](tests/test_brief.py).

In the sample run, 33 claims were drafted. The review pass sent back 2 for overstating what was missing from an answer, and both passed after a rewrite.

## What it gets wrong

- **It has been judged on one company and one quarter.** Other companies may lay out their filings in ways it doesn't handle yet.
- **The live SEC download is lightly tested.** The sample was built from SEC files already saved on disk. The download step has only been run against a local stand-in for the SEC site.
- **The checks prove a claim is sourced, not that it is important.** An early version passed every check but missed that one customer's share of revenue matches the partnership revenue almost exactly. The prompt now asks for that kind of cross-check, but it will miss others.
- **"Didn't answer" is a judgment.** Two runs on the same call agreed on the clearest cases, but one question moved from "not answered" to "partly answered". Follow the link and listen before you rely on one.
- **Two runs won't match word for word.** The model picks slightly different numbers and changes each time.
- **Captions mishear names and figures.** The call links open the right moment, but check a quote by ear.
- **It can't fetch the call by itself.** Transcripts are usually copyrighted and there is no free official source, so you supply one. Downloads and transcripts stay on your computer and are never committed.
- **"Our reading" means inference.** The company has not confirmed those points.

One word was edited by hand in the sample: "He" became "Management", because the captions don't say who was speaking.

## Tests

```bash
python3 -m unittest discover -s tests
```

They cover table extraction, quote matching, units and rounding, the repair step, and SEC downloads for both US (8-K and 10-Q) and foreign (6-K) filers, using a local stand-in for the SEC site.

## Next

More tickers, then a small answer key to score each run against.

Built with Claude Code. Not investment advice, and not affiliated with Nebius. MIT license.
