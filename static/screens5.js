"use strict";
/* Phase 2: Insights (profit and loss, price changes, egg sizes, pre-order outcomes, customers, events, standing orders). Manager and owner only. */

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const sign = (n) => (n > 0 ? "+" : "") + n;

FC.screens.insights = function (view) {
  tabsView(view, "Insights", [["money", "Profit and loss", insMoney], ["prices", "Price changes", insPrices], ["mix", "Product mix", insMix], ["customers", "Customers and pre-orders", insCustomers],
    ["events", "Events", insEvents], ["standing", "Standing orders", insStanding]]);
};

function withRange(body, draw) {
  const st = { days: 30 }, box = h("div", {});
  const sel = select([[30, "Last 30 days"], [90, "Last 90 days"], [365, "Last 12 months"]], 30);
  sel.addEventListener("change", () => { st.days = +sel.value; go(); });
  const go = async () => { clear(box).append(h("p", { class: "muted" }, "Loading…")); const q = `from=${addDays(todayIso(), -(st.days - 1))}&to=${todayIso()}`; const out = await draw(q); clear(box); if (out) box.append(out); };
  body.append(h("div", { class: "row" }, h("span", { class: "grow" }), sel), box);
  go();
}

function insMoney(body) {
  withRange(body, async (q) => {
    const p = await attempt(() => get(`/api/insights/pnl?${q}`));
    if (!p) return null;
    const cash = p.cash_result_kobo;
    return h("div", {},
      h("div", { class: "kpis" }, kpi("Money in (sales + late fees)", naira(p.income_kobo)), kpi("Costs of the period", naira(p.expenses_kobo), "big purchases counted only for the days they cover"),
        kpi("Cash result", naira(cash), cash >= 0 ? "money in minus money spent" : "spent more than came in"),
        kpi("Profit on what was sold", p.margin_gross_profit_kobo == null ? "Set costs" : naira(p.margin_gross_profit_kobo), p.margin_pct == null ? "" : `${p.margin_pct}% margin`)),
      p.owed_by_customers_kobo ? h("div", { class: "note" }, `Customers still owe the farm ${naira(p.owed_by_customers_kobo)}${p.overdue_by_customers_kobo ? ` (${naira(p.overdue_by_customers_kobo)} overdue)` : ""}. This is already counted in sales, but not yet in your pocket. See the Owing screen.`) : null,
      p.owed_to_suppliers_kobo ? h("div", { class: "note" }, `The farm still owes suppliers ${naira(p.owed_to_suppliers_kobo)}${p.overdue_to_suppliers_kobo ? ` (${naira(p.overdue_to_suppliers_kobo)} overdue)` : ""}. These costs are already counted; the money has not left yet. See Transactions > Payables.`) : null,
      h("div", { class: "note" }, p.note),
      p.unallocated_overhead_kobo ? h("div", { class: "note" }, `${naira(p.unallocated_overhead_kobo)} of general farm cost was not carried by any animal or batch (nothing on the farm that month). It is still part of your costs.`) : null,
      p.prepaid_kobo ? h("div", { class: "note" }, `${naira(p.prepaid_kobo)} is paid in advance and belongs to coming months.`) : null,
      h("div", { class: "card scroll" }, h("h2", {}, "Where the money went"), p.expenses_kobo ? h("table", {},
        h("tr", {}, h("th", {}, "Type"), h("th", { class: "n" }, "Spent")), Object.entries(p.expenses_by_category_kobo).map(([c, v]) => h("tr", {}, h("td", {}, catName(c)), h("td", { class: "n" }, naira(v)))),
        h("tr", {}, h("td", { class: "bold", colspan: 1 }, "By batch"), h("td", {})),
        p.expenses_by_batch.map((b) => h("tr", {}, h("td", {}, b.batch), h("td", { class: "n" }, naira(b.amount_kobo))))) : h("p", { class: "muted" }, "No expenses recorded in this period.")));
  });
}

function insPrices(body) {
  (async () => {
    const rows = await attempt(() => get("/api/insights/price-impact"));
    if (!rows) return;
    body.append(h("div", { class: "note" }, "This compares average daily sales in the 14 days before and after each price change. It is a guide, not proof: festivals, weather and supply also move sales, so events in the window are listed."));
    if (!rows.length) body.append(h("p", { class: "muted" }, "No price changes yet."));
    rows.forEach((r) => body.append(h("div", { class: "card" }, h("div", { class: "row" }, h("h2", { class: "grow", style: "margin:0" }, r.product), h("span", { class: "muted" }, fmtWhen(r.changed_on))),
      h("p", { class: "bold" }, `${naira(r.old_price_kobo)} → ${naira(r.new_price_kobo)} per ${r.sale_unit} (${sign(r.price_change_pct)}%)`),
      h("div", { class: "kpis" }, kpi("Before (per day)", `${qtyText(r.before_daily_qty)} ${r.sale_unit}`, `${r.before_days} days`), kpi("After (per day)", r.after_daily_qty == null ? "–" : `${qtyText(r.after_daily_qty)} ${r.sale_unit}`, `${r.after_days} days so far`),
        kpi("Change in quantity sold", r.qty_change_pct == null ? "–" : sign(r.qty_change_pct) + "%")),
      h("p", {}, r.verdict), r.events_in_window.length ? h("p", { class: "small muted" }, "Also happening: " + r.events_in_window.join(", ")) : null)));
  })();
}

function insMix(body) {
  withRange(body, async (q) => {
    const fams = await attempt(() => get(`/api/insights/variant-mix?${q}`));
    if (!fams) return null;
    if (!fams.length) return h("p", { class: "muted" }, "No sales in this period.");
    return h("div", {}, fams.map((f) => h("div", { class: "card scroll" }, h("h2", {}, f.family), h("table", {}, h("tr", {}, ["Product", "Price", "Sold", "Sales", "Share"].map((t, i) => h("th", { class: i ? "n" : "" }, t))),
      f.variants.map((v) => h("tr", {}, h("td", {}, v.product), h("td", { class: "n" }, v.price_per_sale_unit_kobo == null ? "–" : naira(v.price_per_sale_unit_kobo)), h("td", { class: "n" }, `${qtyText(v.qty)} ${v.sale_unit}`), h("td", { class: "n bold" }, naira(v.revenue_kobo)), h("td", { class: "n" }, v.share_pct + "%")))),
      f.monthly.length > 1 ? h("p", { class: "small muted" }, "By month: " + f.monthly.map((m) => `${m.month}: ` + Object.entries(m.by_product).map(([n, q2]) => `${n} ${qtyText(q2)}`).join(", ")).join(" · ")) : null)));
  });
}

function insCustomers(body) {
  withRange(body, async (q) => {
    const [seg, pre] = (await attempt(() => Promise.all([get(`/api/insights/segments?${q}`), get(`/api/insights/preorders?${q}`)]))) || [];
    if (!seg) return null;
    return h("div", {},
      h("div", { class: "card scroll" }, h("h2", {}, "Who buys"), seg.length ? h("table", {}, h("tr", {}, ["Customer type", "Orders", "Sales", "Average order", "Share"].map((t, i) => h("th", { class: i ? "n" : "" }, t))),
        seg.map((s) => h("tr", {}, h("td", {}, s.segment), h("td", { class: "n" }, s.orders), h("td", { class: "n bold" }, naira(s.revenue_kobo)), h("td", { class: "n" }, naira(s.avg_order_kobo)), h("td", { class: "n" }, s.share_pct + "%")))) : h("p", { class: "muted" }, "No sales in this period."),
        h("p", { class: "small muted" }, "Set a customer's type (restaurant, household, caterer…) when you add them at the counter. Sales with no customer are “walk-in”.")),
      h("div", { class: "card" }, h("h2", {}, "Pre-orders"), pre.total ? h("div", {}, h("div", { class: "kpis" }, kpi("Pre-orders", pre.total), kpi("Collected on time", pre.collected_on_time), kpi("Collected late", pre.collected_late),
        kpi("Not collected yet", pre.waiting + pre.overdue, `${pre.overdue} past the hold time`), kpi("Pickup rate", pre.pickup_rate_pct == null ? "–" : pre.pickup_rate_pct + "%"),
        kpi("Late fees", naira(pre.late_fees_charged_kobo), pre.late_fees_waived_kobo ? `${naira(pre.late_fees_waived_kobo)} waived` : "none waived")),
        pre.deposits_held_on_overdue_kobo ? h("div", { class: "note" }, `${naira(pre.deposits_held_on_overdue_kobo)} in deposits is held on pre-orders that are past their hold time.`) : null) : h("p", { class: "muted" }, "No pre-orders in this period.")));
  });
}

function insEvents(body, redraw) {
  const add = () => {
    const name = h("input", { placeholder: "e.g. Sallah week, 20% off crates" }), kind = select([["festival", "Festival / holiday"], ["promotion", "Promotion"], ["supply", "Supply problem"], ["other", "Other"]]);
    const a = h("input", { type: "date", value: todayIso() }), b = h("input", { type: "date", value: todayIso() }), note = h("input", { placeholder: "Note (optional)" });
    modal("Add an event", h("div", {}, h("p", { class: "muted small" }, "Events explain why a month sold more or less. They show up beside the months in Reports and beside price changes."), field("Name", name), field("Kind", kind), h("div", { class: "two" }, field("From", a), field("To", b)), field("Note", note)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => { if (await attempt(() => post("/api/events", { name: name.value, kind: kind.value, start_date: a.value, end_date: b.value, note: note.value }))) { close(); redraw(); } } }, "Save")]);
  };
  body.append(h("div", { class: "row" }, h("span", { class: "grow muted small" }, "Festivals and promotions you want remembered."), h("button", { class: "btn", onclick: add }, "+ Add event")));
  (async () => {
    const ev = await attempt(() => get(`/api/events?from=${addDays(todayIso(), -730)}`));
    if (!ev) return;
    if (!ev.length) body.append(h("p", { class: "muted" }, "No events yet."));
    else body.append(h("div", { class: "card scroll" }, h("table", {}, ev.map((e) => h("tr", {}, h("td", { class: "bold" }, e.name), h("td", {}, badge(e.kind, "blue")), h("td", {}, e.start_date === e.end_date ? fmtWhen(e.start_date) : `${fmtWhen(e.start_date)} – ${fmtWhen(e.end_date)}`),
      h("td", { class: "small muted" }, e.note), h("td", {}, h("button", { class: "link", onclick: async () => { if (confirm(`Delete “${e.name}”? Sales are not affected.`)) { if (await attempt(() => api("DELETE", `/api/events/${e.id}`))) redraw(); } } }, "Delete")))))));
  })();
}

function insStanding(body, redraw) {
  const add = () => {
    const name = h("input", { placeholder: "e.g. Mama Put weekly crates" }), day = select(WEEKDAYS.map((d, i) => [i, d]), 4), cust = h("input", { placeholder: "Search customer name or phone" });
    let chosen = null;
    const found = h("div", { class: "small" });
    cust.addEventListener("input", async () => { chosen = null; clear(found); if (cust.value.trim().length < 2) return; const r = (await attempt(() => get("/api/customers?q=" + encodeURIComponent(cust.value.trim())))) || [];
      r.forEach((c) => found.append(h("div", {}, h("button", { class: "link", onclick: () => { chosen = c; cust.value = `${c.name} ${c.phone}`; clear(found); } }, `${c.name} ${c.phone}`)))); });
    const rows = h("div", {});
    const items = [];
    const addRow = () => {
      const p = select(FC.products.filter((x) => x.active).map((x) => [x.id, x.name])), q = h("input", { type: "number", min: "0", step: "any", placeholder: "Quantity", style: "width:110px" });
      items.push({ p, q }); rows.append(h("div", { class: "row", style: "margin-top:6px" }, p, q));
    };
    addRow();
    modal("New standing order", h("div", {}, h("p", { class: "muted small" }, "A regular weekly order. On that day the cashier sees a banner and loads it into the sale with one tap. Nothing is sold automatically."),
      field("Name", name), field("Customer", cust), found, field("Every", day), h("label", {}, "Items"), rows, h("button", { class: "link", onclick: addRow }, "+ another item")),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
        if (!chosen) return toast("Pick a customer from the list. Add them at the counter first if they are new.", true);
        const its = items.filter((i) => i.q.value).map((i) => ({ product_id: +i.p.value, quantity: i.q.value }));
        if (await attempt(() => post("/api/standing-orders", { name: name.value, customer_id: chosen.id, weekday: +day.value, items: its }))) { close(); redraw(); }
      } }, "Save")]);
  };
  body.append(h("div", { class: "row" }, h("span", { class: "grow muted small" }, "Regular customers who order the same thing every week."), h("button", { class: "btn", onclick: add }, "+ New standing order")));
  (async () => {
    const so = await attempt(() => get("/api/standing-orders"));
    if (!so) return;
    if (!so.length) body.append(h("p", { class: "muted" }, "None yet."));
    so.forEach((s) => body.append(h("div", { class: "card" }, h("div", { class: "row" }, h("strong", { class: "grow" }, s.name), s.due_today ? badge(s.filled_today ? "done today" : "due today", s.filled_today ? "green" : "amber") : null, s.active ? null : badge("paused", "grey"),
      h("button", { class: "link", onclick: async () => { if (await attempt(() => patch(`/api/standing-orders/${s.id}`, { active: !s.active }))) redraw(); } }, s.active ? "Pause" : "Resume")),
      h("p", { class: "small muted" }, `${s.customer.name} · every ${WEEKDAYS[s.weekday]} · about ${naira(s.estimated_total_kobo)}`), h("div", { class: "small" }, s.items.map((i) => `${qtyText(i.quantity)} ${i.sale_unit} ${i.product}`).join(", ")))));
  })();
}
