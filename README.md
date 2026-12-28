# Claim Reconciler

Two tools that find money mistakes in medical billing, to the cent.

| | Question it answers | How | Try it |
|---|---|---|---|
| **1. Bill reader** | Did the AI read every line of this hospital bill? | AI reads, plain math checks | [Live demo](https://claim-reconciler.vercel.app) |
| **2. Payment check** | Did the insurer pay what the contract says? | Plain code, no AI | [Live demo](https://claim-reconciler.vercel.app/payments.html) |

They are separate and use different made-up data. No real patient, hospital or insurer data is used anywhere.
**[How both work, in depth](docs/architecture.md)**

# 1. Bill reader

## The problem

A hospital bill can run to 50 pages and more than a thousand lines. AI can turn it into a clean list, but if it
skips one line, the list is wrong and nothing tells you. In testing, the model dropped one of several
near-identical room charges, and $1,485.00 went missing.

## How it works

![AI reads the pages, plain code checks the sums, suspect pages are read again, and a person sees what still differs](docs/diagrams/overview.svg)

The rules that matter:

- **Money is whole cents.** No rounding errors.
- **Identical lines are kept.** The same room charge every day is real, not a duplicate.
- **Readers are never told that a check failed or what the sum should be,** so they have no answer to aim for.
- **Nothing is adjusted to fit.** If the printed total is wrong, the difference is reported.

## The watcher

The reader instructions will change over time, and a small edit can quietly make results worse. Each version is a
file in `versions/`. After every bill, the watcher compares the live version with the one before it:

1. **Notice:** have reviews, rereads or tokens per page risen by more than luck would explain? It waits for at least
   three bills on the new version.
2. **Check:** run up to three of the affected bills again on the previous version. If most come out better, the
   version is at fault. If not, the bills are.
3. **Act:** roll back and block the bad version, or keep it live and ask a person to look at the bills.
4. **Report:** what changed, since when, which bills, the likely cause and the action taken.

Plain rules make the decision. The model only suggests the likely cause afterwards. The watcher has no answer files,
so it cannot notice a mistake that still adds up.

**The recorded run** (`ops/`, 24 synthetic bills) released two edits meant to cause trouble:

- **Version 2** told the AI to return repeated lines only once. It did no harm: the model kept reading them as separate
  charges, and the only bill sent to review had a wrong total planted in it. The watcher left it live.
- **Version 3** told the AI to drop minus signs, which breaks refunds. Its first three bills all went to review. All
  three came out better on version 2, so the watcher rolled back and blocked version 3.

## Results of the bill reader

<!-- results -->
20 new bills (430 pages, 10,111 billed lines), run once after the code was frozen and the bills were committed. The
comparison is the same model (Claude Haiku 5.5) and the same instructions, with every page in a single prompt.

| | Claim Reconciler | Single prompt |
|---|---|---|
| Good bills rebuilt with every line right | **15 of 16** | 9 of 16 |
| of these: 5 pages | 6 of 6 | 6 of 6 |
| of these: 20 pages | 6 of 6 | 3 of 6 |
| of these: 50 pages | 3 of 4 | 0 of 4 |
| Bills with a wrong total sent to a person | 4 of 4 | 4 of 4 |
| Good bills sent to a person because of a misread | **0** | 4 |
| Accepted with a wrong line | 1 | 1 |
| Bills it could not finish | **0** | 2 |
| Tokens per 100 pages | 723,369 | 600,080 |
| List price per 100 pages | $0.30 | $0.57 |

- **The one miss:** on a 50-page bill, "Complete blood count" was read as "Complete blood count count". The amount was
  right, so the sums matched.
- **The single prompt's two unfinished bills** were 50 pages long. Its replies did not cover the pages it was given,
  even after a second try. The one bill it wrongly accepted had 94 lines placed on the wrong page.
- **The single prompt costs more despite using fewer tokens** because prompts over 100,000 tokens are charged at a
  higher rate. The runs used a Claude subscription, so these are list prices, not money spent.
- Line-by-line scores are in `evals/results/locked.json`. Development results, which flatter the system because it was
  tuned on those bills, are in `evals/results/dev.json`.
<!-- /results -->

## Upload a bill

| | Public site | Your own computer |
|---|---|---|
| Start | `web.app` with `GROQ_API_KEY` set | `web.local` with Claude Code signed in |
| Read by | Qwen 3.8 27B on Groq's free plan | Claude Haiku 5.5, the full pipeline |
| Accepts | a complete one-page bill as PNG, JPG or WebP, up to about 40 lines | PDF or image, up to 10 pages |
| Keeps the file | no | in `runs/uploads/` |

Use a made-up bill, or one with every personal detail removed. The results above were measured with Claude, not Qwen.

# 2. Payment check

## The problem

A clinic charges $1,000. Its contract sets the price at $700, so $300 is dropped. The patient owes $100, and the insurer
should pay $600. It pays $450 instead:

| | Should be | Insurer sent |
|---|---:|---:|
| Clinic's charge | $1,000 | $1,000 |
| Adjustment, the part nobody pays | -$300 | **-$450** |
| Patient owes | -$100 | -$100 |
| Insurer pays | $600 | **$450** |

**Both columns add up.** The missing $150 sits inside the adjustment, so checking the insurer's sums is not enough. Only
the contract shows it.

![The payment check page: the contract allows $700, the insurer allowed $550, so the payment is $150 short](docs/payment-check.png)

## How it works

1. **Read** the clinic's claims (837P files), the insurer's payments (835 files) and the contract rates.
2. **Check the sums** in every payment, and drop files that arrived twice.
3. **Match** each payment to its claim and line.
4. **Compare with the contract** in force on the day of the service.
5. **Report** every difference, with the lines of the original files that prove it.

It handles denials, split payments, reversals, replacement claims, duplicate files, double payments, payments with no
claim and claims with no answer. If a match would need a guess, it goes to a person.

## Results of the payment check

On a locked set of 208 synthetic claims, scored once after the code was frozen, it found 84 of 84 planted
problems, accepted none as correct and raised no false alarms. This shows that the code follows its rules. It does not
show accuracy on real insurer files. Scores are in `evals/results/payments-locked.json`, and the full rules are in
[docs/plan-payments.md](docs/plan-payments.md).

# Both tools

## Limits

**Bill reader**

- Sums only check numbers. A misread description, or two errors that cancel out, can still pass.
- It reads clean pages and simulated office scans. Handwriting and photos are untested.

**Payment check**

- It takes the patient's share from the insurer's file, so it cannot tell if that share is overstated.
- It covers one primary insurer and fee-schedule contracts only.
- An underpayment it finds is a reason to look closer, not proof that the insurer is wrong.

**Both** were tested only on synthetic data, never on real bills or real insurer files.

## Folders

| Folder | What is in it |
|---|---|
| `src/claim_reconciler/` | `reader.py` reads pages, `reconcile.py` does the checks, `pipeline.py` runs a bill, `watcher.py` rolls back a bad version, `claude_client.py` is the only file that calls the model |
| `src/claim_reconciler/payments/` | The payment check: file readers, balance, matching and contract comparison |
| `claims/` | The claim and payment generator, a development set and a locked set, each with its answers |
| `versions/` | Reader instructions, one file per version. `v2` and `v3` were written to test the watcher |
| `ops/` | The watcher's log and incident reports from the recorded run |
| `bills/` | The bill generator, 12 development bills, 20 locked test bills and 24 bills for the watcher, each with its answer file |
| `evals/` | Scores every line against the answers |
| `web/` | The demo site and its saved examples |
| `tests/` | Tests, including bills worked out by hand |
| `docs/` | The full explanation with diagrams, and the original build plan |

## Run it

Needs [uv](https://docs.astral.sh/uv/). Reading a bill also needs [Claude Code](https://code.claude.com), signed in.

```
uv sync --all-groups
uv run pytest -n 4                                      # no AI calls
uv run uvicorn web.app:app                              # the demo site, no AI calls without GROQ_API_KEY
uv run --all-groups uvicorn web.local:app               # the demo site with live uploads read by Claude
uv run claim-reconciler bills/dev/dev-01-5p.pdf         # read and check one bill
uv run claim-reconciler bills/dev/dev-01-5p.pdf --baseline   # the same bill with one single prompt
uv run python -m claim_reconciler.watcher status        # which version is live
uv run claim-payments --claims claims/dev/claims --payments claims/dev/payments \
    --contracts claims/dev/contracts.json --as-of 2026-12-01     # check a folder of payments, no AI
uv run python -m evals.payments locked                  # score the payment check
uv run python -m evals.report dev                       # score finished runs
```

The highlight on the demo's page image uses the known layout of the synthetic bill. The model does not return it.
