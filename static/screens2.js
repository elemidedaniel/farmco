"use strict";
/* Pre-orders and shifts. */

// ---------------------------------------------------------------- PRE-ORDERS
FC.screens.preorders = function (view) {
  const st = { status: "open" };
  const list = h("div", {});
  const tabs = h("div", { class: "chips" });

  function drawTabs() {
    clear(tabs).append([["open", "Waiting for pickup"], ["collected", "Collected"], ["cancelled", "Cancelled"]].map(([k, t]) =>
      h("button", { class: "chip" + (st.status === k ? " on" : ""), onclick: () => { st.status = k; drawTabs(); load(); } }, t)));
  }

  function cancelDialog(p) {
    const pct = parseFloat((FC.me.preorder_terms.match(/(\d+(?:\.\d+)?)% of your deposit/) || [0, 10])[1]);
    const fee = Math.round(p.deposit_held_kobo * pct / 100), refund = p.deposit_held_kobo - fee;
    const reason = h("input", { placeholder: "Why is it being cancelled?" }), method = select([["cash", "Cash"], ["transfer", "Transfer"], ["pos", "POS"]]);
    modal(`Cancel ${p.number}`, h("div", {}, h("p", {}, p.deposit_held_kobo ? `The customer paid ${naira(p.deposit_held_kobo)} as a deposit. ${pct}% (${naira(fee)}) is kept by the farm as the cancellation fee, and ${naira(refund)} is refunded.` : "No deposit was paid, so nothing is kept or refunded."),
      field("Reason", reason), refund > 0 ? field("Refund paid by", method) : null),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Keep it"), h("button", { class: "btn danger", onclick: async () => {
        const r = await attempt(() => post(`/api/preorders/${p.id}/cancel`, { reason: reason.value, refund_method: method.value }));
        if (r) { close(); toast(`Cancelled. Kept ${naira(r.fee_kobo)}, refunded ${naira(r.refund_kobo)}.`); load(); }
      } }, "Cancel pre-order")]);
  }

  async function load() {
    const pres = await attempt(() => get("/api/preorders?status=" + st.status));
    clear(list);
    if (!pres) return;
    if (!pres.length) list.append(h("p", { class: "muted" }, st.status === "open" ? "No pre-orders waiting." : st.status === "cancelled" ? "Nothing cancelled." : "Nothing collected yet."));
    const rules = FC.me.preorder_terms;
    if (st.status === "open") list.append(h("div", { class: "note" }, rules));
    for (const p of pres) {
      const stateBadge = { waiting: badge("Pickup " + fmtWhen(p.pickup_at), "grey"), ready: badge("Ready · held until " + fmtWhen(p.hold_until), "amber"),
        late: badge(`Late ${p.late_days} day${p.late_days > 1 ? "s" : ""} · fee so far ${naira(p.late_fee_kobo)}`, "red"), collected: badge("Collected", "green"), cancelled: badge("Cancelled", "grey") }[p.state];
      const balance = p.estimated_total_kobo - p.deposit_held_kobo;
      list.append(h("div", { class: "card" },
        h("div", { class: "row" }, h("strong", {}, p.number), h("strong", {}, p.customer.name), h("span", { class: "muted" }, p.customer.phone), h("span", { class: "grow" }), stateBadge),
        h("div", { class: "small", style: "margin:8px 0" }, p.items.map((i) => `${qtyText(i.quantity)} ${i.sale_unit} ${i.product_name}${i.agreed_unit_price_kobo ? ` @ ${naira(i.agreed_unit_price_kobo)}` : ""}`).join(" · ")),
        h("div", { class: "row small" }, h("span", {}, "Estimated total: ", h("strong", {}, naira(p.estimated_total_kobo))),
          p.status === "open" ? h("span", {}, "Deposit held: ", h("strong", {}, naira(p.deposit_held_kobo))) : null,
          p.status === "open" ? h("span", {}, "Balance: ", h("strong", {}, naira(Math.max(balance, 0)))) : null,
          p.note ? h("span", { class: "muted" }, "Note: " + p.note) : null),
        h("div", { class: "row", style: "margin-top:8px" },
          h("button", { class: "btn alt", onclick: () => openReceipt("preorder", p.id) }, "Deposit receipt"),
          p.status === "open" ? h("button", { class: "btn alt", onclick: () => depositDialog(p) }, "Add deposit") : null,
          p.status === "open" ? h("button", { class: "btn", onclick: () => collectDialog(p) }, "Collect…") : null,
          p.status === "open" && isManager() ? h("button", { class: "btn alt", onclick: () => cancelDialog(p) }, "Cancel pre-order") : null,
          p.order_id ? h("button", { class: "btn alt", onclick: () => openReceipt("order", p.order_id) }, "Sale receipt") : null)));
    }
  }

  // ---- new pre-order
  function newDialog() {
    const priced = FC.products.filter((p) => p.active && p.price_per_sale_unit_kobo != null);
    const f = { name: h("input"), phone: h("input", { type: "tel" }), when: h("input", { type: "datetime-local", value: addDays(todayIso(), 1) + "T10:00" }),
      dep: h("input", { type: "number", min: "0", step: "any" }), method: h("select", {}, ["cash", "transfer", "pos"].map((m) => h("option", { value: m }, m))), note: h("input") };
    const rows = [];
    const itemsBox = h("div", {}), est = h("div", { class: "bold", style: "margin:6px 0" });
    const sync = () => {
      const total = rows.reduce((s, r) => { const p = priced.find((x) => x.id === +r.sel.value); const q = parseFloat(r.qty.value) || 0; const unit = r.price.value ? toKobo(r.price.value) : p.price_per_sale_unit_kobo; return s + lineKobo(unit, q); }, 0);
      est.textContent = `Estimated total: ${naira(total)}`;
      return total;
    };
    function addRow() {
      const r = { sel: h("select", { onchange: sync }, priced.map((p) => h("option", { value: p.id }, `${p.name} (${p.sale_unit})`))), qty: h("input", { type: "number", min: "0.001", step: "any", value: "1", oninput: sync }),
        price: h("input", { type: "number", min: "0", step: "any", placeholder: "list price", oninput: sync, title: "Agreed price per unit, in naira. Leave empty for the price on the day." }) };
      r.el = h("div", { class: "item-row" }, r.sel, r.qty, r.price, h("button", { class: "link", onclick: () => { rows.splice(rows.indexOf(r), 1); r.el.remove(); sync(); } }, "✕"));
      rows.push(r); itemsBox.append(r.el); sync();
    }
    addRow();
    modal("New pre-order", h("div", {},
      h("div", { class: "two" }, field("Customer name", f.name), field("Phone number", f.phone)),
      field("Pickup date and time", f.when),
      h("h3", {}, "Items"), h("div", { class: "small muted" }, "Quantity, then an agreed price per unit in naira (leave empty to use the price on the day)."), itemsBox,
      h("button", { class: "link", onclick: addRow }, "+ Add another item"), est,
      h("div", { class: "two" }, field("Deposit collected now (naira)", f.dep), field("Paid by", f.method)),
      field("Note (optional)", f.note), h("div", { class: "note" }, FC.me.preorder_terms)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Close"), h("button", { class: "btn", onclick: async () => {
        const body = { customer_name: f.name.value, customer_phone: f.phone.value, pickup_at: f.when.value,
          items: rows.map((r) => ({ product_id: +r.sel.value, quantity: parseFloat(r.qty.value), agreed_unit_price_kobo: r.price.value ? toKobo(r.price.value) : null })),
          deposit: { amount_kobo: toKobo(f.dep.value || 0), method: f.method.value }, note: f.note.value };
        const pre = await attempt(() => post("/api/preorders", body));
        if (pre) { close(); toast(`Pre-order ${pre.number} saved`); openReceipt("preorder", pre.id); load(); }
      } }, "Save and print deposit receipt")]);
  }

  function depositDialog(p) {
    const amt = h("input", { type: "number", min: "0", step: "any" }), m = h("select", {}, ["cash", "transfer", "pos"].map((x) => h("option", { value: x }, x)));
    modal(`Add deposit · ${p.number}`, h("div", {}, h("p", { class: "muted" }, `Held so far ${naira(p.deposit_held_kobo)} of an estimated ${naira(p.estimated_total_kobo)}.`), field("Amount (naira)", amt), field("Paid by", m)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Close"), h("button", { class: "btn", onclick: async () => {
        const r = await attempt(() => post(`/api/preorders/${p.id}/deposits`, { amount_kobo: toKobo(amt.value || 0), method: m.value }));
        if (r) { close(); toast("Deposit added."); openReceipt("preorder", p.id); load(); }
      } }, "Add deposit")]);
  }

  // ---- collect
  async function collectDialog(p) {
    const qty = {}; // item id -> quantity
    const waive = { on: false, reason: "" };
    let quote = null;
    const body = h("div", {});
    let closeIt = () => {};
    const pay = paymentWidget(() => (quote ? Math.max(quote.balance_kobo, 0) : 0), () => drawConfirm());
    const confirm = h("div", {});
    async function requote() {
      const q = await attempt(() => post(`/api/preorders/${p.id}/quote`, { items: Object.entries(qty).map(([id, v]) => ({ item_id: +id, quantity: v })), waive_late_fee: waive.on }));
      if (!q) return;
      quote = q; draw();
    }
    function draw() {
      clear(body);
      body.append(h("div", { class: "row" }, h("strong", {}, p.customer.name), h("span", { class: "muted" }, p.customer.phone)),
        h("p", { class: "small muted" }, "Enter the final weight or quantity. The final amount is worked out from it."),
        quote.lines.map((l) => h("div", { class: "cart-line", style: "grid-template-columns:1fr 100px 100px" }, h("div", {}, l.product_name, h("div", { class: "small muted" }, `${naira(l.unit_price_kobo)} per ${l.unit}`)),
          h("input", { type: "number", step: "any", min: "0.001", value: l.quantity, "aria-label": "Final quantity of " + l.product_name, onchange: (e) => { const v = parseFloat(e.target.value); if (v > 0) { qty[l.item_id] = v; requote(); } } }),
          h("div", { class: "right bold" }, naira(l.line_total_kobo)))),
        quote.late_days > 0 ? h("div", { class: "note red" }, `Collected ${quote.late_days} day${quote.late_days > 1 ? "s" : ""} after the hold ended: late fee ${naira(quote.late_fee_kobo)}.`,
          isManager() ? h("div", {}, h("label", { style: "display:flex;gap:6px;align-items:center;margin:6px 0" }, h("input", { type: "checkbox", checked: waive.on, onchange: (e) => { waive.on = e.target.checked; requote(); } }), "Waive the late fee"),
            waive.on ? h("input", { placeholder: "Reason for waiving", value: waive.reason, style: "width:100%", oninput: (e) => (waive.reason = e.target.value) }) : null)
            : h("div", { class: "small" }, "Only the manager or the owner can waive this fee.")) : null,
        h("table", {}, h("tr", {}, h("td", {}, "Items"), h("td", { class: "n" }, naira(quote.subtotal_kobo))),
          quote.late_fee_charged_kobo ? h("tr", {}, h("td", {}, "Late fee"), h("td", { class: "n" }, naira(quote.late_fee_charged_kobo))) : null,
          h("tr", {}, h("td", { class: "bold" }, "Total"), h("td", { class: "n bold" }, naira(quote.total_kobo))),
          h("tr", {}, h("td", {}, "Deposit already paid"), h("td", { class: "n" }, "-" + naira(quote.deposit_held_kobo))),
          h("tr", {}, h("td", { class: "bold" }, "Balance to pay now"), h("td", { class: "n bold" }, naira(Math.max(quote.balance_kobo, 0))))),
        quote.balance_kobo < 0 ? h("div", { class: "note red" }, "The deposit is more than the final total. Ask the manager to adjust the items.") : null,
        pay.el, confirm);
      pay.redraw(); drawConfirm();
    }
    function drawConfirm() {
      clear(confirm);
      const ok = quote && quote.balance_kobo >= 0 && pay.ready();
      confirm.append(h("div", { class: "actions" }, h("button", { class: "btn alt", onclick: () => closeIt() }, "Close"),
        h("button", { class: "btn", disabled: !ok, onclick: async () => {
          const r = await attempt(() => post(`/api/preorders/${p.id}/collect`, { items: Object.entries(qty).map(([id, v]) => ({ item_id: +id, quantity: v })), payments: quote.balance_kobo > 0 ? pay.payments() : [], waive_late_fee: waive.on, waive_reason: waive.reason }));
          if (r) { closeIt(); toast(`Collected · ${r.number}`); openReceipt("order", r.id); load(); }
        } }, "Complete pickup")));
    }
    closeIt = modal(`Collect ${p.number}`, body);
    clear(body).append(h("p", { class: "muted" }, "Working out the amount…"));
    await requote();
  }

  view.append(h("div", { class: "row" }, h("h1", { class: "grow" }, "Pre-orders"), h("button", { class: "btn", onclick: newDialog }, "+ New pre-order")), tabs, list);
  drawTabs(); load();
};

// ---------------------------------------------------------------- SHIFT
FC.screens.shift = function (view) {
  const box = h("div", {}), history = h("div", {});
  const methods = ["cash", "transfer", "pos"];

  async function load() {
    const s = await attempt(() => get("/api/shifts/current"));
    clear(box);
    if (!s) return;
    const counted = h("input", { type: "number", min: "0", step: "any", style: "width:160px" });
    const diff = h("span", { class: "bold" });
    counted.addEventListener("input", () => { const v = toKobo(counted.value || 0) - s.expected_cash_kobo; diff.textContent = counted.value === "" ? "" : v === 0 ? "Exact" : v > 0 ? `Over by ${naira(v)}` : `Short by ${naira(-v)}`; });
    const note = h("input", { placeholder: "Note (optional)", style: "width:100%" });
    box.append(h("div", { class: "card" }, h("h2", {}, `Your shift · opened ${fmtWhen(s.opened_at)}`),
      h("div", { class: "kpis" }, h("div", { class: "kpi" }, h("div", { class: "v" }, s.orders), h("div", { class: "l" }, "sales")), h("div", { class: "kpi" }, h("div", { class: "v" }, naira(s.sales_kobo)), h("div", { class: "l" }, "sales value"))),
      h("table", {}, h("tr", {}, h("th", {}, "Money received"), h("th", { class: "n" }, "Sales"), h("th", { class: "n" }, "Deposits"), h("th", { class: "n" }, "Total")),
        methods.map((m) => h("tr", {}, h("td", {}, m.toUpperCase()), h("td", { class: "n" }, naira(s.payments_kobo[m])), h("td", { class: "n" }, naira(s.deposits_taken_kobo[m])), h("td", { class: "n bold" }, naira(s.money_in_kobo[m]))))),
      h("p", {}, "Cash that should be in the drawer: ", h("strong", {}, naira(s.expected_cash_kobo)), s.opening_cash_kobo ? ` (including ${naira(s.opening_cash_kobo)} at the start)` : ""),
      h("h3", {}, "Hand over"), h("div", { class: "row" }, h("label", { style: "margin:0" }, "Cash counted (naira)"), counted, diff), h("div", { style: "margin:8px 0" }, note),
      h("button", { class: "btn", onclick: async () => {
        if (counted.value === "") { toast("Count the cash in the drawer and enter it.", true); return; }
        const r = await attempt(() => post("/api/shifts/close", { counted_cash_kobo: toKobo(counted.value), note: note.value }));
        if (r) { toast(r.variance_kobo === 0 ? "Shift closed. The cash is exact." : `Shift closed. ${r.variance_kobo > 0 ? "Over" : "Short"} by ${naira(Math.abs(r.variance_kobo))}.`); load(); loadHistory(); }
      } }, "Close shift")));
  }

  async function loadHistory() {
    if (!isManager()) return;
    const shifts = await attempt(() => get("/api/shifts"));
    clear(history);
    if (!shifts) return;
    history.append(h("div", { class: "card scroll" }, h("h2", {}, "All shifts"), h("table", {},
      h("tr", {}, ["Cashier", "Opened", "Closed", "Sales", "Value", "Expected cash", "Counted", "Difference"].map((t, i) => h("th", { class: i > 2 ? "n" : "" }, t))),
      shifts.map((s) => h("tr", {}, h("td", {}, s.cashier), h("td", {}, fmtWhen(s.opened_at)), h("td", {}, s.closed_at ? fmtWhen(s.closed_at) : badge("open", "amber")),
        h("td", { class: "n" }, s.orders), h("td", { class: "n" }, naira(s.sales_kobo)), h("td", { class: "n" }, naira(s.expected_cash_kobo)), h("td", { class: "n" }, s.counted_cash_kobo == null ? "–" : naira(s.counted_cash_kobo)),
        h("td", { class: "n bold" }, s.variance_kobo == null ? "–" : s.variance_kobo === 0 ? "Exact" : naira(s.variance_kobo)))))));
  }

  view.append(h("h1", {}, "Shift and handover"), box, history);
  load(); loadHistory();
};
