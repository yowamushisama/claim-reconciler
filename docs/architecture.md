# How Claim Reconciler works

A guided tour of the whole project, from the idea down to the code. Read it top to bottom the first time.

1. [The idea](#1-the-idea)
2. [The big picture](#2-the-big-picture)
3. [Follow one bill through the system](#3-follow-one-bill-through-the-system)
4. [Reading: the AI part](#4-reading-the-ai-part)
5. [Checking: the plain code part](#5-checking-the-plain-code-part)
6. [Reading again](#6-reading-again)
7. [The watcher](#7-the-watcher)
8. [How it is tested](#8-how-it-is-tested)
9. [The website and uploads](#9-the-website-and-uploads)
10. [Why it is built this way](#10-why-it-is-built-this-way)
11. [What can still go wrong](#11-what-can-still-go-wrong)
12. [Words used here](#12-words-used-here)
13. [Checking insurer payments](#13-checking-insurer-payments)

## 1. The idea

AI can read a scanned bill, but it sometimes skips or misreads a line, and nothing in its answer shows it.

A bill has a useful property: **it contains its own answer key.** The lines must add up to the printed totals. So the
system lets AI do the reading and lets ordinary code check the reading against those totals.

> AI reads. Code checks. A person sees only what does not add up.

## 2. The big picture

![The whole system: AI reads, plain code checks](diagrams/big-picture.svg)

In the flow diagrams, yellow is AI and dark blue is plain code.

| File | Its one job |
|---|---|
| `models.py` | The shapes of the data, and turning "1,234.50" into 123450 cents |
| `reader.py` | The instructions given to the AI, and turning pages into images |
| `claude_client.py` | The only file that calls Claude |
| `reconcile.py` | Every check. It contains no AI |
| `pipeline.py` | Runs a bill from start to finish |
| `watcher.py` | Guards the live version of the instructions |
| `groq_client.py` | Reads one uploaded page on the public site |

## 3. Follow one bill through the system

Take a 20-page bill where the AI skips one room charge.

![One bill going through the system, step by step](diagrams/one-bill.svg)

This happened with development bill `dev-07`.

## 4. Reading: the AI part

**Two roles look at the bill separately.**

- The **lead** sees all pages but lists no items. It returns the sections, their totals and the final total.
- Each **reader** sees at most five pages and copies every printed line.

If the lead and a reader disagree about the final total, that is a problem too. It is a second pair of eyes on the most
important number.

**What a reader returns.** Every line is labelled with its kind and kept as printed text:

```json
{"t": "charge", "d": "Semi-private room, daily rate", "q": 1, "u": "1,485.00", "a": "1,485.00"}
```

| Field | Meaning |
|---|---|
| `t` | Kind of line: section, charge, refund, discount, tax, subtotal, carried, summary, grand total |
| `d` | Description |
| `q`, `u`, `a` | Quantity, unit price, amount |
| `x` | Marks half of a line that is split over two pages |

The kind matters. A subtotal repeats money that was already counted, so adding it as a charge would count it twice.
Only charges, refunds, discounts and taxes are added up.

**The reply is forced into this shape.** A reply that is cut off or malformed counts as a failed call and is tried once
more. It never becomes a half-read page.

**Finished calls are saved.** If a run is interrupted, running it again repeats only the missing calls.

## 5. Checking: the plain code part

All money is held as whole cents, because computers store fractions like 0.10 inexactly.

| Check | What it catches |
|---|---|
| Every line has a readable amount, and a quantity goes with a unit price | A line that lost part of itself |
| Both halves of a split line match up | A line broken over two pages |
| Quantity x unit price = amount | A misread digit |
| Refunds and discounts are negative, charges are positive | A lost minus sign |
| Running totals ("carried forward") | A skipped or repeated line, narrowed to a few pages |
| Section totals | The same, for a section |
| The summary repeats the section totals | A misread total |
| The final total | Anything left over |
| The lead's final total agrees | A misread final total |

**A worked example**

| Line | Amount | Running sum |
|---|---|---|
| Room | 1,485.00 | 1,485.00 |
| Room | *skipped by the AI* | 1,485.00 |
| Telemetry | 420.00 | 1,905.00 |
| Printed total | **3,390.00** | off by **1,485.00** |

**One mistake is reported once.** If page 4 is off by $1,485.00, every later running total in that section is off by the
same amount. The code reports a gap only when it *changes*. That also shows where the mistake happened: after the last
running total whose gap was already known.

## 6. Reading again

![How suspect pages are read again](diagrams/reading-again.svg)

- **Why one page at a time?** Rereading three pages together dropped the same repeated line again. Reading the page on
  its own recovered it.
- **Why not tell the AI what is wrong?** "You are $1,485.00 short" invites it to invent a line for $1,485.00.
- **Why only once?** Repeated tries raise the chance of a wrong reading that happens to add up.

## 7. The watcher

The instructions in `reader.py` will be edited over time. The watcher asks one question after every bill: *is the live
version doing worse than the one before it?*

![How the watcher decides](diagrams/watcher.svg)

"Worse than luck" uses Fisher's exact test, a standard way to compare two small groups. If one bill in ten needed review
before and three in three do now, the chance of that by luck is about 1.4%. The watcher acts below 5%. Token use
is simpler: it acts if the typical cost per page rises by more than half.

AI writes one sentence of the report, the likely cause. It has no say in the decision.

The recorded run is described in the [README](../README.md#the-watcher).

## 8. How it is tested

![How development and locked bills are used](diagrams/testing.svg)

- **The generator makes the PDF and its answer file together,** so the right answer is known exactly. It adds real-world
  trouble: repeated lines, refunds, split lines, tilted scans, and totals that are printed wrong on purpose.
- **Development bills are for learning.** Results on them are flattering, because the system was tuned on them.
- **Locked bills are for proof.** They include a page layout that was never used in development.
- **Scoring compares every line,** not just the total. "Accepted" and "correct" are different: a misread description
  still adds up. The worst result is accepting a bill that contains a wrong line.
- **The comparison is a single prompt** with every page at once, the same model and the same instructions. The gap shows
  what the extra structure is worth.

## 9. The website and uploads

![The public site and the local site](diagrams/website.svg)

Both sites use the same `reconcile.py`. The public site uses a different, free model because it has to serve strangers.
Its results are not part of the measured results. Its upload appears only when a `GROQ_API_KEY` is set.

## 10. Why it is built this way

| Decision | Reason | What was given up |
|---|---|---|
| Code does the sums, not AI | It is exact, free and gives the same answer every time | Nothing |
| Five pages per reader | Long replies lose track: with all pages at once, 247 lines of `dev-12` were put on the wrong page | More calls |
| A small, cheap model | The checks catch its slips, so a costly model is not needed for every page | Some first-time accuracy |
| Never adjust a number to fit | A bill with a wrong total must reach a person | Some bills need review |
| Synthetic bills only | Real ones hold private patient data | No proof on real bills yet |
| Plain files, no database | Nothing here needs one | Would change with many users |
| The watcher compares, then confirms | A run of bad bills must not roll back a good version | A few extra readings |

## 11. What can still go wrong

- **A mistake that adds up.** A misread description, or two errors that cancel out. This is the main weakness. A second
  independent reading of each line would catch many of these at about twice the cost.
- **A bill with few totals.** The more totals a bill prints, the more precisely a mistake can be found.
- **New layouts.** Two extra layouts have been tried, all synthetic. Handwriting is untested.
- **The watcher is blind to the first point,** because it has no answer files either.

## 12. Words used here

| Word | Meaning |
|---|---|
| Reconcile | Check that two sets of numbers agree |
| Pipeline | The whole chain of steps from PDF to decision |
| Prompt or instructions | The text that tells the AI what to do |
| Token | The unit AI use is measured in, roughly three quarters of a word |
| Baseline | The simpler method used for comparison |
| Locked set | Test bills that were not looked at until the code was finished |
| Roll back | Return to the previous version |

## 13. Checking insurer payments

This is a separate tool in `src/claim_reconciler/payments/`. It shares only the money formatting with the bill reader,
and it contains no AI.

```mermaid
flowchart LR
    A[837P claims] --> D[Read files]
    B[835 payments] --> D
    D --> E[Drop duplicates]
    E --> F[Does it balance?]
    F --> G[Match to claim and line]
    G --> H[Compare with contract]
    C[Contract rates] --> H
    H --> I[Findings with evidence]
```

| File | Its one job |
|---|---|
| `x12.py` | Splits a file into numbered segments and rejects a broken one whole |
| `read_837.py`, `read_835.py` | Turn segments into claims and payments |
| `contracts.py` | Finds the rate in force on the service date |
| `balance.py` | Checks the insurer's numbers against each other |
| `match.py` | Connects payments to claims, or says it is unclear |
| `check.py` | Applies the rules in order and writes the findings |

**The rule that finds an underpayment:** the insurer allowed what it paid plus what it left to the patient. The contract
allows the rate times the units, or the charge if that is lower. Any difference is reported.

**On the site,** `web/payments.py` runs this engine on the files in `web/examples/payments`. When a visitor changes an
amount, it is written into a copy of the payment file, and the whole check runs again. Nothing is saved.

The full rules and test cases are in [plan-payments.md](plan-payments.md).
