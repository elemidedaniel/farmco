"use strict";
/* FarmCo counter app. Plain JavaScript, no build step. Everything shown is built with textContent (never innerHTML). */
const FC = { me: null, products: [], screens: {}, current: null };

// Let append() take arrays, nulls and plain text, so lists of elements can be added in one call.
const _nativeAppend = Element.prototype.append;
Element.prototype.append = function (...nodes) {
  const flat = nodes.flat(9).filter((n) => n != null && n !== false).map((n) => (n.nodeType ? n : document.createTextNode(String(n))));
  return _nativeAppend.apply(this, flat);
};

// ---------------------------------------------------------------- helpers
const h = (tag, attrs, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value" || k === "checked" || k === "disabled" || k === "selected") e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat(9)) {
    if (c == null || c === false) continue;
    e.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return e;
};
const $ = (s, r = document) => r.querySelector(s);
const clear = (e) => { e.replaceChildren(); return e; };
const naira = (k) => {
  if (k == null) return "–";
  const neg = k < 0, a = Math.abs(k), whole = Math.floor(a / 100), rem = a % 100;
  const t = "₦" + whole.toLocaleString("en-NG") + (rem ? "." + String(rem).padStart(2, "0") : "");
  return neg ? "-" + t : t;
};
const toKobo = (v) => Math.round(parseFloat(String(v).replace(/,/g, "")) * 100);
const qtyText = (q) => String(Math.round(q * 1000) / 1000);
const lineKobo = (unitPrice, qty) => Math.floor((unitPrice * Math.round(qty * 1000) + 500) / 1000);
const fmtWhen = (iso) => {
  if (!iso) return "";
  const [d, t] = iso.split("T");
  const [y, m, day] = d.split("-").map(Number);
  const mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][m - 1];
  return `${day} ${mon}${t ? ", " + t.slice(0, 5) : ""}`;
};
const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const addDays = (iso, n) => { const [y, m, d] = iso.split("-").map(Number); const t = new Date(y, m - 1, d + n); return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`; };
const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => { const r = (Math.random() * 16) | 0; return (c === "x" ? r : (r & 3) | 8).toString(16); }));
const isManager = () => FC.me && (FC.me.role === "manager" || FC.me.role === "owner");

let toastTimer;
function toast(msg, isErr) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "show" + (isErr ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = ""), isErr ? 5000 : 2600);
}

async function api(method, url, body) {
  let res;
  try {
    res = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined, credentials: "same-origin" });
  } catch (e) {
    throw new Error("Cannot reach the FarmCo server. Is the shop computer's FarmCo window still open?");
  }
  if (res.status === 401 && FC.me) { FC.me = null; showAuth(); throw new Error("Please sign in again."); }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (e) { /* not json */ }
  if (!res.ok) throw new Error((data && data.detail) || `Something went wrong (${res.status}).`);
  return data;
}
const get = (u) => api("GET", u), post = (u, b) => api("POST", u, b || {}), put = (u, b) => api("PUT", u, b), del = (u) => api("DELETE", u), patch = (u, b) => api("PATCH", u, b);
const attempt = async (fn) => { try { return await fn(); } catch (e) { toast(e.message, true); return undefined; } };

function modal(title, body, actions) {
  const root = $("#modal-root");
  const close = () => clear(root);
  const box = h("div", { class: "modal" }, h("h2", {}, title), body, actions ? h("div", { class: "actions" }, actions(close)) : null);
  const back = h("div", { class: "back", onmousedown: (e) => { if (e.target === back) close(); } }, box);
  clear(root).append(back);
  return close;
}
const field = (label, input) => h("div", { class: "field" }, h("label", {}, label), input);
const badge = (text, kind) => h("span", { class: "badge b-" + kind }, text);
function openReceipt(kind, id, print = true) { window.open(`/receipt/${kind}/${id}${print ? "?print=1" : ""}`, "_blank", "width=420,height=640"); }

// ---------------------------------------------------------------- payments widget (used by sales and pre-order pickup)
function paymentWidget(getTotal, onChange, getCustomer) {
  const st = { method: "cash", split: false, amounts: { cash: "", transfer: "", pos: "" }, tendered: "" };
  const canCredit = () => { const c = getCustomer && getCustomer(); return !!(c && c.credit_limit_kobo > 0); };
  const root = h("div", {});
  const methods = ["cash", "transfer", "pos"];
  const label = { cash: "Cash", transfer: "Transfer", pos: "POS" };
  const splitSum = () => methods.reduce((s, m) => s + (st.amounts[m] ? toKobo(st.amounts[m]) || 0 : 0), 0);
  function draw() {
    const total = getTotal();
    clear(root);
    if (total <= 0) { root.append(h("div", { class: "muted small" }, "Nothing to pay.")); return; }
    root.append(h("div", { class: "row" }, h("strong", {}, "Payment"), h("span", { class: "grow" }),
      h("label", { class: "small", style: "margin:0;display:flex;gap:6px;align-items:center" },
        h("input", { type: "checkbox", checked: st.split, onchange: (e) => { st.split = e.target.checked; draw(); onChange && onChange(); } }), "Split payment")));
    if (!st.split) {
      root.append(h("div", { class: "pay" }, [...methods, ...(canCredit() ? ["credit"] : [])].map((m) => h("button", { type: "button", class: st.method === m ? "on" : "", onclick: () => { st.method = m; draw(); onChange && onChange(); } }, m === "credit" ? "Pay later" : label[m]))));
      if (st.method === "credit") { const c = getCustomer(), room = c.credit_limit_kobo - (c.owing_kobo || 0); root.append(h("div", { class: "note" }, `${c.name} pays later. Owes ${naira(c.owing_kobo || 0)} now; credit limit ${naira(c.credit_limit_kobo)} (room for ${naira(Math.max(room, 0))}). Use Split payment to take a part now.`)); }
      if (st.method === "cash") {
        const change = st.tendered ? toKobo(st.tendered) - total : null;
        root.append(h("div", { class: "row" }, h("label", { style: "margin:0" }, "Cash received"),
          h("input", { type: "number", min: "0", step: "any", value: st.tendered, style: "width:130px", oninput: (e) => { st.tendered = e.target.value; const v = st.tendered ? toKobo(st.tendered) - total : null; $(".change", root).textContent = v == null ? "" : v >= 0 ? `Change: ${naira(v)}` : `Short by ${naira(-v)}`; } }),
          h("span", { class: "change bold" }, change == null ? "" : change >= 0 ? `Change: ${naira(change)}` : `Short by ${naira(-change)}`)));
      }
    } else {
      root.append(h("div", { class: "split" }, methods.map((m) => h("div", {}, h("span", {}, label[m]),
        h("input", { type: "number", min: "0", step: "any", placeholder: "0", value: st.amounts[m], oninput: (e) => { st.amounts[m] = e.target.value; const r = $(".left", root); const left = total - splitSum(); r.textContent = left === 0 ? "Paid in full" : left > 0 ? `Still to pay: ${naira(left)}` : `Over by ${naira(-left)}`; onChange && onChange(); } })))),
        h("div", { class: "left bold small" }, `Still to pay: ${naira(total - splitSum())}`));
    }
  }
  draw();
  return {
    el: root,
    redraw: draw,
    reset() { st.method = "cash"; st.split = false; st.amounts = { cash: "", transfer: "", pos: "" }; st.tendered = ""; draw(); },
    payments() {
      const total = getTotal();
      if (total <= 0) return [];
      if (!st.split) return st.method === "credit" ? [] : [{ method: st.method, amount_kobo: total }];
      return methods.filter((m) => st.amounts[m] && toKobo(st.amounts[m]) > 0).map((m) => ({ method: m, amount_kobo: toKobo(st.amounts[m]) }));
    },
    ready() {
      const total = getTotal();
      if (total <= 0) return true;
      const sum = this.payments().reduce((s, p) => s + p.amount_kobo, 0);
      if (st.method === "credit" && !st.split) return canCredit();
      if (st.split && canCredit()) return sum <= total;
      return sum === total;
    },
  };
}

// ---------------------------------------------------------------- auth screens
function authShell(title, ...kids) {
  $("#top").hidden = true;
  clear($("#view")).append(h("div", { class: "auth card" }, h("h1", {}, title), ...kids));
}

async function showAuth() {
  $("#top").hidden = true;
  const st = await get("/api/setup/status");
  document.title = st.business_name || "FarmCo";
  if (st.needs_setup) return showSetup();
  const user = h("input", { autocomplete: "username", autofocus: true });
  const pin = h("input", { type: "password", autocomplete: "current-password" });
  const go = async () => {
    const me = await attempt(() => post("/api/auth/login", { username: user.value, pin: pin.value }));
    if (me) start();
  };
  pin.addEventListener("keydown", (e) => e.key === "Enter" && go());
  authShell(st.business_name || "FarmCo", h("p", { class: "muted" }, "Sign in to start selling."),
    field("Username", user), field("PIN", pin), h("p", {}, h("button", { class: "btn big", onclick: go }, "Sign in")));
  user.focus();
}

function showSetup() {
  const f = { business_name: h("input", { value: "FarmCo" }), full_name: h("input"), username: h("input"), pin: h("input", { type: "password", autocomplete: "new-password" }), setup_code: h("input", { autocomplete: "off", placeholder: "XXXX-XXXX" }) };
  authShell("Set up FarmCo", h("p", { class: "muted" }, "First time only. This creates the owner account. For safety, FarmCo prints a one-time setup code in the window where it was started (the black window). Type it here so nobody else on the network can claim the farm."),
    field("Setup code (from the black window)", f.setup_code),
    field("Farm name", f.business_name), field("Owner's full name", f.full_name), field("Owner's username (letters and numbers)", f.username), field("Owner's PIN or password (10+ characters, not easy to guess, e.g. three words)", f.pin),
    h("p", {}, h("button", { class: "btn big", onclick: async () => {
      const me = await attempt(() => post("/api/setup", { business_name: f.business_name.value, full_name: f.full_name.value, username: f.username.value, pin: f.pin.value, setup_code: f.setup_code.value }));
      if (me) start();
    } }, "Create owner and start")));
}

// ---------------------------------------------------------------- shell and navigation
const NAV = [
  ["sell", "Sell", () => true], ["orders", "Transactions", () => true], ["shift", "Shift", () => !isManager()], ["herd", "Herd", () => true],
  ["reports", "Reports", isManager], ["insights", "Insights", isManager], ["stock", "Stock", isManager], ["costs", "Costs", isManager], ["prices", "Prices", isManager], ["settings", "Settings", isManager],
];

function changePinDialog(forced) {
  const cur = h("input", { type: "password", autocomplete: "current-password" }), nw = h("input", { type: "password", autocomplete: "new-password" }), again = h("input", { type: "password", autocomplete: "new-password" });
  const need = { cashier: 6, manager: 8, owner: 10 }[FC.me.role] || 6;
  return new Promise((resolve) => modal(forced ? "Choose your own PIN" : "Change my PIN", h("div", {},
    h("p", { class: "muted small" }, (forced ? "You signed in with a one-time code. Choose a PIN only you know. " : "") + `At least ${need} characters. Not something easy like 1234 or your name.`),
    field(forced ? "One-time code" : "Current PIN", cur), field("New PIN", nw), field("New PIN again", again)),
  (close) => [forced ? null : h("button", { class: "btn alt", onclick: () => { close(); resolve(false); } }, "Cancel"),
    h("button", { class: "btn", onclick: async () => {
      if (nw.value !== again.value) return toast("The two new PINs are not the same.", true);
      const r = await attempt(() => post("/api/auth/change-pin", { current: cur.value, new: nw.value }));
      if (r) { toast("PIN changed."); close(); resolve(true); }
    } }, "Save new PIN")]));
}

async function start() {
  FC.me = await get("/api/auth/me");
  if (FC.me.must_change) { await changePinDialog(true); FC.me = await get("/api/auth/me"); }
  document.title = FC.me.business_name;
  $("#brand").textContent = FC.me.business_name;
  $("#who").textContent = `${FC.me.full_name} (${FC.me.role})`;
  $("#top").hidden = false;
  await loadProducts();
  drawNav();
  go(FC.current && FC.screens[FC.current] ? FC.current : isManager() ? "reports" : "sell");
  if (isManager()) refreshAlertBadge();
}

async function loadProducts() { FC.products = await get("/api/products"); }

function drawNav() {
  const nav = clear($("#nav"));
  for (const [id, label, ok] of NAV) {
    if (!ok()) continue;
    nav.append(h("button", { "data-id": id, class: FC.current === id ? "on" : "", onclick: () => go(id) }, label, id === "reports" ? h("span", { class: "dot", id: "alert-dot", hidden: true }) : null));
  }
}

async function refreshAlertBadge() {
  const alerts = await attempt(() => get("/api/alerts"));
  const dot = $("#alert-dot");
  if (dot && alerts) { dot.hidden = alerts.length === 0; dot.textContent = alerts.length; }
}

function go(id) {
  if (id === "payables") { id = "orders"; FC.txTab = "payables"; }
  if (id === "preorders") { id = "orders"; FC.txTab = "pre"; }
  FC.current = id === "owing" ? "orders" : id;
  if (id === "owing") FC.txTab = "owing";
  for (const b of document.querySelectorAll("#nav button")) b.className = b.dataset.id === (id === "owing" ? "orders" : id) ? "on" : "";
  const view = clear($("#view"));
  FC.screens[id === "owing" ? "orders" : id](view);
}

$("#who").style.cursor = "pointer"; $("#who").title = "Change my PIN"; $("#who").addEventListener("click", () => FC.me && changePinDialog(false));
$("#logout").addEventListener("click", async () => { await attempt(() => post("/api/auth/logout")); FC.me = null; FC.current = null; showAuth(); });

// ---------------------------------------------------------------- SELL
FC.cart = { lines: [], customer: null, standing: null, uuid: uuid(), category: "all", note: "" };
FC.animalsFor = {};

FC.screens.sell = function (view) {
  const cart = FC.cart;
  const grid = h("div", { class: "grid" });
  const chips = h("div", { class: "chips" });
  const cartBox = h("div", { class: "card" });
  // price = the set price per kg x the weight on the scale
  const animalOf = (l) => (l.product.category === "livestock" && l.animal ? (FC.animalsFor[l.product.id] || []).find((x) => x.id === l.animal) : null);
  const lineTotal = (l) => lineKobo(l.product.price_per_sale_unit_kobo, l.qty);
  const total = () => cart.lines.reduce((s, l) => s + lineTotal(l), 0);
  const pay = paymentWidget(total, () => drawFooter(), () => cart.customer);
  const footer = h("div", {});
  const standingBanner = h("div", {});
  async function loadStanding() {
    const due = ((await attempt(() => get("/api/standing-orders/due"))) || []).filter((s) => !s.filled_today);
    clear(standingBanner);
    due.forEach((s) => standingBanner.append(h("div", { class: "note" }, h("strong", {}, `Regular order today: ${s.name}`), ` (${s.customer.name}, about ${naira(s.estimated_total_kobo)}) `,
      h("button", { class: "btn alt", onclick: () => {
        cart.lines = []; cart.standing = s; cart.customer = s.customer;
        s.items.forEach((i) => { const p = FC.products.find((x) => x.id === i.product_id); if (p) cart.lines.push({ product: p, qty: i.quantity, animal: null }); });
        pay.reset(); drawCart(); toast("Loaded. Check the quantities and take payment.");
      } }, "Load into order"))));
  }
  const cats = ["all", ...new Set(FC.products.filter((p) => p.active).map((p) => p.category))];

  function drawChips() {
    clear(chips).append(cats.map((c) => h("button", { class: "chip" + (cart.category === c ? " on" : ""), onclick: () => { cart.category = c; drawChips(); drawGrid(); } }, c === "all" ? "All" : c[0].toUpperCase() + c.slice(1))));
  }
  function drawGrid() {
    clear(grid).append(FC.products.filter((p) => p.active && (cart.category === "all" || p.category === cart.category)).map((p) => {
      const priced = p.price_per_sale_unit_kobo != null;
      return h("button", { class: "prod" + (priced ? "" : " off"), disabled: !priced, onclick: () => add(p) },
        h("div", { class: "n" }, p.name), h("div", { class: "p" }, priced ? `${naira(p.price_per_sale_unit_kobo)} / ${p.sale_unit}` : "No price yet"),
        p.base_per_sale_unit > 1 && priced ? h("div", { class: "u" }, `${naira(p.price_per_base_kobo)} per ${p.base_unit} × ${p.base_per_sale_unit}`) : null);
    }));
  }
  function add(p) {
    const ex = cart.lines.find((l) => l.product.id === p.id);
    if (ex && p.category !== "livestock") ex.qty += 1; else cart.lines.push({ product: p, qty: 1, animal: null });
    if (p.category === "livestock" && !FC.animalsFor[p.id]) loadAnimals(p.id);
    drawCart();
    const last = $(`[data-line="${p.id}"] input`, cartBox);
    if (last && p.allow_fraction) { last.focus(); last.select(); }
  }
  async function loadAnimals(pid) {
    FC.animalsFor[pid] = (await attempt(() => get("/api/animals/available?product_id=" + pid))) || [];
    drawCart();
  }
  function animalPicker(l) {
    const p = l.product;
    if (p.category !== "livestock") return null;
    const list = FC.animalsFor[p.id] || [];
    if (!list.length) return h("div", { class: "note", style: "grid-column:1/-1" }, `No ${p.name.toLowerCase()} is for sale. A manager must register the animal, or put it up for sale, before it can be sold.`);
    const cur = list.find((x) => x.id === l.animal);
    const sel = h("select", { "aria-label": "Animal tag", onchange: (e) => {
      l.animal = e.target.value ? +e.target.value : null;
      const a = list.find((x) => x.id === l.animal);
      l.qty = a && a.latest_weight ? a.latest_weight : 0;
      l.weighed = false;
      drawCart();
    } }, h("option", { value: "" }, "Which animal? (tag)"), list.filter((a) => a.id === l.animal || !cart.lines.some((o) => o !== l && o.animal === a.id))
      .map((a) => h("option", { value: a.id, selected: a.id === l.animal }, a.tag + (a.latest_weight ? ` · ${qtyText(a.latest_weight)} kg` : ""))));
    return h("div", { style: "grid-column:1/-1" }, sel,
      cur ? h("div", { class: "small muted" }, `${cur.sex === "male" ? "Male" : "Female"}${cur.age ? ", " + cur.age : ""}. Last weekly weight ${cur.latest_weight ? qtyText(cur.latest_weight) + " kg" : "none"}. Weigh it now and type the weight above: the price follows the weight at sale.`) : h("div", { class: "small muted" }, "Pick the animal by its ear tag, then enter its weight from the scale."));
  }
  function drawCart() {
    clear(cartBox);
    cartBox.append(h("h2", {}, "Order"), standingBanner);
    if (!cart.lines.length) cartBox.append(h("p", { class: "muted" }, "Tap a product to add it."));
    for (const l of cart.lines) {
      const p = l.product;
      cartBox.append(h("div", { class: "cart-line", "data-line": p.id },
        h("div", {}, h("div", { class: "bold" }, p.name, p.category === "livestock" && l.animal ? ` · ${((FC.animalsFor[p.id] || []).find((x) => x.id === l.animal) || {}).tag || ""}` : ""), h("div", { class: "small muted" }, `${naira(p.price_per_sale_unit_kobo)} per ${p.sale_unit}${p.category === "livestock" ? ` × the kg on the scale = ${naira(lineTotal(l))}` : ""}`)),
        h("input", { type: "number", min: p.allow_fraction ? "0.001" : "1", step: p.allow_fraction ? "0.1" : "1", value: l.qty, "aria-label": `Quantity of ${p.name} in ${p.sale_unit}`,
          onchange: (e) => { const v = parseFloat(e.target.value); if (!(v > 0) || (!p.allow_fraction && v % 1)) { toast(`${p.name} is sold in whole ${p.sale_unit}s.`, true); e.target.value = l.qty; return; } 
            if (p.category === "livestock") { const an = (FC.animalsFor[p.id] || []).find((x) => x.id === l.animal); if (an && an.latest_weight && Math.abs(v - an.latest_weight) / an.latest_weight > 0.3 && !confirm(`${v} kg is very different from its last weight (${qtyText(an.latest_weight)} kg). Is that right?`)) { e.target.value = l.qty; return; } }
            l.qty = v; drawCart(); } }),
        h("div", { class: "right bold" }, naira(lineTotal(l))),
        h("button", { class: "link", title: "Remove", onclick: () => { cart.lines = cart.lines.filter((x) => x !== l); drawCart(); } }, "✕"), animalPicker(l)));
    }
    cartBox.append(h("div", { class: "total" }, h("span", {}, "Total"), h("span", {}, naira(total()))), pay.el, footer);
    pay.redraw();
    drawFooter();
  }
  function drawFooter() {
    clear(footer);
    const custIn = h("input", { placeholder: "Customer name or phone (needed to sell on credit)", value: cart.customer ? cart.customer.name : "", style: "width:100%", oninput: async (e) => {
      if (cart.customer) { cart.customer = null; pay.redraw(); }
      const q = e.target.value.trim();
      const list = $(".cust-list", footer);
      clear(list);
      if (q.length < 2) return;
      const found = await attempt(() => get("/api/customers?q=" + encodeURIComponent(q)));
      (found || []).forEach((c) => list.append(h("div", {}, h("button", { class: "link", onclick: () => { cart.customer = c; custIn.value = c.name; clear(list); pay.redraw(); drawFooter(); } }, `${c.name} ${c.phone}${c.owing_kobo ? " · owes " + naira(c.owing_kobo) : ""}${c.credit_limit_kobo ? " · credit OK" : ""}`))));
    } });
    footer.append(h("div", { style: "margin-top:10px" }, custIn, h("div", { class: "cust-list small" })),
      h("div", { style: "margin-top:10px" }, h("button", { class: "btn big", disabled: !cart.lines.length || !pay.ready() || cart.lines.some((l) => l.product.category === "livestock" && (!l.animal || !(l.qty > 0))), onclick: submit },
        cart.lines.length ? (pay.ready() ? (pay.payments().reduce((a, p) => a + p.amount_kobo, 0) < total() ? `Complete sale · ${naira(total())} (${naira(total() - pay.payments().reduce((a, p) => a + p.amount_kobo, 0))} on credit)` : `Complete sale · ${naira(total())}`) : "Payments must add up to the total") : "Add items first")),
      cart.lines.length ? h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "link", onclick: () => { cart.lines = []; cart.customer = null; cart.standing = null; cart.uuid = uuid(); pay.reset(); drawCart(); } }, "Clear order")) : null);
  }
  async function submit() {
    const btn = $("button.big", footer);
    btn.disabled = true;
    const order = await attempt(() => post("/api/orders", { uuid: cart.uuid, customer_id: cart.customer ? cart.customer.id : null,
      items: cart.lines.map((l) => ({ product_id: l.product.id, quantity: l.qty, animal_id: l.animal || null })), payments: pay.payments(), standing_order_id: cart.standing ? cart.standing.id : null }));
    if (!order) { btn.disabled = false; return; }
    toast(`Sale ${order.number} saved · ${naira(order.total_kobo)}`);
    openReceipt("order", order.id);
    cart.lines = []; cart.customer = null; cart.standing = null; cart.uuid = uuid(); pay.reset();
    FC.animalsFor = {};
    loadStanding();
    drawCart();
  }

  view.append(h("div", { class: "sell" }, h("div", {}, chips, grid), cartBox));
  drawChips(); drawGrid(); drawCart(); loadStanding();
};

// ---------------------------------------------------------------- ORDERS
FC.sub = {};
FC.sub.sales = function (view) {
  const day = { v: todayIso() };
  const list = h("div", {});
  async function load() {
    const orders = await attempt(() => get("/api/orders?day=" + day.v));
    clear(list);
    if (!orders) return;
    const live = orders.filter((o) => o.status === "completed");
    list.append(h("p", { class: "muted" }, `${live.length} sales · ${naira(live.reduce((s, o) => s + o.total_kobo, 0))}${orders.length > live.length ? ` · ${orders.length - live.length} void` : ""}`));
    if (!orders.length) list.append(h("p", { class: "muted" }, "No orders yet."));
    for (const o of orders) {
      const detail = h("div", { hidden: true, class: "small" });
      list.append(h("div", { class: "card" },
        h("div", { class: "row", style: "cursor:pointer", onclick: () => (detail.hidden = !detail.hidden) },
          h("strong", {}, o.number), h("span", { class: "muted" }, fmtWhen(o.created_at)), o.status === "void" ? badge("VOID", "red") : null, o.owing_kobo ? badge("Owing " + naira(o.owing_kobo), "red") : null, o.channel === "preorder" ? badge("Pre-order", "blue") : null,
          h("span", { class: "grow" }), h("span", {}, o.cashier), h("strong", {}, naira(o.total_kobo))),
        detail));
      detail.append(h("table", {}, o.items.map((i) => h("tr", {}, h("td", {}, i.product_name), h("td", { class: "n" }, `${qtyText(i.quantity)} ${i.sale_unit}`), h("td", { class: "n" }, naira(i.line_total_kobo)))),
        o.late_fee_kobo ? h("tr", {}, h("td", {}, "Late pickup fee"), h("td", {}), h("td", { class: "n" }, naira(o.late_fee_kobo))) : null),
        h("p", { class: "muted" }, "Paid: " + (o.payments.map((p) => `${p.method} ${naira(p.amount_kobo)}`).join(", ") || "nothing yet") + (o.customer ? ` · Customer: ${o.customer.name}` : "")),
        o.owing_kobo ? h("div", { class: "note" }, `Still owing: ${naira(o.owing_kobo)}. Take the payment under Transactions > Owing.`) : null,
        h("div", { class: "row" }, h("button", { class: "btn alt", onclick: () => openReceipt("order", o.id) }, "Print receipt"),
          o.status === "completed" && o.channel !== "preorder" ? h("button", { class: "btn alt", onclick: () => voidDialog(o) }, "Void…") : null));
    }
  }
  function voidDialog(o) {
    const reason = h("input", { placeholder: "Why is this being voided?" });
    const au = h("input", { placeholder: "Manager's username" }), ap = h("input", { type: "password", placeholder: "Manager's PIN" });
    modal(`Void ${o.number}`, h("div", {}, h("p", { class: "muted" }, "A void keeps the record but removes the sale from the totals. " + (isManager() ? "" : "A manager or the owner must approve it.")),
      field("Reason", reason), isManager() ? null : h("div", { class: "two" }, field("Approver username", au), field("Approver PIN", ap))),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Keep the sale"), h("button", { class: "btn danger", onclick: async () => {
        const r = await attempt(() => post(`/api/orders/${o.id}/void`, { reason: reason.value, approver_username: au.value || null, approver_pin: ap.value || null }));
        if (r) { close(); toast("Sale voided."); load(); }
      } }, "Void sale")]);
  }
  const header = h("div", { class: "row" }, h("h2", { class: "grow" }, "Sales"));
  if (isManager()) header.append(h("input", { type: "date", value: day.v, onchange: (e) => { day.v = e.target.value || todayIso(); load(); } }));
  else header.append(h("span", { class: "muted" }, "Your sales today"));
  view.append(header, list);
  load();
};

document.addEventListener("DOMContentLoaded", async () => {
  let signedIn = false;
  try { signedIn = (await get("/api/auth/status")).signed_in; } catch (e) { /* server unreachable: the login screen explains */ }
  if (signedIn) start(); else showAuth();
});
