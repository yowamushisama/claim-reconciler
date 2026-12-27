# Claim Reconciler: build plan

Revised 27 Dec 2026 after a Codex review. Only an empty Python project exists. Nothing is measured beyond
one test page.

## Goal

Take a long hospital bill (PDF), rebuild every line item with the page it came from, and accept the result
only if it adds up to the bill's stated total, to the cent. Otherwise send it to a person with a one-line
reason.

**First version is done when:** one command runs a bill end to end, the results table is filled from real
runs, and a public link shows it working.

## Scope

| First version | Later | Cut |
|---|---|---|
| Bill generator with answer files | Watcher that rolls back a bad prompt | PostgreSQL |
| Single-prompt baseline | Improvement loop that opens pull requests | Docker |
| Lead, readers, reconciler, one reread | Cost-rise investigator | Second reread, second model |
| Scorer and results table | 2-minute video | Public PDF upload, user accounts |
| Demo site, tests, CI | | |

## How it works

```
PDF -> page images -> LEAD: page types, ordered sections with IDs and boundaries, stated totals
                   -> READERS (3 at a time, up to 5 pages each): rows
                   -> JOIN: rows split across a page break, once, keeping both pages
                   -> RECONCILER (plain code, whole cents)
                        all checks pass -> ACCEPT
                        a check fails   -> reread the pages involved, once -> check everything again
                        still failing   -> REVIEW with a one-line reason
```

### Row types

| Type | Sign | Counted in sums | Check on the row |
|---|---|---|---|
| Charge | + | Yes | quantity x unit price = amount |
| Refund | - | Yes | quantity x unit price, if both are printed |
| Discount, tax | - / + | Yes, in one section or at bill level, never both | Printed amount used as is |
| Subtotal, carried forward, summary | | No | Compared with the computed sum |

### Rules

1. Money is whole cents (integers). No floats.
2. Each page belongs to one reader. A reread replaces that page's rows. Every section touching the page and
   the grand total are then recomputed.
3. Sections can span readers and share a page, so sums run only after all readers return.
4. A row is identified by page and position on the page. A printed line number is stored separately when
   there is one. Matching description and amount is never enough to call two rows duplicates.
5. A row split across a page break is joined once. If the join is unclear, the bill goes to review.
6. Readers see whatever is printed on their pages, including totals. They are never told that a check failed,
   what sum is expected or how large the gap is, so they have no target to invent a row for.
7. If a total looks wrong, the printed total is reread too. The reason says "printed total and items differ
   by X", not "the hospital is wrong".
8. Items are never adjusted to fit.
9. A reply that is cut off, refused, fails its format or skips a page is a failed read.

### Decision criteria

| Outcome | When |
|---|---|
| Accept | Every row check, stated section total and the grand total match exactly |
| Reread | Any check fails and the pages involved have not been reread |
| Review | A check still fails, a stated total is missing or unreadable, or a split row is unclear |

A review reason gives the page, printed amount, computed amount and difference.

## Test bills

| Pages per bill | Development (12) | Locked (20) |
|---|---|---|
| 5 | 5 | 8 |
| 20 | 4 | 7 |
| 50 | 3 | 5 |
| **Total pages** | **255** | **430** |
| Bills with a wrong printed total | 2 | 4 |

One extra 100-page bill is for the demo and is not scored.

- **Traps:** carried-forward totals, subtotals, a summary page repeating charges, refunds, discounts, tax,
  rows split across pages, sections crossing reader boundaries, genuine repeat charges, some noisy scans.
- **Size is confirmed after the pilot, then frozen.** Only then is the locked set generated. Hashes of its
  PDFs and answers are committed before it is run, once.
- The locked set includes one page layout that development bills never use.
- **Hand-calculated fixtures**, separate from the generator, test the arithmetic. They cover negative
  amounts, split rows, repeats, wrong totals and errors that cancel out. Otherwise the generator and
  reconciler could share a bug and agree with each other.

## Measurements

Published as counts, for example 13 of 16, not only percentages.

| Measure | Out of | Single prompt | Pipeline |
|---|---|---|---|
| Rebuilt exactly: every row right and accepted | Good bills | | |
| Wrong total sent to review | Wrong-total bills | | |
| **Accepted with any wrong, missing or invented row** | Accepted bills | | |
| Sent to review unnecessarily | Good bills | | |
| Rows found / rows wrongly added | All rows | | |
| Did not finish (technical failure) | All bills | | |
| Tokens and time | Per 100 pages | | |

- A row is right only if page, description, quantity, unit price and signed amount all match the answer file.
- Two errors can cancel out, so the third measure matters most.
- **Fair baseline:** same page images, model, row format and checker. It finds its own totals and gets nothing
  from the pipeline. A bill it cannot finish counts as a failure, not an exclusion.

## Model access: Claude subscription

All model calls go through Claude Code (`claude -p`) on a Claude Pro plan, using Haiku 5.5. No API key.

**Checked on 27 Dec 2026** with one clean synthetic page: all 25 rows exact in 11 seconds, about 3,400 input
and 2,700 output tokens. About half the output was thinking, which counts toward the 128,000-token reply
limit. This proves the route works, not the accuracy.

- **No usage cap.** Runs continue until they finish or Claude refuses a call because the allowance is used up.
  They then resume from saved steps after it resets.
- Saved steps are keyed by input hash, stage, model, prompt version and attempt, so old results are never
  mistaken for new ones.
- Calls run with no tools and no project settings, so a reader cannot open answer files or earlier runs.
- Cost is reported as tokens plus the API list-price equivalent, labelled as not actually spent.
- CI and the public site never call a model.

**Pilot questions (step 2):** Do 5 pages in one call work? Does the baseline fit 50 pages in one reply? How
much of the allowance does a 50-page bill use? Do 3 calls at once run reliably on Windows? How well are noisy
scans read?

## Build steps

| # | Target | Step | Done when |
|---|---|---|---|
| 1 | 27-28 Dec | Row models, hand-calculated fixtures, reconciler, scorer, CI | Tests pass in CI |
| 2 | 28 Dec | Bill generator, development bills, pilot | Pilot questions answered; test size frozen |
| 3 | 28 Dec | **Demo site deployed early** with a saved example | Public link works |
| 4 | 29 Dec | Baseline and full pipeline | One command takes a PDF to Accept or Review |
| 5 | 29-30 Dec | Development run, one round of fixes, run again | Failures listed by cause |
| 6 | 30 Dec | Freeze the code, run the locked set once | Table filled, good or bad |
| 7 | 31 Dec | Real results on the site, README | Every number traces to a saved run |

**If time runs short,** cut in this order: the 100-page demo bill, the second development run, site styling.
Keep the baseline, the locked set, the wrong-total bills and the failure list.

## Demo site

A small FastAPI app showing saved runs: the page image beside its rows, the sums and the verdict.

- **Break it yourself:** a visitor changes an amount or deletes a row, and the real reconciler catches it.
- No uploads and no model calls. A banner says all bills are synthetic.
- `runs/` is not committed, so chosen examples are copied to `web/examples/`. A CI test reloads each one and
  checks that it still gives the same verdict.
- **Hosting:** Vercel, deployed from GitHub. Render's free plan is the fallback, but it sleeps when idle and
  the first visitor may wait about a minute.

## Layout

```
src/claim_reconciler/  models.py  claude_client.py  lead.py  reader.py  reconcile.py  pipeline.py  baseline.py
bills/                 generate.py  dev/  locked/
evals/                 score.py  results/
web/                   app.py  examples/  templates/
tests/                 fixtures/
runs/                  saved steps (not committed)
```

## Risks

| Risk | Response |
|---|---|
| Allowance runs out near the deadline | Site is already live; saved steps resume; long development bills are cut first |
| Generated bills are easier than real ones | Say so in the README; never claim real-world accuracy |
| Baseline does as well as the pipeline | Publish it; compare wrong accepts, page evidence and tokens |
| Antivirus on this PC intercepts HTTPS | Use `--system-certs` with uv |
| Employer material leaks in | No employer data, screenshots or code; copy nothing from other work folders |
