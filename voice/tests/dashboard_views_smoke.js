// All 9 dashboard views, real bridge.py network-play payload, global alerts, theme toggle, mobile drawer, and filters
// Run: node tests/dashboard_views_smoke.js   (test_dashboard_ui.py runs it)
"use strict";
const fs = require("fs"), path = require("path"), vm = require("vm");

class Node_ {}
class Txt extends Node_ { constructor(t) { super(); this.t = String(t); } get text() { return this.t; } }
class El extends Node_ {
  constructor(tag) {
    super(); this.tag = tag; this.kids = []; this.attrs = {}; this.listeners = {};
    this.className = ""; this.hidden = false; this.value = ""; this.disabled = false;
    this.style = {}; this.dataset = {};
  }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "class") this.className = v; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  append(...ks) { for (const k of ks) { const n = typeof k === "string" ? new Txt(k) : k; n.parent = this; this.kids.push(n); } }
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
for (const id of [
  "login", "login-form", "login-pw", "login-eye", "login-btn", "login-err",
  "app", "logout", "toast", "modal", "modal-card", "tabs", "bottom-tabs", "view",
  "echo-name", "mode-dot", "mode-pill", "side-sub", "side-settings",
  "live-strip", "alert-bar", "theme-btn", "more-sheet", "more-card",
]) ids[id] = new El("div");
const docEl = new El("html");
global.document = {
  documentElement: docEl,
  querySelector: (s) => ids[s.replace(/^#/, "")] || new El("div"),
  createElement: (t) => new El(t),
  createElementNS: (n, t) => new El(t),
  addEventListener() {},
  hidden: false,
};
global.window = { scrollTo() {} };
global.history = { replaceState() {} };
global.location = { hash: "#now" };
global.confirm = () => true;
global.setTimeout = () => 0;
global.clearTimeout = () => {};
global.encodeURIComponent = encodeURIComponent;

const now = Date.now() / 1000;
const where = {
  source: "DeskStation", address: "172.16.99.154", playing_on: "echo", echo_joined: true,
  streaming: true, state: "playing", since: now - 120, late: 0,
  remote: { paired: true, url: "DeskStation agent (127.0.0.1:47800)" },
  echo_linked: true, echo_note: null,
  outputs: { phone: false, selected: ["Echo Dot"] },
  song: {
    title: "Naina", artist: "Diljit Dosanjh", album: "Crew",
    artwork: "https://lh3.googleusercontent.com/art",
    progress: { position: 30, duration: 180, paused: false },
  },
  song_note: null,
};
const state = {
  echo: {
    link: true, mode: "idle", state: "idle", echo: "Echo 2", address: "172.16.99.114",
    hassmic: "2026-11-22", since: now - 600, last_heard: "play music", last_reply: "Playing on the Echo.",
    settings_url: "http://172.16.99.114:28931",
  },
  tasks: { today: 1, overdue: 0, next_reminder: { text: "Call Sam", said: "16:00" } },
  live: { enabled: true, active: false },
  meeting: { enabled: true, active: false, seconds: 0 },
  notes: { busy: null, waiting: 0 },
  phone: { enabled: false, active: false },
  timers: [{ kind: "timer", for: "tea", seconds_left: 125 }],
  alarm_ringing: false,
  alarms: [{ id: "a1", time: "07:00", said: "7:00 AM", label: "Morning", days: [0, 1, 2, 3, 4], enabled: true, next: now + 3600 }],
  music: {
    playing: null, echo_connected: true, paused: false, position: null, volume: 45, muted: false,
    radio: false, repeat: false, queued: 0, next: [],
    netplay: { group: "DeskStation", phone: "172.16.99.154", state: "playing", streaming: true, title: "Naina", artist: "Diljit Dosanjh" },
    where,
  },
  now,
};

const answers = {
  "GET me": { logged_in: true },
  "GET state": state,
  "GET alarms": { alarms: state.alarms },
  "GET ring": { available: true, live: false, light: { on: true, color: "#38bdf8", effect: "None", brightness: 0.8 }, effects: ["None", "Rainbow"], designs: ["Sunrise"], settings_url: "http://172.16.99.114:28931/#/lights" },
  "GET bluetooth?fresh=1": { status: { present: true, pairing: false, searching: false, speaker: null, speaker_on: false }, devices: [], echo: "Echo 2" },
  "GET wake": { engine: "amazon", active: "echo", second: "ziggy", words: [{ id: "echo", name: "Echo", lang: "en-GB" }, { id: "ziggy", name: "Ziggy", lang: "en-GB" }] },
  "GET tasks": { date: "2026-12-09", today: [{ id: 1, text: "Call Sam", due_date: "2026-12-09", due_time: "16:00", priority: "high", person: "Sam", source: "voice", status: "open", rolled: 0 }], upcoming: [], done_today: [] },
  "GET music/queue": { queue: [], note: "network play only" },
  "GET music/history": { history: [], note: "network play only" },
  "GET playlists": { playlists: [{ id: 1, name: "Chill", songs: 1, seconds: 180 }] },
  "GET playlists/1": { id: 1, name: "Chill", songs: [{ id: "abc12345678", title: "Track One", artist: "Artist", duration: 180 }] },
  "GET playlists/1/recommend": { songs: [{ id: "def12345678", title: "Rec Track", artist: "Other", duration: 200 }] },
  "GET meetings": { meetings: [{ name: "meeting-2026-11-22_10-00-00.flac", started: now - 3600, seconds: 120, size: 1024000, status: "done", title: "Standup", summary: "All good." }] },
  "GET meetings/meeting-2026-11-22_10-00-00.flac": { name: "meeting-2026-11-22_10-00-00.flac", started: now - 3600, seconds: 120, size: 1024000, status: "done", title: "Standup", summary: "All good.", points: ["p1"], decisions: ["d1"], actions: [{ task: "Do it", who: "Sam" }], transcript: "[00:00] hi" },
  "GET live/sessions": { sessions: [{ id: 1, started: now - 7200, ended: now - 7100, turns: 2, summary: "Quick chat" }] },
  "GET live/sessions/1": { id: 1, started: now - 7200, summary: "Quick chat", turns: [{ role: "user", text: "Hello", ts: now - 7200 }, { role: "assistant", text: "Hi!", ts: now - 7190 }] },
  "GET facts": { facts: ["Sam likes green tea"] },
  "GET memory/facts": { facts: ["Sam likes green tea"] },
  "GET memory/graph": { passages: 3, embedded: 3, search_by_meaning: true, nodes: [{ id: 1, key: "user", kind: "person", name: "You", links: 1 }, { id: 2, key: "sam", kind: "person", name: "Sam", links: 1 }] },
  "GET history?limit=100": { events: [{ id: 2, ts: now - 60, kind: "request", text: "play music", detail: { reply: "Playing" } }, { id: 1, ts: now - 120, kind: "timer", text: "timer set for tea" }] },
};

const sent = [];
global.fetch = async (url, opt) => {
  const m = (opt && opt.method) || "GET", p = url.replace(/^\/api\//, "");
  if (m !== "GET") sent.push([m, p, opt.body ? JSON.parse(opt.body) : null]);
  return { ok: true, status: 200, statusText: "OK", json: async () => answers[m + " " + p] || { ok: true } };
};

const src = fs.readFileSync(path.join(__dirname, "..", "dashboard", "app.js"), "utf8") + "\n;globalThis.__go = go; globalThis.__L = listeners; globalThis.__T = tickListeners;";
vm.runInThisContext(src, { filename: "app.js" });

const tick = async (n = 8) => { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); };
const fail = (m) => { console.error("FAIL " + m); process.exit(1); };
const has = (el, text, what) => { if (!el.text.includes(text)) fail(`${what || "view"} lacks "${text}":\n${el.text.slice(0, 1500)}`); };

(async () => {
  await tick();
  const v = ids["view"];

  // 1. Now view with bridge.py payload
  has(v, "Naina", "Now song title");
  has(v, "Diljit Dosanjh · Crew", "Now artist and album from where.song");
  has(v, "0:30", "Now progress position");
  has(v, "3:00", "Now progress duration");
  has(v, "tea", "Active timer");
  has(v, "2:05", "Timer badge");
  has(v, "Morning", "Alarm label");
  if (v.text.includes("Invalid Date")) fail("Now view must never show Invalid Date");
  if (!v.all((e) => e.tag === "img" && e.attrs.src === "https://lh3.googleusercontent.com/art").length) fail("artwork from where.song");

  // Previous and Next should be enabled when remote.paired is true, while Radio & Repeat stay disabled
  const bs = v.all((e) => e.tag === "button");
  const prevBtn = bs.find((b) => b.title === "Previous" || b.attrs.title === "Previous");
  const nextBtn = bs.find((b) => b.title === "Next" || b.attrs.title === "Next");
  const playBtn = bs.find((b) => b.title === "Play / pause" || b.attrs.title === "Play / pause");
  if (!prevBtn || prevBtn.disabled) fail("Previous should be enabled when DeskStation remote is paired");
  if (!nextBtn || nextBtn.disabled) fail("Next should be enabled when DeskStation remote is paired");
  await playBtn.onclick({ currentTarget: playBtn }); await tick();
  if (!sent.some((x) => x[0] === "POST" && x[1] === "music/pause" && x[2].on === true)) {
    fail("Play/pause should send pause=true when netplay is active even if playing is null: " + JSON.stringify(sent));
  }
  // 1-second local clock tick updates timer countdown and song progress smoothly
  for (const f of globalThis.__T) f(state, 5);
  has(v, "2:00", "Timer ticked down by 5s");
  has(v, "0:35", "Song progress ticked up by 5s");
  console.log("ok   Now view: bridge.py network-play metadata, paired skip buttons, pause toggle, 1s tick, timers, alarms, ring");

  // 2. Theme toggle
  const beforeTheme = docEl.attrs["data-theme"];
  await ids["theme-btn"].listeners.click[0]();
  const afterTheme = docEl.attrs["data-theme"];
  if (!afterTheme || afterTheme === beforeTheme) fail("theme toggle did not switch data-theme");
  console.log("ok   theme toggle switches light/dark cleanly");

  // 3. Global alerts & live-strip when navigating to Tasks
  state.alarm_ringing = true;
  state.meeting.active = true;
  state.meeting.seconds = 42;
  global.__go("tasks"); await tick();
  has(ids["alert-bar"], "Alarm is ringing", "global alarm alert");
  has(ids["alert-bar"], "Recording meeting", "global recording alert");
  has(ids["live-strip"], "tea", "topbar timer chip");
  has(ids["live-strip"], "Naina", "topbar music chip");
  has(v, "Call Sam", "Tasks view");
  console.log("ok   cross-tab alerts, topbar activity chips, and Tasks view");

  // 4. Music, Playlists (+detail), Meetings (+detail), Live (+detail), Memory, History (+filter)
  global.__go("music"); await tick();
  has(v, "DeskStation network play", "Music DeskStation card");
  has(v, "Play on DeskStation", "Music DeskStation toggle");

  global.__go("playlists"); await tick();
  has(v, "Chill", "Playlists list");
  global.__go("playlists", "1"); await tick();
  has(v, "Track One", "Playlist detail track");
  has(v, "Rec Track", "Playlist recommendations");

  global.__go("meetings"); await tick();
  has(v, "Standup", "Meetings list");
  global.__go("meetings", "meeting-2026-11-22_10-00-00.flac"); await tick();
  has(v, "All good.", "Meeting detail summary");
  has(v, "Do it", "Meeting detail action");

  global.__go("live"); await tick();
  has(v, "Quick chat", "Live sessions");
  has(v, "Sam likes green tea", "Live facts");
  global.__go("live", "1"); await tick();
  has(v, "Hello", "Live session turn");

  global.__go("memory"); await tick();
  has(v, "Sam", "Memory graph entity");
  has(v, "Sam likes green tea", "Memory facts");

  global.__go("history"); await tick();
  has(v, "play music", "History item 1");
  has(v, "timer set for tea", "History item 2");
  const histSearch = v.all((e) => e.tag === "input" && e.attrs.type === "search")[0];
  histSearch.value = "tea";
  await histSearch.listeners.input[0]();
  if (v.text.includes("play music") || !v.text.includes("timer set for tea")) fail("History client filter failed");
  console.log("ok   Music, Playlists, Meetings, Live, Memory, History views + subviews + filter");

  // 5. Mobile More drawer
  const moreBtn = ids["bottom-tabs"].all((e) => e.tag === "button").find((b) => b.text.includes("More"));
  if (!moreBtn) fail("More button missing in bottom-tabs");
  await moreBtn.listeners.click[0]();
  if (ids["more-sheet"].hidden) fail("More drawer did not open");
  has(ids["more-card"], "Meetings", "More drawer items");
  console.log("ok   mobile bottom tabs + More drawer");

  console.log("PASS");
})().catch((e) => { console.error(e); process.exit(1); });
