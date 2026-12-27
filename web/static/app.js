const $ = (id) => document.getElementById(id);
const ITEMS = ["charge", "refund", "discount", "tax"];
let bill, verdict, page = 1, edits = new Map(), turn = 0, opening = 0, uploads = "";

const NAMES = { long: "A long bill, 50 pages", wrong: "A bill with a wrong total", scan: "A messy scan" };
const ABOUT = {
  long: "50 scanned pages and more than a thousand lines. The system read all of them and the sum matches.",
  wrong: "The total printed on this bill is off by $10.00. The lines were read correctly, so a person needs to decide.",
  scan: "A short bill, tilted and speckled like an office scan. It was still read correctly.",
};
const kind = (e) => (e.outcome === "review" ? "wrong" : e.page_count > 20 ? "long" : "scan");

const get = async (url, options) => {
  const r = await fetch(url, options);
  if (!r.ok) {
    const detail = await r.json().then((d) => d.detail, () => null);
    throw new Error(typeof detail === "string" ? detail : `Request failed (${r.status})`);
  }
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
    const v = await get(bill.image ? "api/check" : `api/examples/${bill.bill}/check`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ edits: [...edits.values()], page: bill.image ? bill.pages[0] : undefined }),
    });
    if (mine === turn) showVerdict(v);
  } catch (e) {
    if (mine === turn) $("reason").textContent = `Could not check this change. ${e.message}. Undo your changes and try again.`;
  }
}

// Highlight a row and the same line on the page image.
function mark(i) {
  [...$("rows").children].forEach((tr, n) => tr.classList.toggle("on", n === i));
  $("mark").hidden = i === null || bill.first_row === null;
  if (!$("mark").hidden) $("mark").style.top = `${(bill.first_row + bill.row_step * i - 0.0165) * 100}%`;
}

function showPage() {
  $("page").value = page;
  showMap();
  $("prev").disabled = page === 1;
  $("next").disabled = page === bill.page_count;
  $("image").src = bill.image ?? `api/examples/${bill.bill}/pages/${page}.jpg`;
  $("image").alt = `Page ${page} of the bill`;
  $("caption").textContent = `Page ${page} of ${bill.page_count}` +
    (bill.reread.includes(page) ? ". A check failed here, so this page was read twice." : "");
  const rows = bill.pages.find((p) => p.page === page).rows ?? [];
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
  const mine = ++opening, loaded = await get(`api/examples/${name}`);
  if (mine === opening) show(loaded);
}

function show(loaded) {
  bill = loaded;
  const name = bill.bill;
  $("demo").className = bill.uploaded ? "uploaded" : "";
  $("upload").hidden = !bill.uploaded;
  $("progress").hidden = true;
  $("point").hidden = !!bill.uploaded;
  edits = new Map(); page = 1; turn++;
  for (const b of $("bills").children) b.setAttribute("aria-pressed", b.dataset.bill === (bill.uploaded ? "upload" : name));
  $("page").replaceChildren(...Array.from({ length: bill.page_count }, (_, i) => new Option(i + 1, i + 1)));
  $("about").textContent = bill.uploaded ? "Your bill, read just now. Check the lines below against the page." : ABOUT[kind(bill)];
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

function askForFile() {
  opening++;
  for (const b of $("bills").children) b.setAttribute("aria-pressed", b.dataset.bill === "upload");
  $("about").textContent = "The AI will read this bill live. One page usually takes under a minute.";
  $("demo").className = "idle";
  $("upload").hidden = false;
  $("progress").hidden = true;
  $("file").value = "";
}

const lines = (n) => `${n} ${n === 1 ? "line" : "lines"}`;

// What the readers have finished so far.
function showStages(p) {
  const all = p.pages_read === p.pages, rows = [
    [p.totals_found ? "Found the sections and totals" : "AI is finding the sections and totals", p.totals_found],
    [all ? `Read ${lines(p.lines)} on ${p.pages} ${p.pages === 1 ? "page" : "pages"}` : `AI is reading the lines, ${p.pages_read} of ${p.pages} pages done`, all],
  ];
  if (all && p.totals_found) {
    if (p.state === "reading") rows.push(["A check failed, so AI is reading the suspect pages again", false]);
    else if (p.reread.length) rows.push([`A check failed, so page ${p.reread.join(", ")} was read again`, true]);
  }
  $("stages").replaceChildren(...rows.map(([text, done]) => el("li", text, done ? "done" : "now")));
  if (p.state === "failed") $("stages").append(el("li", p.error, "failed"));
}

// Public site: one image, shrunk here, read by a free model. Nothing is stored, so the browser keeps the result.
async function readOnePage(file, current) {
  let picture;
  try { picture = await createImageBitmap(file, { imageOrientation: "from-image" }); } catch { throw new Error("Use a PNG, JPG or WebP image."); }
  const scale = Math.min(1, 2000 / Math.max(picture.width, picture.height)), canvas = el("canvas");
  canvas.width = Math.round(picture.width * scale); canvas.height = Math.round(picture.height * scale);
  const pen = canvas.getContext("2d");
  pen.fillStyle = "#fff"; pen.fillRect(0, 0, canvas.width, canvas.height);
  pen.drawImage(picture, 0, 0, canvas.width, canvas.height);
  const jpeg = await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.88)), image = URL.createObjectURL(jpeg);
  if (!current()) return;
  $("preview").src = image; $("preview").hidden = false;
  const read = (again) => get(`api/read?again=${again}`, { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: jpeg });
  const stage = (...rows) => $("stages").replaceChildren(...rows.map(([text, cls]) => el("li", text, cls)));
  stage(["AI is reading the lines", "now"]);
  let result = await read(false), reread = [];
  if (!current()) return;
  if (result.verdict.outcome === "review") {
    stage([`Read ${lines(result.page.rows.length)}`, "done"], ["A check failed", "done"],
      ["AI is reading the page again. On the free plan this can take up to a minute", "now"]);
    // If the second reading does not work out, the first one and its verdict stand.
    try { result = await read(true); reread = [1]; } catch { /* keep the first */ }
    if (!current()) return;
  }
  show({ bill: "your-bill", uploaded: true, image, page_count: 1, pages: [result.page], reread, first_row: null, verdict: result.verdict });
}

// Local copy: up to 10 pages, read by Claude in the background.
async function readAll(file, current) {
  const { id } = await get("api/uploads", { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file });
  for (let first = true; ; first = false) {
    const p = await get(`api/uploads/${id}`);
    if (!current()) return;
    if (first) { $("preview").src = `api/uploads/${id}/1.jpg`; $("preview").hidden = false; }
    showStages(p);
    if (p.state === "failed") return;
    if (p.state === "done") return open(id);
    await new Promise((r) => setTimeout(r, 1000));
  }
}

async function readFile(file) {
  const mine = ++opening, controls = $("upload").querySelectorAll("input,button");
  $("demo").className = "idle";
  $("progress").hidden = false;
  $("preview").hidden = true;
  controls.forEach((c) => { c.disabled = true; });
  $("stages").replaceChildren(el("li", "Preparing the page", "now"));
  try {
    await (uploads === "full" ? readAll : readOnePage)(file, () => mine === opening);
  } catch (e) {
    if (mine === opening) $("stages").replaceChildren(el("li", e.message, "failed"));
  } finally {
    controls.forEach((c) => { c.disabled = false; });
    $("file").value = "";
  }
}

$("file").onchange = () => { if ($("file").files[0]) readFile($("file").files[0]); };
for (const b of document.querySelectorAll("[data-sample]")) {
  b.onclick = async () => readFile(await (await fetch(`samples/${b.dataset.sample}`)).blob());
}

// Every line as read, with the visitor's changes applied.
$("csv").onclick = () => {
  // A leading = + - or @ in text could run as a formula in a spreadsheet.
  const cell = (v) => `"${String(v ?? "").replace(/^(?=[=+@-](?![\d.,]+$))/, "'").replaceAll('"', '""')}"`;
  const out = [["Page", "Type", "Description", "Quantity", "Unit price", "Amount"]];
  for (const p of bill.pages) (p.rows ?? []).forEach((r, i) => {
    const edit = edits.get(`${p.page}:${i}`);
    if (edit?.action !== "delete") out.push([p.page, r.t, r.d, r.q, r.u, edit ? edit.value : r.a]);
  });
  const a = el("a");
  a.href = URL.createObjectURL(new Blob(["\ufeff" + out.map((r) => r.map(cell).join(",")).join("\r\n")], { type: "text/csv" }));
  a.download = `${bill.bill}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};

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
    uploads = (await get("api/mode")).upload;
    if (uploads) {
      const full = uploads === "full";
      const b = el("button", "Upload your own");
      b.type = "button"; b.dataset.bill = "upload";
      b.onclick = askForFile;
      $("bills").append(b);
      $("file").accept = full ? ".pdf,.png,.jpg,.jpeg,.webp" : ".png,.jpg,.jpeg,.webp";
      $("file-label").textContent = full ? "Choose a bill: PDF, PNG, JPG or WebP, up to 10 pages" : "Choose a photo or scan of a complete one-page bill: PNG, JPG or WebP";
      $("file-note").textContent = "Use a made-up bill, or one with every personal detail removed. " +
        (full ? "The pages are sent to Claude to be read." : "The image is sent to Groq to be read by a free AI model (Qwen 3.8), not the Claude model used for the bills above. This site does not store it.");
      $("saved").textContent = "The three example bills are saved results. Uploaded bills are read live.";
    }
    await open(list[0].bill);
  } catch (e) {
    $("reason").textContent = `The examples could not be loaded. ${e.message}. Reload the page to try again.`;
  }
})();

// The recorded watcher run.
(async () => {
  let run;
  try { run = await get("watcher.json"); } catch { return; }
  const items = [];
  const events = (n) => run.events.filter((e) => e.after_bills === n).forEach((e) => {
    const words = e.kind === "release" ? `Version ${e.version.slice(1)} released` : e.kind === "rollback" ? "Rolled back" : "Alert";
    items.push(el("li", words, `event ${e.kind}`));
  });
  run.bills.forEach((b, i) => {
    const li = el("li", i + 1, b.review ? "bill review" : "bill");
    li.title = b.reason;
    li.setAttribute("aria-label", `Bill ${i + 1}, version ${b.version.slice(1)}, ${b.review ? "sent to a person" : "accepted"}`);
    items.push(li);
    events(i + 1);
  });
  $("stream").replaceChildren(...items);
  const t = run.incident;
  $("incident").replaceChildren(...[
    ["What changed", t.what_changed], ["Since when", t.since], ["Which bills", t.bill_numbers], ["How it was checked", t.check],
    ["Likely cause", `${t.likely_cause} (suggested by AI)`], ["Action taken", t.action],
  ].map(([k, v]) => { const d = el("div"); d.append(el("dt", k), el("dd", v)); return d; }));
  $("watcher").hidden = false;
})();
