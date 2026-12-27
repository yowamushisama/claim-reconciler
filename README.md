# Claim Reconciler

Rebuilds long hospital bills line by line, with the page each line came from, and accepts the result only if
everything adds up to the printed total, to the cent. Otherwise the bill goes to a person with a one-line reason.

**Status: in progress.** No results are published yet. See [PLAN.md](PLAN.md).

**Every bill here is synthetic.** Hospitals, items and prices are invented. There is no patient data.

## Run it

Needs [uv](https://docs.astral.sh/uv/). Reading a bill also needs [Claude Code](https://code.claude.com), signed in.

```
uv sync --all-groups
uv run pytest -n 4                                      # no model calls
uv run claim-reconciler bills/dev/dev-01-5p.pdf         # the pipeline
uv run claim-reconciler bills/dev/dev-01-5p.pdf --baseline
uv run python -m evals.report dev                       # score finished runs
```

## Demo site

```
uv run uvicorn web.app:app
```

It shows saved runs and lets you change an amount or delete a row to see the reconciler catch it. It takes no
uploads and never calls a model.

The highlight on the page image uses the known layout of the synthetic bill. It is not something the model
returns.
