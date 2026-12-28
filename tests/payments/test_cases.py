"""The 15 cases from docs/plan-payments.md, written and worked out by hand. The generator is not used here.

Contract (files/rates.json): X1001 is $700 until 30 June and $750 from 1 July. X1002 is $50, or $75 with modifier 50.
"""

from datetime import date
from pathlib import Path

from claim_reconciler.payments.check import Report, run
from claim_reconciler.payments.contracts import Contracts
from claim_reconciler.payments.read_835 import read_payments
from claim_reconciler.payments.read_837 import read_claims

FILES = Path(__file__).parent / "files"
RATES = Contracts.load(FILES / "rates.json")
ONE_LINE = "LX*1~SV1*HC:X1001*1000*UN*1***1~DTP*472*D8*20260601~REF*6R*L1~"


def wrap(kind: str, *bodies: str) -> str:
    """The envelope only. Everything inside it is written out in each case."""
    isa = f"ISA*00*{'':10}*00*{'':10}*ZZ*{'A':15}*ZZ*{'B':15}*260603*0900*^*00501*000000001*0*T*:~"
    sets = "".join(
        f"ST*{kind}*{i:04d}~{b}SE*{b.count('~') + 2}*{i:04d}~" for i, b in enumerate(bodies, 1)
    )
    return f"{isa}GS*HC*A*B*20260603*0900*1*X*005010~{sets}GE*{len(bodies)}*1~IEA*1*000000001~"


def sent(*claims: str, day: str = "20260603") -> str:
    head = (
        f"BHT*0019*00*B1*{day}*0900*CH~HL*1**20*1~NM1*85*2*EXAMPLE CLINIC~HL*2*1*22*0~SBR*P*18~"
        "NM1*IL*1*SAMPLE*ANN~NM1*PR*2*MERIDIAN HEALTH*****PI*MER~"
    )
    return wrap("837", head + "".join(claims))


def paid(total: str, trace: str, body: str, day: str = "20260620") -> str:
    return wrap("835", f"BPR*I*{total}*C*ACH{'*' * 12}{day}~TRN*1*{trace}*1~N1*PR*MERIDIAN HEALTH*XV*MER~LX*1~{body}")


def check(claims: list[str], payments: list[str], as_of: str = "2026-07-20") -> Report:
    a = [c for i, t in enumerate(claims, 1) for c in read_claims(t, f"{i}.837")[0]]
    b = [p for i, t in enumerate(payments, 1) for p in read_payments(t, f"{i}.835")[0]]
    report = run(a, b, RATES, date.fromisoformat(as_of))
    m = report.money
    assert m.received == m.to_claims + m.to_unknown_claims - m.withheld + m.unexplained
    return report


def short(report: Report) -> list[tuple]:
    return [(f.kind, f.claim or f.file, f.line, f.amount) for f in report.findings]


CORRECT = "CLP*C1*1*1000*600*100*12*M1~SVC*HC:X1001*1000*600**1~DTM*472*20260601~CAS*CO*45*300~CAS*PR*2*100~REF*6R*L1~"
CLAIM = f"CLM*C1*1000***11:B:1~{ONE_LINE}"


def test_01_paid_correctly():
    assert short(check([sent(CLAIM)], [paid("600", "T1", CORRECT)])) == [("paid_as_agreed", "C1", "1", 0)]


def test_02_short_payment_hidden_in_an_adjustment():
    answer = "CLP*C1*1*1000*450*100*12*M1~SVC*HC:X1001*1000*450**1~CAS*CO*45*450~CAS*PR*2*100~REF*6R*L1~"
    report = check([sent(CLAIM)], [paid("450", "T1", answer)])
    assert short(report) == [("underpaid", "C1", "1", 15000)]
    f = report.findings[0]
    assert (f.expected, f.actual) == (70000, 55000)
    # The evidence points at CLM, LX, SV1, DTP, REF and at CLP, SVC, CAS, CAS, REF.
    assert [e.segments for e in f.evidence] == [[11, 12, 13, 14, 15], [8, 9, 10, 11, 12]]


def test_03_rate_on_the_service_date_not_the_payment_date():
    june = check([sent(CLAIM)], [paid("600", "T1", CORRECT, day="20260710")])
    assert short(june) == [("paid_as_agreed", "C1", "1", 0)]
    claim = CLAIM.replace("20260601", "20260701")
    july = check([sent(claim, day="20260702")], [paid("600", "T1", CORRECT.replace("20260601", "20260701"))])
    assert short(july) == [("underpaid", "C1", "1", 5000)]


def test_04_billed_below_the_contract_rate():
    claim = "CLM*C1*500***11:B:1~LX*1~SV1*HC:X1001*500*UN*1***1~DTP*472*D8*20260601~REF*6R*L1~"
    answer = "CLP*C1*1*500*400*100*12*M1~SVC*HC:X1001*500*400**1~CAS*PR*2*100~REF*6R*L1~"
    assert short(check([sent(claim)], [paid("400", "T1", answer)])) == [("paid_as_agreed", "C1", "1", 0)]


def test_05_denied_but_reported_with_status_1():
    answer = "CLP*C1*1*1000*0**12*M1~SVC*HC:X1001*1000*0**0~CAS*CO*29*1000~REF*6R*L1~"
    report = check([sent(CLAIM)], [paid("0", "T1", answer)])
    assert short(report) == [("denied", "C1", "1", 100000)]
    assert "CO-29" in report.findings[0].reason


def test_06_one_claim_answered_in_two_files():
    claim = f"CLM*C1*1100***11:B:1~{ONE_LINE}LX*2~SV1*HC:X1002*100*UN*1***1~DTP*472*D8*20260601~REF*6R*L2~"
    second = "CLP*C1*1*100*50**12*M9~SVC*HC:X1002*100*50**1~CAS*CO*45*50~REF*6R*L2~"
    first_only = check([sent(claim)], [paid("600", "T1", CORRECT)])
    assert short(first_only) == [("paid_as_agreed", "C1", "1", 0), ("no_response", "C1", "2", 10000)]
    both = check([sent(claim)], [paid("600", "T1", CORRECT), paid("50", "T2", second, day="20260627")])
    assert short(both) == [("paid_as_agreed", "C1", "1", 0), ("paid_as_agreed", "C1", "2", 0)]


SHORT = "CLP*C1*1*1000*450*100*12*M1~SVC*HC:X1001*1000*450**1~CAS*CO*45*450~CAS*PR*2*100~REF*6R*L1~"
TAKEN_BACK = "CLP*C1*22*-1000*-450**12*M1~SVC*HC:X1001*-1000*-450**-1~CAS*CO*45*-450~CAS*PR*2*-100~REF*6R*L1~"


def test_07_reversed_then_corrected():
    # 600 - 450 = 150 arrives in the second payment.
    report = check([sent(CLAIM)], [paid("450", "T1", SHORT), paid("150", "T2", TAKEN_BACK + CORRECT, day="20260701")])
    assert short(report) == [("paid_as_agreed", "C1", "1", 0)]
    assert report.money.to_claims == 60000


def test_07b_reversal_with_nothing_to_cancel():
    report = check([sent(CLAIM)], [paid("150", "T2", TAKEN_BACK + CORRECT)])
    assert short(report) == [("unclear", "C1", None, 0)]


def test_08_same_file_twice_is_counted_once():
    report = check([sent(CLAIM)], [paid("600", "T1", CORRECT), paid("600", "T1", CORRECT)])
    assert short(report) == [("duplicate_file", "2.835", None, 60000), ("paid_as_agreed", "C1", "1", 0)]
    assert report.money.received == 60000


def test_08b_two_versions_of_one_payment_are_both_set_aside():
    report = check([sent(CLAIM)], [paid("600", "T1", CORRECT), paid("450", "T1", SHORT)])
    assert short(report) == [
        ("unclear", "1.835", None, 60000), ("unclear", "2.835", None, 45000), ("unclear", "C1", None, 0),
    ]  # fmt: skip
    assert report.money.received == 0


def test_09_paid_by_two_checks():
    # The insurer paid 1,200 and the patient owes 100 once: 1,300 against 700.
    report = check([sent(CLAIM)], [paid("600", "T1", CORRECT), paid("600", "T2", CORRECT, day="20260701")])
    assert short(report) == [("overpaid", "C1", "1", 60000)]


def test_10_payment_for_an_unknown_claim():
    report = check([], [paid("600", "T1", CORRECT)])
    assert short(report) == [("no_claim", "C1", None, 60000)]


def test_11_never_answered():
    assert short(check([sent(CLAIM)], [], as_of="2026-07-03")) == [("waiting", "C1", "1", 100000)]  # day 30
    assert short(check([sent(CLAIM)], [], as_of="2026-07-04")) == [("no_response", "C1", "1", 100000)]


def test_12_adjustments_do_not_add_up():
    answer = CORRECT.replace("CAS*CO*45*300", "CAS*CO*45*290")
    report = check([sent(CLAIM)], [paid("600", "T1", answer)])
    assert short(report) == [("not_balanced", "C1", None, 0)]
    assert "$10.00" in report.findings[0].reason


def test_13_money_taken_back_from_the_whole_payment():
    report = check([sent(CLAIM)], [paid("520", "T1", CORRECT + "PLB*1*20261231*WO:OLD1*80~")])
    assert short(report) == [("paid_as_agreed", "C1", "1", 0)]
    assert report.money.withheld == 8000


def test_13b_payment_total_is_wrong():
    report = check([sent(CLAIM)], [paid("590", "T1", CORRECT)])
    assert short(report) == [("not_balanced", "1.835", None, 1000), ("paid_as_agreed", "C1", "1", 0)]


def test_14_identical_lines_without_line_numbers():
    line = "SV1*HC:X1002*100*UN*1***1~DTP*472*D8*20260601~"
    claim = f"CLM*C1*200***11:B:1~LX*1~{line}LX*2~{line}"
    answer = (
        "CLP*C1*1*200*50**12*M1~SVC*HC:X1002*100*50**1~DTM*472*20260601~CAS*CO*45*50~"
        "SVC*HC:X1002*100*0**0~DTM*472*20260601~CAS*CO*97*100~"
    )
    assert short(check([sent(claim)], [paid("50", "T1", answer)])) == [("unclear", "C1", None, 0)]


def test_14c_one_answer_that_fits_two_identical_lines():
    line = "SV1*HC:X1002*100*UN*1***1~DTP*472*D8*20260601~"
    claim = f"CLM*C1*200***11:B:1~LX*1~{line}LX*2~{line}"
    answer = "CLP*C1*1*100*50**12*M1~SVC*HC:X1002*100*50**1~DTM*472*20260601~CAS*CO*45*50~"
    assert short(check([sent(claim)], [paid("50", "T1", answer)])) == [("unclear", "C1", None, 0)]


def test_14b_different_lines_without_line_numbers():
    claim = (
        "CLM*C1*250***11:B:1~LX*1~SV1*HC:X1002*100*UN*1***1~DTP*472*D8*20260601~"
        "LX*2~SV1*HC:X1002:50*150*UN*1***1~DTP*472*D8*20260601~"
    )
    answer = (
        "CLP*C1*1*250*125**12*M1~SVC*HC:X1002:50*150*75**1~DTM*472*20260601~CAS*CO*45*75~"
        "SVC*HC:X1002*100*50**1~DTM*472*20260601~CAS*CO*45*50~"
    )
    report = check([sent(claim)], [paid("125", "T1", answer)])
    assert short(report) == [("paid_as_agreed", "C1", "1", 0), ("paid_as_agreed", "C1", "2", 0)]


DENIED = "CLP*C1*1*1000*0**12*M1~SVC*HC:X1001*1000*0**0~CAS*CO*16*1000~REF*6R*L1~"


def test_15_replacement_with_a_new_number():
    new = f"CLM*C2*1000***11:B:7~REF*F8*M1~{ONE_LINE}"
    answer = CORRECT.replace("CLP*C1", "CLP*C2").replace("*M1~", "*M2~")
    report = check([sent(CLAIM), sent(new, day="20260625")], [paid("0", "T1", DENIED), paid("600", "T2", answer)])
    assert short(report) == [("replaced", "C1", None, 0), ("paid_as_agreed", "C2", "1", 0)]


def test_15b_replacement_with_the_same_number():
    new = f"CLM*C1*1000***11:B:7~REF*F8*M1~{ONE_LINE}"
    later = paid("600", "T2", CORRECT.replace("*M1~", "*M2~"), day="20260710")
    report = check([sent(CLAIM), sent(new, day="20260625")], [paid("0", "T1", DENIED), later])
    assert short(report) == [("replaced", "C1", None, 0), ("paid_as_agreed", "C1", "1", 0)]


def test_15c_original_and_replacement_both_paid():
    new = f"CLM*C2*1000***11:B:7~REF*F8*M1~{ONE_LINE}"
    answer = CORRECT.replace("CLP*C1", "CLP*C2").replace("*M1~", "*M2~")
    report = check([sent(CLAIM), sent(new, day="20260625")], [paid("450", "T1", SHORT), paid("600", "T2", answer)])
    assert short(report) == [("overpaid", "C1", None, 45000), ("paid_as_agreed", "C2", "1", 0)]


# Beyond the 15 cases


def test_patient_pays_everything_is_not_a_denial():
    answer = "CLP*C1*1*1000*0*700*12*M1~SVC*HC:X1001*1000*0**1~CAS*CO*45*300~CAS*PR*1*700~REF*6R*L1~"
    assert short(check([sent(CLAIM)], [paid("0", "T1", answer)])) == [("paid_as_agreed", "C1", "1", 0)]


def test_not_covered_is_a_denial_even_when_the_patient_is_charged():
    answer = "CLP*C1*1*1000*0*1000*12*M1~SVC*HC:X1001*1000*0**0~CAS*PR*204*1000~REF*6R*L1~"
    assert short(check([sent(CLAIM)], [paid("0", "T1", answer)])) == [("denied", "C1", "1", 100000)]


def test_another_adjustment_is_named_in_the_finding():
    answer = "CLP*C1*1*1000*588*100*12*M1~SVC*HC:X1001*1000*588**1~CAS*CO*45*300**253*12~CAS*PR*2*100~REF*6R*L1~"
    report = check([sent(CLAIM)], [paid("588", "T1", answer)])
    assert short(report) == [("underpaid", "C1", "1", 1200)]
    assert "$12.00 was reduced for reason CO-253" in report.findings[0].reason


def test_no_rate_is_never_called_correct():
    claim, answer = CLAIM.replace("X1001", "X9999"), CORRECT.replace("X1001", "X9999")
    assert short(check([sent(claim)], [paid("600", "T1", answer)])) == [("no_rate", "C1", "1", 100000)]


def test_insurer_answers_with_another_code():
    report = check([sent(CLAIM)], [paid("600", "T1", CORRECT.replace("X1001", "X1002"))])
    assert short(report) == [("unclear", "C1", None, 0)]


def test_insurer_answers_with_another_charge():
    answer = "CLP*C1*1*900*600*100*12*M1~SVC*HC:X1001*900*600**1~CAS*CO*45*200~CAS*PR*2*100~REF*6R*L1~"
    assert short(check([sent(CLAIM)], [paid("600", "T1", answer)])) == [("unclear", "C1", None, 0)]


def test_answer_from_another_insurer():
    report = check([sent(CLAIM)], [paid("600", "T1", CORRECT).replace("XV*MER", "XV*CAS")])
    assert short(report) == [("unclear", "C1", None, 0)]


def test_claim_whose_lines_do_not_add_up():
    report = check([sent(CLAIM.replace("C1*1000", "C1*1001"))], [paid("600", "T1", CORRECT)])
    assert short(report) == [("unclear", "C1", None, 0)]


def test_same_claim_number_sent_twice():
    assert short(check([sent(CLAIM), sent(CLAIM)], [])) == [("unclear", "C1", None, 0)]


def test_second_insurer_is_not_supported():
    claim = CLAIM.replace("LX*1~", "SBR*S*18~NM1*IL*1*OTHER~NM1*PR*2*OTHER PLAN*****PI*OTH~LX*1~")
    assert short(check([sent(claim)], [])) == [("unclear", "C1", None, 0)]
