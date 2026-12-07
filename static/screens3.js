"use strict";
/* Reports, prices and settings (manager and owner). */

function bars(points, fmt, highlight) {
  const max = Math.max(1, ...points.map((p) => p.value));
  const best = highlight ? points.reduce((b, p) => (p.value > (b ? b.value : -1) ? p : b), null) : null;
  return h("div", {}, h("div", { class: "bars" }, points.map((p) => h("div", { class: "bar" + (best && p === best && p.value > 0 ? " best" : ""), style: `height:${Math.max(2, (p.value / max) * 100)}%`, title: `${p.label}: ${fmt(p.value)}` }))),
    h("div", { class: "barlbl" }, points.map((p) => h("span", {}, p.short || p.label))));
}
const kpi = (label, value, sub) => h("div", { class: "kpi" }, h("div", { class: "v" }, value), h("div", { class: "l" }, label), sub ? h("div", { class: "small muted" }, sub) : null);
const monthName = (ym) => { const [y, m] = ym.split("-"); return ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+m - 1] + " " + y; };

// ---------------------------------------------------------------- REPORTS
function monthPdf() {
  const t = todayIso(), prev = new Date(+t.slice(0, 4), +t.slice(5, 7) - 2, 1), val = `${prev.getFullYear()}-${String(prev.getMonth() + 1).padStart(2, "0")}`;
  const m = h("input", { type: "month", value: val, max: t.slice(0, 7), style: "width:150px" });
  return h("div", { class: "row" }, m, h("button", { class: "btn alt", onclick: () => window.open(`/api/reports/monthly.pdf?month=${m.value}`, "_blank") }, "Month-end report (PDF)"));
}
FC.sub.overview = function (view) {
  const ranges = { today: ["Today", () => [todayIso(), todayIso()]], "7": ["Last 7 days", () => [addDays(todayIso(), -6), todayIso()]], "30": ["Last 30 days", () => [addDays(todayIso(), -29), todayIso()]],
    month: ["This month", () => [todayIso().slice(0, 8) + "01", todayIso()]], "90": ["Last 90 days", () => [addDays(todayIso(), -89), todayIso()]], "365": ["Last 12 months", () => [addDays(todayIso(), -364), todayIso()]] };
  const st = { range: "30", closeDay: todayIso() };
  const body = h("div", {});
  const sel = h("select", { onchange: (e) => { st.range = e.target.value; load(); } }, Object.entries(ranges).map(([k, [t]]) => h("option", { value: k, selected: k === st.range }, t)));

  async function load() {
    const [from, to] = ranges[st.range][1]();
    const days = (new Date(to) - new Date(from)) / 86400000 + 1;
    const gran = days <= 45 ? "day" : days <= 120 ? "week" : "month";
    const q = `from=${from}&to=${to}`;
    clear(body).append(h("p", { class: "muted" }, "Loading…"));
    const res = await attempt(() => Promise.all([get(`/api/reports/overview?${q}`), get(`/api/reports/products?${q}`), get(`/api/reports/timeseries?granularity=${gran}&${q}`),
      get("/api/reports/months"), get(`/api/reports/patterns?${q}`), get("/api/alerts"), get("/api/attention")]));
    if (!res) return;
    const [ov, pr, ts, mo, pat, alerts, attn] = res;
    clear(body);
    if (alerts.length) body.append(h("div", { class: "card" }, h("div", { class: "row" }, h("h2", { class: "grow" }, "Needs your attention"), h("button", { class: "btn alt", onclick: async () => { await attempt(() => post("/api/alerts/read")); load(); refreshAlertBadge(); } }, "Mark all as seen")),
      alerts.map((a) => h("div", { class: "note" }, `${fmtWhen(a.created_at)} · ${a.message}`))));
    if (attn.length) body.append(h("div", { class: "card" }, h("h2", {}, "Stock and pre-orders"), attn.map((a) => h("div", { class: "note" }, a.message))));
    body.append(h("div", { class: "kpis" }, kpi("Sales (items)", naira(ov.revenue_kobo)), kpi("Orders", ov.orders, `average ${naira(ov.avg_order_kobo)}`),
      kpi("Gross profit", ov.gross_profit_kobo == null ? "Set costs" : naira(ov.gross_profit_kobo), ov.margin_pct == null ? "enter costs under Prices" : `${ov.margin_pct}% margin · costs known for ${ov.cost_coverage_pct}% of sales`),
      kpi("Late fees", naira(ov.late_fees_kobo)), kpi("Deposits held", naira(ov.deposits_held_kobo), "not sales until collected")));
    if (ov.margin_pct != null && ov.margin_pct < 0) body.append(h("div", { class: "note red" }, "Profit is negative in this period. If that is not true, the costs entered under Prices are probably wrong: a cost is for ONE kg or ONE egg, not a crate. Costs saved on past sales are not changed when you correct a cost."));
    const label = (p) => (gran === "month" ? monthName(p.period) : p.period.slice(5));
    body.append(h("div", { class: "card" }, h("h2", {}, `Sales by ${gran}`), ts.points.length ? bars(ts.points.map((p) => ({ value: p.revenue_kobo, label: label(p), short: gran === "day" ? p.period.slice(8) : label(p) })), naira, true) : h("p", { class: "muted" }, "No sales in this period.")));

    const sellers = pr.best_sellers.filter((p) => p.revenue_kobo > 0);
    body.append(h("div", { class: "card scroll" }, h("h2", {}, "Best sellers"), h("p", { class: "small muted" }, "Ranked by money earned, so kilograms and crates can be compared fairly."), sellers.length ? h("table", {},
      h("tr", {}, ["Product", "Sold", "Sales", "Share", "Profit", "Margin"].map((t, i) => h("th", { class: i ? "n" : "" }, t))),
      sellers.map((p, i) => h("tr", {}, h("td", {}, `${i + 1}. ${p.name}`), h("td", { class: "n" }, `${qtyText(p.qty)} ${p.unit}`), h("td", { class: "n bold" }, naira(p.revenue_kobo)), h("td", { class: "n" }, p.share_pct + "%"),
        h("td", { class: "n" }, p.gross_profit_kobo == null ? "–" : naira(p.gross_profit_kobo)), h("td", { class: "n" }, p.margin_pct == null ? "–" : p.margin_pct + "%")))) : h("p", { class: "muted" }, "No sales in this period.")));
    body.append(h("div", { class: "card scroll" }, h("h2", {}, "Slow movers"), h("p", { class: "small muted" }, "Lowest sales first. “Stuck” means no sale for 14 days or more (the owner can change this in Settings)."), h("table", {},
      h("tr", {}, ["Product", "Sold in period", "Sales", "Last sold"].map((t, i) => h("th", { class: i ? "n" : "" }, t)), h("th", {}, "")),
      pr.slow_movers.slice(0, 8).map((p) => h("tr", {}, h("td", {}, p.name), h("td", { class: "n" }, `${qtyText(p.qty)} ${p.unit}`), h("td", { class: "n" }, naira(p.revenue_kobo)),
        h("td", { class: "n" }, p.last_sold ? `${p.last_sold} (${p.days_since_last_sale}d ago)` : "never"), h("td", {}, p.stuck ? badge("stuck", "red") : null))))));

    // months
    const signed = (n) => (n > 0 ? "+" : "") + n + "%";
    const topText = (m) => "Top: " + m.top_products.map((t) => `${t.name} ${t.share_pct}%`).join(", ");
    const why = (m) => {
      if (m.partial) return "";
      if (!m.driver) return topText(m);
      const drv = (m.product_drivers || []).slice(0, 2).map((d) => `${d.name} ${d.vs_average_kobo > 0 ? "up" : "down"} ${naira(Math.abs(d.vs_average_kobo))}`).join(", ");
      return `${m.driver} (${signed(m.orders_vs_average_pct)} orders, ${signed(m.avg_order_vs_average_pct)} order size). ${drv ? "Biggest movers: " + drv + ". " : ""}${topText(m)}`;
    };
    const monthRow = (m) => h("tr", {},
      h("td", {}, monthName(m.month), m.month === mo.best ? " ⭐" : "", m.partial ? h("span", { class: "muted small" }, " (month not finished)") : null),
      h("td", { class: "n bold" }, naira(m.revenue_kobo)), h("td", { class: "n" }, m.orders), h("td", { class: "n" }, naira(m.avg_order_kobo)),
      h("td", { class: "n" }, m.partial ? "–" : signed(m.vs_average_pct)), h("td", { class: "small" }, m.events && m.events.length ? [badge(m.events.join(", "), "blue"), " "] : null, why(m)));
    const monthHead = ["Month", "Sales", "Orders", "Average order", "Compared with average month", "What made it stand out"];
    const months = mo.months;
    body.append(h("div", { class: "card scroll" }, h("h2", {}, "Which months sold most"),
      months.length
        ? h("div", {}, bars(months.map((m) => ({ value: m.revenue_kobo, label: monthName(m.month) + (m.partial ? " (so far)" : ""), short: m.month.slice(5) })), naira, true),
            h("table", { style: "margin-top:10px" }, h("tr", {}, monthHead.map((t, i) => h("th", { class: i && i < 5 ? "n" : "" }, t))), [...months].reverse().map(monthRow)))
        : h("p", { class: "muted" }, "Month rankings appear after the first sales.")));

    body.append(h("div", { class: "card" }, h("h2", {}, "When customers buy"), h("div", { class: "two" },
      h("div", {}, h("h3", {}, "By day of the week"), bars(pat.by_weekday.map((d) => ({ value: d.revenue_kobo, label: d.weekday, short: d.weekday.slice(0, 3) })), naira, true)),
      h("div", {}, h("h3", {}, "By hour of the day"), bars(pat.by_hour.filter((x) => x.hour >= 5 && x.hour <= 21).map((d) => ({ value: d.revenue_kobo, label: d.hour + ":00", short: String(d.hour) })), naira, true)))));

    const closeBox = h("div", {});
    body.append(h("div", { class: "card scroll" }, h("div", { class: "row" }, h("h2", { class: "grow" }, "Daily close"), h("input", { type: "date", value: st.closeDay, onchange: (e) => { st.closeDay = e.target.value || todayIso(); loadClose(closeBox); } })), closeBox));
    loadClose(closeBox);
  }

  async function loadClose(box) {
    const d = await attempt(() => get("/api/reports/daily-close?day=" + st.closeDay));
    clear(box);
    if (!d) return;
    const m = ["cash", "transfer", "pos"];
    box.append(h("div", { class: "kpis" }, kpi("Sales", naira(d.sales_kobo), `${d.orders} orders${d.voided ? ` · ${d.voided} void` : ""}`), kpi("Gross profit", d.gross_profit_kobo == null ? "–" : naira(d.gross_profit_kobo)),
      kpi("Deposit applied", naira(d.deposit_applied_kobo), "from earlier pre-orders"), kpi("Deposits held now", naira(d.deposits_held_total_kobo))),
      h("table", {}, h("tr", {}, h("th", {}, "Money received today"), h("th", { class: "n" }, "Total"), h("th", { class: "n" }, "Of which deposits")),
        m.map((x) => h("tr", {}, h("td", {}, x.toUpperCase()), h("td", { class: "n bold" }, naira(d.money_in_kobo[x] || 0)), h("td", { class: "n" }, naira(d.deposits_taken_kobo[x] || 0))))),
      h("h3", {}, "By cashier"), h("table", {}, d.by_cashier.map((c) => h("tr", {}, h("td", {}, c.cashier), h("td", { class: "n" }, `${c.orders} orders`), h("td", { class: "n bold" }, naira(c.sales_kobo))))),
      h("h3", {}, "Shifts"), d.shifts.length ? h("table", {}, h("tr", {}, ["Cashier", "Opened", "Closed", "Expected cash", "Counted", "Difference"].map((t, i) => h("th", { class: i > 2 ? "n" : "" }, t))),
        d.shifts.map((s) => h("tr", {}, h("td", {}, s.cashier), h("td", {}, fmtWhen(s.opened_at)), h("td", {}, s.closed_at ? fmtWhen(s.closed_at) : badge("open", "amber")), h("td", { class: "n" }, naira(s.expected_cash_kobo)),
          h("td", { class: "n" }, s.counted_cash_kobo == null ? "–" : naira(s.counted_cash_kobo)), h("td", { class: "n bold" }, s.variance_kobo == null ? "–" : s.variance_kobo === 0 ? "Exact" : naira(s.variance_kobo))))) : h("p", { class: "muted" }, "No shifts."));
  }

  view.append(h("div", { class: "row" }, h("h2", { class: "grow" }, "Sales and money"), monthPdf(), sel), body);
  load();
};

// ---------------------------------------------------------------- PRICES AND PRODUCTS
FC.screens.prices = async function (view) {
  const box = h("div", {}), logBox = h("div", {});
  const reason = h("input", { placeholder: "Reason for a price change (optional)", style: "width:100%" });

  async function load() {
    await loadProducts();
    const prods = FC.products;
    const cfg = (await attempt(() => get("/api/settings"))) || {};
    const low = parseFloat(cfg.margin_low_pct || "10"), high = parseFloat(cfg.margin_high_pct || "30");
    const verdict = (pr, co) => (co > 0 && pr >= co ? (((pr - co) * 100) / co < low ? "low" : ((pr - co) * 100) / co > high ? "high" : "ok") : pr < co ? "loss" : "ok");
    clear(box).append(h("div", { class: "card scroll" }, h("h2", {}, "Prices and costs"),
      h("p", { class: "small muted" }, "Costs of eggs, dressed chicken, fish and layer meat update by themselves from your batches and general costs. Prices are per kg (or per egg for eggs; a crate is 30 eggs). Costs are what ONE kg (or ONE egg, for eggs) costs the farm to produce: total production cost divided by the kg or eggs produced. Never enter a crate cost here. Cashiers never see costs. A price change applies to new orders only; old orders keep their price."),
      h("table", {}, h("tr", {}, h("th", {}, "Product"), h("th", {}, "Sold by"), h("th", {}, "Price (naira)"), h("th", { class: "n" }, "Price per sale unit"), h("th", {}, "Cost (naira)"), h("th", {}, "Active"), h("th", {})),
        prods.map((p) => {
          const price = h("input", { type: "number", min: "0", step: "any", style: "width:110px", value: p.price_per_base_kobo != null ? p.price_per_base_kobo / 100 : "", placeholder: "not set", "aria-label": `Price of ${p.name}` });
          const cost = h("input", { type: "number", min: "0", step: "any", style: "width:110px", value: p.cost_per_base_kobo != null ? p.cost_per_base_kobo / 100 : "", placeholder: "not set", "aria-label": `Cost of ${p.name}` });
          const active = h("input", { type: "checkbox", checked: p.active });
          const preview = h("div", { class: "small" });
          const showPreview = () => {
            const pr = price.value === "" ? null : toKobo(price.value), co = cost.value === "" ? null : toKobo(cost.value);
            const n = p.base_per_sale_unit;
            if (pr == null || co == null) { preview.textContent = co == null ? "" : "Set a price to see the profit."; preview.className = "small muted"; return; }
            const gain = (pr - co) * n, pct = pr ? Math.round(((pr - co) * 1000) / pr) / 10 : 0;
            const perUnit = p.sale_unit === p.base_unit ? "" : ` per ${p.sale_unit}`;
            preview.className = "small " + (gain < 0 ? "bold" : "muted");
            preview.style.color = gain < 0 ? "var(--red)" : "";
            const v = verdict(pr, co), over = co > 0 ? Math.round(((pr - co) * 1000) / co) / 10 : 0;
            const tag = v === "low" ? ` · TOO LOW: only ${over}% over cost (you want at least ${low}%)` : v === "high" ? ` · TOO HIGH: ${over}% over cost (above ${high}%): customers may walk away` : "";
            if (v === "low" || v === "high") { preview.style.color = "var(--amber, #b26a00)"; preview.className = "small bold"; }
            preview.textContent = (n > 1 ? `Cost ${naira(co * n)} per ${p.sale_unit}. ` : "") + (gain < 0 ? `LOSS of ${naira(-gain)}${perUnit} (${pct}%)` : `Profit ${naira(gain)}${perUnit} (${pct}%)`) + tag;
          };
          price.addEventListener("input", showPreview); cost.addEventListener("input", showPreview); showPreview();
          return h("tr", { style: p.active ? "" : "opacity:.55" }, h("td", {}, h("strong", {}, p.name), h("div", { class: "small muted" }, p.family + " · " + p.category)),
            h("td", {}, p.base_per_sale_unit > 1 ? `${p.sale_unit} (${p.base_per_sale_unit} ${p.base_unit}s)` : p.sale_unit),
            h("td", {}, price, h("span", { class: "small muted" }, ` per ${p.base_unit}`)), h("td", { class: "n" }, p.price_per_sale_unit_kobo != null ? `${naira(p.price_per_sale_unit_kobo)} / ${p.sale_unit}` : "–"),
            h("td", {}, cost, h("span", { class: "small muted" }, ` per ${p.base_unit}`), preview), h("td", {}, active),
            h("td", {}, h("button", { class: "btn", onclick: async () => {
              const newPrice = price.value === "" ? null : toKobo(price.value);
              const newCost = cost.value === "" ? null : toKobo(cost.value);
              const finalPrice = newPrice != null ? newPrice : p.price_per_base_kobo;
              if (newCost != null && finalPrice != null && newCost > finalPrice &&
                  !confirm(`${p.name}: the cost (${naira(newCost)} per ${p.base_unit}) is higher than the price (${naira(finalPrice)} per ${p.base_unit}). Every sale would be a loss. Is the cost per ${p.base_unit}, not per ${p.sale_unit}? Save anyway?`)) return;
              const fc = newCost != null ? newCost : p.cost_per_base_kobo, vv = fc && finalPrice ? verdict(finalPrice, fc) : "ok";
              if ((vv === "low" || vv === "high") && !confirm(`${p.name}: this price is ${vv === "low" ? `too low (under ${low}% over cost)` : `too high (over ${high}% over cost)`}. Save anyway?`)) return;
              if (newPrice && p.price_per_base_kobo && Math.abs(newPrice - p.price_per_base_kobo) * 100 >= 15 * p.price_per_base_kobo &&
                  !confirm(`${p.name}: ${naira(p.price_per_base_kobo)} → ${naira(newPrice)}. That is a big change and the owner will be alerted. Continue?`)) return;
              const ok = await attempt(async () => {
                if (newPrice && newPrice !== p.price_per_base_kobo) await put(`/api/products/${p.id}/price`, { price_kobo: newPrice, reason: reason.value });
                if (cost.value !== "" && toKobo(cost.value) !== p.cost_per_base_kobo) await put(`/api/products/${p.id}/cost`, { cost_kobo: toKobo(cost.value) });
                if (active.checked !== p.active) await patch(`/api/products/${p.id}`, { active: active.checked });
                return true;
              });
              if (ok) { toast(`${p.name} saved.`); load(); loadLog(); }
            } }, "Save")));
        }))));
    box.insertBefore(h("div", { class: "card" }, h("div", { class: "row" }, h("strong", {}, "Reason (optional):"), h("span", { class: "grow" }, reason))), box.firstChild);
    addForm();
  }

  function addForm() {
    const f = { name: h("input"), family: h("input", { placeholder: "e.g. Chicken (so variants group together)" }), category: h("select", {}, ["poultry", "livestock", "fish", "eggs", "other"].map((c) => h("option", { value: c }, c))),
      unit: h("input", { value: "kg" }), base: h("input", { placeholder: "same as above" }), per: h("input", { type: "number", min: "1", value: "1" }), frac: h("input", { type: "checkbox", checked: true }), price: h("input", { type: "number", min: "0", step: "any" }) };
    box.append(h("div", { class: "card" }, h("h2", {}, "Add a product"), h("p", { class: "small muted" }, "Examples: “Catfish - Smoked” (kg), “Eggs - Medium” (sold by crate, base unit egg, 30 per crate, no decimals), “Palm oil” (litre)."),
      h("div", { class: "two" }, field("Name", f.name), field("Family (groups variants)", f.family), field("Category", f.category), field("Sold by (unit)", f.unit), field("Price is per (base unit)", f.base), field("Base units in one sale unit", f.per), field("Starting price per base unit (naira)", f.price),
        h("label", { style: "display:flex;gap:8px;align-items:center" }, f.frac, "Can be sold in decimals (2.5 kg)")),
      h("button", { class: "btn", onclick: async () => {
        const r = await attempt(() => post("/api/products", { name: f.name.value, family: f.family.value || null, category: f.category.value, sale_unit: f.unit.value, base_unit: f.base.value || null, base_per_sale_unit: +f.per.value || 1, allow_fraction: f.frac.checked, price_per_base_kobo: f.price.value ? toKobo(f.price.value) : null }));
        if (r) { toast(`${r.name} added.`); load(); }
      } }, "Add product")));
  }

  async function loadLog() {
    const log = await attempt(() => get("/api/price-log"));
    clear(logBox);
    if (!log) return;
    logBox.append(h("div", { class: "card scroll" }, h("h2", {}, "Price change log"), log.length ? h("table", {}, h("tr", {}, ["When", "Product", "Old", "New", "By", "Reason"].map((t, i) => h("th", { class: i === 2 || i === 3 ? "n" : "" }, t))),
      log.map((l) => h("tr", {}, h("td", {}, fmtWhen(l.at)), h("td", {}, l.product, l.large ? [" ", badge("large", "amber")] : null), h("td", { class: "n" }, l.old_kobo == null ? "–" : naira(l.old_kobo)), h("td", { class: "n bold" }, `${naira(l.new_kobo)} / ${l.base_unit}`), h("td", {}, l.by), h("td", { class: "small" }, l.reason)))) : h("p", { class: "muted" }, "No price changes yet.")));
  }

  view.append(h("h1", {}, "Prices and products"), box, logBox);
  load(); loadLog();
};

// ---------------------------------------------------------------- SETTINGS (staff, rules, backup)
FC.screens.settings = function (view) {
  const owner = FC.me.role === "owner";
  const rules = h("div", {}), staff = h("div", {}), activity = h("div", {}), data = h("div", {});

  async function loadRules() {
    const s = await attempt(() => get("/api/settings"));
    if (!s) return;
    const f = {
      business_name: h("input", { value: s.business_name, disabled: !owner }), business_phone: h("input", { value: s.business_phone, disabled: !owner }), receipt_footer: h("input", { value: s.receipt_footer, disabled: !owner }),
      preorder_hold_hours: h("input", { type: "number", min: "0", value: s.preorder_hold_hours, disabled: !owner }), late_fee_pct: h("input", { type: "number", min: "0", step: "0.01", value: s.late_fee_bp / 100, disabled: !owner }),
      large_price_change_pct: h("input", { type: "number", min: "0", value: s.large_price_change_pct, disabled: !owner }), slow_mover_days: h("input", { type: "number", min: "0", value: s.slow_mover_days, disabled: !owner }),
      margin_low_pct: h("input", { type: "number", min: "0", value: s.margin_low_pct, disabled: !owner }), margin_high_pct: h("input", { type: "number", min: "0", value: s.margin_high_pct, disabled: !owner }), cancel_fee: h("input", { type: "number", min: "0", max: "100", value: s.preorder_cancel_fee_pct, disabled: !owner }) };
    clear(rules).append(h("div", { class: "card" }, h("h2", {}, "Shop rules"), owner ? null : h("p", { class: "small muted" }, "Only the owner can change these."),
      h("div", { class: "two" }, field("Farm name", f.business_name), field("Phone on receipts", f.business_phone), field("Receipt footer", f.receipt_footer),
        field("Pre-order hold (hours after pickup time)", f.preorder_hold_hours), field("Late fee per extra day (% of order total)", f.late_fee_pct),
        field("Alert the owner when a price changes by (%)", f.large_price_change_pct), field("Mark a product “stuck” after (days unsold)", f.slow_mover_days),
        field("Price alert: “too low” when profit over cost is under (%)", f.margin_low_pct), field("Price alert: “too high” when profit over cost is above (%)", f.margin_high_pct),
        field("Pre-order cancellation: % of the deposit the farm keeps", f.cancel_fee)),
      owner ? h("button", { class: "btn", style: "margin-top:10px", onclick: async () => {
        const r = await attempt(() => put("/api/settings", { values: { business_name: f.business_name.value, business_phone: f.business_phone.value, receipt_footer: f.receipt_footer.value,
          preorder_hold_hours: f.preorder_hold_hours.value, late_fee_bp: String(Math.round(parseFloat(f.late_fee_pct.value) * 100)), large_price_change_pct: f.large_price_change_pct.value, slow_mover_days: f.slow_mover_days.value, margin_low_pct: f.margin_low_pct.value, margin_high_pct: f.margin_high_pct.value, preorder_cancel_fee_pct: f.cancel_fee.value } }));
        if (r) { toast("Settings saved."); FC.me = await get("/api/auth/me"); $("#brand").textContent = FC.me.business_name; }
      } }, "Save rules") : null));
  }

  function showCode(name, code) {
    modal("One-time code for " + name, h("div", {}, h("p", {}, "Give them this code now. It is shown only once and stops working after they choose their own PIN."),
      h("p", { style: "font-size:2rem;font-weight:700;letter-spacing:.15em;text-align:center" }, code)), (close) => [h("button", { class: "btn", onclick: close }, "Done")]);
  }

  async function loadActivity() {
    const ev = await attempt(() => get("/api/security/events"));
    if (!ev) return;
    const label = { login_ok: "Signed in", login_fail: "Wrong PIN", locked: "Locked out", pin_changed: "Changed PIN", pin_reset: "PIN reset", user_created: "Account created", owner_created: "Owner created", role_changed: "Role changed", account_on: "Account switched on/off", account_off: "Account switched off", setup_fail: "Wrong setup code" };
    clear(activity).append(h("div", { class: "card scroll" }, h("h2", {}, "Sign-in activity"),
      h("p", { class: "small muted" }, "Newest first. Several wrong PINs from one name or device means someone is guessing: FarmCo locks them out for a while on its own."),
      h("table", {}, h("tr", {}, ["When", "What", "Who", "Device", "Note"].map((x) => h("th", {}, x))),
        ev.slice(0, 40).map((e) => h("tr", {}, h("td", {}, e.at.replace("T", " ")), h("td", {}, label[e.kind] || e.kind), h("td", {}, e.username || e.by), h("td", {}, e.ip), h("td", { class: "small" }, e.detail))))));
  }

  async function loadStaff() {
    if (!owner) return;
    const users = await attempt(() => get("/api/users"));
    if (!users) return;
    const f = { name: h("input"), user: h("input"), role: h("select", {}, ["cashier", "manager", "owner"].map((r) => h("option", { value: r }, r))) };
    clear(staff).append(h("div", { class: "card scroll" }, h("h2", {}, "Staff"),
      h("table", {}, h("tr", {}, ["Name", "Username", "Role", "Status", ""].map((t) => h("th", {}, t))),
        users.map((u) => h("tr", {}, h("td", {}, u.full_name), h("td", {}, u.username), h("td", {}, u.role), h("td", {}, u.active ? badge("active", "green") : badge("off", "grey")),
          h("td", {}, h("button", { class: "link", onclick: async () => { if (!confirm(`Give ${u.full_name} a new one-time code? They will be signed out everywhere.`)) return; const r = await attempt(() => patch(`/api/users/${u.id}`, { reset_pin: true })); if (r && r.temporary_pin) showCode(u.full_name, r.temporary_pin); } }, "Reset PIN"),
            h("button", { class: "link", onclick: async () => { const r = await attempt(() => patch(`/api/users/${u.id}`, { active: !u.active })); if (r) loadStaff(); } }, u.active ? "Switch off" : "Switch on"))))),
      h("h3", {}, "Add a staff member"), h("div", { class: "two" }, field("Full name", f.name), field("Username (letters, numbers)", f.user), field("Role", f.role), h("p", { class: "small muted" }, "FarmCo makes a one-time code for them. They must choose their own PIN at first sign-in.")),
      h("button", { class: "btn", style: "margin-top:8px", onclick: async () => {
        const r = await attempt(() => post("/api/users", { full_name: f.name.value, username: f.user.value, role: f.role.value }));
        if (r) { loadStaff(); if (r.temporary_pin) showCode(r.full_name, r.temporary_pin); }
      } }, "Add staff")));
  }

  async function loadData() {
    const backups = await attempt(() => get("/api/admin/backups"));
    clear(data).append(h("div", { class: "card" }, h("h2", {}, "Backup and export"),
      h("p", { class: "small muted" }, "FarmCo makes a backup copy every night at 23:30 while the shop computer is on, and keeps the last 30. Copy the backups folder to a flash drive or cloud drive now and then, so one broken computer cannot take your records."),
      h("div", { class: "row" }, h("button", { class: "btn", onclick: async () => { const r = await attempt(() => post("/api/admin/backup")); if (r) { toast(r.copy_error ? "Backup saved here, but NOT copied: " + r.copy_error : r.copied_to ? "Backup saved and copied to " + r.copied_to : "Backup saved: " + r.file, !!r.copy_error); loadData(); } } }, "Back up now"),
        h("a", { class: "btn alt", href: "/api/admin/export.xlsx", style: "text-decoration:none;display:inline-block", download: "" }, "Download everything as Excel"),
        FC.me.role === "owner" ? h("a", { class: "btn alt", href: "/api/admin/backup.db", style: "text-decoration:none;display:inline-block", download: "" }, "Download a backup file") : null),
      FC.me.role === "owner" ? (() => { const f = h("input", { placeholder: "e.g. E:\\FarmCo-backups   or   C:\\Users\\You\\OneDrive\\FarmCo", style: "width:100%", value: FC.copyFolder || "" });
        attempt(() => get("/api/settings")).then((s) => { if (s) f.value = s.backup_copy_folder || ""; });
        return h("div", { class: "card" }, h("h3", {}, "Keep a second copy somewhere safe"), h("p", { class: "small muted" }, "Choose a folder on a USB drive, or a folder your cloud app (OneDrive, Dropbox, Google Drive) keeps in sync. Every backup is then copied there too. Leave empty to turn this off."), f,
          h("button", { class: "btn", style: "margin-top:8px", onclick: async () => { if (await attempt(() => put("/api/settings", { values: { backup_copy_folder: f.value } }))) toast(f.value.trim() ? "Saved. The next backup is copied there." : "Second copy turned off."); } }, "Save folder")); })() : null,
      h("h3", {}, "Recent backups"), backups && backups.length ? h("table", {}, backups.slice(0, 8).map((b) => h("tr", {}, h("td", {}, b.name), h("td", { class: "n" }, b.size_kb + " KB"), h("td", {}, b.modified)))) : h("p", { class: "muted" }, "No backups yet.")));
  }

  const shiftBox = h("div", {});
  view.append(h("h1", {}, "Settings"), h("div", { class: "card" }, h("h2", {}, "Shift"), shiftBox), rules, staff, activity, data);
  if (FC.screens.shift) FC.screens.shift(shiftBox);
  loadRules(); loadStaff(); if (owner) loadActivity(); loadData();
};
