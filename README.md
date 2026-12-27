# Claim Reconciler

AI reads a long hospital bill line by line. Plain math checks every line against the printed total, to the cent.

**[Try the live demo](https://claim-reconciler.vercel.app)** | **[How it works, in depth](docs/architecture.md)**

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

## Results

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

## Limits

- Sums only check numbers. A misread description, or two errors that cancel out, can still pass.
- Every bill is synthetic. It has not been tested on real bills, and no patient data is used.
- It reads clean pages and simulated office scans. Handwriting and photos are untested.

## Folders

| Folder | What is in it |
|---|---|
| `src/claim_reconciler/` | `reader.py` reads pages, `reconcile.py` does the checks, `pipeline.py` runs a bill, `watcher.py` rolls back a bad version, `claude_client.py` is the only file that calls the model |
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
uv run python -m evals.report dev                       # score finished runs
```

The highlight on the demo's page image uses the known layout of the synthetic bill. The model does not return it.
