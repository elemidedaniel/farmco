"use strict";
/* Credit sales: who owes the farm, receiving their payments, credit limits. */

function receiveDialog(c, owing, done) {
  const amt = nairaInput("Amount received"), method = select([["cash", "Cash"], ["transfer", "Transfer"], ["pos", "POS"]], "cash"), ref = h("input", { placeholder: "Reference (optional)" });
  amt.value = (owing / 100).toFixed(2);
  modal(`Payment from ${c.name}`, h("div", {}, h("p", { class: "muted" }, `Owes ${naira(owing)}. The payment clears the oldest sales first and goes into your till.`),
    field("Amount", amt), field("How paid", method), field("Reference", ref)),
  (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
    const r = await attempt(() => post(`/api/customers/${c.id}/payments`, { amount_kobo: toKobo(amt.value), method: method.value, reference: ref.value }));
    if (r) { close(); toast(r.owing_kobo ? `Payment saved. Still owing ${naira(r.owing_kobo)}.` : "Payment saved. Fully paid."); done(); }
  } }, "Save payment")]);
}

function limitDialog(c, done) {
  const lim = nairaInput("Credit limit in naira");
  lim.value = c.credit_limit_kobo ? (c.credit_limit_kobo / 100).toFixed(2) : "";
  modal(`Credit for ${c.name}`, h("div", {}, h("p", { class: "muted" }, "The most this customer may owe you at one time. Leave it at 0 to stop credit. Give credit only to people you know and can find."), field("Credit limit", lim)),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
      if (await attempt(() => put(`/api/customers/${c.id}/credit`, { credit_limit_kobo: lim.value ? toKobo(lim.value) : 0 }))) { close(); toast("Credit limit saved."); done(); }
    } }, "Save")]);
}

async function statementDialog(c, reload) {
  const s = await attempt(() => get(`/api/customers/${c.customer_id || c.id}/statement`));
  if (!s) return;
  const cu = s.customer;
  modal(`${cu.name} · ${cu.phone || "no phone"}`, h("div", { class: "scroll" },
    h("p", {}, h("strong", {}, `Owes ${naira(s.owing_kobo)}`), h("span", { class: "muted" }, ` · credit limit ${naira(cu.credit_limit_kobo)}`)),
    h("table", {}, h("tr", {}, ["Sale", "Date", "Total", "Paid", "Owing"].map((t, i) => h("th", { class: i > 1 ? "n" : "" }, t))),
      s.orders.map((o) => h("tr", {}, h("td", {}, o.number), h("td", {}, fmtWhen(o.date)), h("td", { class: "n" }, naira(o.total_kobo)), h("td", { class: "n" }, naira(o.paid_kobo)), h("td", { class: "n" }, o.owing_kobo ? h("strong", {}, `${naira(o.owing_kobo)} (${o.days}d)`) : "-")))),
    s.payments.length ? h("div", {}, h("h3", {}, "Payments received"), h("table", {}, s.payments.map((p) => h("tr", {}, h("td", {}, fmtWhen(p.date)), h("td", {}, p.order), h("td", {}, p.method), h("td", { class: "n" }, naira(p.amount_kobo)))))) : null),
  (close) => [h("button", { class: "btn alt", onclick: close }, "Close")]);
}

FC.sub.owing = async function (view) {
  const box = h("div", {});
  view.append(h("div", { class: "row" }, h("h2", { class: "grow" }, "Owing"), h("button", { class: "btn alt", onclick: () => addCustomerDialog(load) }, "+ Customer")), box);
  async function load() {
    const a = await attempt(() => get("/api/credit/owing"));
    if (!a) return;
    clear(box);
    box.append(h("div", { class: "kpis" }, kpi("Owed to the farm", naira(a.total_kobo), `${a.customers.length} customer(s)`), kpi("Overdue", naira(a.overdue_kobo), `unpaid after ${a.due_days} days`),
      ...a.buckets.map((b) => kpi(b.label, naira(b.amount_kobo)))));
    if (!a.customers.length) box.append(h("p", { class: "muted" }, "Nobody owes you anything. To sell on credit, give a regular customer a credit limit (+ Customer, or Settings for managers), then pick them at the till and choose Pay later."));
    else box.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["Customer", "Owes", "Overdue", "Oldest", "Limit", ""].map((t, i) => h("th", { class: i && i < 5 ? "n" : "" }, t))),
      a.customers.map((c) => h("tr", {}, h("td", {}, h("button", { class: "link", onclick: () => statementDialog(c) }, c.name), h("div", { class: "small muted" }, c.phone)),
        h("td", { class: "n" }, naira(c.owing_kobo)), h("td", { class: "n" }, c.overdue_kobo ? h("strong", { style: "color:var(--red)" }, naira(c.overdue_kobo)) : "-"),
        h("td", { class: "n" }, `${c.oldest_days} d`), h("td", { class: "n" }, naira(c.credit_limit_kobo)),
        h("td", {}, h("button", { class: "btn", onclick: () => receiveDialog(c, c.owing_kobo, load) }, "Receive payment")))))));
    if (isManager()) box.append(creditPeople(load));
  }
  load();
};

function addCustomerDialog(done) {
  const name = h("input", { placeholder: "Name" }), phone = h("input", { placeholder: "Phone" }), seg = select([["regular", "Regular"], ["restaurant", "Restaurant"], ["reseller", "Reseller"], ["walk-in", "Walk-in"], ["other", "Other"]], "regular");
  modal("Add a customer", h("div", {}, field("Name", name), field("Phone", phone), field("Type", seg), h("p", { class: "muted small" }, "A manager sets the credit limit afterwards, if you trust this customer to pay later.")),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
      if (await attempt(() => post("/api/customers", { name: name.value, phone: phone.value, segment: seg.value }))) { close(); done(); }
    } }, "Save")]);
}

function creditPeople(reload) {
  const card = h("div", { class: "card" }, h("h2", {}, "Credit limits"), h("p", { class: "small muted" }, "Search a customer to give or change their credit limit."));
  const q = h("input", { placeholder: "Customer name or phone" }), out = h("div", {});
  q.addEventListener("input", async () => {
    clear(out);
    if (q.value.trim().length < 2) return;
    (await attempt(() => get("/api/customers?q=" + encodeURIComponent(q.value.trim()))) || []).forEach((c) => out.append(h("div", { class: "row" }, h("strong", {}, c.name), h("span", { class: "muted small" }, c.phone),
      h("span", { class: "grow" }), h("span", { class: "small" }, c.credit_limit_kobo ? `limit ${naira(c.credit_limit_kobo)}` : "no credit"), h("button", { class: "btn alt", onclick: () => limitDialog(c, reload) }, "Set limit"))));
  });
  card.append(q, out);
  return card;
}

FC.screens.orders = function (view) {
  const cur = FC.txTab || "sales";
  FC.txTab = null;
  tabsView(view, "Transactions", [["sales", "Sales", FC.sub.sales], ["pre", "Pre-orders", FC.screens.preorders], ["owing", "Owing", FC.sub.owing], ...(isManager() ? [["payables", "Payables", FC.sub.payables]] : [])], cur);
};
