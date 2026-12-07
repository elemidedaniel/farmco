"use strict";
/* Phase 3: Herd departments (Cows, Goats, Rams, Pigs, Broilers, Layers, Fish...), batches, daily eggs, and general farm costs. */

const choice = (opts, value) => {
  const el = h("div", { class: "chips" });
  let cur = value !== undefined ? value : opts[0][0];
  const draw = () => clear(el).append(opts.map(([v, t]) => h("button", { type: "button", class: "chip" + (cur === v ? " on" : ""), onclick: () => { cur = v; draw(); el.dispatchEvent(new Event("change")); } }, t)));
  Object.defineProperty(el, "value", { get: () => cur });
  draw();
  return el;
};
CAT_LABEL.sorting = "Sorting and packing labour"; CAT_LABEL.structure = "Structures and repairs"; CAT_LABEL.chicks = "Chicks / fingerlings / pullets";
CAT_LABEL.vet = "Medicine and vet"; CAT_LABEL.labour = "Wages and labour";

function miniTabs(parent, defs) {
  let cur = defs[0][0];
  const bar = h("div", { class: "chips" }), body = h("div", {});
  const draw = () => {
    clear(bar).append(defs.map(([id, label]) => h("button", { class: "chip" + (cur === id ? " on" : ""), onclick: () => { cur = id; draw(); } }, label)));
    clear(body);
    defs.find((d) => d[0] === cur)[2](body, draw);
  };
  parent.append(bar, body);
  draw();
}

// ---------------------------------------------------------------- one expense dialog for every kind of cost
async function expenseDialog(preset, done) {
  preset = preset || {};
  const [depts, batches, animals, sups] = (await attempt(() => Promise.all([get("/api/departments"), get("/api/batches"), get("/api/animals?status=alive"), get("/api/suppliers")]))) || [];
  if (!depts) return;
  const date = dateField(), cat = select(Object.entries(CAT_LABEL), preset.category || "feed"), amt = nairaInput(), kg = h("input", { type: "number", min: "0", step: "any", placeholder: "kg of feed (optional)" });
  const desc = h("input", { placeholder: "e.g. 20 bags of starter feed" }), sup = select([["", "No supplier"], ...sups.map((x) => [x.id, x.name])], ""), paidNow = nairaInput("Paid now (empty = paid in full)");
  const paidField = field("Paid now (naira)", paidNow), supNote = h("p", { class: "small muted" }, "Not paying everything today? Type what you paid now (0 for nothing). The rest is listed under Transactions > Payables until you pay it.");
  const syncSup = () => { paidField.style.display = sup.value ? "" : "none"; supNote.style.display = sup.value ? "" : "none"; };
  sup.addEventListener("change", syncSup); syncSup();
  const scopes = [["general", "Whole farm"], ["department", "One department"], ["batch", "One batch"], ["animal", "One animal"]];
  const scope = choice(preset.lock ? scopes.filter((s) => s[0] === preset.scope) : scopes, preset.scope || "general");
  const target = h("div", {});
  const drawTarget = () => {
    clear(target);
    if (scope.value === "department") target.append(field("Which department?", (target.sel = select(depts.map((d) => [d.id, d.name]), preset.department_id))));
    if (scope.value === "batch") target.append(field("Which batch?", (target.sel = select(batches.filter((b) => b.status === "open").map((b) => [b.id, `${b.serial} ${b.name !== b.serial ? b.name : ""}`]), preset.batch_id))));
    if (scope.value === "animal") target.append(field("Which animal?", (target.sel = select(animals.map((a) => [a.id, `${a.tag} (${a.product})`]), preset.animal_id))));
    if (scope.value === "general") target.append(h("p", { class: "muted small" }, "Wages, electricity, structures and other bills of the whole farm. FarmCo shares them across all the animals and birds by their weight and days on the farm."));
  };
  scope.addEventListener("change", drawTarget);
  drawTarget();
  const PRE = { feed: 30, structure: 1826, equipment: 365 };
  const covers = select(PERIODS, preset.covers || 1);
  const coversField = field("This cost covers", covers);
  const coversNote = h("p", { class: "small muted" }, "Bought feed for a month or two, or built a pen? Choose how long it lasts. FarmCo counts only the part that belongs to each month.");
  const syncCovers = () => { const on = scope.value === "general" || scope.value === "department"; coversField.style.display = on ? "" : "none"; coversNote.style.display = on ? "" : "none"; };
  cat.addEventListener("change", () => { if (PRE[cat.value]) covers.value = PRE[cat.value]; else covers.value = 1; });
  scope.addEventListener("change", syncCovers); syncCovers();
  const kgField = field("Feed quantity (kg)", kg);
  const sync = () => { kgField.style.display = cat.value === "feed" && scope.value !== "general" ? "" : "none"; };
  cat.addEventListener("change", sync); scope.addEventListener("change", sync); sync();
  modal(preset.title || "Add a cost", h("div", {}, h("div", { class: "two" }, field("Date", date), field("Amount (naira)", amt)), field("Type", cat), kgField, coversField, coversNote, field("What was it for?", desc), field("Supplier", sup), paidField, supNote,
    preset.lock ? null : field("Belongs to", scope), target),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
      const id = target.sel ? +target.sel.value : null, s = scope.value;
      const r = await attempt(() => post("/api/expenses", { spent_on: date.value, category: cat.value, amount_kobo: toKobo(amt.value), description: desc.value, supplier_id: sup.value ? +sup.value : null, paid_kobo: sup.value && paidNow.value !== "" ? toKobo(paidNow.value) : null,
        quantity_kg: cat.value === "feed" && kg.value ? kg.value : null, department_id: s === "department" ? id : null, batch_id: s === "batch" ? id : null, animal_id: s === "animal" ? id : null, covers_days: (s === "general" || s === "department") && +covers.value > 1 ? +covers.value : null }));
      if (r) { close(); toast("Saved. Costs and prices are updated."); if (done) done(); }
    } }, "Save")]);
}

// ---------------------------------------------------------------- Herd: departments
FC.screens.herd = async function (view) {
  const depts = await attempt(() => get("/api/departments"));
  if (!depts) return;
  let cur = FC._dept || (depts[0] && depts[0].id);
  const bar = h("div", { class: "chips" }), body = h("div", {});
  const draw = () => {
    clear(bar).append(depts.map((d) => h("button", { class: "chip" + (cur === d.id ? " on" : ""), onclick: () => { cur = d.id; FC._dept = cur; draw(); } }, d.name)),
      h("button", { class: "chip" + (cur === "tag" ? " on" : ""), onclick: () => { cur = "tag"; draw(); } }, "Find by tag"),
      FC.me.role === "owner" ? h("button", { class: "chip" + (cur === "deleted" ? " on" : ""), onclick: () => { cur = "deleted"; draw(); } }, "Deleted records") : null,
      isManager() ? h("button", { class: "chip alt", onclick: addKind }, "+ New animal kind") : null);
    clear(body);
    if (cur === "tag") return herdLookup(body);
    if (cur === "deleted") return deletedRecords(body);
    const d = depts.find((x) => x.id === cur);
    if (!d) return;
    if (d.type === "animals") animalDept(body, d);
    else if (d.type === "layers") batchDept(body, d, true);
    else batchDept(body, d, false);
  };
  const addKind = () => {
    const name = h("input", { placeholder: "e.g. Sheep" });
    modal("New kind of animal", h("div", {}, h("p", { class: "muted small" }, "This adds a page for it under Herd, with its own serial numbers, weights, costs and stock."), field("Name (singular)", name)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
        if (await attempt(() => post("/api/products", { name: name.value, category: "livestock", sale_unit: "kg" }))) { close(); await loadProducts(); go("herd"); }
      } }, "Add")]);
  };
  view.append(h("h1", {}, "Herd"), bar, body);
  draw();
};

function animalDept(body, d) {
  const defs = [["list", "Animals", (b, r) => herdList(b, r, d.product_id)], ["weigh", "Weigh-in day", (b, r) => herdWeighIn(b, r, d.product_id)]];
  if (isManager()) defs.push(["costs", "Costs and price", (b, r) => herdUpkeep(b, r, d)]);
  body.append(h("p", { class: "muted small" }, `${d.alive} on the farm, ${d.for_sale} for sale. Each animal has its own serial number, age, weight and costs.`));
  miniTabs(body, defs);
}

// ---------------------------------------------------------------- batches (broilers, fish, layers)
const KIND_NAME = { broiler: "Broiler batch", fish: "Fish batch", layer: "Layer flock" };
const dayWord = (n) => `${n} day${n === 1 ? "" : "s"}`;

function batchDept(body, d, isLayers) {
  const kind = d.type === "broilers" ? "broiler" : d.type === "fish" ? "fish" : "layer";
  const list = h("div", {});
  const reload = () => { clear(body); batchDept(body, d, isLayers); };
  const add = () => {
    const name = h("input", { placeholder: "Optional. Leave empty to use the serial number" }), on = dateField(), n = h("input", { type: "number", min: "1", step: "1", placeholder: kind === "fish" ? "Fingerlings" : "Chicks" });
    const cost = nairaInput("What the chicks cost (optional)"), days = h("input", { type: "number", min: "1", step: "1", value: "45" }), months = h("input", { type: "number", min: "1", step: "1", value: "18" });
    modal(`New ${KIND_NAME[kind].toLowerCase()}`, h("div", {}, h("p", { class: "muted small" }, "The batch gets its own serial number. Feed, medicine, sorting and packing costs are recorded against it, and deaths are counted."),
      field("Name", name), field("Started on", on), field(kind === "fish" ? "Number of fingerlings" : "Number of birds", n), field("What they cost (naira)", cost),
      kind === "broiler" ? field("Days on the farm before packing", days) : null, kind === "layer" ? field("Months expected to lay", months) : null),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
        const r = await attempt(() => post("/api/batches", { kind, name: name.value, started_on: on.value, start_count: parseInt(n.value || "0", 10), chicks_cost_kobo: cost.value ? toKobo(cost.value) : 0,
          expected_days: kind === "broiler" ? +days.value : null, laying_months: kind === "layer" ? +months.value : null }));
        if (r) { close(); toast(`Created ${r.serial}.`); reload(); }
      } }, "Start batch")]);
  };
  body.append(h("div", { class: "row" }, h("span", { class: "grow muted small" }, kind === "layer" ? "Each flock records its eggs every day. Eggs go into stock as they are recorded." : "Everything spent on a batch is added up. The batch joins stock when it is closed with its total weight."),
    isManager() ? h("button", { class: "btn", onclick: add }, "+ New batch") : null), list);
  (async () => {
    const bs = await attempt(() => get(`/api/batches?kind=${kind}`));
    if (!bs) return;
    if (!bs.length) list.append(h("div", { class: "card" }, h("p", {}, "No batches yet.")));
    if (isManager() && kind !== "layer") {
      const cmp = await attempt(() => get(`/api/batches/compare?kind=${kind}`));
      if (cmp && cmp.best && cmp.worst) list.append(h("div", { class: "note" }, `Best closed batch: ${cmp.best.serial} (${naira(cmp.best.profit_per_kg_kobo)} profit per kg). Weakest: ${cmp.worst.serial} (${naira(cmp.worst.profit_per_kg_kobo)} per kg).`));
    }
    bs.forEach((b) => list.append(batchCardNew(b, reload)));
  })();
}

function deathsDialog(b, reload) {
  const on = dateField(), n = h("input", { type: "number", min: "1", step: "1", placeholder: "How many died" }), why = h("input", { placeholder: "Cause, if known (optional)" });
  modal(`Record deaths: ${b.serial}`, h("div", {}, h("p", { class: "muted small" }, `${b.alive} are alive now.`), field("Day", on), field("Number that died", n), field("Cause", why)),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => { if (await attempt(() => post(`/api/batches/${b.id}/deaths`, { day: on.value, count: +n.value, cause: why.value }))) { close(); reload(); } } }, "Save")]);
}

function eggsDialog(b, reload, day) {
  const on = dateField(day), mn = h("input", { type: "number", min: "0", step: "1", placeholder: "0" }), mx = h("input", { type: "number", min: "0", step: "1", placeholder: "0" });
  const br = h("input", { type: "number", min: "0", step: "1", placeholder: "0" }), dd = h("input", { type: "number", min: "0", step: "1", placeholder: "0" });
  const fill = () => { const r = (b.eggs_recent || []).find((x) => x.day === on.value); mn.value = r ? r.eggs_min : ""; mx.value = r ? r.eggs_max : ""; br.value = r ? r.broken : ""; dd.value = r ? r.deaths : ""; };
  on.addEventListener("change", fill); fill();
  modal(`Eggs for ${b.serial}`, h("div", {}, h("p", { class: "muted small" }, "Count the good eggs collected for the day. They are added to stock straight away. Saving the same day again corrects it."),
    field("Day", on), h("div", { class: "two" }, field("Eggs, Min size", mn), field("Eggs, Max size", mx)), h("div", { class: "two" }, field("Broken (not added to stock)", br), field("Hens that died", dd))),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
      if (await attempt(() => post(`/api/batches/${b.id}/daily`, { day: on.value, eggs_min: +(mn.value || 0), eggs_max: +(mx.value || 0), broken: +(br.value || 0), deaths: +(dd.value || 0) }))) { close(); toast("Eggs saved and stock updated."); reload(); }
    } }, "Save")]);
}

function closeDialog(b, reload) {
  const isLayer = b.kind === "layer";
  const on = dateField(), w = h("input", { type: "number", min: "0", step: "any", placeholder: "kg" }), n = h("input", { type: "number", min: "1", step: "1", value: b.alive });
  const basis = choice([["dressed", isLayer ? "Packed (dressed) weight" : "Packed weight"], ["live", "Live weight"]]), yld = h("input", { type: "number", min: "30", max: "95", step: "any", placeholder: "e.g. 72" });
  const yf = field("Dressing yield (%)", yld); yf.style.display = "none";
  basis.addEventListener("change", () => { yf.style.display = basis.value === "live" ? "" : "none"; });
  modal(`Close ${b.serial}`, h("div", {}, h("p", { class: "muted" }, `${b.alive} are still alive of ${b.start_count} (${b.mortality_pct}% died). Weigh everything that is left together and enter the overall weight. FarmCo works out the average weight and the cost per kg, and adds it to stock.`),
    field("Day", on), field("How many are being packed?", n), field("Overall weight of all of them (kg)", w), field("This weight is", basis), yf),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
      const r = await attempt(() => post(`/api/batches/${b.id}/close`, { closed_on: on.value, weight_kg: w.value, count: +n.value, weight_basis: basis.value, yield_pct: basis.value === "live" ? yld.value : null }));
      if (r) { close(); toast(`Closed. Average ${qtyText(r.avg_weight_kg)} kg. Added to stock.`); reload(); }
    } }, "Close batch")]);
}

function batchCardNew(b, reload) {
  const open = b.status === "open", m = isManager();
  const ks = [];
  ks.push(kpi("Started", fmtWhen(b.started_on), b.kind === "broiler" && open && b.expected_days ? `day ${b.age_days} of about ${b.expected_days}${b.days_left ? ", " + dayWord(b.days_left) + " to go" : ", ready to pack"}` : `${dayWord(b.age_days)} on the farm`));
  ks.push(kpi(b.kind === "fish" ? "Fish" : "Birds", open ? `${b.alive} alive` : `${b.closed_count} packed`, `${b.start_count} at the start`));
  ks.push(kpi("Mortality", `${b.mortality_pct}%`, `${b.deaths} died`));
  if (b.kind === "layer") {
    ks.push(kpi("Eggs so far", String(b.eggs_total), b.lay_rate_pct == null ? "no daily records yet" : `laying ${b.lay_rate_pct}% of hens (last 7 days)`));
    if (open) ks.push(kpi("Lays until", fmtWhen(b.lay_until), `${b.laying_months} months`));
  }
  if (!open && b.closed_weight_kg) ks.push(kpi("Overall weight", `${qtyText(b.closed_weight_kg)} kg`, `average ${qtyText(b.avg_weight_kg)} kg each`));
  if (b.samples && b.samples.length && open) { const s = b.samples[b.samples.length - 1]; ks.push(kpi("Last sample", `${qtyText(s.avg_weight_kg)} kg`, `${s.sample_size} weighed, ${fmtWhen(s.on)}`)); }
  if (m) {
    ks.push(kpi("Cost so far", naira(b.total_cost_kobo), `own ${naira(b.direct_kobo)} + shared ${naira(b.shared_kobo)}`));
    if (b.cost_per_kg_kobo != null) ks.push(kpi("Cost per kg", naira(b.cost_per_kg_kobo), b.mortality_cost_kobo ? `deaths cost about ${naira(b.mortality_cost_kobo)} of this` : "no deaths"));
    if (b.profit_per_kg_kobo != null) ks.push(kpi("Profit per kg", naira(b.profit_per_kg_kobo), `at ${naira(b.price_per_kg_kobo)} / kg`));
    if (b.fcr) ks.push(kpi("Feed conversion", `${b.fcr} kg feed per kg`, `${qtyText(b.feed_kg)} kg of feed used`));
    if (b.cost_per_egg_kobo) ks.push(kpi("Cost per egg", naira(b.cost_per_egg_kobo), b.running_cost_per_egg_kobo != null ? `feed, labour and shared ${naira(b.running_cost_per_egg_kobo)} + hens wearing out` : ""));
    if (b.layer_cost && b.layer_cost.hens_price_kobo) ks.push(kpi("Hens' value left", naira(b.layer_cost.book_value_kobo), `${naira(b.layer_cost.wear_kobo)} used up by laying${b.layer_cost.written_off_kobo ? `, ${naira(b.layer_cost.written_off_kobo)} lost to deaths` : ""}`));
  }
  const acts = [];
  if (open) {
    if (b.kind === "layer") acts.push(h("button", { class: "btn" + (b.today_recorded ? " alt" : ""), onclick: () => eggsDialog(b, reload) }, b.today_recorded ? "Edit today's eggs" : "Record today's eggs"));
    else acts.push(h("button", { class: "btn alt", onclick: () => sampleDialog2(b, reload) }, "Weigh a sample"));
    if (b.kind !== "layer") acts.push(h("button", { class: "btn alt", onclick: () => deathsDialog(b, reload) }, "Record deaths"));
    if (m) {
      acts.push(h("button", { class: "btn alt", onclick: () => expenseDialog({ scope: "batch", batch_id: b.id, lock: true, title: `Cost for ${b.serial}` }, reload) }, "+ Add cost"));
      if (b.kind === "layer") acts.push(h("button", { class: "btn alt", onclick: async () => { if (await attempt(() => post(`/api/batches/${b.id}/for-sale`, { for_sale: !b.for_sale }))) reload(); } }, b.for_sale ? "Take off sale" : "Put flock up for sale"));
      if (FC.me.role === "owner") acts.push(h("button", { class: "btn alt", onclick: () => deleteDialog(b.serial, `/api/batches/${b.id}/delete`, reload) }, "Delete batch"));
      if (b.kind !== "layer" || b.for_sale) acts.push(h("button", { class: "btn", onclick: () => closeDialog(b, reload) }, b.kind === "layer" ? "Sell off flock" : "Close batch"));
    }
    if (b.kind === "layer") acts.push(h("button", { class: "btn alt", onclick: () => deathsDialog(b, reload) }, "Record deaths"));
  }
  const days = b.kind === "layer" && b.eggs_recent && b.eggs_recent.length ? h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Day", "Min", "Max", "Total", "Broken", "Died", ""].map((t, i) => h("th", { class: i > 0 && i < 6 ? "n" : "" }, t))),
    b.eggs_recent.slice(0, 10).map((r) => h("tr", {}, h("td", {}, fmtWhen(r.day)), h("td", { class: "n" }, r.eggs_min), h("td", { class: "n" }, r.eggs_max), h("td", { class: "n bold" }, r.total), h("td", { class: "n" }, r.broken), h("td", { class: "n" }, r.deaths),
      open ? h("td", {}, h("button", { class: "link", onclick: () => eggsDialog(b, reload, r.day) }, "Edit")) : h("td", {}))))) : null;
  const sales = m && b.sales ? salesPanel(b) : null;
  return h("div", { class: "card" }, h("div", { class: "row" }, h("h2", { class: "grow", style: "margin:0" }, b.serial, b.name !== b.serial ? ` · ${b.name}` : ""),
    b.weights_guessed ? badge("weights guessed: weigh a sample", "amber") : null, b.sales && b.sales.sold_out ? badge("Sold out", "green") : null,
    b.for_sale && open ? badge("Up for sale", "amber") : null, badge(open ? "Open" : "Closed", open ? "green" : "grey")),
    h("div", { class: "kpis" }, ks), sales, h("div", { class: "row" }, acts), days);
}

function salesPanel(b) {
  const s = b.sales, n = (x) => qtyText(x);
  const stage = { growing: "Still growing: nothing to sell yet.", laying: "Laying: eggs are sold from stock.", "in stock": "Packed and in stock, none sold yet.", selling: "Selling.", "sold out": "Everything from this batch has been sold.", closed: "Closed." }[s.stage] || "";
  const kp = [];
  kp.push(kpi("Sold", s.sold_pct == null ? "none yet" : `${s.sold_pct}%`, stage));
  kp.push(kpi("Money received", naira(s.revenue_kobo)));
  kp.push(kpi(s.sold_out ? "Final profit" : "Profit on what was sold", naira(s.profit_on_sold_kobo), s.margin_pct == null ? "no sales yet" : `${s.margin_pct}% margin`));
  if (b.status === "closed" && !s.sold_out && s.if_all_sold_profit_kobo != null) kp.push(kpi("Profit if the rest sells", naira(s.if_all_sold_profit_kobo), `at today's price; stock at cost ${naira(s.stock_at_cost_kobo)}`));
  if (s.cost_of_lost_kobo) kp.push(kpi("Lost or used at home", naira(s.cost_of_lost_kobo), "cost of what was spoiled, broken, given away or eaten"));
  if (b.kind === "layer") kp.push(kpi("Flock result so far", naira(s.net_so_far_kobo), "money received + eggs and hens still owned, at cost, minus everything spent"));
  const rows = s.rows.length ? h("table", {}, h("tr", {}, ["Product", "Made", "Sold", "Lost / home", "In stock", "Avg price", "Cost each", "Money in"].map((t, i) => h("th", { class: i ? "n" : "" }, t))),
    s.rows.map((r) => h("tr", {}, h("td", {}, r.product), h("td", { class: "n" }, n(r.made)), h("td", { class: "n" }, `${n(r.sold)}${r.sold_pct != null ? ` (${r.sold_pct}%)` : ""}`), h("td", { class: "n" }, n(r.lost + r.own_use)), h("td", { class: "n" }, n(r.in_stock)),
      h("td", { class: "n" }, r.avg_price_kobo == null ? "" : naira(r.avg_price_kobo)), h("td", { class: "n" }, naira(r.cost_per_unit_kobo)), h("td", { class: "n bold" }, naira(r.revenue_kobo))))) : null;
  return h("div", { class: "card scroll", style: "margin-top:8px" }, h("h3", { style: "margin-top:0" }, "Sales and profit of this " + (b.kind === "layer" ? "flock" : "batch")), h("div", { class: "kpis" }, kp), rows,
    h("p", { class: "small muted" }, "Sales are matched to the oldest stock first. Cost each is what one kg (or egg) cost to produce, deaths included."));
}

function sampleDialog2(b, reload) {
  const on = dateField(), n = h("input", { type: "number", min: "1", step: "1", placeholder: "How many weighed" }), w = h("input", { type: "number", min: "0", step: "any", placeholder: "Average weight of one, in kg" });
  modal(`Weigh a sample: ${b.serial}`, h("div", {}, h("p", { class: "muted small" }, "Weigh a handful and enter their average weight. It shows how fast the batch is growing and sharpens how costs are shared."), field("Date", on), field("Number weighed", n), field("Average weight of one (kg)", w)),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => { if (await attempt(() => post(`/api/batches/${b.id}/samples`, { sampled_on: on.value, sample_size: +n.value, avg_weight_kg: w.value }))) { close(); reload(); } } }, "Save")]);
}

// ---------------------------------------------------------------- Costs
FC.screens.costs = function (view) {
  tabsView(view, "Costs", [["general", "General farm costs", costsGeneral], ["repeat", "Repeating costs", costsRepeating], ["pnl", "Profit by department", costsPnl], ["expenses", "All expenses", costsExpenses]]);
};

function costsGeneral(body, redraw) {
  const st = { days: 30 };
  const box = h("div", {});
  const sel = select([[30, "Last 30 days"], [90, "Last 90 days"], [365, "Last 12 months"]]);
  sel.addEventListener("change", () => { st.days = +sel.value; load(); });
  body.append(h("div", { class: "row" }, h("span", { class: "grow muted small" }, "Wages, electricity, structures and other farm bills. They are shared across the departments by the rule you choose for each kind of cost (see the bottom of this page), and added into the cost of what each department produces."),
    sel, h("button", { class: "btn", onclick: () => expenseDialog({ scope: "general", category: "labour", title: "Add a general farm cost" }, redraw) }, "+ General cost")), box);
  async function load() {
    const o = await attempt(() => get(`/api/costs/overview?from=${addDays(todayIso(), -(st.days - 1))}&to=${todayIso()}`));
    clear(box);
    if (!o) return;
    box.append(h("div", { class: "kpis" }, kpi("General farm costs", naira(o.general_total_kobo), Object.entries(o.general_by_category_kobo).map(([c, v]) => `${catName(c)} ${naira(v)}`).join(", ") || "none in this period")));
    if (o.prepaid_kobo) box.append(h("div", { class: "note" }, `${naira(o.prepaid_kobo)} is paid in advance (feed or structures that cover coming months). It is counted in those months, not now.`));
    if (o.general_not_shared_kobo) box.append(h("div", { class: "note" }, `${naira(o.general_not_shared_kobo)} of general costs fell in months when nothing was on the farm to share them with.`));
    box.append(h("div", { class: "card scroll" }, h("h2", {}, "How it is shared"), h("table", {}, h("tr", {}, ["Department", "Its share of general costs", "Its own costs", "Costs of its batches / animals", "Total"].map((t, i) => h("th", { class: i ? "n" : "" }, t))),
      o.departments.map((d) => h("tr", {}, h("td", { class: "bold" }, d.name), h("td", { class: "n" }, naira(d.general_share_kobo)), h("td", { class: "n" }, naira(d.own_kobo)), h("td", { class: "n" }, naira(d.items_kobo)), h("td", { class: "n bold" }, naira(d.total_kobo))))),
      h("p", { class: "small muted" }, o.note)));
    box.append(rulesCard(o, load));
  }
  load();
}

function rulesCard(o, reload) {
  const owner = FC.me.role === "owner";
  const rules = { ...o.rules }, pct = { ...o.percent };
  const cats = ["feed", "vet", "labour", "utilities", "structure", "equipment", "transport", "sorting", "packaging", "other"];
  const sels = {};
  const pctBox = h("div", {});
  const drawPct = () => {
    clear(pctBox);
    if (!Object.values(rules).includes("percent")) return;
    pctBox.append(h("p", { class: "small muted" }, "Your percentages per department (must add up to 100):"), h("div", { class: "two" }, o.departments.map((d) => {
      const i = h("input", { type: "number", min: "0", max: "100", step: "any", value: pct[d.id] || "", disabled: !owner });
      i.addEventListener("input", () => { pct[d.id] = i.value; });
      return field(d.name + " %", i);
    })));
  };
  const rows = cats.map((c) => {
    const s = select(Object.entries(o.rule_choices), rules[c]);
    s.disabled = !owner;
    s.addEventListener("change", () => { rules[c] = s.value; drawPct(); });
    sels[c] = s;
    return h("tr", {}, h("td", {}, catName(c)), h("td", {}, s));
  });
  drawPct();
  return h("div", { class: "card" }, h("h2", {}, "How each kind of cost is shared"),
    h("p", { class: "small muted" }, "Feed and medicine follow the weight each department carries. Wages follow the number of animals. A shared meter or fence is split equally. Change a rule if your farm works differently."),
    h("table", {}, rows), pctBox,
    owner ? h("p", {}, h("button", { class: "btn", onclick: async () => { if (await attempt(() => put("/api/costs/rules", { rules, percent: pct }))) { toast("Sharing rules saved."); reload(); } } }, "Save sharing rules")) : h("p", { class: "small muted" }, "Only the owner can change these rules."));
}

function costsPnl(body) {
  const st = { days: 30 };
  const box = h("div", {});
  const sel = select([[30, "Last 30 days"], [90, "Last 90 days"], [365, "Last 12 months"]]);
  sel.addEventListener("change", () => { st.days = +sel.value; load(); });
  body.append(h("div", { class: "row" }, h("span", { class: "grow muted small" }, "Is each part of the farm making money? Sales minus every cost it carries, with nothing hidden."), sel), box);
  async function load() {
    const p = await attempt(() => get(`/api/reports/departments?from=${addDays(todayIso(), -(st.days - 1))}&to=${todayIso()}`));
    clear(box);
    if (!p) return;
    box.append(h("div", { class: "kpis" }, kpi("Sales", naira(p.revenue_kobo)), kpi("Profit on what was sold", naira(p.gross_profit_kobo), p.revenue_kobo ? `${Math.round(p.gross_profit_kobo * 1000 / p.revenue_kobo) / 10}% margin` : ""),
      kpi("Spent in the period", naira(p.total_costs_kobo), "all departments + unclaimed overhead"), kpi("Cash result", naira(p.farm_result_kobo), p.farm_result_kobo >= 0 ? "sales minus money spent" : "spent more than sold")));
    box.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Department", "Sales", "Cost of what was sold", "Profit on sales", "Margin", "Spent in period", "Cash result"].map((t, i) => h("th", { class: i ? "n" : "" }, t))),
      p.departments.map((d) => h("tr", {}, h("td", { class: "bold" }, d.name, d.held_upkeep_kobo ? h("div", { class: "small muted" }, `upkeep of animals not for sale (all time): ${naira(d.held_upkeep_kobo)}`) : null),
        h("td", { class: "n" }, naira(d.revenue_kobo)), h("td", { class: "n" }, naira(d.cost_of_sales_kobo)), h("td", { class: "n bold", style: d.gross_profit_kobo < 0 ? "color:var(--bad,#b3261e)" : "" }, naira(d.gross_profit_kobo)),
        h("td", { class: "n" }, d.margin_pct == null ? "" : d.margin_pct + "%"), h("td", { class: "n" }, naira(d.total_costs_kobo), h("div", { class: "small muted" }, `own ${naira(d.own_kobo)} · items ${naira(d.items_kobo)} · general ${naira(d.general_kobo)}`)),
        h("td", { class: "n", style: d.result_kobo < 0 ? "color:var(--bad,#b3261e)" : "" }, naira(d.result_kobo)))),
      p.unallocated_kobo ? h("tr", {}, h("td", {}, "Not carried by any department"), h("td", {}), h("td", {}), h("td", {}), h("td", {}), h("td", { class: "n" }, naira(p.unallocated_kobo)), h("td", { class: "n" }, naira(-p.unallocated_kobo))) : null),
      h("p", { class: "small muted" }, p.note)));
    if (p.prepaid_kobo) box.append(h("div", { class: "note" }, `${naira(p.prepaid_kobo)} paid in advance belongs to coming months and is not counted here.`));
  }
  load();
}

// ---------------------------------------------------------------- deleted records (owner)
function deletedRecords(body) {
  (async () => {
    const rows = await attempt(() => get("/api/deleted"));
    if (!rows) return;
    body.append(h("p", { class: "muted small" }, "Profiles the owner deleted. They are gone from every list and report; this record is kept."));
    if (!rows.length) return body.append(h("p", { class: "muted" }, "Nothing has been deleted."));
    body.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Deleted", "Serial", "What it was", "Reason", "By"].map((t) => h("th", {}, t))),
      rows.map((r) => h("tr", {}, h("td", {}, fmtWhen(r.deleted_on)), h("td", { class: "bold" }, r.serial), h("td", {}, r.title), h("td", {}, r.reason), h("td", {}, r.by))))));
  })();
}
function deleteDialog(what, url, done) {
  const reason = h("input", { placeholder: "Why is it being deleted?" });
  modal(`Delete ${what}`, h("div", {}, h("p", { class: "muted" }, "It disappears from every list and report, and its own costs are cancelled. They are not moved to the farm or to other animals. A record of the deletion is kept. This cannot be undone."), field("Reason", reason)),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Keep it"), h("button", { class: "btn danger", onclick: async () => { if (await attempt(() => post(url, { reason: reason.value }))) { close(); toast("Deleted. A record was kept."); done(); } } }, "Delete")]);
}
