"use strict";
/* Phase 2.5: the cow and goat herd. Everyone can look an animal up by ear tag, weigh and report a health problem.
   Managers and owners also see costs, profit, health history, upkeep and the for-sale switch. */

const sexWord = (s) => (s === "male" ? "Male" : "Female");
const ago = (d) => (d == null ? "never weighed" : d === 0 ? "today" : d === 1 ? "yesterday" : `${d} days ago`);

// ---------------------------------------------------------------- dialogs shared by several tabs
function healthDialog(a, done) {
  const on = dateField(), problem = h("input", { placeholder: "What is wrong? e.g. limping on left leg" }), treat = h("input", { placeholder: "What was done? e.g. antibiotic injection" });
  const cost = isManager() ? nairaInput("Medicine cost in naira (optional)") : null;
  modal(`Health problem: ${a.tag}`, h("div", {}, h("p", { class: "muted small" }, "This goes on the animal's profile for the manager. Entries are never deleted, only corrected."),
    field("Date", on), field("Problem", problem), field("Treatment", treat), cost ? field("Medicine cost (naira)", cost) : null),
    (close) => [h("button", { class: "btn alt", onclick: () => { close(); if (done) done(); } }, "Cancel"), h("button", { class: "btn", onclick: async () => {
      if (await attempt(() => post(`/api/animals/${a.id}/health`, { recorded_on: on.value, problem: problem.value, treatment: treat.value, cost_kobo: cost && cost.value ? toKobo(cost.value) : 0 }))) { close(); toast("Saved on the animal's profile."); if (done) done(); }
    } }, "Save")]);
}
function weighDialog(a, done) {
  const on = dateField(), w = h("input", { type: "number", min: "0", step: "any", placeholder: "kg", autofocus: true });
  modal(`Weigh ${a.tag}`, h("div", {}, field("Date", on), field("Weight (kg)", w)),
    (close) => [h("button", { class: "btn alt", onclick: () => { close(); if (done) done(); } }, "Cancel"), h("button", { class: "btn", onclick: async () => { if (await attempt(() => post(`/api/animals/${a.id}/weights`, { weighed_on: on.value, weight_kg: w.value }))) { close(); toast("Weight saved."); if (done) done(); } } }, "Save")]);
}

// ---------------------------------------------------------------- find by tag
function tagCard(a, done) {
  return h("div", { class: "card" },
    h("div", { class: "row" }, h("h2", { class: "grow", style: "margin:0" }, a.tag), badge(a.status === "alive" ? (a.for_sale ? "For sale" : "Not for sale") : a.status, a.for_sale ? "green" : a.status === "alive" ? "amber" : "grey")),
    h("p", { class: "muted" }, `${a.product} · ${sexWord(a.sex)}${a.age ? " · " + a.age : ""}${a.breed ? " · " + a.breed : ""}`),
    h("div", { class: "kpis" }, kpi("Last weight", a.latest_weight == null ? "none" : `${qtyText(a.latest_weight)} kg`, a.latest_weighed_on ? "on " + fmtWhen(a.latest_weighed_on) : "needs weighing"),
      kpi("Price per kg", a.price_per_kg_kobo == null ? "not set" : naira(a.price_per_kg_kobo)), kpi("Estimated price", a.estimated_price_kobo == null ? "–" : naira(a.estimated_price_kobo), "from the last weight")),
    h("div", { class: "row" }, a.status === "alive" ? [h("button", { class: "btn alt", onclick: () => weighDialog(a, done) }, "Weigh"), h("button", { class: "btn alt", onclick: () => healthDialog(a, done) }, "Report health problem")] : null,
      isManager() ? h("button", { class: "btn", onclick: () => openProfile(a.id, done) }, "Open profile") : null));
}
function herdLookup(body) {
  const out = h("div", {}), q = h("input", { placeholder: "Type the serial number from the ear tag, e.g. COW-0001", style: "width:100%", autofocus: true });
  const run = async () => {
    clear(out);
    if (q.value.trim().length < 2) return;
    const r = await attempt(() => get("/api/animals/lookup?q=" + encodeURIComponent(q.value.trim())));
    if (!r) return;
    if (!r.length) out.append(h("p", { class: "muted" }, "No animal with that tag."));
    r.forEach((a) => out.append(tagCard(a, run)));
  };
  q.addEventListener("input", run);
  body.append(h("div", { class: "card" }, q), out);
}

// ---------------------------------------------------------------- weigh-in day
function herdWeighIn(body, redraw, pid) {
  (async () => {
    const rows = await attempt(() => get("/api/animals/weigh-in" + (pid ? `?product_id=${pid}` : "")));
    if (!rows) return;
    if (!rows.length) return body.append(h("p", { class: "muted" }, "No animals to weigh. A manager registers them under Herd > All animals."));
    const date = dateField(), inputs = new Map();
    body.append(h("div", { class: "note" }, "Weigh each animal and type its weight beside its tag. Those longest since their last weighing are first. Leave a row empty to skip it."), h("div", { class: "row" }, h("span", { class: "grow" }), h("label", {}, "Weighing date "), date));
    body.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Tag", "Kind", "Last weight", "Last weighed", "New weight (kg)"].map((t, i) => h("th", { class: i === 2 || i === 4 ? "n" : "" }, t))),
      rows.map((r) => { const inp = h("input", { type: "number", min: "0", step: "any", "aria-label": `Weight of ${r.tag}`, style: "width:110px;text-align:right" }); inputs.set(r.id, inp);
        return h("tr", {}, h("td", { class: "bold" }, r.tag), h("td", {}, `${r.product}, ${sexWord(r.sex).toLowerCase()}`), h("td", { class: "n" }, r.last_weight == null ? "–" : qtyText(r.last_weight) + " kg"),
          h("td", {}, r.due ? badge(ago(r.days_since), "amber") : ago(r.days_since)), h("td", { class: "n" }, inp)); }))));
    body.append(h("p", {}, h("button", { class: "btn big", onclick: async () => {
      const entries = [...inputs].filter(([, i]) => i.value !== "").map(([id, i]) => ({ animal_id: id, weight_kg: i.value }));
      if (!entries.length) return toast("Type at least one weight.", true);
      const r = await attempt(() => post("/api/animals/weigh-in", { weighed_on: date.value, entries }));
      if (r) { toast(`${r.saved} weights saved.`); redraw(); }
    } }, "Save weights")));
  })();
}

// ---------------------------------------------------------------- all animals (manager)
function herdList(body, redraw, pid) {
  const st = { q: "", status: "alive", sex: "" }, list = h("div", {});
  const add = async () => {
    const dams = ((await attempt(() => get("/api/animals?sex=female&status=alive"))) || []);
    const sex = choice([["male", "Male"], ["female", "Female"]]), src = choice([["bought", "Bought"], ["born", "Born on the farm"]]);
    const date = dateField(), cost = nairaInput("What you paid (naira)"), wt = h("input", { type: "number", min: "0", step: "any", placeholder: "kg" }), breed = h("input", { placeholder: "Breed (optional)" });
    const dob = h("input", { type: "date", max: todayIso() }), est = h("input", { type: "checkbox" }), tag = h("input", { placeholder: "Leave empty to generate one" });
    const mother = select([["", "Not known"], ...dams.map((d) => [d.id, `${d.tag}`])]);
    const costBox = field("Price paid (naira)", cost), dateLbl = h("label", {}, "Date bought");
    const sync = () => { const born = src.value === "born"; costBox.style.display = born ? "none" : ""; dateLbl.textContent = born ? "Date of birth" : "Date bought"; wtLbl.textContent = born ? "Birth weight (kg), needed to set its starting value" : "Weight now (kg, optional)"; };
    const wtLbl = h("label", {}, "Weight");
    src.addEventListener("change", sync);
    modal("Register an animal", h("div", {}, h("p", { class: "muted small" }, "Each animal gets an ear-tag serial number. Write or print it on the tag. A bought animal starts at the price paid; one born here starts at its birth weight times today's price per kg."),
      field("Sex", sex), field("Origin", src), h("div", { class: "field" }, dateLbl, date), costBox, h("div", { class: "field" }, wtLbl, wt),
      field("Date of birth (if known, for bought animals)", dob), h("label", {}, est, " This date of birth is an estimate"), field("Breed", breed), field("Mother (if born here)", mother), field("Serial number", tag)),
      (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
        const born = src.value === "born";
        const r = await attempt(() => post("/api/animals", { product_id: pid, sex: sex.value, source: src.value, acquired_on: date.value, tag: tag.value || null,
          purchase_cost_kobo: !born && cost.value ? toKobo(cost.value) : 0, weight_kg: wt.value || null, dob: born ? date.value : dob.value || null, dob_estimated: est.checked, breed: breed.value, mother_id: mother.value ? +mother.value : null }));
        if (r) { close(); toast(`Registered ${r.tag}. Write it on the ear tag.`); redraw(); }
      } }, "Save animal")]);
    sync();
  };
  const q = h("input", { placeholder: "Search by tag", style: "width:160px" }), status = select([["alive", "On the farm"], ["sold", "Sold"], ["died", "Died"], ["", "All"]]), sex = select([["", "Male and female"], ["male", "Male"], ["female", "Female"]]);
  const load = async () => {
    const qs = new URLSearchParams(); if (pid) qs.set("product_id", pid); if (st.status) qs.set("status", st.status); if (st.sex) qs.set("sex", st.sex); if (st.q) qs.set("q", st.q);
    const as = await attempt(() => get("/api/animals?" + qs));
    clear(list);
    if (!as) return;
    if (!as.length) return list.append(h("p", { class: "muted" }, "No animals match. Register one with the button above."));
    list.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Tag", "Kind", "Age", "Status", "Weight", "Carried cost", "Worth now", "Break-even / kg", ""].map((t, i) => h("th", { class: i > 3 ? "n" : "" }, t))),
      as.map((a) => h("tr", { class: "click", onclick: () => openProfile(a.id, load) }, h("td", { class: "bold" }, a.tag), h("td", {}, `${a.product}, ${sexWord(a.sex).toLowerCase()}`), h("td", {}, a.age || "–"),
        h("td", {}, badge(a.status === "alive" ? (a.for_sale ? "For sale" : "Not for sale") : a.status, a.for_sale ? "green" : a.status === "alive" ? "amber" : "grey")),
        h("td", { class: "n" }, a.latest_weight == null ? "–" : qtyText(a.latest_weight) + " kg"), h("td", { class: "n" }, naira(a.carried_cost_kobo)),
        h("td", { class: "n" }, a.estimated_value_kobo == null ? (a.sold_for_kobo != null ? naira(a.sold_for_kobo) : "–") : naira(a.estimated_value_kobo)),
        h("td", { class: "n" }, a.break_even_per_kg_kobo == null ? "–" : naira(a.break_even_per_kg_kobo)),
        h("td", {}, a.underwater ? badge("Costs more than it is worth", "red") : a.slow_gainer ? badge("Not gaining", "amber") : null))))));
  };
  q.addEventListener("input", () => { st.q = q.value.trim(); load(); }); status.addEventListener("change", () => { st.status = status.value; load(); }); sex.addEventListener("change", () => { st.sex = sex.value; load(); });
  body.append(h("div", { class: "row" }, q, status, sex, h("span", { class: "grow" }), h("button", { class: "btn", onclick: add }, "+ Register animal")), list);
  load();
}

// ---------------------------------------------------------------- one animal's profile (manager)
async function openProfile(id, done) {
  const a = await attempt(() => get(`/api/animals/${id}`));
  if (!a) return;
  const refresh = () => { openProfile(id, done); if (done) done(); };
  const parts = [];
  parts.push(h("p", { class: "muted" }, `${a.product} · ${sexWord(a.sex)}${a.age ? " · " + a.age + (a.dob_estimated ? " (estimated)" : "") : ""}${a.breed ? " · " + a.breed : ""} · ${a.source === "born" ? "born on the farm" + (a.mother_tag ? ", mother " + a.mother_tag : "") : "bought"} · here since ${fmtWhen(a.acquired_on)}`));
  const money = [kpi("Started at", naira(a.start_value_kobo), a.source === "born" ? "birth weight × price per kg" : "price paid"), kpi("Medicine and direct costs", naira(a.direct_costs_kobo)),
    kpi("Share of upkeep", naira(a.upkeep_kobo), a.for_sale ? "feed, power, wages… while up for sale" : "none: only animals for sale carry upkeep"), kpi("Carried cost", naira(a.carried_cost_kobo), "all of the above")];
  parts.push(h("div", { class: "kpis" }, money));
  if (a.sold_for_kobo != null) parts.push(h("div", { class: "kpis" }, kpi("Sold for", naira(a.sold_for_kobo), `${qtyText(a.sold_weight)} kg`), kpi("Profit over what it cost", naira(a.growth_profit_kobo), "after its starting value"),
    kpi("Cash profit", naira(a.cash_profit_kobo), a.source === "born" ? "its starting value was never paid in cash" : "same as above for a bought animal"), kpi("Break-even was", naira(a.break_even_per_kg_kobo) + " / kg")));
  else if (a.status === "alive") {
    parts.push(h("div", { class: "kpis" }, kpi("Weight", a.latest_weight == null ? "never weighed" : qtyText(a.latest_weight) + " kg", a.gain_28d_kg == null ? "needs 2 weeks of weights" : `${a.gain_28d_kg >= 0 ? "+" : ""}${a.gain_28d_kg} kg in 28 days`),
      kpi("Worth now", a.estimated_value_kobo == null ? "–" : naira(a.estimated_value_kobo), a.price_per_kg_kobo ? `at ${naira(a.price_per_kg_kobo)} / kg` : ""), kpi("Break-even price", a.break_even_per_kg_kobo == null ? "–" : naira(a.break_even_per_kg_kobo) + " / kg", "carried cost ÷ weight"),
      a.needed_per_kg_kobo ? kpi("Price per kg for your profit", naira(a.needed_per_kg_kobo) + " / kg", `carried cost + ${a.markup_bp / 100}% ÷ weight`) : null));
    if (a.underwater) parts.push(h("div", { class: "note" }, "This animal has cost more to keep than it would sell for today."));
    if (a.slow_gainer) parts.push(h("div", { class: "note" }, "It has barely gained weight in 4 weeks, but its upkeep keeps adding up."));
    if (a.keep_month) { const k = a.keep_month; parts.push(h("p", { class: "small" }, `Keeping it one more month costs about ${naira(k.cost_kobo)} in upkeep` + (k.expected_gain_kg != null ? ` and adds about ${qtyText(k.expected_gain_kg)} kg (${naira(k.expected_value_kobo)}): ${k.verdict === "keep" ? "worth keeping on current growth" : "consider selling soon"}.` : ". Not enough weights yet to estimate growth."))); }
  }
  if (a.weights && a.weights.length) parts.push(h("div", {}, h("h3", {}, "Weights"), h("div", { class: "small" }, a.weights.slice(-12).map((w) => `${fmtWhen(w.on)}: ${qtyText(w.kg)} kg`).join(" · "))));
  // health
  parts.push(h("div", {}, h("div", { class: "row" }, h("h3", { class: "grow" }, "Health record"), a.status === "alive" ? h("button", { class: "btn alt", onclick: () => healthDialog(a, refresh) }, "+ Add entry") : null),
    a.health.length ? a.health.map((e) => h("div", { class: "note", style: e.corrected ? "opacity:.55" : "" },
      h("div", {}, h("strong", {}, fmtWhen(e.recorded_on)), ` · ${e.problem}`, e.treatment ? ` → ${e.treatment}` : "", e.cost_kobo ? ` · ${naira(e.cost_kobo)}` : "", e.corrected ? " (corrected, see newer entry)" : "", e.is_correction ? ` (correction: ${e.correction_reason})` : ""),
      h("div", { class: "small muted" }, `recorded by ${e.by}`, e.corrected ? null : [" · ", h("button", { class: "link", onclick: () => correctDialog(e, refresh) }, "Correct")]))) : h("p", { class: "muted small" }, "No health problems recorded.")));
  if (a.sale_log.length) parts.push(h("div", { class: "small muted" }, "For-sale changes: " + a.sale_log.map((s) => `${s.for_sale ? "put up for sale" : "held back"} by ${s.by} (${s.reason})`).join("; ")));
  modal(`${a.tag}`, h("div", {}, parts), (close) => [
    a.status === "alive" ? h("button", { class: "btn alt", onclick: () => saleDialog(a, close, refresh) }, a.for_sale ? "Hold back from sale" : "Put up for sale") : null,
    a.status === "alive" ? h("button", { class: "btn alt", onclick: () => weighDialog(a, refresh) }, "Weigh") : null,
    a.status === "alive" ? h("button", { class: "btn alt", onclick: async () => { if (confirm(`Mark ${a.tag} as died? This cannot be undone.`)) { if (await attempt(() => post(`/api/animals/${a.id}/died`))) { close(); if (done) done(); } } } }, "Died") : null,
    FC.me.role === "owner" && a.status !== "sold" ? h("button", { class: "btn alt", onclick: () => { close(); deleteDialog(a.tag, `/api/animals/${a.id}/delete`, () => { if (done) done(); }); } }, "Delete profile") : null,
    h("button", { class: "btn", onclick: () => { close(); if (done) done(); } }, "Close")]);
}
function correctDialog(e, refresh) {
  const on = h("input", { type: "date", value: e.recorded_on, max: todayIso() }), problem = h("input", { value: e.problem }), treat = h("input", { value: e.treatment }), cost = nairaInput(); cost.value = e.cost_kobo ? e.cost_kobo / 100 : "";
  const reason = h("input", { placeholder: "Why is the old entry wrong?" });
  modal("Correct health entry", h("div", {}, h("p", { class: "muted small" }, "The old entry stays on the record, marked as corrected."), field("Date", on), field("Problem", problem), field("Treatment", treat), field("Medicine cost (naira)", cost), field("Reason for the correction", reason)),
    (close) => [h("button", { class: "btn alt", onclick: () => { close(); refresh(); } }, "Cancel"), h("button", { class: "btn", onclick: async () => {
      if (await attempt(() => post(`/api/health/${e.id}/correct`, { recorded_on: on.value, problem: problem.value, treatment: treat.value, cost_kobo: cost.value === "" ? 0 : toKobo(cost.value), reason: reason.value }))) { close(); refresh(); }
    } }, "Save correction")]);
}
function saleDialog(a, closeProfile, refresh) {
  const reason = h("input", { placeholder: a.for_sale ? "e.g. keeping as breeding sire" : "e.g. culling: too old to breed" });
  modal(a.for_sale ? `Hold back ${a.tag}` : `Put ${a.tag} up for sale`, h("div", {}, h("p", { class: "muted" }, a.for_sale ? "The counter will no longer be able to sell this animal." : "The counter will be able to sell this animal. This is logged with your name."), field("Reason", reason)),
    (close) => [h("button", { class: "btn alt", onclick: () => { close(); refresh(); } }, "Cancel"), h("button", { class: "btn", onclick: async () => { if (await attempt(() => post(`/api/animals/${a.id}/for-sale`, { for_sale: !a.for_sale, reason: reason.value }))) { close(); closeProfile(); refresh(); } } }, "Confirm")]);
}

// ---------------------------------------------------------------- herd upkeep (manager)
function herdUpkeep(body, redraw, d) {
  const pid = d.product_id;
  const addPool = () => expenseDialog({ scope: "department", department_id: d.id, lock: true, title: `Cost for ${d.name}` }, redraw);
  const pricing = h("div", {});
  body.append(h("div", { class: "row" }, h("span", { class: "grow muted small" }, `Costs of the ${d.name} department (feed, bedding, pen repairs). Farm-wide bills such as wages and electricity are added automatically from general costs. All of it is shared between the animals by weight and days on the farm.`), h("button", { class: "btn", onclick: addPool }, "+ Add cost")), pricing);
  (async () => {
    const kinds = await attempt(() => get("/api/herd/kinds")); const k = (kinds || []).find((x) => x.id === pid);
    if (!k) return;
    const method = choice([["cost", "By cost plus profit"], ["weight", "By weight (price per kg)"]], k.pricing_method), pct = h("input", { type: "number", step: "any", min: "0", value: k.markup_pct, style: "width:90px" });
    pricing.append(h("div", { class: "card" }, h("h2", {}, "How these animals are priced"), method, h("div", { class: "row" }, h("span", {}, "Profit on top of cost (%)"), pct,
      h("button", { class: "btn alt", onclick: async () => { if (await attempt(() => patch(`/api/herd/kinds/${pid}/pricing`, { method: method.value, markup_pct: pct.value || 0 }))) toast("Pricing saved."); } }, "Save"))));
  })();
  (async () => {
    const [c, sig] = (await attempt(() => Promise.all([get(`/api/herd/costs?product_id=${pid}`), get(`/api/herd/signals?product_id=${pid}`)]))) || [];
    if (!c) return;
    const o = c.overview;
    body.append(h("div", { class: "kpis" }, kpi("Shared costs recorded", naira(o.pool_spent_kobo)), kpi("Carried by animals for sale", naira(o.to_animals_for_sale_kobo)), kpi("Upkeep of animals not for sale", naira(o.held_upkeep_kobo), "breeders and growing animals: a real cost of the herd, kept off the price of the animals for sale"),
      kpi("Carried by sold or dead animals", naira(o.to_sold_or_dead_kobo))));
    if (o.unallocated_kobo) body.append(h("div", { class: "note" }, `${naira(o.unallocated_kobo)} was spent in months when no animal had a weight on record, so it is not charged to any animal. Add weights for those months.`));
    if (o.break_even_per_kg_for_sale_kobo) body.append(h("div", { class: "card" }, h("h2", {}, "Break-even price per kg"), h("p", {}, `Animals for sale (${qtyText(o.kg_for_sale)} kg in total): ${naira(o.break_even_per_kg_for_sale_kobo)} per kg to cover what they have cost.`),
      h("p", {}, `Counting the upkeep of animals not for sale too: ${naira(o.break_even_per_kg_with_unsold_upkeep_kobo)} per kg. This is the true floor if the males sold must also pay for the rest of the herd.`),
      h("p", { class: "small muted" }, "A guide for your decisions. Prices are still set per kg by weight, not by cost.")));
    body.append(h("div", { class: "card" }, h("h2", {}, "Animals to look at"), sig.length ? sig.map((s) => h("div", { class: "note" }, h("strong", {}, s.tag), ` (${s.product}): `,
      s.underwater ? "costs more than it is worth. " : "", s.slow_gainer ? `barely gaining (${s.gain_28d_kg} kg in 28 days). ` : "", s.keep_month && s.keep_month.verdict === "sell soon" ? `Another month costs ${naira(s.keep_month.cost_kobo)} and adds ${naira(s.keep_month.expected_value_kobo || 0)}.` : ""))
      : h("p", { class: "muted" }, "Nothing flagged. Signals need at least two weeks of weights.")));
    body.append(h("div", { class: "card scroll" }, h("h2", {}, "Month by month"), c.months.length ? h("table", {}, h("tr", {}, ["Month", "Shared cost", "Animals", "Cost per kg per day", "Biggest shares"].map((t, i) => h("th", { class: i === 1 || i === 3 ? "n" : "" }, t))),
      c.months.map((m) => h("tr", {}, h("td", {}, m.month), h("td", { class: "n" }, naira(m.pool_kobo)), h("td", {}, m.animals), h("td", { class: "n" }, m.rate_per_kg_day_kobo == null ? "–" : naira(Math.round(m.rate_per_kg_day_kobo))),
        h("td", { class: "small" }, m.shares.slice(0, 3).map((s) => `${s.tag} ${naira(s.amount_kobo)}`).join(", "))))) : h("p", { class: "muted" }, "No shared costs recorded yet."), h("p", { class: "small muted" }, c.note)));
  })();
}
