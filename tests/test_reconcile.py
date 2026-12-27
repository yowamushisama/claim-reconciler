"""Hand-calculated bills. Every amount here was worked out by hand, not by the generator."""

import pytest

from claim_reconciler.models import LeadReport, ReadPage, ReadRow, parse_cents
from claim_reconciler.pipeline import reread_groups
from claim_reconciler.reconcile import reconcile


def page(n, *rows):
    return ReadPage(page=n, rows=[ReadRow(**r) for r in rows])


def c(d, q, u, a, **k):
    return dict(t="charge", d=d, q=q, u=u, a=a, **k)


def line(t, d="", a=None, **k):
    return dict(t=t, d=d, a=a, **k)


def bill(**change):
    """Room 3 x 1,200.00 on separate days = 3,600.00. Pharmacy 25.00 + 25.00 + 3 x 10.10 - 25.00 = 55.30.
    Sections 3,655.30, bill discount 100.00, tax 35.55: 3,590.85 due."""
    v = dict(aspirin="25.00", aspirin2="25.00", pharmacy="55.30", total="3,590.85", summary="55.30") | change
    return [
        page(
            1,
            line("section", "Room and Board"),
            c("Semi-private room", 1, "1,200.00", "1,200.00"),
            c("Semi-private room", 1, "1,200.00", "1,200.00"),
            line("carried", "Carried forward", "2,400.00"),
        ),
        page(
            2,
            line("section", "Room and Board (continued)"),
            line("carried", "Brought forward", "2,400.00"),
            c("Semi-private room", 1, "1,200.00", "1,200.00"),
            line("subtotal", "Total Room and Board", "3,600.00"),
            line("section", "Pharmacy"),
            c("Aspirin 81 mg", 1, v["aspirin"], v["aspirin"]),
            c("Aspirin 81 mg", 1, v["aspirin2"], v["aspirin2"]),
            c("Heparin", 3, "10.10", "30.30"),
            line("refund", "Aspirin returned", "25.00 CR"),
            line("subtotal", "Total Pharmacy", v["pharmacy"]),
        ),
        page(
            3,
            line("summary_heading", "Account summary"),
            line("summary", "Room and Board", "3,600.00"),
            line("summary", "Pharmacy", v["summary"]),
            line("discount", "Prompt payment discount", "(100.00)"),
            line("tax", "State tax", "35.55"),
            line("grand_total", "Amount due", v["total"]),
        ),
    ]


def kinds(v):
    return [p.kind for p in v.problems]


def test_good_bill_is_accepted_and_repeats_are_kept():
    v = reconcile(bill())
    assert v.outcome == "accept", v.reason
    assert v.computed_cents == v.printed_cents == 359085
    assert sum(r.description == "Semi-private room" for r in v.rows) == 3
    assert sum(r.description == "Aspirin 81 mg" for r in v.rows) == 2


def test_wrong_grand_total_is_reported_not_fixed():
    v = reconcile(bill(total="3,600.85"))
    assert v.outcome == "review" and kinds(v) == ["grand_total"]
    assert "$3,600.85" in v.reason and "$3,590.85" in v.reason and "$10.00" in v.reason
    assert v.problems[0].pages == [3]  # only the page with adjustments and the total is reread


def test_wrong_section_total():
    v = reconcile(bill(pharmacy="65.30"))
    assert kinds(v) == ["section_total"] and "Pharmacy" in v.reason


def test_misread_item_breaks_section_and_total():
    v = reconcile(bill(aspirin="52.00"))
    assert v.outcome == "review" and kinds(v)[0] == "section_total" and "grand_total" in kinds(v)


def test_cancelling_errors_balance_which_is_why_rows_are_scored():
    assert reconcile(bill(aspirin="20.00", aspirin2="30.00")).outcome == "accept"


def test_summary_must_agree_with_section():
    assert kinds(reconcile(bill(summary="56.30"))) == ["summary"]


def test_running_total_narrows_the_pages_to_reread():
    pages = bill()
    pages[1].rows[2].u = pages[1].rows[2].a = "1,300.00"
    first = next(p for p in reconcile(pages).problems if p.kind == "section_total")
    assert first.pages == [2]


def test_row_math():
    pages = bill()
    pages[1].rows[7].q = 2
    assert kinds(reconcile(pages)) == ["row_math"]


def test_positive_refund_is_caught():
    pages = bill()
    pages[1].rows[8].a = "25.00"
    assert "sign" in kinds(reconcile(pages))


@pytest.mark.parametrize("missing", ["subtotal", "grand_total"])
def test_missing_total_goes_to_review(missing):
    pages = bill()
    for p in pages:
        p.rows = [r for r in p.rows if r.t != missing]
    assert "missing_total" in kinds(reconcile(pages))


def split_bill(top):
    return [
        page(1, line("section", "Lab"), c("Blood count", 1, "40.00", "40.00"),
             dict(t="charge", d="Metabolic panel,", x="bottom")),
        page(2, line("section", "Lab (continued)"), top,
             line("subtotal", "Total Lab", "100.00"), line("grand_total", "Amount due", "100.00")),
    ]  # fmt: skip


def test_split_row_is_joined_once_and_keeps_both_pages():
    v = reconcile(split_bill(c("comprehensive", 2, "30.00", "60.00", x="top")))
    assert v.outcome == "accept", v.reason
    joined = [r for r in v.rows if r.pages == [1, 2]]
    assert len(joined) == 1 and joined[0].description == "Metabolic panel, comprehensive"
    assert joined[0].amount_cents == 6000


def test_one_mistake_is_reported_once_not_at_every_later_total():
    pages = bill()
    pages[0].rows[1].u = pages[0].rows[1].a = "1,000.00"
    v = reconcile(pages)
    assert kinds(v) == ["carried", "grand_total"] and v.problems[0].pages == [1]


def test_split_row_that_lost_its_quantity_or_description():
    lost_qty = c("comprehensive", 2, "30.00", "60.00", x="top") | {"q": None}
    v = reconcile(split_bill(lost_qty))
    assert kinds(v) == ["unreadable"] and "missing its quantity" in v.reason
    v = reconcile(split_bill(c("", 2, "30.00", "60.00", x="top")))
    assert kinds(v) == ["split"] and v.problems[0].pages == [1, 2]


def test_rereads_are_single_pages_unless_a_row_is_split_between_them():
    pages = {p.page: p for p in split_bill(c("comprehensive", 2, "30.00", "60.00", x="top"))}
    pages[3] = page(3, line("section", "Lab (continued)"))
    assert reread_groups({2, 3}, pages) == [[1, 2], [3]]
    assert reread_groups({3}, pages) == [[3]]


def test_unclear_split_goes_to_review():
    v = reconcile(split_bill(c("Lipid panel", 2, "30.00", "60.00")))
    assert v.outcome == "review" and v.problems[0].kind in ("split", "unreadable")


def test_lead_disagreement_is_flagged():
    lead = LeadReport(sections=[], grand_total="3,590.35", grand_total_page=3)
    assert kinds(reconcile(bill(), lead)) == ["lead"]


def test_unreadable_amount():
    pages = bill()
    pages[1].rows[5].a = "2S.00"
    assert reconcile(pages).problems[0].kind == "unreadable"


@pytest.mark.parametrize(
    "text,cents",
    [("1,234.50", 123450), ("$0.05", 5), ("(12.00)", -1200), ("-12.00", -1200), ("12.00-", -1200),
     ("12.00 CR", -1200), ("1234.50", 123450)],
)  # fmt: skip
def test_parse_cents(text, cents):
    assert parse_cents(text) == cents


@pytest.mark.parametrize("text", ["12", "12.5", "1,23.00", "abc", "", "1.234,50"])
def test_parse_cents_rejects(text):
    with pytest.raises(ValueError):
        parse_cents(text)
