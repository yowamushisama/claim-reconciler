# Claims and payments: plan for phases 1 and 2

Written on 28 Dec 2026, before any of it was built. Phase 1 is now built; see [what changed](#phase-1-as-built). The first plan, for reading bills, is in [plan.md](plan.md).

## Goal

Compare what a clinic claimed, what the insurer paid and what the contract says it should have paid. Explain every
difference, to the cent.

**The case that matters most:** a payment file can balance perfectly and still be wrong.

| One claim line | Correct | Underpaid |
|---|---:|---:|
| Billed | $1,000 | $1,000 |
| Contractual adjustment (CO-45) | -$300 | **-$450** |
| Coinsurance, owed by the patient (PR-2) | -$100 | -$100 |
| Paid by the insurer | $600 | **$450** |
| Does the payment file balance? | Yes | **Yes** |
| Allowed amount, paid + patient share | $700 | **$550** |
| Allowed amount in the contract | $700 | $700 |
| Underpaid by | $0 | **$150** |

The missing $150 is inside an ordinary-looking adjustment. Only the contract shows it.

## Phases

| Phase | Result |
|---|---|
| **1. Engine** | One command reads claims, payments and contracts and lists every problem |
| **2. Demo page** | A visitor follows one underpayment from claim to contract, with nothing to upload |
| Later | Trust gaps in bill reading, review desk, Fabric and Power BI, root cause of denials |

## Rules for both phases

1. No AI. Every result comes from plain code.
2. Money is whole cents.
3. Nothing is guessed. An unclear match goes to a person.
4. Nothing is adjusted to fit.
5. All data is invented. No employer data, files, code or screenshots.
6. Procedure codes are invented, and descriptions are our own words. CPT and the X12 guides are copyrighted.

---

# Phase 1: the engine

```
837P claims ----> read --\
835 payments ---> read ----> match ---> balance ---> compare with contract ---> findings
contract rates -> load --/
```

## Scope

| In | Out for now |
|---|---|
| Professional claims (837P) | Hospital claims (837I), dental |
| One primary insurer per claim | Secondary insurance |
| Fee-schedule contracts with start and end dates | Case rates, percent of Medicare, multiple-procedure cuts |
| JSON output from a command | Database, web page, sending appeals |

**The bill reader and this engine stay separate.** The long test bills are hospital bills, which would normally be
837I claims, so they do not match this data. The site must say so.

## What is read from each file

Only the segments listed here are supported. Separators are read from the ISA header, not assumed. An unsupported
segment is listed in the output, never silently dropped.

| File | Segments | Used for |
|---|---|---|
| Both | ISA, GS, ST, SE, GE, IEA | Separators, control numbers, segment counts |
| 837P | NM1 | Billing provider, patient, insurer |
| 837P | CLM | Our claim number, total billed, original or replacement |
| 837P | REF\*F8 | Insurer's number for the claim being replaced |
| 837P | HI | Diagnosis |
| 837P | LX, SV1, DTP\*472, REF\*6R | Line: code, modifiers, charge, units, service date, line number |
| 835 | BPR, TRN | Total paid, payment date, check or EFT number |
| 835 | N1 | Insurer and payee |
| 835 | CLP | Claim number, status, charge, paid, patient share, insurer's number |
| 835 | CAS | Adjustments, at claim or line level |
| 835 | SVC, DTM\*472, REF\*6R | Line: code, charge, paid, units, service date, line number |
| 835 | PLB | Adjustments to the whole payment, such as money taken back |

X12 amounts can be written `1000` or `1000.5`. The existing `parse_cents` rejects both, so EDI needs its own parser.

**Contract rates** are a JSON file: insurer, code, modifier, rate per unit, start date, end date. Overlapping dates for
the same insurer, code and modifier are an error when the file is loaded.

## Checks, in order

### 1. Is the file new?

| Situation | Result |
|---|---|
| Same insurer, same trace number, same content | Duplicate file: ignored and reported |
| Same insurer, same trace number, different content | Sent to a person; neither copy is preferred |

### 2. Does the payment balance?

| Level | Must be true |
|---|---|
| Line | charge - line adjustments = paid |
| Claim | charge - all claim and line adjustments = paid |
| Whole file | sum of claim payments - PLB adjustments = total paid |

A claim that does not balance goes to a person and is not compared with the contract.

### 3. Which claim does it belong to?

1. **Claim:** the claim number must match exactly.
2. **Line:** use the line number (REF\*6R).
3. **No line number:** use code, modifiers, service date and charge, but only if exactly one line fits.
4. **Otherwise:** a person decides.

Replacement claims link to the original by the insurer's claim number. The original is then closed, not counted twice.

### 4. What was paid in the end?

Payments are added up per line over all files. A reversal (claim status 22) cancels the earlier payment, and the
corrected payment is counted after it. A reversal with nothing to cancel goes to a person.

### 5. Does it match the contract?

```
contract allowed = the lower of (rate x units) and the billed charge
actual allowed   = paid + patient share
difference       = contract allowed - actual allowed
```

- The rate is the one in force on the **service date**, not the payment date.
- No rate found means "cannot check", never "correct".
- A denied line is reported as a denial, not as an underpayment.
- A denial is recognised from its zero payment and adjustment reasons, **not from claim status 4 alone**. Insurers
  often report a denied claim with status 1.
- If an adjustment other than CO-45 explains part of the gap, the finding names it, because it may be legitimate.

## Findings

| Finding | Meaning |
|---|---|
| `paid_as_agreed` | Matches the contract to the cent |
| `underpaid` | Allowed less than the contract, with the amount |
| `overpaid` | Allowed more than the contract, or the same service paid twice |
| `denied` | Line or claim denied, with the reason |
| `no_response` | No payment or denial after 30 days, measured from a date given to the command |
| `no_claim` | Payment for a claim we do not have |
| `duplicate_file` | Payment file already received |
| `not_balanced` | The insurer's own numbers do not add up |
| `no_rate` | No contract rate for that code and date |
| `unclear` | Needs a person, with the reason |

Each finding holds the claim, line, amount, a one-sentence reason and the **file and segment numbers it came from**.
Phase 2 uses these to show the evidence.

## Test data

**Hand-worked cases come first.** They are small files written and calculated by hand, separate from the generator.
Otherwise the generator and engine could share a mistake and agree with each other.

| # | Case | Expected |
|---|---|---|
| 1 | Paid correctly | `paid_as_agreed` |
| 2 | The $150 example above | `underpaid`, $150.00 |
| 3 | Rate changed on 1 July; service in June, paid in July | June rate used |
| 4 | Billed below the contract rate | `paid_as_agreed` at the billed charge |
| 5 | Denied, reported with status 1 | `denied`, not `underpaid` |
| 6 | One claim paid in two parts, in two files | Parts added together |
| 7 | Payment reversed, then corrected | Only the corrected payment counts |
| 8 | Same file received twice | `duplicate_file`, counted once |
| 9 | Same claim paid by two different checks | `overpaid` |
| 10 | Payment for an unknown claim | `no_claim` |
| 11 | Claim never answered | `no_response` |
| 12 | Adjustments do not add up | `not_balanced` |
| 13 | Money taken back through PLB | File balances; amount shown |
| 14 | Two identical lines, no line numbers | `unclear`, not a guess |
| 15 | Replacement claim | Original closed, replacement checked |

**The generator** then makes larger sets: about 200 claims, two insurers, one clinic and 12 invented codes. It records
the answer at the moment it plants each problem. Two sets are made: `dev` for building and `locked`, run once after the
code is frozen.

## Measurements

| Measure | Target |
|---|---|
| Planted problems found, with the right type and amount | All |
| **Problems accepted as correct** | **0** |
| Correct lines wrongly flagged | 0 |
| Every cent paid is assigned to a claim, a PLB or a named finding | Yes |

These targets are strict because no AI is involved, so any miss is a bug. The results show that the code follows our
rules. They do not show accuracy on real insurer files, and the README must say so.

## Files

```
src/claim_reconciler/payments/
    x12.py         splits a file into numbered segments, checks the envelope
    models.py      claim, payment, contract rate, finding
    read_837.py    read_835.py    contracts.py
    match.py       balance.py     check.py
    cli.py         claim-payments --claims DIR --payments DIR --contracts FILE --as-of DATE
claims/            generate.py  dev/  locked/
evals/payments.py  scores findings against the answers
tests/payments/    hand-worked files and tests
```

No new dependencies. The existing bill code is not changed.

## Build steps

| # | Step | Done when |
|---|---|---|
| 1 | Segment reader and models | Files with different separators read correctly; broken envelopes are rejected |
| 2 | 837P, 835 and contract readers | Hand-worked files load with every amount right |
| 3 | Balance checks | Cases 12 and 13 pass |
| 4 | Matching, reversals, duplicates | Cases 6 to 11, 14 and 15 pass |
| 5 | Contract check | Cases 1 to 5 pass |
| 6 | Command and JSON output | One command runs the hand-worked files end to end |
| 7 | Generator, `dev` set, scorer | All targets met on `dev` |
| 8 | Freeze, then run `locked` once | Result saved and published, good or bad |

**Phase 1 is done when** step 8 is finished, the existing 176 tests still pass and CI is green.

---

## Phase 1 as built

Two findings were added, so that every claim line ends with a result:

| Finding | Meaning |
|---|---|
| `waiting` | No answer yet, but 30 days have not passed |
| `replaced` | Closed by a replacement claim |

Rules the plan left open:

- If two versions of one payment disagree, neither is counted and their claims go to a person.
- A service paid twice counts the patient's share once.
- A charge the patient must pay because it is not covered (such as PR-204) is a denial, not a patient share.
- If one line of a claim cannot be matched, the whole claim goes to a person.
- A payment file that cannot be read is reported, but its claims may also appear as unanswered.

Results are in `evals/results/payments-dev.json` and `payments-locked.json`, each with a hash of the engine's code.

---

# Phase 2: the demo page

## What the visitor should understand within a minute

> The insurer's numbers add up. The payment is still $150 short. Here is the proof.

## The page

A new page at `/payments.html`, using the current site's style. It opens on the $150 case, already loaded.

| Part | Shows |
|---|---|
| **Summary** | Claims checked, amount paid, possible underpayment, items needing a person |
| **List** | Every finding, filtered by type |
| **One claim** | Claim, payment and contract side by side, then the calculation in plain words |
| **Two verdicts** | "Payment file balances: yes" beside "Matches the contract: no" |
| **Evidence** | The original 837 and 835 segments, with the ones used highlighted |

### Try it yourself

This is the main interaction, and it runs the real engine:

1. The visitor lowers the insurer's payment. **The balance check fails.**
2. They press "Hide it in the adjustment", which adds the gap to CO-45. **The file balances again.**
3. **The contract check still catches it.**

They can also change the contract rate, or reset.

## How it works

| Request | Returns |
|---|---|
| `GET /api/payments` | Summary and list of findings |
| `GET /api/payments/{claim}` | Claim, payment, contract, calculation, evidence |
| `POST /api/payments/{claim}/check` | New verdict after the visitor's changes; nothing is saved |

- FastAPI and plain JavaScript, as now. No React, database, accounts or file upload.
- The demo data is copied to `web/examples/payments/`, because `.vercelignore` keeps `bills/` off the site and
  `claims/` should be kept off too.
- A CI test reruns the engine on that copy and checks that the findings are unchanged.

## Changes to the existing site and README

- The home page gets one short section and a link. It is not redesigned.
- Both say that bill reading and payment checking are two separate parts using different synthetic data.
- Amounts are called "possible underpayment in made-up data", never savings.

## Build steps

| # | Step | Done when |
|---|---|---|
| 1 | Export the demo data; add the three requests | Tests cover each request, bad input and unknown claims |
| 2 | Single-claim view with evidence | The $150 case can be followed without help |
| 3 | Try it yourself | All three steps give the right verdicts |
| 4 | Summary and list | Every finding type can be opened |
| 5 | Phone, keyboard and screen-reader check | Works at 375 px wide and without a mouse |
| 6 | Home page, README, architecture page | Every published number traces to a saved run |
| 7 | Deploy | The live page gives the same results as the local one |

**Phase 2 is done when** someone who does not know billing can open the public link and explain why the payment is wrong.

---

## Phase 2 as built

- The page opens on the case itself. The summary and list come below it.
- Claims with one line, one answer and one CO-45 adjustment can be changed. Others are shown as they are.
- Demo files are in `sent` and `received`, because `.vercelignore` keeps every folder called `claims` off the site.

---

# Limits to state openly

- The patient's share is taken from the payment file. If the insurer overstates it, this engine cannot tell, because
  that needs the patient's benefit details.
- Synthetic files are tidier than real ones.
- An underpayment finding is a reason to look, not proof that the insurer is wrong.

# Risks

| Risk | Response |
|---|---|
| The rules do not match how billing really works | Arham reviews the 15 cases before the engine is written |
| Generator and engine share a mistake | Hand-worked cases, written first |
| Scope grows into a full EDI parser | Only the listed segments; anything else is reported as unsupported |
| Employer material leaks in | Everything is written from scratch; nothing is copied from work |

# To confirm before building

| Question | Used unless changed |
|---|---|
| Is "the lower of rate and billed charge" the right contract rule? | Yes |
| When is an unanswered claim late? | 30 days after it was sent |
| Are differences of a few cents ignored? | No, every cent is reported |
| Which modifiers change the price? | Only those with their own rate in the contract file |
| Are any common cases missing from the 15? | None added |
