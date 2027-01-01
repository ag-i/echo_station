// The dashboard's Now tab, the phone's stream (network play), against a fake DOM and canned API answers: no browser here, so this runs app.js for real and
// reads back what it built.  Run: node tests/dashboard_now_smoke.js   (test_dashboard_ui.py runs it)
"use strict";
const fs = require("fs"), path = require("path"), vm = require("vm");

class Node_ {}
class Txt extends Node_ { constructor(t) { super(); this.t = String(t); } get text() { return this.t; } }
class El extends Node_ {
  constructor(tag) { super(); this.tag = tag; this.kids = []; this.attrs = {}; this.listeners = {}; this.className = ""; this.hidden = false;
    this.value = ""; this.disabled = false; this.style = {}; this.dataset = {}; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "class") this.className = v; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  append(...ks) { for (const k of ks) { const n = typeof k === "string" ? new Txt(k) : k; n.parent = this; this.kids.push(n); } }
  replaceWith(n) { const p = this.parent; if (p) { p.kids[p.kids.indexOf(this)] = n; n.parent = p; } }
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
global.location = { hash: "#now" };
global.confirm = () => true;
global.setTimeout = () => 0; global.clearTimeout = () => {};
global.encodeURIComponent = encodeURIComponent;

const now = Date.now() / 1000;
const np = { url: "ws://172.16.99.154:8927/sendspin", phone: "172.16.99.154", streaming: true, since: now - 300, streaming_since: now - 290,
  group: "DeskStation", state: "playing", format: { codec: "pcm", rate: 48000, channels: 2, bits: 16 }, roles: ["player@v1"],
  title: null, artist: null, album: null, artwork: null, progress: null };
const where = { source: "DeskStation", address: "172.16.99.154", playing_on: "echo", echo_joined: true, streaming: true, song: null,
  song_note: "waiting for DeskStation's song details", late: 0 };
const music = { where, playing: { title: "Phone stream", artist: "DeskStation", duration: null, source: "phone" }, echo_connected: true, radio: true,
  repeat: false, queued: 0, paused: false, position: null, volume: 39, muted: false, next: [], netplay: np };
const state = { echo: { link: true, mode: "idle", state: "idle", echo: "Echo 2", address: "172.16.99.114", since: now - 600 }, tasks: null,
  live: { enabled: true, active: false }, meeting: { enabled: true, active: false }, notes: null, phone: { enabled: false, active: false },
  timers: [], alarm_ringing: false, alarms: [], music, now };
const sent = [];
global.fetch = async (url, opt) => {
  const m = (opt && opt.method) || "GET", p = url.replace(/^\/api\//, "");
  if (m !== "GET") sent.push([m, p, opt.body ? JSON.parse(opt.body) : null]);
  const out = { "GET me": { logged_in: true }, "GET state": state, "GET alarms": { alarms: [] } }[m + " " + p];
  return { ok: true, status: 200, statusText: "OK", json: async () => out || { ok: true } };
};
const src = fs.readFileSync(path.join(__dirname, "..", "dashboard", "app.js"), "utf8") + "\n;globalThis.__S = () => S; globalThis.__L = listeners;";
vm.runInThisContext(src, { filename: "app.js" });
const tick = async (n = 8) => { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); };
const fail = (m) => { console.error("FAIL " + m); process.exit(1); };
const has = (el, text, what) => { if (!el.text.includes(text)) fail(`${what || "page"} lacks "${text}":\n${el.text.slice(0, 2000)}`); };
const redraw = async () => { for (const f of globalThis.__L) f(state); await tick(); };

(async () => {
  await tick(); await redraw();          // the page draws from the polled state, as poll() calls its listeners
  const v = ids["view"];
  has(v, "Phone stream", "the title"); has(v, "Network play", "the source pill"); has(v, "DeskStation · 172.16.99.154", "the source"); has(v, "Playing on the Echo", "where");
  has(v, "DeskStation → Echo, with its other players", "the where line");
  has(v, "playing on the Echo", "the state"); has(v, "PCM 48 kHz · stereo · 16-bit", "the stream's format");
  has(v, "the phone sends no song details", "why there is no title");
  const bs = v.all((e) => e.tag === "button");
  const by = (t) => bs.find((b) => b.attrs.title === t || b.title === t);
  for (const b of bs.filter((b) => ["Next", "Previous"].includes(b.dataset ? b.dataset.t : "") || b.title === "Control the phone's stream on the phone"))
    if (!b.disabled) fail("next/previous/radio/repeat are off during the phone's stream");
  if (bs.filter((b) => b.title === "Control the phone's stream on the phone").length !== 4) fail("four controls left to the phone");
  const ph = bs.find((b) => b.text.includes("DeskStation") && b.className.startsWith("chip"));
  if (!ph || !ph.className.includes("on")) fail("the Phone chip shows it is on");
  console.log("ok   the phone's stream: source, group, state, format, and the controls left to the phone");

  Object.assign(np, { title: "Tum Hi Ho", artist: "Arijit Singh", album: "Aashiqui 2", artwork: "https://lh3.googleusercontent.com/x",
    roles: ["player@v1", "metadata@v1"], progress: { position: 61, duration: 262, paused: false } });
  await redraw();
  has(v, "Tum Hi Ho", "the song"); has(v, "Arijit Singh · Aashiqui 2", "artist and album"); has(v, "1:01", "position"); has(v, "4:22", "length");
  if (!v.all((e) => e.tag === "img" && e.attrs.src === "https://lh3.googleusercontent.com/x").length) fail("the artwork");
  if (v.text.includes("sends no song details")) fail("no 'no details' note once the song is known");
  console.log("ok   the phone's song: title, artist, album, artwork and progress");

  await ph.onclick({ currentTarget: ph }); await tick();      // set as .onclick in app.js
  if (!sent.some((x) => x[1] === "music/netplay" && x[2].on === false)) fail("the Phone chip turns it off: " + JSON.stringify(sent));
  state.music = { ...music, netplay: null, playing: null, where: { ...where, playing_on: "deskstation", echo_joined: false } };
  await redraw();
  has(v, "Nothing playing", "after the phone's stream"); has(v, "DeskStation: not on the Echo", "where, after");
  if (bs.some((b) => b.title === "Control the phone's stream on the phone")) fail("controls back after the phone's stream");
  console.log("ok   the Phone chip turns it off, and the player is back to the bridge's own");
  console.log("PASS");
})().catch((e) => { console.error(e); process.exit(1); });
