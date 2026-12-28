const $ = (id) => document.getElementById(id);
const FINE = ["paid_as_agreed", "waiting", "replaced"];
const KINDS = {
  underpaid: ["Underpaid", "The insurer allowed less than the contract."],
  overpaid: ["Overpaid", "The insurer allowed more than the contract, or paid twice."],
  denied: ["Denied", "Nothing was allowed. The amount is what the clinic charged."],
  no_response: ["No answer, late", "More than 30 days have passed since the claim was sent."],
  not_balanced: ["Does not add up", "The insurer's own numbers disagree."],
  unclear: ["Needs a person", "Checking further would need a guess."],
  no_rate: ["No contract rate", "The contract has no price for this service on this date."],
  no_claim: ["No matching claim", "Money arrived for a claim that was never sent."],
  duplicate_file: ["Duplicate file", "The same payment file arrived twice. It was counted once."],
  waiting: ["Waiting", "No answer yet, but it is not late."],
  replaced: ["Replaced", "Closed because a corrected claim was sent."],
  paid_as_agreed: ["Paid as agreed", "Matches the contract to the cent."],
};
let shown, start, summary, kind = "underpaid", rows = 12, turn = 0;

const get = async (url, options) => {
  const r = await fetch(url, options);
  if (!r.ok) {
    const detail = await r.json().then((d) => d.detail, () => null);
    throw new Error(typeof detail === "string" ? detail : `Request failed (${r.status}).`);
  }
  return r.json();
};

function el(tag, text = "", cls = "", ...inside) {
  const e = document.createElement(tag);
  e.textContent = text;
  if (cls) e.className = cls;
  e.append(...inside);
  return e;
}

function sums(lines) {
  return el("dl", "", "sums", ...lines.map(([name, value, cls = ""]) => {
    const dd = el("dd");
    dd.append(value);
    return el("div", "", cls, el("dt", name), dd);
  }));
}

function input(name, value, label) {
  const i = el("input");
  i.id = `edit-${name}`;
  i.value = value;
  i.maxLength = 20;
  i.inputMode = "decimal";
  i.setAttribute("aria-label", label);
  i.onchange = () => recheck("");
  return i;
}

function showVerdict(d) {
  const f = d.findings[0], off = d.findings.some((x) => !FINE.includes(x.kind));
  $("verdict").className = off ? "review" : "accept";
  $("figures").hidden = !f.expected;
  $("expected").textContent = f.expected ?? "";
  $("actual").textContent = f.actual ?? "";
  $("sign").textContent = f.expected === f.actual ? "=" : "\u2260";

  const adds = $("adds-up"), agrees = $("agrees");
  adds.hidden = d.is_file || d.balances === null;
  adds.className = d.balances ? "" : "no";
  adds.lastElementChild.textContent = d.balances ? "Yes" : d.edit ? `No, off by ${d.edit.gap}` : "No";
  agrees.className = off ? "no" : "";
  const compared = ["underpaid", "overpaid", "paid_as_agreed"].includes(f.kind);
  agrees.firstElementChild.textContent = compared || f.kind === "not_balanced" ? "Does it match the contract?" : "Result";
  agrees.lastElementChild.textContent = {
    underpaid: `No, ${f.amount} short`, overpaid: `No, ${f.amount} too much`, paid_as_agreed: "Yes",
    not_balanced: d.is_file ? "Payment does not add up" : "Not compared until it adds up",
  }[f.kind] ?? KINDS[f.kind][0];
  if (d.is_file && f.kind === "not_balanced") agrees.firstElementChild.textContent = "Result";

  const many = d.findings.length > 1;
  $("reasons").replaceChildren(...d.findings.map((x) => el("p", (many && x.line ? `Line ${x.line}, ${KINDS[x.kind][0].toLowerCase()}: ` : "") + x.reason)));
}

function showRecords(d) {
  $("records").hidden = d.is_file;
  $("billed").replaceChildren(...(d.claims.length ? d.claims.map((c) => el("div", "", "entry",
    el("p", `${c.type} sent to ${c.insurer} on ${c.sent}`),
    ...c.lines.map((x) => el("div", "", "item", el("strong", x.name),
      el("span", `Code ${x.code}, ${x.units} ${x.units === 1 ? "unit" : "units"}, ${x.day}`), sums([["Charge", x.charge]]))),
    sums([["Total billed", c.total, "total"]]))) : [el("p", "The clinic has no claim with this number.", "entry")]));

  $("paid").replaceChildren(...(d.payments.length ? d.payments.map((p) => {
    const e = el("div", "", "entry", el("p", `${p.type} from ${p.insurer} on ${p.day}, number ${p.trace}`));
    if (p.note) e.append(el("p", p.note, "note"));
    for (const x of p.lines) {
      const editing = Boolean(d.edit);
      e.append(el("div", "", "item", el("strong", x.code === "Whole claim" ? x.code : `Code ${x.code}`), sums([
        ["Charge", x.charge],
        ...x.adjustments.map((a) => {
          const name = `${a.label}, ${a.means}`;
          if (!editing || a.label !== "CO-45") return [name, a.amount];
          return [`${name}, taken off`, input("adjustment", d.edit.adjustment, "Contractual adjustment taken off, in dollars")];
        }),
        ["Insurer paid", editing ? input("paid", d.edit.paid, "Amount the insurer paid, in dollars") : x.paid, "total"],
      ])));
    }
    if (d.edit) e.append(el("p", "You can change the two amounts in boxes."));
    return e;
  }) : [el("p", "No payment or denial has arrived.", "entry")]));

  $("contract").replaceChildren(...(d.contract.length ? d.contract.map((x) => {
    if (!x.rate) return el("div", "", "entry", el("strong", `Code ${x.code}`), el("p", "No rate for this service and date."));
    const allowed = el("span", x.allowed);
    if (d.edit) allowed.id = "allowed";
    return el("div", "", "entry", el("strong", `Code ${x.code}`), el("p", `Rate in force ${x.dates}`), sums([
      ["Rate per unit", d.edit ? input("rate", d.edit.rate, "Contract rate per unit, in dollars") : x.rate],
      ["Units", String(x.units)], ["Allowed", allowed, "total"]]),
      ...(x.capped ? [el("p", "The clinic charged less than the rate, so the charge is the limit.")] : []));
  }) : [el("p", "There is no claim to price.", "entry")]));
}

function showProof(d) {
  $("files").replaceChildren(...d.evidence.map((e) => {
    let last = null;
    return el("div", "", "file", el("h3", `${e.file.endsWith(".837") ? "Claim file" : "Payment file"} ${e.file}`),
      el("ol", "", "", ...e.segments.flatMap((s) => {
        const li = el("li", "", [s.used ? "used" : "", s.changed ? "changed" : ""].join(" ").trim(),
          el("span", String(s.n)), el("code", s.text), el("span", s.means + (s.changed ? " (changed by you)" : "")));
        const gap = last && s.n > last + 1 ? [el("li", "", "", el("span", "\u22ee"), el("span", "Lines not needed here"))] : [];
        last = s.n;
        return [...gap, li];
      })));
  }));
  $("proof").hidden = d.evidence.length === 0;
}

const same = () => ["paid", "adjustment", "rate"].every((k) => shown.edit[k] === start.edit[k]);

function showTry() {
  $("try").hidden = !shown.edit;
  if (!shown.edit) return;
  const { gap, gap_is_short, adjustment_to_fit } = shown.edit, open = gap !== "$0.00";
  $("lower").disabled = Number(shown.edit.paid) < 50 || open;
  $("hide").disabled = !open || adjustment_to_fit === null;
  $("hide").textContent = open && !gap_is_short ? "2. Lower the adjustment to fit" : "2. Hide the gap in the adjustment";
  $("reset").disabled = same();
  $("lower").classList.toggle("next", !open && same());
  $("hide").classList.toggle("next", open);
  document.querySelector("#edit-adjustment").closest("div").classList.toggle("off", open);
}

async function recheck(told) {
  const mine = ++turn, key = shown.key, fields = ["paid", "adjustment", "rate"].map((k) => [k, $(`edit-${k}`)]);
  try {
    const d = await get(`api/payments/${encodeURIComponent(key)}/check`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.fromEntries(fields.map(([k, f]) => [k, f.value]))),
    });
    if (mine !== turn) return;
    shown = d;
    for (const [k, f] of fields) { f.value = d.edit[k]; f.removeAttribute("aria-invalid"); }
    $("allowed").textContent = d.contract[0].allowed;
    $("told").textContent = told;
    showVerdict(d);
    showProof(d);
    showTry();
  } catch (e) {
    if (mine !== turn) return;
    for (const [, f] of fields) f.setAttribute("aria-invalid", String(!/^\s*\$?[\d,]{1,8}(\.\d{1,2})?\s*$/.test(f.value)));
    $("told").textContent = `Not checked. ${e.message}`;
  }
}

$("lower").onclick = async () => {
  $("edit-paid").value = (Number(shown.edit.paid) - 50).toFixed(2);
  await recheck("The payment no longer adds up, so it is caught straight away. Now hide the gap.");
  if (!$("hide").disabled) $("hide").focus();
};
$("hide").onclick = async () => {
  $("edit-adjustment").value = shown.edit.adjustment_to_fit;
  await recheck("The payment adds up again. Now look at the contract check.");
  $("reset").focus();
};
$("reset").onclick = async () => {
  for (const k of ["paid", "adjustment", "rate"]) $(`edit-${k}`).value = start.edit[k];
  await recheck("Back to the original payment.");
  $("lower").focus();
};

async function open(key, move) {
  const mine = ++turn;
  try {
    const d = await get(`api/payments/${encodeURIComponent(key)}`);
    if (mine !== turn) return;
    shown = start = d;
    const insurer = d.claims[0]?.insurer ?? d.payments[0]?.insurer;
    $("title").textContent = d.is_file ? `File ${key}` : `Claim ${key}, ${insurer}`;
    $("told").textContent = "";
    showVerdict(d);
    showRecords(d);
    showProof(d);
    showTry();
  } catch (e) {
    if (mine !== turn) return;
    $("title").textContent = `Could not open ${key}. ${e.message}`;
  }
  if (move) { $("title").focus({ preventScroll: true }); $("title").scrollIntoView(); }
}

function showList() {
  [...$("kinds").children].forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.kind === kind)));
  const found = summary.findings.filter((f) => f.kind === kind);
  $("kind-note").textContent = KINDS[kind][1];
  $("list").replaceChildren(...found.slice(0, rows).map((f) => {
    const b = el("button", f.key + (f.line ? `, line ${f.line}` : ""));
    b.type = "button";
    b.onclick = () => { if (location.hash === `#claim=${encodeURIComponent(f.key)}`) open(f.key, true); else location.hash = `claim=${encodeURIComponent(f.key)}`; };
    return el("tr", "", "", el("td", "", "", b), el("td", f.insurer), el("td", KINDS[f.kind][0]), el("td", f.amount, "num"));
  }));
  $("more-rows").hidden = found.length <= rows;
  $("more-rows").textContent = `Show ${Math.min(50, found.length - rows)} more of ${found.length}`;
}
$("more-rows").onclick = () => { rows += 50; showList(); };

const wanted = () => location.hash.startsWith("#claim=") ? decodeURIComponent(location.hash.slice(7)) : null;
addEventListener("hashchange", () => { const key = wanted() ?? (location.hash ? null : summary?.opens_on); if (key) open(key, true); });

(async () => {
  try {
    summary = await get("api/payments");
    $("counts").textContent = `${summary.claims} claims, ${summary.received} received. ${summary.underpaid_lines} lines look underpaid, by ${summary.underpaid} in total. ${summary.for_a_person} results need a person. All of it is made-up data, as of ${summary.as_of}.`;
    $("kinds").append(...Object.keys(KINDS).filter((k) => summary.kinds[k]).map((k) => {
      const b = el("button", `${KINDS[k][0]} (${summary.kinds[k]})`);
      b.type = "button";
      b.dataset.kind = k;
      b.onclick = () => { kind = k; rows = 12; showList(); };
      return b;
    }));
    showList();
    await open(wanted() ?? summary.opens_on, Boolean(wanted()));
  } catch (e) {
    $("title").textContent = `The page could not load its data. ${e.message} Reload to try again.`;
  }
})();
