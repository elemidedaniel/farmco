"use strict";
/* Suppliers: what the farm owes, paying them, their price history. Managers and owner. */

function supplierPayDialog(sp, owing, done) {
  const amt = nairaInput("Amount paid"), method = select([["cash", "Cash"], ["transfer", "Transfer"], ["pos", "POS"]], "transfer"), ref = h("input", { placeholder: "Reference (optional)" });
  amt.value = (owing / 100).toFixed(2);
  modal(`Pay ${sp.name}`, h("div", {}, h("p", { class: "muted" }, `The farm owes ${naira(owing)}. A payment clears the oldest bills first.`), field("Amount", amt), field("How paid", method), field("Reference", ref)),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
      const r = await attempt(() => post(`/api/suppliers/${sp.supplier_id || sp.id}/payments`, { amount_kobo: toKobo(amt.value), method: method.value, reference: ref.value }));
      if (r) { close(); toast(r.owing_kobo ? `Paid. Still owing ${naira(r.owing_kobo)}.` : "Paid. Nothing more owed."); done(); }
    } }, "Save payment")]);
}

async function supplierStatementDialog(sp) {
  const id = sp.supplier_id || sp.id;
  const [s, prices] = (await attempt(() => Promise.all([get(`/api/suppliers/${id}/statement`), get(`/api/suppliers/${id}/prices`)]))) || [];
  if (!s) return;
  modal(`${s.supplier.name} · ${s.supplier.phone || "no phone"}`, h("div", { class: "scroll" },
    h("p", {}, h("strong", {}, s.owing_kobo ? `The farm owes ${naira(s.owing_kobo)}` : "Nothing owed")),
    prices.length ? h("div", {}, h("h3", {}, "Price per kg over time"), prices.map((g) => h("div", { class: "small" }, h("strong", {}, g.item + ": "),
      g.points.map((p) => `${fmtDay(p.date)} ₦${(p.per_kg_kobo / 100).toLocaleString("en-NG", { maximumFractionDigits: 2 })}${p.change_pct == null ? "" : ` (${p.change_pct > 0 ? "+" : ""}${p.change_pct}%)`}`).join("  →  ")))) : h("p", { class: "small muted" }, "Enter the kilograms when you record a feed purchase and prices will show here."),
    h("h3", {}, "Purchases"), h("table", {}, s.purchases.map((p) => h("tr", {}, h("td", {}, fmtDay(p.date)), h("td", {}, p.what), h("td", { class: "n" }, naira(p.amount_kobo)), h("td", { class: "n" }, p.owing_kobo ? h("strong", {}, `owing ${naira(p.owing_kobo)}`) : "paid")))),
    s.payments.length ? h("div", {}, h("h3", {}, "Payments made"), h("table", {}, s.payments.map((p) => h("tr", {}, h("td", {}, fmtDay(p.date)), h("td", {}, p.method), h("td", {}, p.reference), h("td", { class: "n" }, naira(p.amount_kobo)))))) : null),
  (close) => [h("button", { class: "btn alt", onclick: close }, "Close")]);
}

FC.sub.payables = async function (view) {
  const box = h("div", {});
  view.append(h("div", { class: "row" }, h("h2", { class: "grow" }, "Payables: what the farm owes"), h("button", { class: "btn alt", onclick: addSupplier }, "+ Supplier")), box);
  function addSupplier() {
    const name = h("input", { placeholder: "e.g. Grand Feed Mill" }), phone = h("input", { placeholder: "Phone" }), note = h("input", { placeholder: "What they sell (optional)" });
    modal("Add a supplier", h("div", {}, field("Name", name), field("Phone", phone), field("Note", note)), (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"),
      h("button", { class: "btn", onclick: async () => { if (await attempt(() => post("/api/suppliers", { name: name.value, phone: phone.value, note: note.value }))) { close(); load(); } } }, "Save")]);
  }
  async function load() {
    const [a, all] = (await attempt(() => Promise.all([get("/api/payables"), get("/api/suppliers")]))) || [];
    if (!a) return;
    clear(box);
    box.append(h("div", { class: "kpis" }, kpi("The farm owes", naira(a.total_kobo), `${a.suppliers.length} supplier(s)`), kpi("Overdue", naira(a.overdue_kobo), `unpaid after ${a.due_days} days`), ...a.buckets.map((b) => kpi(b.label, naira(b.amount_kobo)))));
    if (!a.suppliers.length) box.append(h("p", { class: "muted" }, "You owe no supplier anything. When you buy on credit, add a cost under Costs, pick the supplier and type what you paid now: the rest is listed here."));
    else box.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Supplier", "Owed", "Overdue", "Oldest", ""].map((t, i) => h("th", { class: i && i < 4 ? "n" : "" }, t))),
      a.suppliers.map((s) => h("tr", {}, h("td", {}, h("button", { class: "link", onclick: () => supplierStatementDialog(s) }, s.name), h("div", { class: "small muted" }, s.phone)),
        h("td", { class: "n" }, naira(s.owing_kobo)), h("td", { class: "n" }, s.overdue_kobo ? h("strong", { style: "color:var(--red)" }, naira(s.overdue_kobo)) : "-"), h("td", { class: "n" }, `${s.oldest_days} d`),
        h("td", {}, h("button", { class: "btn", onclick: () => supplierPayDialog(s, s.owing_kobo, load) }, "Pay")))))));
    box.append(h("div", { class: "card" }, h("h2", {}, "All suppliers"), all.length ? h("div", {}, all.map((s) => h("div", { class: "row" }, h("button", { class: "link", onclick: () => supplierStatementDialog(s) }, s.name), h("span", { class: "muted small" }, s.phone), h("span", { class: "grow" }), h("span", { class: "small" }, s.owing_kobo ? `owed ${naira(s.owing_kobo)}` : "")))) : h("p", { class: "muted small" }, "No suppliers yet. Add the feed mill, hatchery, vet and fuel seller.")));
  }
  load();
};
