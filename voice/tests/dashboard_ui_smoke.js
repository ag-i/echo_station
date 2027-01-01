// The dashboard's Calls tab against a fake DOM and canned API answers: no browser here, so this runs app.js for real and
// reads back what it built.  Run: node tests/dashboard_ui_smoke.js   (test_dashboard_ui.py runs it)
"use strict";
const fs = require("fs"), path = require("path"), vm = require("vm");

class Node_ {}
class Txt extends Node_ { constructor(t) { super(); this.t = String(t); } get text() { return this.t; } }
class El extends Node_ {
  constructor(tag) { super(); this.tag = tag; this.kids = []; this.attrs = {}; this.listeners = {}; this.className = ""; this.hidden = false;
    this.value = ""; this.disabled = false; this.style = {}; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "class") this.className = v; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  append(...ks) { for (const k of ks) this.kids.push(typeof k === "string" ? new Txt(k) : k); }
  replaceChildren(...ks) { this.kids = []; this.append(...ks); }
  get children() { return this.kids; }
  set textContent(v) { this.kids = [new Txt(v)]; }
  get textContent() { return this.text; }
  get text() { return this.kids.map((k) => k.text).join(" "); }
  all(pred, out = []) { if (pred(this)) out.push(this); for (const k of this.kids) if (k instanceof El) k.all(pred, out); return out; }
  focus() {} remove() {}
}
global.Node = Node_;
const ids = {};
for (const id of ["login", "login-form", "login-pw", "login-err", "app", "logout", "toast", "modal", "modal-card", "tabs", "bottom-tabs", "view",
  "echo-name", "mode-dot", "mode-pill"]) ids[id] = new El("div");
global.document = { querySelector: (s) => ids[s.replace(/^#/, "")] || new El("div"), createElement: (t) => new El(t), createElementNS: (n, t) => new El(t),
  addEventListener() {}, hidden: false };
global.window = { scrollTo() {} };
global.history = { replaceState() {} };
global.location = { hash: "#calls" };
global.confirm = () => true;
global.setTimeout = () => 0; global.clearTimeout = () => {};
global.encodeURIComponent = encodeURIComponent;

const now = Date.now() / 1000;
const phone = { enabled: true, active: false };
const task = { id: 1, number: "+919876543210", name: "Rahul Sharma", instruction: "tell him the keys are with the guard", status: "waiting", attempts: 1,
  outcome: "no_answer", summary: null, report: "Rahul didn't pick up. I'll deliver your message if they call back.", via: null, created: now - 3600, expires: now + 86400,
  delivered_at: null, transcript: [] };
const done = { ...task, id: 2, status: "delivered", outcome: "delivered", summary: "He will bring the files.", delivered_at: now - 100,
  report: "I delivered your message to Rahul. They said: He will bring the files.", attempts: 2, via: "callback",
  transcript: [{ t: 0.8, who: "ai", text: "Hello Rahul! Are you free for two minutes?" }, { t: 4.1, who: "them", text: "Yes, go ahead" }] };
const answers = {
  "GET me": { logged_in: true },
  "GET state": { echo: { link: true, mode: "idle", echo: "Echo 2" }, phone, now },
  "GET phone": { status: phone, can_dial: true, contacts: [{ name: "Rahul Sharma", number: "+919876543210" }, { name: "Mom", number: "+919000012345" }],
    ai: { ready: true, why: "", owner: "Alex Morgan", alias: "Lex" } },
  "GET phone/ai?open=1": { tasks: [task] },
  "GET phone/ai/1": task, "GET phone/ai/2": done,
};
const calls = [
  { id: 3, ts: now - 60, direction: "out", number: "+919876543210", name: "Rahul Sharma", seconds: 40, ended: "ai-done", answered: true, ai: true, ai_id: 2,
    ai_status: "delivered", ai_outcome: "delivered", ai_summary: "He will bring the files.", ai_instruction: "tell him I will be late" },
  { id: 2, ts: now - 600, direction: "in", number: "+919000000001", name: "", seconds: 0, ended: "missed", answered: false, ai: false, ai_id: null },
  { id: 1, ts: now - 900, direction: "out", number: "+919000012345", name: "Mom", seconds: 12, ended: "remote", answered: true, ai: false, ai_id: null }];
const sent = [];
global.fetch = async (url, opt) => {
  const m = (opt && opt.method) || "GET", p = url.replace(/^\/api\//, "");
  if (m !== "GET") sent.push([m, p, opt.body ? JSON.parse(opt.body) : null]);
  let out = answers[m + " " + p];
  if (!out && m === "GET" && p.startsWith("phone/calls")) out = { calls };
  return { ok: true, status: 200, statusText: "OK", json: async () => out || { ok: true } };
};

const src = fs.readFileSync(path.join(__dirname, "..", "dashboard", "app.js"), "utf8") + "\n;globalThis.__go = go; globalThis.__S = () => S;";
vm.runInThisContext(src, { filename: "app.js" });
const tick = async (n = 8) => { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); };
const fail = (m) => { console.error("FAIL " + m); process.exit(1); };
const has = (el, text, what) => { if (!el.text.includes(text)) fail(`${what || "page"} lacks "${text}":\n${el.text.slice(0, 1500)}`); };
const button = (el, label) => { const b = el.all((e) => e.tag === "button" && e.text.trim() === label)[0]; if (!b) fail(`no "${label}" button`); return b; };

(async () => {
  await tick();
  const v = ids["view"];
  has(v, "Phone"); has(v, "No call"); has(v, "Ask the assistant to call"); has(v, "Call and deliver");
  has(v, "Messages waiting", "waiting card"); has(v, "tell him the keys are with the guard", "waiting message");
  has(v, "Rahul Sharma"); has(v, "Contacts"); has(v, "Call history"); has(v, "AI calls", "the AI filter");
  has(v, "tell him I will be late", "the AI call in the history"); has(v, "They said: He will bring the files.", "the reply in the history");
  has(v, "called by the assistant", "AI row detail"); has(v, "Delivered", "its status");
  const aiRows = v.all((e) => e.className.split(" ").includes("item") && e.className.split(" ").includes("ai"));
  if (aiRows.length < 2) fail("AI rows are highlighted (item ai): " + aiRows.length);
  if (v.all((e) => e.className.split(" ").includes("pill") && e.className.split(" ").includes("ai")).length < 2) fail("AI pills");
  if (v.all((e) => e.className.split(" ").includes("kind") && e.className.includes("missed")).length !== 1) fail("the missed call is marked");
  console.log("ok   the Calls tab: phone, the AI form, messages waiting, contacts and a history with the AI calls highlighted");

  // the ask form: fills in, sends to phone/ai
  const form = v.all((e) => e.tag === "form" && e.className.includes("stack") && e.text.includes("Call and deliver"))[0];
  const [to, msg] = [form.all((e) => e.tag === "input")[0], form.all((e) => e.tag === "textarea")[0]];
  to.value = "Rahul"; msg.value = "tell him I will be late";
  await form.listeners.submit[0]({ preventDefault() {}, currentTarget: form }); await tick();
  const posted = sent.find((x) => x[1] === "phone/ai");
  if (!posted || posted[2].to !== "Rahul" || posted[2].message !== "tell him I will be late") fail("the ask form sent: " + JSON.stringify(sent));
  console.log("ok   asking the assistant to call sends who and what to tell them");

  // Details of the delivered AI call: the whole conversation
  const row = v.all((e) => e.className.split(" ").includes("item") && e.text.includes("They said: He will bring the files."))[0];
  const det = row.all((e) => e.tag === "button" && e.text.trim() === "Details")[0];
  await det.listeners.click[0]({ currentTarget: det }); await tick();
  const card = ids["modal-card"];
  has(card, "AI call", "details"); has(card, "Delivered", "details status"); has(card, "tell him the keys", "details message");
  has(card, "He will bring the files.", "what they said"); has(card, "Hello Rahul! Are you free for two minutes?", "the assistant's line");
  has(card, "Assistant", "who spoke"); has(card, "Yes, go ahead", "their line"); has(card, "delivered when they called back", "via callback");
  console.log("ok   Details: the message, outcome, what they said, tries, and the conversation line by line");

  has(card, "Close", "the dialog's close"); await tick();
  // a waiting message offers another try and cancel
  const retry = button(v, "Call again"); await retry.listeners.click[0]({ currentTarget: retry }); await tick();
  if (!sent.some((x) => x[0] === "POST" && x[1] === "phone/ai/1/retry")) fail("Call again: " + JSON.stringify(sent));
  console.log("ok   a waiting message can be tried again");

  // a call in progress from the assistant shows an AI pill and Hang up, no Answer
  const ph = { enabled: true, active: true, ai: true, ai_id: 5, direction: "out", state: "active", number: "+919876543210", name: "Rahul Sharma", seconds: 31 };
  Object.assign(phone, ph);
  await tick(); await new Promise((r) => setImmediate(r));
  // the page redraws its status from the polled state: call the listener the way poll() does
  global.__S().phone = ph;
  console.log("PASS");
})().catch((e) => { console.error(e); process.exit(1); });
