"use strict";
/* Today (the daily to-do list) and Repeating costs. */

FC.sub.today = async function (view) {
  const box = h("div", {});
  view.append(box);
  const goTo = (id) => { if (id && (FC.screens[id] || id === "owing" || id === "preorders")) go(id); };
  async function load() {
    const t = await attempt(() => get("/api/todo"));
    if (!t) return;
    clear(box);
    if (t.posted.length) box.append(h("div", { class: "note" }, `Recorded for you: ${t.posted.join("; ")}.`));
    const now = t.items.filter((i) => i.level === "now"), soon = t.items.filter((i) => i.level === "soon"), info = t.items.filter((i) => i.level === "info");
    const row = (i) => h("div", { class: "card" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("div", { class: "bold" }, i.title), i.detail ? h("div", { class: "small muted" }, i.detail) : null),
      i.tick ? h("button", { class: "btn", onclick: async () => { if (await attempt(() => post("/api/todo/done", { key: i.key }))) { toast("Ticked off."); load(); } } }, "Done") : null,
      i.link ? h("button", { class: "btn alt", onclick: () => goTo(i.link) }, "Open") : null));
    box.append(h("div", { class: "kpis" }, kpi("To do now", String(now.length)), kpi("Soon", String(soon.length))));
    if (!t.items.length) box.append(h("p", { class: "muted" }, "Nothing needs you right now. Good."));
    if (now.length) box.append(h("h2", {}, "Do today"), ...now.map(row));
    if (soon.length) box.append(h("h2", {}, "Soon"), ...soon.map(row));
    if (info.length) box.append(h("h2", {}, "Coming up"), ...info.map(row));
    box.append(h("p", { class: "small muted" }, "Vaccine reminders follow a common starting schedule. Confirm the vaccines with your vet and tick off what you really gave."));
  }
  load();
};

async function costsRepeating(body) {
  const list = h("div", {});
  const depts = (await attempt(() => get("/api/departments"))) || [];
  async function load() {
    const rows = await attempt(() => get("/api/recurring"));
    if (!rows) return;
    clear(list);
    if (!rows.length) list.append(h("p", { class: "muted" }, "Nothing repeats yet. Add wages, diesel, rent or data: FarmCo records each one on its date, so you stop retyping them."));
    else list.append(h("div", { class: "card scroll" }, h("table", {}, h("tr", {}, ["What", "Kind", "Every", "Amount", "Next", ""].map((t, i) => h("th", { class: i === 3 ? "n" : "" }, t))),
      rows.map((r) => h("tr", { style: r.active ? "" : "opacity:.5" }, h("td", {}, r.label, r.department ? h("div", { class: "small muted" }, (depts.find((d) => d.id === r.department) || {}).name || "") : h("div", { class: "small muted" }, "whole farm")),
        h("td", {}, catName(r.category)), h("td", {}, r.frequency === "weekly" ? "week" : "month"), h("td", { class: "n" }, naira(r.amount_kobo)), h("td", {}, r.active ? fmtDay(r.next_due) : "stopped"),
        h("td", {}, r.active ? h("button", { class: "link", onclick: async () => { if (confirm(`Stop "${r.label}"? Costs already recorded stay.`) && await attempt(() => post(`/api/recurring/${r.id}/stop`))) load(); } }, "Stop") : null))))));
  }
  function add() {
    const label = h("input", { placeholder: "e.g. Borehole diesel" }), cat = select(Object.entries(CAT_LABEL), "utilities"), amt = nairaInput(), freq = select([["monthly", "Every month"], ["weekly", "Every week"]], "monthly");
    const first = h("input", { type: "date", value: todayIso() }), dep = select([["", "Whole farm (shared by the rules)"], ...depts.map((d) => [d.id, d.name])], "");
    modal("A cost that repeats", h("div", {}, field("What is it?", label), h("div", { class: "two" }, field("Kind of cost", cat), field("Amount each time", amt)), h("div", { class: "two" }, field("How often", freq), field("First date", first)), field("Belongs to", dep),
      h("p", { class: "small muted" }, "A monthly cost stays on the same day of the month (the last day if the month is shorter). If the first date is in the past, the missed ones are recorded now.")),
    (close) => [h("button", { class: "btn alt", onclick: close }, "Cancel"), h("button", { class: "btn", onclick: async () => {
      if (await attempt(() => post("/api/recurring", { label: label.value, category: cat.value, amount_kobo: toKobo(amt.value), frequency: freq.value, first_due: first.value, department_id: dep.value ? +dep.value : null }))) { close(); toast("Saved. FarmCo records it on its dates."); load(); }
    } }, "Save")]);
  }
  body.append(h("div", { class: "row" }, h("span", { class: "grow muted small" }, "Bills that come every week or month. FarmCo records each one for you on its date."), h("button", { class: "btn", onclick: add }, "+ Repeating cost")), list);
  load();
}
const fmtDay = (iso) => new Date(iso + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

FC.screens.reports = function (view) {
  const cur = FC.rTab || "today";
  FC.rTab = null;
  tabsView(view, "Reports", [["today", "Today", FC.sub.today], ["overview", "Sales and money", FC.sub.overview]], cur);
};
