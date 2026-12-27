const $ = (id) => document.getElementById(id);
const ITEMS = ["charge", "refund", "discount", "tax"];
let bill, verdict, page = 1, edits = new Map(), turn = 0;

const NAMES = { long: "A long bill, 50 pages", wrong: "A bill with a wrong total", scan: "A messy scan" };
const ABOUT = {
  long: "50 scanned pages and more than a thousand lines. The system read all of them and the sum matches.",
  wrong: "The total printed on this bill is off by $10.00. The lines were read correctly, so a person needs to decide.",
  scan: "A short bill, tilted and speckled like an office scan. It was still read correctly.",
};
const kind = (e) => (e.outcome === "review" ? "wrong" : e.page_count > 20 ? "long" : "scan");

const get = async (url, options) => {
  const r = await fetch(url, options);
  if (!r.ok) throw new Error(`Request failed (${r.status})`);
  return r.json();
};

function el(tag, text = "", cls = "") {
  const e = document.createElement(tag);
  e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

// One cell per page: red where the first failing check points, yellow where the visitor changed something.
function showMap() {
  const problem = new Set(verdict.problems[0]?.pages ?? []), edited = new Set([...edits.values()].map((e) => e.page));
  [...$("map").children].forEach((b, i) => {
    const n = i + 1, notes = [];
    b.classList.toggle("problem", problem.has(n));
    b.classList.toggle("edited", edited.has(n));
    if (problem.has(n)) notes.push("check this page");
    if (edited.has(n)) notes.push("changed by you");
    b.setAttribute("aria-label", [`Page ${n}`, ...notes].join(", "));
    if (n === page) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  });
  $("map-note").textContent = (problem.size ? "Red marks where a person should look first." : "No page needs a second look.") +
    (edited.size ? " Yellow marks your changes." : "");
}

function showVerdict(v) {
  verdict = v;
  const ok = v.outcome === "accept", off = v.difference && v.difference !== "$0.00";
  $("verdict").className = v.outcome;
  $("computed").textContent = v.computed;
  $("printed").textContent = v.printed ?? "Not found";
  $("sign").textContent = off || !v.printed ? "\u2260" : "=";
  $("outcome").textContent = ok ? "Accepted: every check matches" : "Sent to a person for review";
  $("reason").textContent = v.reason;
  const others = v.problems.length - 1;
  $("more").textContent = others > 0 ? `${others} other ${others === 1 ? "check fails" : "checks fail"} too.` : "";
  showMap();
  $("status").className = v.outcome;
  $("status").textContent = ok ? "Balances to the cent" : off ? `Off by ${v.difference.replace("-", "")}` : "Needs review";
}

async function recheck() {
  const mine = ++turn;
  $("undo").hidden = edits.size === 0;
  try {
    const v = await get(`api/examples/${bill.bill}/check`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ edits: [...edits.values()] }),
    });
    if (mine === turn) showVerdict(v);
  } catch (e) {
    if (mine === turn) $("reason").textContent = `Could not check this change. ${e.message}. Undo your changes and try again.`;
  }
}

// Highlight a row and the same line on the page image.
function mark(i) {
  [...$("rows").children].forEach((tr, n) => tr.classList.toggle("on", n === i));
  $("mark").hidden = i === null;
  if (i !== null) $("mark").style.top = `${(bill.first_row + bill.row_step * i - 0.0165) * 100}%`;
}

function showPage() {
  $("page").value = page;
  showMap();
  $("prev").disabled = page === 1;
  $("next").disabled = page === bill.page_count;
  $("image").src = `api/examples/${bill.bill}/pages/${page}.jpg`;
  $("image").alt = `Page ${page} of the bill`;
  $("caption").textContent = `Page ${page} of ${bill.page_count}` +
    (bill.reread.includes(page) ? ". A check failed here, so this page was read twice." : "");
  const rows = bill.pages.find((p) => p.page === page).rows;
  $("rows").replaceChildren(...rows.map((r, i) => {
    const key = `${page}:${i}`, edit = edits.get(key), tr = el("tr");
    tr.className = [ITEMS.includes(r.t) ? "" : "total", edit ? (edit.action === "delete" ? "gone" : "changed") : ""].join(" ").trim();
    tr.append(el("td", r.d ?? ""), el("td", r.q ?? "", "num"), el("td", r.u ?? "", "num"));
    const amount = el("td", "", "num"), act = el("td");
    if (r.a != null) {
      const input = el("input");
      input.value = edit?.action === "amount" ? edit.value : r.a;
      input.maxLength = 20;
      input.disabled = edit?.action === "delete";
      input.setAttribute("aria-label", `Amount for ${r.d}`);
      input.onchange = () => {
        if (input.value === r.a) edits.delete(key);
        else edits.set(key, { page, row: i, action: "amount", value: input.value });
        tr.classList.toggle("changed", edits.has(key));
        recheck();
      };
      amount.append(input);
    }
    if (ITEMS.includes(r.t)) {
      const b = el("button", edit?.action === "delete" ? "Restore" : "Delete");
      b.type = "button";
      b.setAttribute("aria-label", `${b.textContent} ${r.d}`);
      b.onclick = () => {
        if (edits.get(key)?.action === "delete") edits.delete(key);
        else edits.set(key, { page, row: i, action: "delete" });
        showPage();
        mark(i);
        $("rows").children[i].querySelector("button").focus({ preventScroll: true });
        recheck();
      };
      act.append(b);
    }
    tr.append(amount, act);
    tr.onpointerenter = tr.onclick = () => mark(i);
    tr.addEventListener("focusin", () => mark(i));
    return tr;
  }));
  mark(null);
}

async function open(name) {
  bill = await get(`api/examples/${name}`);
  edits = new Map(); page = 1; turn++;
  for (const b of $("bills").children) b.setAttribute("aria-pressed", b.dataset.bill === name);
  $("page").replaceChildren(...Array.from({ length: bill.page_count }, (_, i) => new Option(i + 1, i + 1)));
  $("about").textContent = ABOUT[kind(bill)];
  $("map").replaceChildren(...Array.from({ length: bill.page_count }, (_, i) => {
    const b = el("button", i + 1);
    b.type = "button";
    b.onclick = () => go(i + 1);
    return b;
  }));
  $("undo").hidden = true;
  showVerdict(bill.verdict);
  showPage();
}

const go = (n) => { page = n; showPage(); };
$("prev").onclick = () => go(page - 1);
$("next").onclick = () => go(page + 1);
$("page").onchange = (e) => go(Number(e.target.value));
$("undo").onclick = () => { edits.clear(); showPage(); recheck(); };

(async () => {
  try {
    const list = (await get("api/examples")).sort((a, b) => b.page_count - a.page_count);
    $("bills").append(...list.map((e) => {
      const what = kind(e);
      const b = el("button", NAMES[what]);
      b.type = "button"; b.dataset.bill = e.bill;
      b.onclick = () => open(e.bill);
      return b;
    }));
    await open(list[0].bill);
  } catch (e) {
    $("reason").textContent = `The examples could not be loaded. ${e.message}. Reload the page to try again.`;
  }
})();
