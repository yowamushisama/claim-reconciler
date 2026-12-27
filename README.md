# Claim Reconciler

AI reads a long hospital bill line by line. Plain math checks every line against the printed total, to the cent.

**[Try the live demo](https://claim-reconciler.vercel.app)**

## The problem

A hospital bill can run to 50 pages and more than a thousand lines. AI can turn it into a clean list, but if it
skips one line, the list is wrong and nothing tells you. In testing, the model dropped one of several
near-identical room charges, and $1,485.00 went missing.

## How it works

```mermaid
flowchart LR
    A[Bill PDF] --> L[Lead<br>finds sections and totals]
    A --> R[Readers<br>copy every line, 5 pages each]
    L --> C{Checks<br>plain code, no AI}
    R --> C
    C -->|everything matches| OK[Accept]
    C -->|something differs| RR[Read the suspect<br>pages again, once]
    RR --> C2{Check again}
    C2 -->|matches| OK
    C2 -->|still differs| H[Send to a person<br>with page and amount]
```

The rules that matter:

- **Money is whole cents.** No rounding errors.
- **Identical lines are kept.** The same room charge every day is real, not a duplicate.
- **Readers are never told that a check failed or what the sum should be,** so they have no answer to aim for.
- **Nothing is adjusted to fit.** If the printed total is wrong, the difference is reported.

## Results

<!-- results -->
The final test on 20 unseen bills is running. Results will be published here, good or bad.
<!-- /results -->

## Limits

- Sums only check numbers. A shortened description, or two errors that cancel out, can still pass.
- Every bill is synthetic. It has not been tested on real bills, and no patient data is used.
- It reads clean pages and simulated office scans. Handwriting and photos are untested.

## Folders

| Folder | What is in it |
|---|---|
| `src/claim_reconciler/` | `reader.py` reads pages, `reconcile.py` does the checks, `pipeline.py` runs a bill, `claude_client.py` is the only file that calls the model |
| `bills/` | The bill generator, 12 development bills and 20 locked test bills, each with its answer file |
| `evals/` | Scores every line against the answers |
| `web/` | The demo site and its saved examples |
| `tests/` | Tests, including bills worked out by hand |
| `docs/` | The build plan |

## Run it

Needs [uv](https://docs.astral.sh/uv/). Reading a bill also needs [Claude Code](https://code.claude.com), signed in.

```
uv sync --all-groups
uv run pytest -n 4                                      # no AI calls
uv run uvicorn web.app:app                              # the demo site, no AI calls
uv run claim-reconciler bills/dev/dev-01-5p.pdf         # read and check one bill
uv run claim-reconciler bills/dev/dev-01-5p.pdf --baseline   # the same bill with one single prompt
uv run python -m evals.report dev                       # score finished runs
```

The highlight on the demo's page image uses the known layout of the synthetic bill. The model does not return it.
