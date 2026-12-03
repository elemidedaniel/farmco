"use strict";
/* Phase 2: Costs (batches, expenses, suggested costs) and Stock (levels, production and losses, dressing, animals). Manager and owner only. */

const KIND_LABEL = { produced: "Produced / collected", loss_died: "Lost: died", loss_broken: "Lost: broken", loss_spoiled: "Lost: spoiled", gift: "Given away", home_use: "Used at home",
  sold: "Sold", void_return: "Sale voided (returned)", count_adjust: "Stock count correction", convert_out: "Dressed (live used)", convert_in: "Dressed (dressed produced)" };
const CAT_LABEL = { feed: "Feed", labour: "Labour", vet: "Vet and medicine", transport: "Transport", utilities: "Utilities", packaging: "Packaging", equipment: "Equipment", purchase_stock: "Bought for resale", other: "Other" };
const catName = (c) => CAT_LABEL[c] || c;

function tabsView(view, title, defs, first) {
  let cur = first || defs[0][0];
  const bar = h("div", { class: "chips" }), body = h("div", {});
  const draw = () => {
    clear(bar).append(defs.map(([id, label]) => h("button", { class: "chip" + (cur === id ? " on" : ""), onclick: () => { cur = id; draw(); } }, label)));
    clear(body);
    defs.find((d) => d[0] === cur)[2](body, () => draw());
  };
  view.append(h("h1", {}, title), bar, body);
  draw();
}
const nairaInput = (ph) => h("input", { type: "number", min: "0", step: "any", placeholder: ph || "Amount in naira" });
const select = (opts, value) => h("select", {}, opts.map(([v, t]) => h("option", { value: v, selected: String(v) === String(value) }, t)));
const families = () => [...new Set(FC.products.filter((p) => p.family).map((p) => p.family))];
const unitWord = (p) => (p.base_per_sale_unit > 1 ? `${p.sale_unit}s (1 ${p.sale_unit} = ${p.base_per_sale_unit} ${p.base_unit}s)` : p.base_unit);
const toBase = (p, v) => parseFloat(v) * (p.base_per_sale_unit > 1 ? p.base_per_sale_unit : 1);
const plural = (u, n) => (u === "kg" || n === 1 ? u : u + "s");
const dateField = (v) => h("input", { type: "date", value: v || todayIso(), max: todayIso() });

// ================================================================ COSTS
function batchCard(b, reload) {
  const per = (k) => naira(k);
  return h("div", { class: "card" },
    h("div", { class: "row" }, h("h2", { class: "grow", style: "margin:0" }, b.name), badge(b.status === "open" ? "Open" : "Closed", b.status === "open" ? "green" : "grey"),
      b.status === "open" ? h("button", { class: "btn alt", onclick: () => sampleDialog(b, reload) }, "Weigh a sample") : null,
      b.status === "open" ? h("button", { class: "btn alt", onclick: async () => { if (confirm(`Close ${b.name}? You can still see it afterwards.`)) { if (await attempt(() => post(`/api/batches/${b.id}/close`))) reload(); } } }, "Close batch") : null),
    h("p", { class: "muted small" }, `${b.family} · started ${fmtWhen(b.started_on)}${b.start_count ? ` · ${b.start_count} at start` : ""}`),
    h("div", { class: "kpis" },
      kpi("Spent", naira(b.expenses_kobo), Object.entries(b.expenses_by_category_kobo).map(([c, v]) => `${catName(c)} ${naira(v)}`).join(", ") || "no expenses yet"),
      kpi("Produced", b.outputs.length ? b.outputs.map((o) => `${qtyText(o.quantity)} ${o.base_unit}`).join(", ") : "none yet", b.outputs.map((o) => o.product).join(", ") || "record output under Stock"),
      kpi("Cost per " + (b.outputs[0] ? b.outputs[0].base_unit : "unit"), b.cost_per_base_unit_kobo == null ? "–" : per(b.cost_per_base_unit_kobo),
        b.cost_per_base_unit_kobo == null ? "needs spending and output" : b.margin_per_base_unit_kobo == null ? "" : `selling at ${per(b.current_price_per_base_unit_kobo)} → ${b.margin_per_base_unit_kobo >= 0 ? "profit" : "LOSS"} ${per(Math.abs(b.margin_per_base_unit_kobo))} each`),
      b.samples && b.samples.length ? kpi("Average weight", `${qtyText(b.samples[b.samples.length - 1].avg_weight_kg)} kg`, `sample of ${b.samples[b.samples.length - 1].sample_size} on ${fmtWhen(b.samples[b.samples.length - 1].on)}`) : null,
      b.start_count ? kpi("Deaths", String(b.deaths), b.mortality_pct == null ? "" : `${b.mortality_pct}% of ${b.start_count}`) : null));
}

function costsBatches(body, redraw) {
  const list = h("div", {});
  const add = () => {
    const name = h("input", { placeholder: "e.g. Broiler flock March" }), fam = select(families().map((f) => [f, f])), on = dateField(), cnt = h("input", { type: "number", min: "0", step: "1", placeholder: "Birds or animals at the start (optional)" });
    modal("New batch", h("div", {}, h("p", { class: "muted small" }, "A batch is one flock, one pond, or one cycle of production. Everything spent on it is added up to find the real cost per kg."),
      field("Name", name), field("What does it produce?", fam), field("Started on", on), field("Number at the start", cnt)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
        if (await attempt(() => post("/api/batches", { name: name.value, family: fam.value, started_on: on.value, start_count: parseInt(cnt.value || "0", 10) }))) { close(); redraw(); }
      } }, "Save batch")]);
  };
  body.append(h("div", { class: "row" }, h("span", { class: "grow muted small" }, "Group your spending by batch to see what each kg really costs."), h("button", { class: "btn", onclick: add }, "+ New batch")), list);
  (async () => {
    const bs = await attempt(() => get("/api/batches"));
    if (!bs) return;
    if (!bs.length) list.append(h("div", { class: "card" }, h("p", {}, "No batches yet. Create one (for example “Broiler flock March”), then add what you spend on it under Expenses and what it produces under Stock."), h("p", { class: "muted small" }, "Skip this if you prefer. Costs can still be typed by hand under Prices.")));
    bs.forEach((b) => list.append(batchCard(b, redraw)));
  })();
}

function costsExpenses(body, redraw) {
  const st = { days: 30 };
  const list = h("div", {});
  const add = () => expenseDialog({}, () => load());
  const voidIt = (e) => {
    const reason = h("input", { placeholder: "Why is this wrong?" });
    modal("Cancel this expense", h("div", {}, h("p", { class: "muted" }, `${naira(e.amount_kobo)} for ${catName(e.category)}. It stays in the record, marked cancelled, and stops counting.`), field("Reason", reason)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Keep it"), h("button", { class: "btn danger", onclick: async () => { if (await attempt(() => post(`/api/expenses/${e.id}/void`, { reason: reason.value }))) { close(); load(); } } }, "Cancel expense")]);
  };
  async function load() {
    const r = await attempt(() => get(`/api/expenses?from=${addDays(todayIso(), -(st.days - 1))}&to=${todayIso()}`));
    clear(list);
    if (!r) return;
    list.append(h("p", { class: "bold" }, `Spent in this period: ${naira(r.total_kobo)}`),
      h("p", { class: "small muted" }, Object.entries(r.by_category_kobo).map(([c, v]) => `${catName(c)} ${naira(v)}`).join(" · ")));
    if (!r.expenses.length) list.append(h("p", { class: "muted" }, "No expenses in this period."));
    else list.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Date", "Type", "Details", "Belongs to", "Amount", ""].map((t, i) => h("th", { class: i === 4 ? "n" : "" }, t))),
      r.expenses.map((e) => h("tr", { style: e.voided ? "opacity:.5;text-decoration:line-through" : "" }, h("td", {}, fmtWhen(e.spent_on)), h("td", {}, catName(e.category)), h("td", {}, e.description || e.supplier || ""),
        h("td", {}, e.batch || e.animal || e.department || "General farm"), h("td", { class: "n" }, naira(e.amount_kobo)), h("td", {}, e.voided ? badge("cancelled", "grey") : h("button", { class: "link", onclick: () => voidIt(e) }, "Cancel")))))));
  }
  body.append(h("div", { class: "row" }, h("span", { class: "grow" }, select([[30, "Last 30 days"], [90, "Last 90 days"], [365, "Last 12 months"]]) ), h("button", { class: "btn", onclick: add }, "+ Add expense")), list);
  $("select", body).addEventListener("change", (e) => { st.days = +e.target.value; load(); });
  load();
}

function costsSuggest(body, redraw) {
  const box = h("div", {});
  body.append(h("div", { class: "card" }, h("p", {}, "The cost of a product is worked out from what you actually spent on its batches, divided by what the batches produced. Nothing changes until you press Use, and sales already made keep the cost they were sold with.")), box);
  (async () => {
    const rows = await attempt(() => get("/api/costs/suggestions"));
    if (!rows) return;
    box.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Product", "Cost now", "Worked out from batches", ""].map((t, i) => h("th", { class: i === 1 ? "n" : "" }, t))),
      rows.map((r) => h("tr", {}, h("td", {}, r.product), h("td", { class: "n" }, r.current_cost_kobo == null ? "not set" : `${naira(r.current_cost_kobo)} / ${r.base_unit}`),
        h("td", {}, r.suggestion ? h("div", {}, h("strong", {}, `${naira(r.suggestion.cost_per_base_kobo)} / ${r.base_unit}`), h("div", { class: "small muted" }, `${naira(r.suggestion.expenses_kobo)} spent ÷ ${qtyText(r.suggestion.output)} ${r.suggestion.base_unit} · ${r.suggestion.basis}`)) : h("span", { class: "muted small" }, "needs a batch with spending and output")),
        h("td", {}, r.suggestion && r.suggestion.cost_per_base_kobo !== r.current_cost_kobo ? h("button", { class: "btn", onclick: async () => { if (await attempt(() => post(`/api/products/${r.product_id}/cost/apply-suggestion`))) { toast(`Cost for ${r.product} updated.`); await loadProducts(); redraw(); } } }, "Use") : null))))));
  })();
}
function sampleDialog(b, reload) {
  const on = dateField(), n = h("input", { type: "number", min: "1", step: "1", placeholder: "How many weighed" }), w = h("input", { type: "number", min: "0", step: "any", placeholder: "Average weight of one, in kg" });
  modal(`Weigh a sample: ${b.name}`, h("div", {}, h("p", { class: "muted small" }, "Weigh a handful (say 10 fish) and enter their average weight. It shows how fast the batch is growing. Fish are still weighed again at sale."), field("Date", on), field("Number weighed", n), field("Average weight (kg)", w)),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => { if (await attempt(() => post(`/api/batches/${b.id}/samples`, { sampled_on: on.value, sample_size: +n.value, avg_weight_kg: w.value }))) { close(); reload(); } } }, "Save")]);
}

// ================================================================ STOCK
FC.screens.stock = function (view) {
  tabsView(view, "Stock", [["levels", "Stock levels", stockLevels], ["history", "History and losses", stockHistory]]);
};

function stockLevels(body, redraw) {
  const prod = (id) => FC.products.find((p) => p.id === id);
  const list = h("div", {});
  const recordDialog = (preset) => {
    const stocked = FC.products.filter((p) => p.active);
    const p = select(stocked.map((x) => [x.id, x.name]), preset), kind = select([["produced", "Produced / collected"], ["loss_died", "Lost: died"], ["loss_broken", "Lost: broken"], ["loss_spoiled", "Lost: spoiled"], ["gift", "Given away"], ["home_use", "Used at home"]]);
    const qty = h("input", { type: "number", min: "0", step: "any" }), qlabel = h("label", {}, "Quantity"), lot = dateField(), heads = h("input", { type: "number", min: "0", step: "1", placeholder: "How many animals" }), note = h("input", { placeholder: "Note (optional)" });
    const batch = select([["", "No batch"]]);
    const sync = async () => { const pr = prod(+p.value); qlabel.textContent = `Quantity (${unitWord(pr)})`; };
    p.addEventListener("change", sync); sync();
    get("/api/batches").then((bs) => bs.filter((b) => b.status === "open").forEach((b) => batch.append(h("option", { value: b.id }, `${b.serial} ${b.name}`))));
    modal("Record production or loss", h("div", {}, h("p", { class: "muted small" }, "Production adds to stock. Losses take away. Selling is never blocked, but every loss shows in your reports."),
      field("Product", p), field("What happened?", kind), h("div", { class: "field" }, qlabel, qty), field("Date collected (eggs: used to sell the oldest first)", lot), field("Animals (if some died)", heads), field("Batch", batch), field("Note", note)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
        const pr = prod(+p.value);
        const r = await attempt(() => post("/api/stock/movements", { product_id: pr.id, kind: kind.value, quantity: toBase(pr, qty.value), batch_id: batch.value ? +batch.value : null, lot_date: lot.value, head_count: heads.value ? +heads.value : null, note: note.value }));
        if (r) { close(); toast("Recorded."); redraw(); }
      } }, "Save")]);
  };
  const countDialog = (row) => {
    const pr = prod(row.product_id), qty = h("input", { type: "number", min: "0", step: "any", autofocus: true });
    if (row.heads) return toast("Animals are counted from the Herd pages. Register or mark animals there.", true);
    modal(`Count ${row.name}`, h("div", {}, h("p", { class: "muted" }, `Count what is really there. The system shows ${qtyText(row.on_hand_sale_units)} ${plural(pr.sale_unit, row.on_hand_sale_units)}. The difference is recorded as a correction, so nothing is lost from the history.`), field(`Counted (${unitWord(pr)})`, qty)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
        if (!qty.value) return toast("Enter the number you counted.", true);
        const r = await attempt(() => post("/api/stock/count", { product_id: pr.id, counted: toBase(pr, qty.value) }));
        if (r) { close(); toast("Count saved."); redraw(); }
      } }, "Save count")]);
  };
  const settingsDialog = (row) => {
    const pr = prod(row.product_id);
    const low = h("input", { type: "number", min: "0", step: "any", value: row.low_stock_level == null ? "" : row.low_stock_level / (pr.base_per_sale_unit || 1), placeholder: "no alert" });
    const life = h("input", { type: "number", min: "0", step: "1", value: row.shelf_life_days == null ? "" : row.shelf_life_days, placeholder: "no limit" });
    const track = h("input", { type: "checkbox", checked: true });
    modal(`${row.name}: stock rules`, h("div", {}, field(`Warn me when stock drops to (${plural(pr.sale_unit, 2)})`, low), field("Sell within how many days of collection (eggs)", life)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
        const body = { clear_low_stock: low.value === "", clear_shelf_life: life.value === "" };
        if (low.value !== "") body.low_stock = toBase(pr, low.value);
        if (life.value !== "") body.shelf_life_days = +life.value;
        if (await attempt(() => patch(`/api/products/${pr.id}/stock-settings`, body))) { close(); redraw(); }
      } }, "Save")]);
  };
  const dressDialog = () => {
    const live = FC.products.filter((p) => p.family && p.active);
    const from = select(live.map((x) => [x.id, x.name]), (live.find((x) => /live/i.test(x.name)) || live[0] || {}).id), to = select(live.map((x) => [x.id, x.name]), (live.find((x) => /dressed/i.test(x.name)) || live[0] || {}).id);
    const fq = h("input", { type: "number", min: "0", step: "any", placeholder: "kg of live birds used" }), tq = h("input", { type: "number", min: "0", step: "any", placeholder: "kg of dressed meat produced" });
    modal("Dress birds", h("div", {}, h("p", { class: "muted small" }, "Live weight goes down, dressed weight goes up, and FarmCo learns your real yield. That yield shows whether your dressed price covers the weight lost."), field("From", from), field("Live weight used", fq), field("To", to), field("Dressed weight produced", tq)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
        const r = await attempt(() => post("/api/stock/dress", { from_product_id: +from.value, to_product_id: +to.value, from_qty: fq.value, to_qty: tq.value }));
        if (r) { close(); toast("Dressing recorded."); redraw(); }
      } }, "Save")]);
  };
  body.append(h("div", { class: "row" }, h("span", { class: "grow muted small" }, "Stock is worked out from everything recorded, not typed over. Do a count whenever you like."),
    h("button", { class: "btn", onclick: () => recordDialog() }, "Record production / loss")), list);
  (async () => {
    const [rows, att] = (await attempt(() => Promise.all([get("/api/stock"), get("/api/attention")]))) || [];
    if (!rows) return;
    if (att.length) list.append(h("div", { class: "card" }, h("h2", {}, "Needs your attention"), att.map((a) => h("div", { class: "note" }, a.message))));
    list.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Product", "In stock", "Last count", "Status", ""].map((t, i) => h("th", { class: i === 1 ? "n" : "" }, t))),
      rows.map((r) => {
        const pr = prod(r.product_id) || {};
        return h("tr", {}, h("td", {}, r.name, r.lots && r.lots.length ? h("div", { class: "small muted" }, r.lots.map((l) => `${qtyText(l.quantity / (r.base_per_sale_unit || 1))} ${pr.sale_unit || ""}${pr.sale_unit === "kg" ? "" : "s"} from ${fmtWhen(l.lot_date)} (${l.age_days}d)${l.expired ? " ⚠ old" : ""}`).join(" · ")) : null),
          h("td", { class: "n bold" }, r.heads ? `${r.on_hand} for sale (${r.on_farm} on the farm)` : `${qtyText(r.on_hand_sale_units)} ${plural(pr.sale_unit || r.sale_unit, r.on_hand_sale_units)}`),
          h("td", { class: "small muted" }, r.last_count ? fmtWhen(r.last_count) : "never counted"),
          h("td", {}, r.negative ? badge("Check: below zero", "red") : r.low ? badge("Low", "red") : r.has_expired ? badge("Old stock", "red") : badge("OK", "green")),
          h("td", {}, h("button", { class: "link", onclick: () => countDialog(r) }, "Count"), " ", h("button", { class: "link", onclick: () => recordDialog(r.product_id) }, "Record"), " ", h("button", { class: "link", onclick: () => settingsDialog(r) }, "Rules")));
      }))));
    const never = rows.some((r) => !r.last_count);
    if (never) list.append(h("p", { class: "small muted" }, "Products that were never counted show only what the system has seen since it started. Do a count for each to set the starting point."));
  })();
}

function stockHistory(body) {
  (async () => {
    const [mv, ls, yl] = (await attempt(() => Promise.all([get("/api/stock/movements?limit=60"), get("/api/stock/losses"), get("/api/insights/yield")]))) || [];
    if (!mv) return;
    body.append(h("div", { class: "card scroll" }, h("h2", {}, "Last 30 days: where stock went"), ls.rows.length ? h("table", {}, h("tr", {}, ["Product", "Produced", "Sold", "Lost", "Given / home", "Dressed"].map((t, i) => h("th", { class: i ? "n" : "" }, t))),
      ls.rows.map((r) => h("tr", {}, h("td", {}, r.product), ...[r.produced, r.sold, r.lost_total, r.gift_home, r.converted_out].map((v) => h("td", { class: "n" }, `${qtyText(v)} ${r.base_unit}`))))) : h("p", { class: "muted" }, "Nothing recorded yet.")));
    if (yl.rows.length) body.append(h("div", { class: "card scroll" }, h("h2", {}, "Dressing yield"), h("table", {}, h("tr", {}, ["Live → Dressed", "Runs", "Yield", "Break-even dressed price", "Your price", ""].map((t, i) => h("th", { class: i ? "n" : "" }, t))),
      yl.rows.map((r) => h("tr", {}, h("td", {}, `${r.from} → ${r.to}`), h("td", { class: "n" }, r.runs), h("td", { class: "n bold" }, r.yield_pct + "%"), h("td", { class: "n" }, naira(r.breakeven_dressed_price_kobo) + " / " + r.base_unit),
        h("td", { class: "n" }, naira(r.dressed_price_per_unit_kobo)), h("td", {}, r.covers_weight_loss === false ? badge("Too low", "red") : r.covers_weight_loss ? badge("Covers loss", "green") : null))))),
      h("p", { class: "small muted" }, "Break-even is the dressed price at which dressing a bird earns the same money as selling it live."));
    body.append(h("div", { class: "card scroll" }, h("h2", {}, "Every stock movement"), mv.length ? h("table", {}, h("tr", {}, ["When", "Product", "What", "Quantity"].map((t, i) => h("th", { class: i === 3 ? "n" : "" }, t))),
      mv.map((m) => h("tr", {}, h("td", {}, fmtWhen(m.at)), h("td", {}, m.product), h("td", {}, KIND_LABEL[m.kind] || m.kind, m.note ? h("span", { class: "muted small" }, " · " + m.note) : null),
        h("td", { class: "n" }, (m.quantity > 0 ? "+" : "") + qtyText(m.quantity) + " " + m.base_unit)))) : h("p", { class: "muted" }, "No movements yet.")));
  })();
}
