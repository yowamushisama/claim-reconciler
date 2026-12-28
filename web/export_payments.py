"""Copies the development set into web/examples/payments and adds the $150 case the page opens on.

    python -m web.export_payments

The folders are called sent and received because .vercelignore keeps every folder called claims off the site.
"""

import json
import shutil
from pathlib import Path

from claims.generate import AS_OF, CODES

ROOT = Path(__file__).parent.parent
OUT = ROOT / "web/examples/payments"
SERVICE = "X7001"
CLAIM = f"""\
ISA*00*          *00*          *ZZ*SENDER         *ZZ*RECEIVER       *260603*0900*^*00501*000000901*0*T*:~
GS*HC*SENDER*RECEIVER*20260603*0900*901*X*005010X222A1~
ST*837*0001~
BHT*0019*00*B1*20260603*0900*CH~
HL*1**20*1~
NM1*85*2*EXAMPLE CLINIC*****XX*0000000000~
HL*2*1*22*0~
SBR*P*18*******CI~
NM1*IL*1*SAMPLE*ANN****MI*T00001~
NM1*PR*2*MERIDIAN HEALTH*****PI*MER~
CLM*DEMO150*1000***11:B:1*Y*A*Y*Y~
HI*ABK:Z000~
LX*1~
SV1*HC:{SERVICE}*1000*UN*1***1~
DTP*472*D8*20260601~
REF*6R*DEMO150-1~
SE*15*0001~
GE*1*901~
IEA*1*000000901~
"""
PAYMENT = f"""\
ISA*00*          *00*          *ZZ*SENDER         *ZZ*RECEIVER       *260620*0900*^*00501*000000902*0*T*:~
GS*HP*SENDER*RECEIVER*20260620*0900*902*X*005010X221A1~
ST*835*0001~
BPR*I*450*C*ACH************20260620~
TRN*1*EFT-DEMO150*1000000000~
N1*PR*MERIDIAN HEALTH*XV*MER~
LX*1~
CLP*DEMO150*1*1000*450*100*12*MERDEMO150~
SVC*HC:{SERVICE}*1000*450**1~
DTM*472*20260601~
CAS*CO*45*450~
CAS*PR*2*100~
REF*6R*DEMO150-1~
SE*12*0001~
GE*1*902~
IEA*1*000000902~
"""


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def main() -> None:
    dev = ROOT / "claims/dev"
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(dev / "claims", OUT / "sent")
    shutil.copytree(dev / "payments", OUT / "received")
    write(OUT / "sent/demo-150.837", CLAIM)
    write(OUT / "received/demo-150.835", PAYMENT)
    rates = json.loads((dev / "contracts.json").read_text(encoding="utf-8"))
    rates.append(dict(payer_id="MER", code=SERVICE, modifier="", cents=70000, start="2026-01-01", end="2026-12-31"))
    write(OUT / "contracts.json", json.dumps(rates, indent=1) + "\n")
    services = {code: name for code, (name, _) in CODES.items()} | {SERVICE: "Minor surgery, one hour"}
    about = dict(as_of=AS_OF.isoformat(), opens_on="DEMO150", services=services)
    write(OUT / "about.json", json.dumps(about, indent=1) + "\n")


if __name__ == "__main__":
    main()
