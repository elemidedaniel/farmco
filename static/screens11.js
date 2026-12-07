"use strict";
/* Advisor (owner only): a chat that answers from FarmCo's own numbers. */

const SUGGESTIONS = ["How are we doing this month?", "What should I worry about?", "Which department makes the most profit?", "Who owes us money, and for how long?", "Are any of my batches doing badly?", "Which products should I raise the price of?", "Anything to check with my staff?", "Compare this month with last month"];

// A small, safe renderer for the answer's light markdown (bold, lists, headings, tables). It builds elements, never raw HTML.
function mdInline(text) {
  const out = [];
  for (const part of String(text).split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
    if (!part) continue;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) out.push(h("strong", {}, part.slice(2, -2)));
    else if (part.startsWith("`") && part.endsWith("`") && part.length > 2) out.push(h("code", {}, part.slice(1, -1)));
    else out.push(part.replace(/\*\*/g, ""));
  }
  return out;
}
function renderMd(raw) {
  const lines = String(raw).replace(/[\u00a0\u2009\u202f]/g, " ").replace(/(\d) %/g, "$1%").split("\n");
  const nodes = [];
  const bullet = /^\s*([-*•]|\d+[.)])\s+(.*)$/;
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (/^\s*\|/.test(line)) {                                   // table
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) { if (!/^\s*\|[\s:|-]+\|?\s*$/.test(lines[i])) rows.push(lines[i].trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim())); i++; }
      if (rows.length) nodes.push(h("div", { class: "tbl" }, h("table", {}, rows.map((r, ri) => h("tr", {}, r.map((c) => h(ri === 0 ? "th" : "td", {}, ...mdInline(c))))))));
      continue;
    }
    const hd = line.match(/^\s*#{1,4}\s+(.*)$/) || (line.match(/^\s*\*\*([^*]{2,60})\*\*:?\s*$/));
    if (hd) { nodes.push(h("h4", {}, ...mdInline(hd[1].replace(/:$/, "")))); i++; continue; }
    if (bullet.test(line)) {                                       // list
      const ordered = /^\s*\d/.test(line), items = [];
      while (i < lines.length && lines[i].trim()) {
        const m = lines[i].match(bullet);
        if (m) items.push([m[2]]);
        else if (items.length && /^\s{2,}/.test(lines[i])) items[items.length - 1].push(lines[i].trim());
        else break;
        i++;
      }
      nodes.push(h(ordered ? "ol" : "ul", {}, items.map((it) => h("li", {}, ...mdInline(it.join(" "))))));
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !bullet.test(lines[i]) && !/^\s*(\||#{1,4}\s)/.test(lines[i])) { para.push(lines[i].trim()); i++; }
    nodes.push(h("p", {}, ...mdInline(para.join(" "))));
  }
  return nodes;
}

FC.sub.advisor = async function (view) {
  const st = { chatId: null, busy: false };
  const status = await attempt(() => get("/api/advisor/status"));
  if (!status) return;
  const wrap = h("div", { class: "chat" });
  view.append(wrap);

  if (!status.key_set) {
    const k = h("input", { type: "password", placeholder: "Paste your Groq API key (starts with gsk_)", style: "width:100%", autocomplete: "off" });
    wrap.append(h("div", { class: "card" }, h("h2", {}, "FarmCo Advisor"),
      h("p", {}, "Ask questions about your farm in plain words and get answers from your own records: sales, costs, profit, batches, debts, prices and staff activity."),
      h("p", { class: "small muted" }, "It runs on Groq. Get a free key at console.groq.com, then paste it here. Only summary figures are sent; PINs, phone numbers and receipts never are, and names of customers, suppliers and staff are replaced by codes and put back here."),
      k, h("button", { class: "btn", style: "margin-top:8px", onclick: async () => { if (await attempt(() => put("/api/advisor/key", { key: k.value }))) { toast("Key saved."); clear(view); FC.sub.advisor(view); } } }, "Save key")));
    return;
  }

  const log = h("div", { class: "chat-log" });
  const input = h("textarea", { class: "chat-input", rows: 1, placeholder: "Ask about your business…", onkeydown: (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }, oninput: (e) => { e.target.style.height = "auto"; e.target.style.height = Math.min(e.target.scrollHeight, 140) + "px"; } });
  const sendBtn = h("button", { class: "btn", onclick: () => send() }, "Send");
  const sideList = h("div", { class: "chat-side" });
  const head = h("div", { class: "row" }, h("h2", { class: "grow" }, "Advisor"), h("span", { class: "small muted" }, `Groq · ${status.model}`),
    h("button", { class: "btn alt", onclick: () => newChat() }, "New chat"), h("button", { class: "link", onclick: () => { if (confirm("Remove the saved Groq key?")) attempt(() => put("/api/advisor/key", { key: "" })).then(() => { clear(view); FC.sub.advisor(view); }); } }, "Change key"));
  wrap.append(head, h("div", { class: "chat-box" }, sideList, h("div", { class: "chat-main" }, log, h("div", { class: "chat-bar" }, input, sendBtn))),
    h("p", { class: "small muted" }, "Answers come only from your FarmCo records. Every figure is checked against them; one that cannot be matched is marked. The advisor can still misjudge what a number means, so use it to know where to look."));

  const bubble = (m) => {
    const body = h("div", { class: "bubble" });
    if (m.role === "user") body.append(h("p", {}, m.content));
    else body.append(...renderMd(m.content));
    const b = h("div", { class: "msg " + (m.role === "user" ? "me" : "ai") }, body);
    if (m.role === "assistant") {
      if (m.warnings && m.warnings.length) body.append(h("div", { class: "warn" }, `Could not match to your records: ${m.warnings.join(", ")}. Do not rely on ${m.warnings.length > 1 ? "these figures" : "this figure"}.`));
      if (m.followups && m.followups.length) b.append(h("div", { class: "follow" }, m.followups.map((q) => h("button", { class: "chip", onclick: () => send(q) }, q))));
      if (m.sources && m.sources.length) body.append(h("div", { class: "src" }, h("strong", {}, "Based on: "), m.sources.map((s) => s.label).join(" · ")));
    }
    return b;
  };
  const scroll = () => { log.scrollTop = log.scrollHeight; };

  function welcome() {
    clear(log).append(h("div", { class: "hello" }, h("h3", {}, "What would you like to know?"), h("p", { class: "muted small" }, "Ask in your own words, or start with one of these."),
      h("div", { class: "chips" }, SUGGESTIONS.map((s) => h("button", { class: "chip", onclick: () => send(s) }, s)))));
  }
  async function loadChats() {
    const chats = (await attempt(() => get("/api/advisor/chats"))) || [];
    clear(sideList).append(h("div", { class: "small muted", style: "padding:4px 8px" }, "Earlier chats"), chats.length ? chats.map((c) => h("div", { class: "side-item" + (c.id === st.chatId ? " on" : "") },
      h("button", { class: "link grow", onclick: () => openChat(c.id) }, c.title || "Chat"), h("button", { class: "link", title: "Delete", onclick: async () => { if (confirm("Delete this chat?") && await attempt(() => del(`/api/advisor/chats/${c.id}`))) { if (st.chatId === c.id) newChat(); else loadChats(); } } }, "✕"))) : h("div", { class: "small muted", style: "padding:4px 8px" }, "None yet."));
  }
  async function openChat(id) {
    const c = await attempt(() => get(`/api/advisor/chats/${id}`));
    if (!c) return;
    st.chatId = id;
    clear(log).append(...c.messages.map(bubble));
    scroll(); loadChats();
  }
  function newChat() { st.chatId = null; welcome(); loadChats(); input.focus(); }
  async function send(text) {
    const msg = (text || input.value).trim();
    if (!msg || st.busy) return;
    st.busy = true; sendBtn.disabled = true; input.value = ""; input.style.height = "auto";
    if (log.querySelector(".hello")) clear(log);
    log.append(bubble({ role: "user", content: msg }));
    const typing = h("div", { class: "msg ai" }, h("div", { class: "bubble typing" }, h("span", {}), h("span", {}), h("span", {}), h("em", { class: "small muted", style: "margin-left:8px" }, "Checking your records…")));
    log.append(typing); scroll();
    const r = await attempt(() => post("/api/advisor/chat", { message: msg, chat_id: st.chatId }));
    typing.remove();
    if (r) { st.chatId = r.chat_id; log.append(bubble({ role: "assistant", content: r.answer, sources: r.sources, warnings: r.warnings, followups: r.followups })); loadChats(); }
    else log.append(h("div", { class: "msg ai" }, h("div", { class: "bubble warn" }, "That did not go through. Try again.")));
    st.busy = false; sendBtn.disabled = false; scroll(); input.focus();
  }
  welcome(); loadChats();
};
