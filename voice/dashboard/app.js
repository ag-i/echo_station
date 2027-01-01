"use strict";
/* The Echo dashboard. Everything shown that came from outside (song titles, transcripts, what was said) goes in as
 * text nodes, never as HTML: h() below builds every element. */

// --- tiny DOM helpers -------------------------------------------------------------------------------------------
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "html") throw new Error("no html");
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat(9)) if (c != null && c !== false) el.append(c instanceof Node ? c : String(c));
  return el;
}
const $ = (s) => document.querySelector(s);
const setKids = (el, ...kids) => {
  const flat = [];
  for (const c of kids.flat(9)) if (c != null && c !== false) flat.push(c);
  el.replaceChildren(...flat);
};

const ICONS = {
  now: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 5a4 4 0 1 1 0 8 4 4 0 0 1 0-8Z",
  calls: "M6.6 10.8a15 15 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.25 11.4 11.4 0 0 0 3.6.57 1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.5a1 1 0 0 1 1 1c0 1.25.2 2.45.57 3.57a1 1 0 0 1-.25 1l-2.2 2.2Z",
  history: "M13 3a9 9 0 1 0 9 9h-2a7 7 0 1 1-7-7V3Zm-1 5v5l4 2 .8-1.6-2.8-1.4V8h-2Z",
  live: "M4 5h16v10H8l-4 4V5Zm4 4v2h8V9H8Z",
  meetings: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3Zm-7 9h2a5 5 0 0 0 10 0h2a7 7 0 0 1-6 6.9V21h-2v-2.1A7 7 0 0 1 5 12Z",
  music: "M9 4v11.3A3.5 3.5 0 1 0 11 18V8h7V4H9Z",
  playlists: "M3 6h12v2H3V6Zm0 5h12v2H3v-2Zm0 5h8v2H3v-2Zm14-6v6.3A3.5 3.5 0 1 0 19 19v-7h3v-2h-5Z",
  tasks: "M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4L9 16.2Z",
  memory: "M7 4a3 3 0 0 0-2.8 4A3.5 3.5 0 0 0 5 14.5 3 3 0 0 0 9 19h1V4H7Zm10 0h-3v15h1a3 3 0 0 0 4-4.5A3.5 3.5 0 0 0 19.8 8 3 3 0 0 0 17 4Z",
  play: "M8 5v14l11-7L8 5Z",
  pause: "M7 5h4v14H7V5Zm6 0h4v14h-4V5Z",
  next: "M6 6l9 6-9 6V6Zm10 0h2v12h-2V6Z",
  prev: "M18 6l-9 6 9 6V6ZM6 6h2v12H6V6Z",
  stop: "M6 6h12v12H6V6Z",
  phone: "M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Zm0 3v13h10V5H7Zm5 14.2a1 1 0 1 0 0 2 1 1 0 0 0 0-2Z",
  timer: "M15 1H9v2h6V1Zm-4 13h2V8h-2v6Zm8.03-6.61 1.42-1.42c-.43-.51-.9-.99-1.41-1.41l-1.42 1.42A8.96 8.96 0 0 0 12 4a9 9 0 1 0 9 9c0-2.12-.74-4.07-1.97-5.61ZM12 20a7 7 0 1 1 0-14 7 7 0 0 1 0 14Z",
  alarm: "M22 5.72 17.4 1.86l-1.29 1.53 4.6 3.86L22 5.72ZM7.88 3.39 6.6 1.86 2 5.71l1.29 1.53 4.59-3.85ZM12 4a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 16a7 7 0 1 1 0-14 7 7 0 0 1 0 14Zm.5-11H11v6l4.75 2.85.75-1.23-4-2.37V9Z",
  ring: "M12 2a10 10 0 1 0 10 10A10 10 0 0 0 12 2Zm0 16a6 6 0 1 1 6-6 6 6 0 0 1-6 6Zm0-9a3 3 0 1 0 3 3 3 3 0 0 0-3-3Z",
  bt: "M17.71 7.71 12 2h-1v7.59L6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 11 14.41V22h1l5.71-5.71-4.3-4.29 4.3-4.29ZM13 5.83l1.88 1.88L13 9.59V5.83Zm1.88 10.46L13 18.17v-3.76l1.88 1.88Z",
  wake: "M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3Zm5.3-3c0 3-2.54 5.1-5.3 5.1S6.7 14 6.7 11H5c0 3.41 2.72 6.23 6 6.72V21h2v-3.28c3.28-.48 6-3.3 6-6.72h-1.7Z",
  vol: "M3 9v6h4l5 5V4L7 9H3Zm13.5 3A4.5 4.5 0 0 0 14 7.97v8.05c1.48-.73 2.5-2.25 2.5-4.02ZM14 3.23v2.06c2.89.86 5 3.54 5 6.71s-2.11 5.85-5 6.71v2.06c4.01-.91 7-4.49 7-8.77s-2.99-7.86-7-8.77Z",
  mute: "M16.5 12A4.5 4.5 0 0 0 14 7.97v2.21l2.45 2.45c.03-.2.05-.41.05-.63Zm2.5 0c0 .94-.2 1.82-.54 2.64l1.51 1.51A8.8 8.8 0 0 0 21 12c0-4.28-2.99-7.86-7-8.77v2.06c2.89.86 5 3.54 5 6.71ZM4.27 3 3 4.27 7.73 9H3v6h4l5 5v-6.73l4.25 4.25c-.67.52-1.42.93-2.25 1.18v2.06a8.99 8.99 0 0 0 3.69-1.81L19.73 21 21 19.73l-9-9L4.27 3ZM12 4 9.91 6.09 12 8.18V4Z",
  sun: "M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10Zm0-5h-1v3h2V2h-1Zm0 17h-1v3h2v-3h-1Zm10-7v-1h-3v2h3v-1ZM5 12v-1H2v2h3v-1Zm14.07-5.66-1.41-1.41-2.12 2.12 1.41 1.41 2.12-2.12ZM7.46 17.95l-1.41-1.41-2.12 2.12 1.41 1.41 2.12-2.12Zm11.61 1.41-1.41 1.41-2.12-2.12 1.41-1.41 2.12 2.12ZM7.46 6.05 6.05 7.46 3.93 5.34 5.34 3.93 7.46 6.05Z",
  moon: "M12 3a9 9 0 1 0 9 9c0-.46-.04-.92-.1-1.36a5.389 5.389 0 0 1-4.4 2.26 5.403 5.403 0 0 1-3.14-9.8c-.44-.06-.9-.1-1.36-.1Z",
  eye: "M12 5C7 5 2.73 8.11 1 12.5 2.73 16.89 7 20 12 20s9.27-3.11 11-7.5C21.27 8.11 17 5 12 5Zm0 12.5a5 5 0 1 1 0-10 5 5 0 0 1 0 10Zm0-8a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z",
  more: "M6 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4Zm6 0a2 2 0 1 0 0 4 2 2 0 0 0 0-4Zm6 0a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z",
  refresh: "M17.65 6.35A7.958 7.958 0 0 0 12 4c-4.42 0-7.99 3.58-7.99 8s3.57 8 7.99 8c3.73 0 6.84-2.55 7.73-6h-2.08A5.99 5.99 0 0 1 12 18c-3.31 0-6-2.69-6-6s2.69-6 6-6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35Z",
  plus: "M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2Z",
};

const icon = (n) => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", ICONS[n] || ICONS.now);
  p.setAttribute("fill", "currentColor");
  s.append(p);
  return s;
};

const cardHead = (ico, title, right) =>
  h("div", { class: "card-head" },
    h("div", { class: "card-title" }, ico ? h("span", { class: "card-ico" }, icon(ico)) : null, h("h2", {}, title)),
    right || null);

function toast(msg, bad) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast on" + (bad ? " bad" : "");
  clearTimeout(toast.t);
  toast.t = setTimeout(() => (t.className = "toast"), bad ? 4000 : 2200);
}

const fmt = {
  dur(s) {
    s = Math.max(0, Math.round(s || 0));
    const hh = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60;
    return (hh ? hh + ":" + String(m).padStart(2, "0") : m) + ":" + String(ss).padStart(2, "0");
  },
  long(s) {
    s = Math.round(s || 0);
    if (s < 60) return s + " s";
    const m = Math.round(s / 60);
    return m < 60 ? m + " min" : Math.floor(m / 60) + " h " + (m % 60) + " min";
  },
  time(ts) { return new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); },
  day(ts) {
    const d = new Date(ts * 1000), t = new Date(), y = new Date();
    y.setDate(t.getDate() - 1);
    if (d.toDateString() === t.toDateString()) return "Today";
    if (d.toDateString() === y.toDateString()) return "Yesterday";
    return d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short", year: d.getFullYear() === t.getFullYear() ? undefined : "numeric" });
  },
  when(ts) { return fmt.day(ts) + ", " + fmt.time(ts); },
  size(b) { return b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : b > 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.round(b / 1e3) + " kB"; },
  artist(a) { return (a || "").replace(/ - Topic$/, ""); },
};

const thumb = (id, cls) => id
  ? h("img", { class: cls || "thumb", src: `https://i.ytimg.com/vi/${encodeURIComponent(id)}/mqdefault.jpg`, alt: "", loading: "lazy" })
  : h("div", { class: cls || "thumb" });

// --- theme ------------------------------------------------------------------------------------------------------
function getTheme() {
  try {
    const saved = typeof window !== "undefined" && window.localStorage ? window.localStorage.getItem("echo_theme") : null;
    if (saved === "light" || saved === "dark") return saved;
  } catch (e) { /* ignore */ }
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return "dark";
}
function applyTheme(mode, persist) {
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.setAttribute("data-theme", mode);
  }
  const meta = $('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", mode === "dark" ? "#0b0e14" : "#f3f5f9");
  const btn = $("#theme-btn");
  if (btn) {
    btn.replaceChildren(icon(mode === "dark" ? "sun" : "moon"));
    btn.title = mode === "dark" ? "Switch to light mode" : "Switch to dark mode";
  }
  if (persist) {
    try { if (typeof window !== "undefined" && window.localStorage) window.localStorage.setItem("echo_theme", mode); } catch (e) { /* ignore */ }
  }
}
applyTheme(getTheme(), false);
$("#theme-btn").addEventListener("click", () => applyTheme(getTheme() === "dark" ? "light" : "dark", true));

// --- the API ----------------------------------------------------------------------------------------------------
async function api(method, path, body) {
  const opt = { method, credentials: "same-origin", headers: {} };
  if (method !== "GET") opt.headers["X-Dashboard"] = "1";
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch("/api/" + path, opt);
  if (r.status === 401 && path !== "login") { showLogin(); throw new Error("log in first"); }
  const out = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(out.error || r.statusText);
  return out;
}

const act = (fn, ok) => async (ev) => {
  const b = ev && ev.currentTarget;
  if (b && b.disabled !== undefined) b.disabled = true;
  try { await fn(ev); if (ok) toast(ok); }
  catch (e) { toast(e.message, true); }
  finally { if (b && b.disabled !== undefined) b.disabled = false; }
};

let modalOpen = false;
let closeModalFn = null;
function ask(title, build) {     // a small dialog; build(close) returns its content
  const m = $("#modal"), card = $("#modal-card");
  card.replaceChildren();
  const close = () => { modalOpen = false; closeModalFn = null; m.hidden = true; card.replaceChildren(); };
  closeModalFn = close;
  modalOpen = true;
  card.append(h("div", { class: "spread" }, h("h2", {}, title), h("button", { class: "btn ghost small", onclick: close }, "Close")), build(close));
  m.hidden = false;
  m.onclick = (e) => { if (e.target === m) close(); };
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (closeModalFn) closeModalFn();
    const ms = $("#more-sheet");
    if (ms && !ms.hidden) ms.hidden = true;
  }
});

// --- login ------------------------------------------------------------------------------------------------------
function showLogin() { $("#app").hidden = true; $("#login").hidden = false; $("#login-pw").focus(); stopPolling(); }
const pwInput = $("#login-pw"), eyeBtn = $("#login-eye");
eyeBtn.replaceChildren(icon("eye"));
eyeBtn.addEventListener("click", () => {
  const show = pwInput.type === "password";
  pwInput.type = show ? "text" : "password";
  eyeBtn.title = show ? "Hide password" : "Show password";
});
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#login-err").textContent = "";
  const btn = $("#login-btn");
  btn.disabled = true;
  try { await api("POST", "login", { password: pwInput.value }); pwInput.value = ""; start(); }
  catch (err) { $("#login-err").textContent = err.message; }
  finally { btn.disabled = false; }
});
$("#logout").addEventListener("click", act(async () => { await api("POST", "logout"); showLogin(); }));

// --- state, polled + 1s local clock -----------------------------------------------------------------------------
let S = null, stateAt = Date.now(), pollT = null, tickT = null, tab = "now";
const listeners = new Set();
const tickListeners = new Set();

function drawShellStatus(s) {
  if (!s) return;
  const e = s.echo || {};
  const mode = e.link ? e.mode : "offline";
  $("#echo-name").textContent = e.echo || "Echo";
  $("#mode-dot").className = "dot " + mode;
  const pill = $("#mode-pill");
  pill.textContent = mode;
  pill.className = "pill " + mode;
  $("#side-sub").textContent = e.address ? `${e.address} · ${e.link ? "linked" : "offline"}` : "Local station";
  const sideSet = $("#side-settings");
  if (e.settings_url) { sideSet.href = e.settings_url; sideSet.hidden = false; }

  // urgent cross-tab alert banner
  const alerts = [];
  if (s.alarm_ringing) {
    alerts.push(h("div", { class: "alert-item alarm" },
      h("div", { class: "row" }, icon("alarm"), h("strong", {}, "Alarm is ringing")),
      h("button", { class: "btn rec small", onclick: act(async () => { await api("POST", "alarms/stop"); pollNow(); }, "Alarm stopped") }, "Stop alarm")));
  }
  if (s.phone && s.phone.active && tab !== "calls") {
    const who = s.phone.name || s.phone.number || "Call";
    alerts.push(h("div", { class: "alert-item call" },
      h("div", { class: "row" }, icon("calls"), h("strong", {}, who), h("span", { class: "muted small num" }, s.phone.state === "active" ? fmt.dur(s.phone.seconds) : s.phone.state)),
      h("div", { class: "row" },
        h("button", { class: "btn small", onclick: () => go("calls") }, "Open Calls"),
        h("button", { class: "btn danger small", onclick: act(async () => { await api("POST", "phone/hangup"); pollNow(); }) }, s.phone.state === "ringing" ? "Decline" : "Hang up"))));
  }
  if (s.meeting && s.meeting.active && tab !== "meetings") {
    const el = Math.max(0, (s.meeting.seconds || 0) + (Date.now() - stateAt) / 1000);
    alerts.push(h("div", { class: "alert-item rec" },
      h("div", { class: "row" }, icon("meetings"), h("strong", {}, "Recording meeting"), h("span", { class: "muted small num" }, fmt.dur(el))),
      h("div", { class: "row" },
        h("button", { class: "btn small", onclick: () => go("meetings") }, "Meetings"),
        h("button", { class: "btn rec small", onclick: act(async () => { await api("POST", "meeting/stop"); pollNow(); }, "Stopped") }, "Stop"))));
  }
  if (s.live && s.live.active && tab !== "now" && tab !== "live") {
    alerts.push(h("div", { class: "alert-item live" },
      h("div", { class: "row" }, icon("live"), h("strong", {}, "Live conversation active")),
      h("button", { class: "btn live small", onclick: act(async () => { await api("POST", "live/stop"); pollNow(); }, "Stopped") }, "Stop live")));
  }
  const ab = $("#alert-bar");
  ab.replaceChildren(...alerts);
  ab.hidden = !alerts.length;

  // compact topbar activity chips when browsing other tabs
  const chips = [];
  if (tab !== "now") {
    if (s.timers && s.timers.length) {
      const nextT = s.timers[0];
      const left = Math.max(0, nextT.seconds_left - (Date.now() - stateAt) / 1000);
      chips.push(h("button", { class: "live-chip", title: "Go to Now", onclick: () => go("now") },
        icon("timer"), h("span", { class: "num" }, `${nextT.for}: ${fmt.dur(left)}`)));
    }
    const m = s.music || {};
    const songTitle = (m.netplay && (m.netplay.title || "DeskStation")) || (m.playing && m.playing.title);
    if (songTitle) {
      chips.push(h("button", { class: "live-chip", title: "Open Player", onclick: () => go("now") },
        icon("music"), h("span", {}, (m.paused ? "Paused: " : "") + songTitle)));
    }
  }
  const ls = $("#live-strip");
  ls.replaceChildren(...chips);
  ls.hidden = !chips.length;
}

async function poll() {
  try {
    S = await api("GET", "state");
    stateAt = Date.now();
    drawShellStatus(S);
    listeners.forEach((f) => f(S));
  } catch (e) { /* offline for a moment: keep the last picture */ }
  pollT = setTimeout(poll, document.hidden ? 8000 : 2000);
}
function pollNow() { clearTimeout(pollT); pollT = null; poll(); }
function tickClock() {
  if (S && !document.hidden) {
    drawShellStatus(S);
    tickListeners.forEach((f) => f(S, Math.max(0, (Date.now() - stateAt) / 1000)));
  }
  tickT = setTimeout(tickClock, 1000);
}
function stopPolling() {
  clearTimeout(pollT); pollT = null;
  clearTimeout(tickT); tickT = null;
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && pollT) { pollNow(); }
});

// --- tabs & mobile drawer ---------------------------------------------------------------------------------------
const TABS = [
  ["now", "Now", "station"],
  ["calls", "Calls", "station"],
  ["tasks", "Tasks", "station"],
  ["music", "Music", "station"],
  ["playlists", "Playlists", "station"],
  ["meetings", "Meetings", "logs"],
  ["live", "Live", "logs"],
  ["memory", "Memory", "logs"],
  ["history", "History", "logs"],
];
const MOBILE_PRIMARY = ["now", "calls", "tasks", "music"];
const MOBILE_EXTRA = ["playlists", "meetings", "live", "memory", "history"];

function openMoreSheet() {
  const ms = $("#more-sheet"), mc = $("#more-card");
  const goClose = (id) => { ms.hidden = true; go(id); };
  const eSet = S && S.echo && S.echo.settings_url;
  setKids(mc,
    h("div", { class: "spread" }, h("h2", {}, "More sections"),
      h("button", { class: "btn ghost small", onclick: () => (ms.hidden = true) }, "Close")),
    h("div", { class: "sheet-grid" },
      ...TABS.filter(([id]) => MOBILE_EXTRA.includes(id)).map(([id, name]) =>
        h("button", { class: "sheet-btn" + (tab === id ? " on" : ""), onclick: () => goClose(id) }, icon(id), name))),
    h("div", { class: "row" },
      eSet ? h("a", { class: "btn small grow", href: eSet, target: "_blank", rel: "noopener" }, "Echo settings ↗") : null,
      h("a", { class: "btn small grow", href: "/docs", target: "_blank", rel: "noopener" }, "API guide ↗"))
  );
  ms.hidden = false;
  ms.onclick = (e) => { if (e.target === ms) ms.hidden = true; };
}

function tabs() {
  const station = TABS.filter((t) => t[2] === "station");
  const logs = TABS.filter((t) => t[2] === "logs");
  const mkBtn = ([id, name]) => h("button", { class: tab === id ? "on" : "", "data-tab": id, onclick: () => go(id) }, icon(id), name);
  $("#tabs").replaceChildren(
    ...station.map(mkBtn),
    h("div", { class: "nav-sep" }, "Memory & Logs"),
    ...logs.map(mkBtn)
  );
  const inMore = MOBILE_EXTRA.includes(tab);
  $("#bottom-tabs").replaceChildren(
    ...TABS.filter(([id]) => MOBILE_PRIMARY.includes(id)).map(mkBtn),
    h("button", { class: inMore ? "on" : "", onclick: openMoreSheet }, icon("more"), "More")
  );
}

function go(id, arg) {
  tab = id;
  listeners.clear();
  tickListeners.clear();
  tabs();
  history.replaceState(null, "", "#" + id + (arg != null ? "/" + arg : ""));
  const v = $("#view");
  v.replaceChildren();
  window.scrollTo(0, 0);
  if (S) drawShellStatus(S);
  VIEWS[id](v, arg);
}

// --- Now --------------------------------------------------------------------------------------------------------
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
function alarmDays(days) {
  if (!days || !days.length) return "Once";
  const k = days.join(",");
  return k === "0,1,2,3,4,5,6" ? "Every day" : k === "0,1,2,3,4" ? "Weekdays" : k === "5,6" ? "Weekends" : days.map((d) => DAY_NAMES[d]).join(" ");
}

function editAlarm(a, done) {     // a: an alarm to change, or null for a new one
  ask(a ? "Edit alarm" : "New alarm", (close) => {
    const time = h("input", { type: "time", value: a ? a.time : "07:00", required: true, "aria-label": "Time", class: "alarm-input" });
    const label = h("input", { type: "text", placeholder: "Label (optional), e.g. Wake up", value: a ? a.label : "", maxlength: 60, class: "grow" });
    const on = h("input", { type: "checkbox", class: "switch", checked: a ? a.enabled : true });
    const days = new Set(a ? a.days : []);
    const chips = h("div", { class: "chips" });
    const presets = h("div", { class: "chips" });
    const drawDays = () => {
      chips.replaceChildren(...DAY_NAMES.map((n, i) => h("button", { type: "button", class: "chip" + (days.has(i) ? " on" : ""),
        "aria-pressed": days.has(i) ? "true" : "false",
        onclick: () => { days.has(i) ? days.delete(i) : days.add(i); drawDays(); } }, n)));
      const cur = alarmDays([...days].sort());
      presets.replaceChildren(...[["Once", []], ["Every day", [0, 1, 2, 3, 4, 5, 6]], ["Weekdays", [0, 1, 2, 3, 4]], ["Weekends", [5, 6]]].map(([n, ds]) =>
        h("button", { type: "button", class: "chip" + (cur === n ? " on" : ""),
          onclick: () => { days.clear(); ds.forEach((d) => days.add(d)); drawDays(); } }, n)));
    };
    drawDays();
    const save = h("button", { type: "submit", class: "btn primary" }, a ? "Save" : "Add alarm");
    const form = h("form", { class: "stack", onsubmit: act(async (e) => {
      e.preventDefault();
      if (!time.value) throw new Error("Pick a time");
      const body = { time: time.value, label: label.value, days: [...days].sort(), enabled: on.checked };
      if (a) await api("PUT", "alarms/" + a.id, body); else await api("POST", "alarms", body);
      close(); done && done();
    }, a ? "Alarm saved" : "Alarm set") },
      h("div", { class: "row" }, time, label),
      h("h3", {}, "Repeat"), presets, chips,
      h("label", { class: "row small" }, on, "Enabled"),
      h("div", { class: "row" }, save,
        a && a.days.length && a.enabled && a.next ? h("button", { type: "button", class: "btn", title: "Leave out " + fmt.when(a.next), onclick: act(async () => {
          await api("POST", "alarms/" + a.id + "/skip"); close(); done && done(); }, "Next ring skipped") }, "Skip next") : null,
        a ? h("button", { type: "button", class: "btn danger", onclick: act(async () => {
          if (!confirm("Delete this alarm?")) return;
          await api("DELETE", "alarms/" + a.id); close(); done && done(); }, "Alarm deleted") }, "Delete") : null));
    setTimeout(() => time.focus(), 0);
    return form;
  });
}

function viewNow(v) {
  const echoCard = h("div", { class: "card" });
  const player = h("div", { class: "card" });
  const timers = h("div", { class: "card" });
  const alarmsCard = h("div", { class: "card" });
  const ringCard = h("div", { class: "card" });
  const btCard = h("div", { class: "card" });
  const wakeCard = h("div", { class: "card" });

  v.append(
    h("div", { class: "hero-grid" }, echoCard, player),
    h("div", { class: "grid-2" }, timers, alarmsCard),
    h("div", { class: "grid-3" }, ringCard, btCard, wakeCard)
  );

  // --- Echo Station Hero (Status + Live/Record + Announce) ---
  const echoTitle = h("h2", {}, "Echo");
  const echoPill = h("span", { class: "pill" }, "offline");
  const echoSetLink = h("a", { href: "#", target: "_blank", rel: "noopener", class: "btn ghost small" }, "Settings ↗");
  const echoMeta = h("div", { class: "meta-pills" });
  const heardVal = h("div", { class: "ex-val" }, "–");
  const replyVal = h("div", { class: "ex-val" }, "–");
  const statStrip = h("div", { class: "stat-strip" });
  const liveBtn = h("button", { class: "btn live" }, icon("live"), "Start live");
  const recBtn = h("button", { class: "btn rec" }, icon("meetings"), "Record meeting");
  const recInfo = h("span", { class: "muted small num" });
  liveBtn.onclick = act(async () => { await api("POST", "live/" + (S.live.active ? "stop" : "start")); pollNow(); });
  recBtn.onclick = act(async () => { await api("POST", "meeting/" + (S.meeting.active ? "stop" : "start")); pollNow(); });
  const say = h("input", { type: "text", class: "grow", placeholder: "Say something on the Echo…", maxlength: 500 });
  const sayBtn = h("button", { type: "submit", class: "btn primary" }, "Announce");
  const sayForm = h("form", { class: "say-form", onsubmit: act(async (e) => {
    e.preventDefault();
    if (!say.value.trim()) return;
    await api("POST", "echo/announce", { text: say.value });
    say.value = "";
  }, "Said") }, say, sayBtn);

  echoCard.append(
    h("div", { class: "card-head" },
      h("div", { class: "card-title" }, h("span", { class: "card-ico" }, icon("now")), echoTitle, echoPill),
      echoSetLink),
    echoMeta,
    h("div", { class: "echo-exchange" },
      h("div", { class: "ex-row" }, h("span", { class: "ex-lbl" }, "Heard"), heardVal),
      h("div", { class: "ex-row" }, h("span", { class: "ex-lbl" }, "Reply"), replyVal)),
    statStrip,
    h("div", { class: "row" }, liveBtn, recBtn, recInfo),
    sayForm
  );

  // --- Player Card ---
  let cover = thumb(null, "cover");
  const coverSlot = h("div", { class: "cover-slot" }, cover);
  const title = h("div", { class: "title" });
  const artist = h("div", { class: "muted small" });
  const fill = h("div"), pos = h("span"), len = h("span");
  const nextList = h("div", { class: "list" });
  const nextHead = h("h3", {}, "Up next");
  const playBtn = h("button", { class: "btn icon play-main primary", title: "Play / pause" });
  const vol = h("input", { type: "range", min: 0, max: 100, step: 1, "aria-label": "Volume" });
  const volLbl = h("span", { class: "vol-pct" }, "–");
  const muteBtn = h("button", { class: "btn ghost icon-btn small", title: "Mute / unmute", "aria-label": "Mute / unmute" }, icon("vol"));
  const radio = h("button", { class: "chip" }, "Radio");
  const repeat = h("button", { class: "chip", title: "Repeat this song" }, "Repeat");
  const phoneBtn = h("button", { class: "chip", title: "Play DeskStation's music on the Echo, or leave it to DeskStation" }, icon("phone"), " DeskStation");
  const whereLine = h("div", { class: "muted small" });
  const npInfo = h("div", { class: "np-info muted small", hidden: true });
  const prevBtn = h("button", { class: "btn icon", title: "Previous", onclick: act(() => api("POST", "music/previous")) }, icon("prev"));
  const nextBtn = h("button", { class: "btn icon", title: "Next", onclick: act(() => api("POST", "music/next")) }, icon("next"));
  const stopBtn = h("button", { class: "btn icon", title: "Stop", onclick: act(() => api("POST", "music/stop")) }, icon("stop"));
  const qInput = h("input", { type: "search", class: "grow", placeholder: "Play a song…" });
  const qGo = h("button", { class: "btn", onclick: act(async () => {
    if (!qInput.value.trim()) return;
    await api("POST", "music/play", { query: qInput.value });
    qInput.value = "";
  }) }, "Play");
  qInput.addEventListener("keydown", (e) => { if (e.key === "Enter") qGo.click(); });
  let volTouched = 0;
  vol.addEventListener("input", () => { volTouched = Date.now(); volLbl.textContent = vol.value + "%"; });
  vol.addEventListener("change", act(async () => { await api("POST", "echo/volume", { percent: Number(vol.value) }); }));
  muteBtn.onclick = act(async () => { await api("POST", "echo/volume", { mute: !(S && S.music && S.music.muted) }); pollNow(); });
  playBtn.onclick = act(async () => {
    const m = S.music;
    const active = !!(m.playing || m.netplay);
    await api("POST", "music/pause", { on: !(m.paused || !active) });
    pollNow();
  });
  radio.onclick = act(async () => { await api("POST", "music/radio", { on: !S.music.radio }); pollNow(); });
  repeat.onclick = act(async () => { await api("POST", "music/repeat", { on: !S.music.repeat }); pollNow(); });
  phoneBtn.onclick = act(async () => {
    const on = !S.music.netplay;
    await api("POST", "music/netplay", { on });
    toast(on ? "Playing from the phone" : "Phone stream stopped");
  });

  const addPlBtn = h("button", { class: "btn ghost small", onclick: act(() => addToPlaylist({ current: true })) }, "+ Playlist");
  const qRow = h("div", { class: "row" }, qInput, qGo);
  player.append(
    cardHead("music", "Player", h("div", { class: "row tight" }, phoneBtn, addPlBtn)),
    h("div", { class: "player" }, coverSlot, h("div", { class: "stack" }, h("div", {}, title, artist),
      h("div", {}, h("div", { class: "bar" }, fill), h("div", { class: "times" }, pos, len)))),
    npInfo,
    whereLine,
    h("div", { class: "transport" },
      h("div", { class: "transport-main" }, prevBtn, playBtn, nextBtn, stopBtn),
      h("div", { class: "chips" }, radio, repeat)),
    h("div", { class: "vol-row" }, muteBtn, h("div", { class: "grow" }, vol), volLbl),
    qRow,
    nextHead,
    nextList
  );

  // --- Timers Card ---
  const mins = h("input", { type: "number", min: 0.1, step: "any", value: 5, class: "grow num", "aria-label": "Minutes" });
  const label = h("input", { type: "text", placeholder: "Label (optional)", class: "grow", maxlength: 60 });
  const tlist = h("div", { class: "list" });
  const cancelTimersBtn = h("button", { class: "btn ghost small danger", onclick: act(async () => { await api("POST", "timers/cancel"); pollNow(); }, "Timers cancelled") }, "Cancel all");
  const quickMins = h("div", { class: "chips" }, [1, 3, 5, 10, 15, 30].map((m) =>
    h("button", { type: "button", class: "chip", onclick: () => { mins.value = m; label.focus(); } }, `${m}m`)));
  timers.append(
    cardHead("timer", "Timers", cancelTimersBtn),
    quickMins,
    h("div", { class: "row" }, mins, h("span", { class: "muted small" }, "min"), label,
      h("button", { class: "btn primary", onclick: act(async () => {
        await api("POST", "timers", { seconds: Number(mins.value) * 60, label: label.value });
        label.value = "";
        pollNow();
      }, "Timer set") }, "Set")),
    tlist
  );

  // --- Alarms Card ---
  const alist = h("div", { class: "list" });
  const stopRing = h("button", { class: "btn rec full", hidden: true, onclick: act(async () => { await api("POST", "alarms/stop"); stopRing.hidden = true; }, "Alarm stopped") }, icon("alarm"), "Stop the alarm");
  alarmsCard.append(
    cardHead("alarm", "Alarms", h("button", { class: "btn primary small", onclick: () => editAlarm(null, loadAlarms) }, "+ New alarm")),
    stopRing,
    alist
  );
  const drawAlarms = (list) => {
    if (list == null) { alist.replaceChildren(h("div", { class: "empty" }, "Alarms are not available on this server.")); return; }
    alist.replaceChildren(...(list.length ? list.map((a) => {
      const sw = h("input", { type: "checkbox", class: "switch", checked: a.enabled, "aria-label": "On", title: a.enabled ? "On" : "Off" });
      sw.onchange = act(async () => { await api("PUT", "alarms/" + a.id, { enabled: sw.checked }); loadAlarms(); }, sw.checked ? "Alarm on" : "Alarm off");
      return h("div", { class: "item click" + (a.enabled ? "" : " off"), onclick: (e) => { if (e.target !== sw) editAlarm(a, loadAlarms); } },
        h("div", { class: "main" },
          h("div", {}, h("strong", { class: "alarm-time" }, a.said), a.label ? " · " + a.label : ""),
          h("div", { class: "muted small" }, alarmDays(a.days) + (a.enabled && a.next ? ` · rings ${fmt.when(a.next)} (in ${fmt.long(a.next - Date.now() / 1000)})` : a.enabled ? "" : " · off"))),
        h("label", { class: "row small", onclick: (e) => e.stopPropagation() }, sw));
    }) : [h("div", { class: "empty" }, "No alarms. Say “set an alarm for 7”, or add one here.")]));
  };
  const loadAlarms = () => api("GET", "alarms").then((r) => drawAlarms(r.alarms)).catch((e) => toast(e.message, true));

  // --- Light Ring Card ---
  const ringColor = h("input", { type: "color", value: "#38bdf8", "aria-label": "Colour" });
  const ringBri = h("input", { type: "range", min: 5, max: 100, value: 100, "aria-label": "Brightness" });
  const ringBriLbl = h("span", { class: "vol-pct" }, "100%");
  const ringEff = h("select", { class: "grow", "aria-label": "Effect" });
  const ringPreview = h("div", { class: "ring-preview" }, h("div", { class: "ring-preview-core" }));
  const ringDesigns = h("div", { class: "list" }), ringLine = h("p", { class: "muted small" }), ringSaid = h("p", { class: "small" });
  const liveBox = h("input", { type: "checkbox", class: "switch", "aria-label": "Live" });
  const ringSettings = h("a", { href: "#", target: "_blank", rel: "noopener", class: "small" }, "Design animations on the Echo ↗");

  const syncRingPreview = () => {
    const bri = Math.max(0.15, Number(ringBri.value) / 100);
    ringPreview.style.borderColor = ringColor.value;
    ringPreview.style.boxShadow = `0 0 18px ${ringColor.value}`;
    ringPreview.style.opacity = String(bri);
    ringBriLbl.textContent = ringBri.value + "%";
  };
  ringColor.addEventListener("input", syncRingPreview);
  ringBri.addEventListener("input", syncRingPreview);
  syncRingPreview();

  const swatches = h("div", { class: "swatches" },
    [["sky", "#38bdf8"], ["amber", "#f59e0b"], ["coral", "#f43f5e"], ["violet", "#8b5cf6"], ["emerald", "#10b981"], ["white", "#f8fafc"]].map(([cls, hex]) =>
      h("button", { type: "button", class: "swatch " + cls, title: hex, "aria-label": "Colour " + hex,
        onclick: () => { ringColor.value = hex; syncRingPreview(); } })));

  const ringDo = (body, ok) => act(async () => { const r = await api("POST", "ring", body); ringSaid.textContent = r.said || ""; loadRing(); }, ok);
  const drawRing = (st) => {
    liveBox.checked = !!st.live;
    if (!ringEff.options.length || ringEff.options.length !== (st.effects || []).length + 1) {
      const plain = (st.effects || []).filter((e) => !e.startsWith("Music")), music = (st.effects || []).filter((e) => e.startsWith("Music"));
      setKids(ringEff,
        h("optgroup", { label: "Effects" }, plain.map((e) => h("option", { value: e }, e === "None" ? "Solid colour" : e))),
        music.length ? h("optgroup", { label: "Follow the music" }, music.map((e) => h("option", { value: e }, e.slice(6)))) : null);
    }
    if (st.light && st.light.on) {
      ringColor.value = st.light.color;
      ringEff.value = st.light.effect;
      ringBri.value = Math.round(st.light.brightness * 100);
      syncRingPreview();
    }
    const shown = { alarm: "a sound alarm", announce: "an announcement", meeting: "the recording light", live: "live mode's light", user: "your choice" }[st.shown];
    ringLine.textContent = !st.available ? "This Echo's ring cannot be drawn on from here." :
      (st.playing ? `Playing: ${st.playing}. ` : "") + (shown ? `Showing ${shown}.` : "Showing the Echo's own lights.") + (st.error ? " " + st.error : "");
    ringDesigns.replaceChildren(...((st.designs || []).length ? st.designs.map((n) => h("div", { class: "item" },
      h("div", { class: "main" }, h("div", {}, n)),
      h("button", { class: "btn small", onclick: ringDo({ kind: "design", value: n }) }, icon("play"), "Play")))
      : [h("div", { class: "empty" }, "No designs yet: draw some, or import the starter pack, on the Echo's settings page.")]));
    ringSettings.href = st.settings_url;
  };
  liveBox.onchange = act(async () => { const r = await api("POST", "ring", { kind: "live", on: liveBox.checked }); ringSaid.textContent = r.said; loadRing(); });
  ringCard.append(
    cardHead("ring", "Light ring", h("label", { class: "row small" }, liveBox, "Live")),
    h("div", { class: "ring-hero" }, ringPreview, h("div", { class: "stack grow" }, ringLine, swatches)),
    h("div", { class: "row" }, ringColor, ringEff,
      h("button", { class: "btn primary", onclick: act(async () => {
        const r = await api("POST", "ring", { kind: "light", color: ringColor.value, effect: ringEff.value, brightness: Number(ringBri.value) / 100 });
        ringSaid.textContent = r.said;
        loadRing();
      }) }, "Show"),
      h("button", { class: "btn", onclick: ringDo({ kind: "off" }) }, "Off")),
    h("div", { class: "vol-row" }, h("span", { class: "muted xs" }, "Brightness"), h("div", { class: "grow" }, ringBri), ringBriLbl),
    ringSaid,
    h("h3", {}, "Designs"),
    ringDesigns,
    ringSettings
  );
  const loadRing = () => api("GET", "ring").then(drawRing).catch((e) => (ringLine.textContent = e.message));
  loadRing();

  // --- Bluetooth Card ---
  const btLine = h("div", { class: "muted small" }), btSaid = h("p", { class: "small" }), btList = h("div", { class: "list" });
  const btDo = (what) => act(async () => { const r = await api("POST", "bluetooth", { do: what }); btSaid.textContent = r.said; drawBt(r); });
  btCard.append(
    cardHead("bt", "Bluetooth", h("button", { class: "btn ghost small", onclick: act(() => loadBt(true)) }, icon("refresh"), "Refresh")),
    btLine,
    h("div", { class: "row" },
      h("button", { class: "btn primary small", onclick: btDo("pair") }, "Pair a phone"),
      h("button", { class: "btn small", onclick: btDo("speaker-search") }, "Find a speaker"),
      h("button", { class: "btn small", onclick: btDo("speaker-on") }, "Play on speaker"),
      h("button", { class: "btn small", onclick: btDo("speaker-off") }, "Play on Echo"),
      h("button", { class: "btn ghost small", onclick: btDo("pair-stop") }, "Stop")),
    btSaid,
    h("h3", {}, "Recently"),
    btList
  );
  function drawBt(r) {
    const st = r.status;
    btLine.textContent = !st ? "No answer from the Echo yet (it needs the 2026-11-22 update)." : !st.present ? "This Echo has no Bluetooth." :
      [st.pairing ? "pairing: on, pick " + (r.echo || "the Echo") + " on your phone" : "pairing: off",
       st.searching ? "looking for a speaker…" : null, "speaker: " + (st.speaker || "none") + (st.speaker_on ? " (in use)" : "")].filter(Boolean).join(" · ");
    if (r.devices) {
      btList.replaceChildren(...(r.devices.length ? r.devices.slice(0, 6).map((x) => h("div", { class: "item" },
        h("span", { class: "dot " + (x.on ? "idle" : "offline") }),
        h("div", { class: "main" }, h("div", {}, (x.on ? "Connected: " : "Disconnected: ") + x.name)),
        h("span", { class: "muted small num" }, fmt.time(x.ts))))
        : [h("div", { class: "empty" }, "No phone or speaker since the voice server started")]));
    }
  }
  const loadBt = (fresh) => api("GET", "bluetooth" + (fresh ? "?fresh=1" : "")).then(drawBt).catch((e) => (btLine.textContent = e.message));
  loadBt(true);
  let btTick = 0;
  listeners.add(() => { if (++btTick % 3 === 0) loadBt(false); });

  // --- Wake Word Card ---
  const engSel = h("select", { "aria-label": "Engine", class: "grow" },
    h("option", { value: "amazon" }, "Amazon's (hears best)"),
    h("option", { value: "microwakeword" }, "microWakeWord"));
  const wordSel = h("select", { "aria-label": "Wake word", class: "grow" });
  const secondSel = h("select", { "aria-label": "Second wake word, starts live mode", class: "grow" });
  const secondRow = h("div", { class: "row", hidden: true }, secondSel,
    h("button", { class: "btn", onclick: act(async () => drawWake(await api("POST", "wake", { second: secondSel.value })), "Second wake word changed") }, "Use for live"));
  const wakeLine = h("p", { class: "muted small" });
  const wakeActivePill = h("span", { class: "pill" }, "–");
  const drawWake = (st) => {
    engSel.value = st.engine;
    wordSel.replaceChildren(...(st.words || []).map((w) => h("option", { value: w.id, selected: w.id === st.active }, w.name + (w.lang ? ` (${w.lang})` : ""))));
    const activeW = (st.words || []).find((w) => w.id === st.active);
    const secondW = (st.words || []).find((w) => w.id === st.second);
    secondRow.hidden = st.second === undefined || (st.words || []).length < 2;      // an older hassmic listens for one
    secondSel.replaceChildren(h("option", { value: "", selected: !secondW }, "No second wake word"),
      ...(st.words || []).filter((w) => w.id !== st.active).map((w) => h("option", { value: w.id, selected: w.id === st.second }, w.name + (w.lang ? ` (${w.lang})` : ""))));
    wakeActivePill.textContent = activeW ? activeW.name + (secondW ? " + " + secondW.name : "") : "–";
    wakeActivePill.className = "pill" + (activeW ? " ok" : "");
    wakeLine.textContent = (activeW ? `Now: say “${activeW.name}”.` : "") + (secondW ? ` “${secondW.name}” starts a live conversation.` : "") + (st.refused ? " " + st.refused : "");
  };
  engSel.onchange = act(async () => drawWake(await api("POST", "wake", { engine: engSel.value })));
  wakeCard.append(
    cardHead("wake", "Wake word", wakeActivePill),
    h("div", { class: "row" }, engSel),
    h("div", { class: "row" }, wordSel,
      h("button", { class: "btn primary", onclick: act(async () => drawWake(await api("POST", "wake", { set: wordSel.value })), "Wake word changed") }, "Use")),
    secondRow,
    wakeLine,
    h("p", { class: "muted xs" }, "More of Amazon's words: Download from Amazon on the Echo's settings page.")
  );
  api("GET", "wake").then(drawWake).catch((e) => (wakeLine.textContent = e.message));

  // --- State Render + 1s Live Ticking ---
  let lastSong = null;
  const drawTimers = (s, elapsed) => {
    cancelTimersBtn.disabled = !(s.timers && s.timers.length);
    tlist.replaceChildren(...(s.timers && s.timers.length ? s.timers.map((t) => {
      const left = Math.max(0, t.seconds_left - elapsed);
      return h("div", { class: "item" },
        h("div", { class: "main" }, h("div", {}, `${t.kind}: ${t.for}`)),
        h("span", { class: "timer-badge" }, fmt.dur(left)));
    }) : [h("div", { class: "empty" }, "No active timers")]));
  };

  const draw = (s) => {
    const e = s.echo;
    const mode = e.link ? e.mode : "offline";
    echoTitle.textContent = e.echo || "Echo";
    echoPill.textContent = mode;
    echoPill.className = "pill " + mode;
    echoSetLink.href = e.settings_url || "#";
    setKids(echoMeta,
      e.address ? h("span", { class: "meta-tag num" }, e.address) : null,
      e.hassmic ? h("span", { class: "meta-tag" }, "hassmic " + e.hassmic) : null,
      e.since ? h("span", { class: "meta-tag num" }, "Since " + fmt.time(e.since)) : null
    );
    heardVal.textContent = e.last_heard || "–";
    replyVal.textContent = e.last_reply || "–";

    const chips = [];
    if (s.tasks) {
      chips.push(h("a", { class: "stat-link", href: "#tasks", onclick: (ev) => { ev.preventDefault(); go("tasks"); } },
        icon("tasks"), `${s.tasks.today} today` + (s.tasks.overdue ? ` · ${s.tasks.overdue} overdue` : "") +
        (s.tasks.next_reminder ? ` · next: ${s.tasks.next_reminder.text} (${s.tasks.next_reminder.said})` : "")));
    }
    if (s.notes) {
      chips.push(h("span", { class: "meta-tag" }, "Notes: " + (s.notes.busy ? `making notes for ${s.notes.busy}` + (s.notes.waiting ? ` (+${s.notes.waiting} waiting)` : "") : "idle")));
    }
    statStrip.replaceChildren(...chips);

    liveBtn.replaceChildren(icon("live"), s.live.active ? "Stop live" : "Start live");
    liveBtn.disabled = !s.live.enabled || !e.link || s.meeting.active;
    recBtn.replaceChildren(icon("meetings"), s.meeting.active ? "Stop recording" : "Record meeting");
    recBtn.disabled = !s.meeting.enabled || !e.link || (s.live.active && !s.meeting.active);
    recInfo.textContent = s.meeting.active ? `Recording: ${fmt.dur(s.meeting.seconds)}` : "";

    drawTimers(s, 0);
    stopRing.hidden = !s.alarm_ringing;
    if (!modalOpen) drawAlarms(s.alarms);

    const m = s.music;
    if (m.error) { title.textContent = "Music bridge not reachable"; artist.textContent = m.error; npInfo.hidden = true; return; }
    const p = m.playing, np = m.netplay, w = m.where;
    const ws = (w && w.song) || {};
    const npAlbum = np && (np.album || ws.album);
    const npArt = np && (np.artwork || ws.artwork);
    const npProg = np && (np.progress || ws.progress);
    const npSince = np && (np.since != null ? np.since : w && w.since);
    const npStreamSince = np && np.streaming_since;

    const coverKey = np ? "np:" + (npArt || "") : p && p.id;
    if (coverKey !== lastSong) {
      lastSong = coverKey;
      const c = !np ? thumb(p && p.id, "cover") : npArt ? h("img", { class: "cover", src: npArt, alt: "", referrerpolicy: "no-referrer" })
        : h("div", { class: "cover phone-cover" }, icon("phone"));
      coverSlot.replaceChildren(c);
      cover = c;
    }
    if (np) {                               // the phone's stream: its song when it says, else where it comes from
      title.textContent = np.title || "Phone stream";
      artist.textContent = [fmt.artist(np.artist), npAlbum].filter(Boolean).join(" · ") || "from " + (np.group || "the phone");
      const f = np.format;
      const state = m.paused ? "paused here" : np.streaming ? "playing on the Echo" : np.state === "playing" ? "buffering" : (np.state || "waiting for the phone");
      const songNote = np.roles
        ? ((np.roles || []).includes("metadata@v1") ? "the phone has not said yet" : "the phone sends no song details to this player")
        : ((w && w.song_note) || "the phone has not said yet");
      setKids(npInfo,
        h("span", { class: "pill " + (np.streaming && !m.paused ? "live" : "waiting") }, icon("phone"), " Network play"),
        h("dl", { class: "kv" },
          h("dt", {}, "From"), h("dd", {}, (np.source || np.group || "the phone") + " · " + np.phone),
          h("dt", {}, "Playing on"), h("dd", {}, "the Echo"),
          h("dt", {}, "State"), h("dd", {}, state + (np.state && np.state !== "playing" ? ` (phone: ${np.state})` : "")),
          f ? [h("dt", {}, "Stream"), h("dd", {}, `${String(f.codec).toUpperCase()} ${(f.rate / 1000).toFixed(1).replace(/\.0$/, "")} kHz · ${f.channels === 2 ? "stereo" : f.channels + " ch"} · ${f.bits}-bit`)] : null,
          npSince ? [h("dt", {}, "Since"), h("dd", {}, fmt.time(npSince) + (npStreamSince ? ` · on the Echo ${fmt.long(s.now - npStreamSince)}` : ""))] : null,
          np.title ? null : [h("dt", {}, "Song"), h("dd", {}, songNote)]));
      npInfo.hidden = false;
      fill.style.width = npProg && npProg.duration ? Math.min(100, 100 * npProg.position / npProg.duration) + "%" : "0";
      pos.textContent = npProg ? fmt.dur(npProg.position) : "";
      len.textContent = npProg && npProg.duration ? fmt.dur(npProg.duration) : "";
    } else {
      npInfo.hidden = true;
      title.textContent = p ? p.title : "Nothing playing";
      artist.textContent = p ? fmt.artist(p.artist) : (m.echo_connected ? "" : "the Echo is not paired");
      fill.style.width = p && p.duration ? Math.min(100, 100 * (m.position || 0) / p.duration) + "%" : "0";
      pos.textContent = p ? fmt.dur(m.position) : "";
      len.textContent = p ? fmt.dur(p.duration) : "";
    }
    phoneBtn.className = "chip" + (np ? " on" : "");
    if (w) {
      phoneBtn.replaceChildren(icon("phone"), " " + w.source);
      const outName = w.outputs ? (w.outputs.phone ? "phone speaker" : (w.outputs.selected || []).join(", ")) : "";
      whereLine.textContent = w.echo_joined
        ? `${w.source} → Echo, with its other players` + (w.late ? ` · ${w.late} late chunks` : "") + (w.song ? "" : (w.song_note ? ` · ${w.song_note}` : ""))
        : `${w.source}: not on the Echo (it plays on its other players, or its own speaker)` +
          (outName ? ` · on ${outName}` : "") + (w.echo_note && !w.echo_linked ? ` · ${w.echo_note}` : "");
    } else {
      whereLine.textContent = "";
    }
    const remotePaired = !!(w && w.remote && w.remote.paired);
    for (const b of [prevBtn, nextBtn, radio, repeat]) {
      if (b.dataset && b.dataset.t == null) b.dataset.t = b.title || (b.attrs && b.attrs.title) || "";
      const isSkip = (b === prevBtn || b === nextBtn);
      const off = !!np && !(isSkip && remotePaired);
      b.disabled = off;
      b.title = off ? "Control the phone's stream on the phone" : (b.dataset ? b.dataset.t : b.title);
    }
    playBtn.replaceChildren(icon((p || np) && !m.paused ? "pause" : "play"));
    addPlBtn.disabled = !(p && p.id);
    addPlBtn.title = p && p.id ? "Add current song to a playlist" : "Available when playing a YouTube track";
    radio.className = "chip" + (m.radio ? " on" : "");
    repeat.className = "chip" + (m.repeat ? " on" : "");
    muteBtn.replaceChildren(icon(m.muted ? "mute" : "vol"));
    if (m.volume != null && Date.now() - volTouched > 3000) {
      vol.value = m.volume;
      volLbl.textContent = m.volume + "%" + (m.muted ? " (muted)" : "");
    }
    const hasQueue = !!(m.next && m.next.length);
    const hideEmptyQueue = !!np && !hasQueue;
    nextHead.hidden = hideEmptyQueue;
    nextList.hidden = hideEmptyQueue;
    nextList.replaceChildren(...(hasQueue ? m.next.map((n) => h("div", { class: "item" },
      h("div", { class: "main" }, h("div", {}, n.title), h("div", { class: "muted small" }, fmt.artist(n.artist)))))
      : [h("div", { class: "empty" }, "Nothing lined up")]));
  };

  listeners.add((s) => { draw(s); });
  tickListeners.add((s, elapsed) => {
    drawTimers(s, elapsed);
    if (s.meeting && s.meeting.active) recInfo.textContent = `Recording: ${fmt.dur((s.meeting.seconds || 0) + elapsed)}`;
    const m = s.music || {};
    if (!m.paused) {
      const p = m.playing, np = m.netplay, ws = (m.where && m.where.song) || {};
      const pr = np ? (np.progress || ws.progress) : null;
      if (pr && pr.duration && !pr.paused) {
        const cur = Math.min(pr.duration, (pr.position || 0) + elapsed);
        fill.style.width = Math.min(100, 100 * cur / pr.duration) + "%";
        pos.textContent = fmt.dur(cur);
      } else if (p && p.duration && m.position != null) {
        const cur = Math.min(p.duration, m.position + elapsed);
        fill.style.width = Math.min(100, 100 * cur / p.duration) + "%";
        pos.textContent = fmt.dur(cur);
      }
    }
  });
  if (S) draw(S);
}

// --- History ----------------------------------------------------------------------------------------------------
function viewHistory(v) {
  const KINDS = [["", "All"], ["request", "Requests"], ["music", "Music"], ["timer", "Timers"], ["announce", "Announcements"],
    ["live", "Live"], ["meeting", "Meetings"], ["phone", "Calls"], ["task", "Tasks"], ["sound", "Sounds"], ["bluetooth", "Bluetooth"],
    ["volume", "Volume"], ["link", "Connection"], ["dashboard", "Dashboard"]];
  let kind = "", oldest = null, loaded = [];
  const chips = h("div", { class: "chips" }), list = h("div", { class: "list" }), more = h("button", { class: "btn" }, "Load more");
  const filterQ = h("input", { type: "search", class: "grow", placeholder: "Filter loaded events…", "aria-label": "Filter events" });

  const renderEvents = () => {
    const q = filterQ.value.trim().toLowerCase();
    const shown = q ? loaded.filter((e) => (e.text || "").toLowerCase().includes(q) || (e.kind || "").toLowerCase().includes(q) ||
      (e.detail && e.detail.reply && e.detail.reply.toLowerCase().includes(q))) : loaded;
    list.replaceChildren();
    let lastDay = null;
    for (const e of shown) {
      const d = fmt.day(e.ts);
      if (d !== lastDay) { list.append(h("div", { class: "day" }, d)); lastDay = d; }
      list.append(h("div", { class: "item" },
        h("div", { class: "kind" }, e.kind),
        h("div", { class: "main" },
          h("div", { class: "wrap" }, e.text),
          e.detail && e.detail.reply ? h("div", { class: "muted small wrap" }, "→ " + e.detail.reply) : null),
        h("div", { class: "muted small num" }, fmt.time(e.ts))));
    }
    if (!list.children.length) list.append(h("div", { class: "empty" }, q ? "No matching events" : "Nothing yet"));
  };
  filterQ.addEventListener("input", renderEvents);

  const card = h("div", { class: "card" },
    cardHead("history", "History",
      h("button", { class: "btn ghost small danger", onclick: act(async () => {
        if (!confirm("Delete the whole history?")) return;
        await api("DELETE", "history");
        reset();
      }, "History cleared") }, "Clear")),
    h("div", { class: "row" }, filterQ),
    chips,
    list,
    h("div", { class: "row" }, more));
  v.append(card);

  const drawChips = () => chips.replaceChildren(...KINDS.map(([k, n]) =>
    h("button", { class: "chip" + (k === kind ? " on" : ""), onclick: () => { kind = k; reset(); } }, n)));

  async function load() {
    const out = await api("GET", "history?limit=100" + (kind ? "&kind=" + kind : "") + (oldest ? "&before=" + oldest : ""));
    loaded = loaded.concat(out.events);
    if (out.events.length) oldest = out.events[out.events.length - 1].id;
    more.hidden = out.events.length < 100;
    renderEvents();
  }
  function reset() { oldest = null; loaded = []; list.replaceChildren(); drawChips(); load().catch((e) => toast(e.message, true)); }
  more.onclick = act(load);
  reset();
}

// --- Calls ------------------------------------------------------------------------------------------------------
const CALL_ENDED = { remote: "the other side hung up", button: "ended on the Echo", voice: "ended by voice", api: "ended", dashboard: "ended here",
  missed: "not answered", declined: "declined", "no-answer": "no answer", failed: "did not connect", limit: "time limit", max: "time limit",
  "no-mic": "the Echo's microphone was off", "mic-stopped": "the microphone stopped", link: "the Echo went offline", run: "interrupted",
  refused: "could not ring (busy)", error: "error" };
const fmtNum = (n) => { const m = /^\+91(\d{5})(\d{5})$/.exec(n || ""); return m ? `+91 ${m[1]} ${m[2]}` : (n || ""); };

function contactForm(c0, done) {   // c0: a contact to change, or null (or {number}) for a new one
  const c = c0 && !c0._new ? c0 : null;
  const name = h("input", { type: "text", placeholder: "Name, e.g. Mom", value: c0 ? c0.name : "", maxlength: 40, required: true, class: "grow", "aria-label": "Name" });
  const num = h("input", { type: "tel", placeholder: "Number, e.g. 90000 12345 or +14155550123", value: c0 ? c0.number : "", required: true, class: "grow", "aria-label": "Number" });
  return h("form", { class: "stack", onsubmit: act(async (e) => {
    e.preventDefault();
    const body = { name: name.value, number: num.value };
    if (c) await api("PUT", "phone/contacts/" + encodeURIComponent(c.name), body); else await api("POST", "phone/contacts", body);
    done && done();
  }, c ? "Contact saved" : "Contact added") }, name, num,
    h("p", { class: "muted small" }, "A 10-digit number gets +91. Say \u201ccall \u2026\u201d and the name to call by voice."),
    h("div", { class: "row" }, h("button", { type: "submit", class: "btn primary" }, c ? "Save" : "Add contact")));
}

const AI_STATUS = { delivered: "Delivered", waiting: "Waiting for a call back", calling: "Calling", queued: "Queued", failed: "Failed",
  refused: "Asked not to be called", cancelled: "Cancelled", expired: "Expired" };
const AI_STATUS_CLASS = { delivered: "ok", waiting: "waiting", calling: "live", queued: "waiting", failed: "failed", refused: "failed", cancelled: "", expired: "" };
const AI_OUTCOME = { delivered: "delivered", not_free: "was busy", wrong_person: "wrong person", refused: "asked not to be called",
  voicemail: "voicemail", no_response: "said nothing", no_answer: "did not pick up", failed: "did not connect", other: "call ended early" };

function aiDetails(id, done) {     // the whole story of one message the assistant carries: ask, outcome, reply, transcript
  ask("AI call", (close) => {
    const body = h("div", { class: "stack" }, h("div", { class: "empty" }, "Loading…"));
    api("GET", "phone/ai/" + id).then((t) => {
      const who = t.name || fmtNum(t.number);
      const row = (k, val) => val ? h("div", { class: "kv" }, h("div", { class: "muted small" }, k), h("div", { class: "wrap" }, val)) : null;
      body.replaceChildren(...[
        h("div", { class: "spread" }, h("div", {}, h("strong", {}, who), h("div", { class: "muted small num" }, t.name ? fmtNum(t.number) : "")),
          h("span", { class: "pill " + (AI_STATUS_CLASS[t.status] || "") }, AI_STATUS[t.status] || t.status)),
        row("You asked", t.instruction),
        row("How it went", t.outcome ? AI_OUTCOME[t.outcome] || t.outcome : null),
        row("What they said", t.summary),
        row("What I told you", t.report),
        row("Tries", t.attempts + (t.via === "callback" ? " (delivered when they called back)" : "")),
        row("Asked", fmt.when(t.created)),
        row("Delivered", t.delivered_at ? fmt.when(t.delivered_at) : null),
        row("Waits for a call back until", t.status === "waiting" ? fmt.when(t.expires) : null),
        h("h3", {}, "Conversation"),
        h("div", { class: "transcript" }, ...(t.transcript.length ? t.transcript.map((x) => h("div", { class: "tline " + x.who },
          h("span", { class: "muted small tt" }, fmt.dur(x.t)), h("b", {}, x.who === "ai" ? "Assistant" : (t.name || "Them").split(" ")[0]), " ", x.text))
          : [h("div", { class: "empty" }, "Nobody talked")])),
        h("div", { class: "row" },
          ["waiting", "queued"].includes(t.status) ? h("button", { class: "btn primary", onclick: act(async () => {
            await api("POST", `phone/ai/${t.id}/retry`); close(); done && done(); }, "Calling…") }, "Call again") : null,
          ["waiting", "queued", "calling"].includes(t.status) ? h("button", { class: "btn danger", onclick: act(async () => {
            if (!confirm("Stop waiting to deliver this message?")) return;
            await api("DELETE", "phone/ai/" + t.id); close(); done && done(); }, "Cancelled") }, "Cancel") : null)
      ].filter(Boolean));
    }).catch((e) => body.replaceChildren(h("div", { class: "empty" }, e.message)));
    return body;
  });
}

function viewCalls(v) {
  let contacts = [], canDial = false, ai = { ready: false, why: "" }, oldest = null, lastDay = null, kind = "", wasActive = null;
  const last10 = (n) => (n || "").replace(/\D/g, "").slice(-10);
  const nameFor = (n) => { const k = last10(n); const c = k && contacts.find((x) => last10(x.number) === k); return c ? c.name : ""; };
  const statusLine = h("div", { class: "stack" }), list = h("datalist", { id: "contact-names" });
  const to = h("input", { type: "text", list: "contact-names", placeholder: "A name or number to call", class: "grow", "aria-label": "Who to call", autocomplete: "off" });
  const dial = h("button", { type: "submit", class: "btn primary" }, "Call");
  const dialForm = h("form", { class: "row", onsubmit: act(async (e) => {
    e.preventDefault(); if (!to.value.trim()) throw new Error("Type a name or a number");
    await api("POST", "phone/call", { to: to.value.trim() }); to.value = ""; pollNow();
  }, "Calling…") }, to, dial);
  const status = h("div", { class: "card" }, cardHead("calls", "Phone"), statusLine, dialForm, list);

  // the assistant calls for you
  const aiTo = h("input", { type: "text", list: "contact-names", placeholder: "Who to call: a name or number", class: "grow", "aria-label": "Who should the assistant call", autocomplete: "off" });
  const aiMsg = h("textarea", { rows: 3, placeholder: "What should it tell them? e.g. Tell him I will be ten minutes late for the meeting", class: "grow", "aria-label": "What to tell them", maxlength: 600 });
  const aiGo = h("button", { type: "submit", class: "btn primary" }, "Call and deliver");
  const aiNote = h("p", { class: "muted small" });
  const aiForm = h("form", { class: "stack", onsubmit: act(async (e) => {
    e.preventDefault();
    if (!aiTo.value.trim() || !aiMsg.value.trim()) throw new Error("Say who to call and what to tell them");
    await api("POST", "phone/ai", { to: aiTo.value.trim(), message: aiMsg.value.trim() }); aiTo.value = aiMsg.value = ""; pollNow();
  }, "The assistant is calling…") }, h("div", { class: "row" }, aiTo), aiMsg, h("div", { class: "row" }, aiGo), aiNote);
  const aiCard = h("div", { class: "card ai-card" },
    cardHead("live", "Ask the assistant to call", h("span", { class: "pill ai" }, "AI")), aiForm);
  const waitingEl = h("div", { class: "list" }), waitingCard = h("div", { class: "card" },
    cardHead("timer", "Messages waiting"),
    h("p", { class: "muted small" }, "When someone does not pick up, the assistant keeps the message and delivers it when they call back."), waitingEl);

  const contactsEl = h("div", { class: "list" });
  const contactSearch = h("input", { type: "search", placeholder: "Search contacts…", "aria-label": "Search contacts", hidden: true });
  const hist = h("div", { class: "list" }), chips = h("div", { class: "chips" }), more = h("button", { class: "btn" }, "Load more");

  function drawStatus(ph) {
    ph = ph || {};
    dial.disabled = to.disabled = !ph.enabled || !canDial || !!ph.active;
    aiGo.disabled = aiTo.disabled = aiMsg.disabled = !ph.enabled || !ai.ready || !!ph.active;
    aiNote.textContent = !ph.enabled ? "" : ai.ready ? "It greets them by first name, asks if they have two minutes, says it is an AI assistant calling for you, gives your message, hears the reply, and tells you on the Echo." : ai.why;
    if (!ph.enabled) return statusLine.replaceChildren(h("div", { class: "empty" }, "Phone calls are off. Start the voice server with --phone-listen (see PHONE.md)."));
    if (!ph.active) {
      return statusLine.replaceChildren(h("div", { class: "muted small" }, canDial ? "No call" : "No call. Calls out are not set up (--phone-ami); incoming calls work."));
    }
    const who = ph.name || fmtNum(ph.number) || "an unknown number";
    const label = { dialing: "Calling…", ringing: "Ringing on the Echo", answering: "Answering…", active: "Connected " + fmt.dur(ph.seconds) }[ph.state] || ph.state;
    statusLine.replaceChildren(h("div", { class: "spread" },
      h("div", {}, h("div", {}, (ph.direction === "in" ? "↙ " : "↗ ") + who, ph.ai ? " " : null, ph.ai ? h("span", { class: "pill ai" }, "AI") : null),
        h("div", { class: "muted small num" }, (ph.ai ? "The assistant is talking · " : "") + label)),
      h("div", { class: "row" },
        !ph.ai && ph.direction === "in" && ph.state === "ringing" ? h("button", { class: "btn primary", onclick: act(async () => { await api("POST", "phone/answer"); pollNow(); }, "Answered") }, "Answer") : null,
        h("button", { class: "btn danger", onclick: act(async () => { await api("POST", "phone/hangup"); pollNow(); }) }, ph.state === "ringing" ? "Decline" : "Hang up"))));
  }
  const callTo = (target) => act(async () => { await api("POST", "phone/call", { to: target }); pollNow(); }, "Calling…");

  const drawContacts = () => {
    const q = contactSearch.value.trim().toLowerCase();
    const shown = q ? contacts.filter((c) => c.name.toLowerCase().includes(q) || (c.number || "").includes(q)) : contacts;
    contactsEl.replaceChildren(...(shown.length ? shown.map((c) => h("div", { class: "item" },
      h("span", { class: "avatar" }, (c.name || "?").slice(0, 1).toUpperCase()),
      h("div", { class: "main" }, h("div", { class: "wrap" }, c.name), h("div", { class: "muted small num" }, fmtNum(c.number))),
      h("button", { class: "btn small", disabled: !canDial, onclick: callTo(c.name) }, "Call"),
      h("button", { class: "btn small", onclick: () => ask("Edit contact", (close) => contactForm(c, () => { close(); loadContacts(); })) }, "Edit"),
      h("button", { class: "btn small danger", title: "Delete", onclick: act(async () => {
        if (!confirm("Delete " + c.name + "?")) return;
        await api("DELETE", "phone/contacts/" + encodeURIComponent(c.name)); loadContacts(); }, "Contact deleted") }, "✕")))
      : [h("div", { class: "empty" }, q ? "No matching contacts" : "No contacts yet")]));
  };
  contactSearch.addEventListener("input", drawContacts);

  async function loadWaiting() {
    const o = await api("GET", "phone/ai?open=1");
    waitingCard.hidden = !o.tasks.length;
    waitingEl.replaceChildren(...o.tasks.map((t) => h("div", { class: "item ai" },
      h("div", { class: "main" }, h("div", { class: "wrap" }, (t.name || fmtNum(t.number))), h("div", { class: "muted small wrap" }, t.instruction),
        h("div", { class: "muted small" }, [AI_STATUS[t.status] || t.status, t.attempts ? `${t.attempts} ${t.attempts === 1 ? "try" : "tries"}` : null,
          t.status === "waiting" ? "until " + fmt.when(t.expires) : null].filter(Boolean).join(" · "))),
      h("button", { class: "btn small", onclick: () => aiDetails(t.id, () => { loadWaiting(); resetHist(); }) }, "Details"),
      ["waiting", "queued"].includes(t.status) ? h("button", { class: "btn small", disabled: !ai.ready, onclick: act(async () => { await api("POST", `phone/ai/${t.id}/retry`); pollNow(); loadWaiting(); }, "Calling…") }, "Call again") : null,
      h("button", { class: "btn small danger", title: "Stop waiting", onclick: act(async () => { if (!confirm("Stop waiting to deliver this message?")) return;
        await api("DELETE", "phone/ai/" + t.id); loadWaiting(); resetHist(); }, "Cancelled") }, "✕"))));
  }
  async function loadContacts() {
    const o = await api("GET", "phone");
    contacts = o.contacts; canDial = o.can_dial; ai = o.ai || ai;
    list.replaceChildren(...contacts.map((c) => h("option", { value: c.name }, fmtNum(c.number))));
    contactSearch.hidden = contacts.length <= 5;
    drawContacts();
    drawStatus(S && S.phone);
  }
  const drawChips = () => chips.replaceChildren(...[["", "All"], ["ai", "AI calls"], ["in", "Incoming"], ["out", "Outgoing"], ["missed", "Missed"]].map(([k, n]) =>
    h("button", { class: "chip" + (k === kind ? " on" : ""), onclick: () => { kind = k; resetHist(); } }, n)));
  async function loadHist() {
    const o = await api("GET", "phone/calls?limit=50" + (kind ? "&kind=" + kind : "") + (oldest ? "&before=" + oldest : ""));
    for (const c of o.calls) {
      const d = fmt.day(c.ts); if (d !== lastDay) { hist.append(h("div", { class: "day" }, d)); lastDay = d; }
      const missed = c.direction === "in" && !c.answered && !c.ai;
      const nm = c.name || nameFor(c.number), known = !!nameFor(c.number);
      const outcome = c.ai ? (AI_STATUS[c.ai_status] || "") + (c.ai_outcome && c.ai_status !== "delivered" ? ` (${AI_OUTCOME[c.ai_outcome] || c.ai_outcome})` : "") : "";
      hist.append(h("div", { class: "item" + (c.ai ? " ai" : "") },
        h("div", { class: "kind" + (missed ? " missed" : "") }, c.ai ? h("span", { class: "pill ai" }, "AI") : (missed ? "missed" : c.direction === "in" ? "in" : "out")),
        h("div", { class: "main" }, h("div", { class: "wrap" }, nm || fmtNum(c.number) || "Unknown number"),
          c.ai && c.ai_instruction ? h("div", { class: "muted small wrap" }, "“" + c.ai_instruction + "”") : null,
          c.ai && c.ai_summary ? h("div", { class: "small wrap" }, "They said: " + c.ai_summary) : null,
          h("div", { class: "muted small" }, [nm && c.number ? fmtNum(c.number) : null, c.ai ? (c.direction === "in" ? "they called back" : "called by the assistant") : null,
            c.answered ? fmt.long(c.seconds) : null, outcome || CALL_ENDED[c.ended] || c.ended].filter(Boolean).join(" · "))),
        h("div", { class: "muted small num" }, fmt.time(c.ts)),
        c.ai ? h("button", { class: "btn small", onclick: () => aiDetails(c.ai_id, () => { loadWaiting(); resetHist(); }) }, "Details") : null,
        !c.ai && c.number && canDial ? h("button", { class: "btn small", title: "Call back", onclick: callTo(c.number) }, "Call") : null,
        c.number && !known ? h("button", { class: "btn small", title: "Save as a contact", onclick: () => ask("Save contact", (close) => contactForm({ name: "", number: c.number, _new: true }, () => { close(); loadContacts(); })) }, "Save") : null,
        h("button", { class: "btn small danger", title: "Delete from the list", onclick: act(async () => { await api("DELETE", "phone/calls/" + c.id); resetHist(); }) }, "✕")));
      oldest = c.id;
    }
    more.hidden = o.calls.length < 50;
    if (!hist.children.length) hist.append(h("div", { class: "empty" }, "No calls yet"));
  }
  function resetHist() { oldest = null; lastDay = null; hist.replaceChildren(); drawChips(); loadHist().catch((e) => toast(e.message, true)); }
  more.onclick = act(loadHist);

  v.append(
    h("div", { class: "grid-2" }, status, aiCard),
    waitingCard,
    h("div", { class: "grid-2" },
      h("div", { class: "card" },
        cardHead("phone", "Contacts", h("button", { class: "btn small", onclick: () => ask("New contact", (close) => contactForm(null, () => { close(); loadContacts(); })) }, "Add contact")),
        contactSearch, contactsEl),
      h("div", { class: "card" },
        cardHead("history", "Call history", h("button", { class: "btn ghost small danger", onclick: act(async () => {
          if (!confirm("Delete the whole call history?")) return;
          await api("DELETE", "phone/calls"); resetHist(); }, "Call history cleared") }, "Clear")),
        chips, hist, h("div", { class: "row" }, more)))
  );

  listeners.add((s) => {
    const ph = s.phone || {}; drawStatus(ph);
    if (wasActive === true && !ph.active) setTimeout(() => { resetHist(); loadWaiting().catch(() => {}); }, 800);
    wasActive = !!ph.active;
  });
  tickListeners.add((s, elapsed) => {
    const ph = s.phone || {};
    if (ph.active && ph.state === "active") drawStatus({ ...ph, seconds: (ph.seconds || 0) + elapsed });
  });
  loadContacts().then(() => { resetHist(); return loadWaiting(); }).catch((e) => statusLine.replaceChildren(h("div", { class: "empty" }, e.message)));
}

// --- Live sessions ----------------------------------------------------------------------------------------------
function viewLive(v, id) {
  if (id) return liveOne(v, id);
  const list = h("div", { class: "list" }), facts = h("div", { class: "list" });
  v.append(h("div", { class: "grid-2" },
    h("div", { class: "card" }, cardHead("live", "Live sessions"), list),
    h("div", { class: "card" }, cardHead("memory", "What it remembers"), h("p", { class: "muted small" }, "Facts live mode was told. Deleting one makes it forget."), facts)));
  api("GET", "live/sessions").then((out) => {
    list.replaceChildren(...(out.sessions.length ? out.sessions.map((s) => h("div", { class: "item click", onclick: () => go("live", s.id) },
      h("div", { class: "main" },
        h("div", {}, fmt.when(s.started) + " · " + fmt.long((s.ended || s.started) - s.started) + " · " + s.turns + " lines"),
        h("div", { class: "muted small wrap" }, s.summary || (s.ended ? "No summary" : "In progress")))))
      : [h("div", { class: "empty" }, "No live sessions yet. Say your wake word and “let's talk”.")]));
  }).catch((e) => list.replaceChildren(h("div", { class: "empty" }, e.message)));
  const loadFacts = () => api("GET", "facts").then((out) => facts.replaceChildren(...(out.facts.length ? out.facts.map((f) => h("div", { class: "item" },
    h("div", { class: "main" }, h("div", { class: "wrap" }, f)),
    h("button", { class: "btn ghost small danger", onclick: act(async () => { await api("DELETE", "facts?text=" + encodeURIComponent(f)); loadFacts(); }, "Forgotten") }, "Forget")))
    : [h("div", { class: "empty" }, "Nothing remembered")]))).catch((e) => facts.replaceChildren(h("div", { class: "empty" }, e.message)));
  loadFacts();
}
async function liveOne(v, id) {
  const card = h("div", { class: "card" }); v.append(card);
  try {
    const s = await api("GET", "live/sessions/" + id);
    card.append(
      cardHead("live", fmt.when(s.started), h("button", { class: "btn ghost small", onclick: () => go("live") }, "← All sessions")),
      s.summary ? h("p", {}, s.summary) : null,
      h("div", { class: "bubbles" }, s.turns.map((t) => h("div", { class: "bubble " + (t.role === "user" ? "user" : "") }, t.text, h("div", { class: "t" }, fmt.time(t.ts))))));
  } catch (e) { card.append(h("div", { class: "empty" }, e.message)); }
}

// --- Meetings ---------------------------------------------------------------------------------------------------
function viewMeetings(v, name) {
  if (name) return meetingOne(v, name);
  const banner = h("div", { class: "card banner", hidden: true }), list = h("div", { class: "list" });
  v.append(banner, h("div", { class: "card" },
    cardHead("meetings", "Meetings", h("button", { class: "btn rec small", onclick: act(async () => { await api("POST", "meeting/start"); pollNow(); }, "Asked the Echo to record") }, "Record meeting")),
    h("p", { class: "muted small" }, "Say your wake word and “start meeting notes”, or use the button. Notes are made on this PC after each meeting."),
    list));
  let shown = "";
  const load = () => api("GET", "meetings").then((out) => {
    const key = JSON.stringify(out.meetings.map((m) => [m.name, m.status, m.title, Math.round(m.seconds / 10)]));
    if (key === shown) return;
    shown = key;
    list.replaceChildren(...(out.meetings.length ? out.meetings.map((m) => h("div", { class: "item click", onclick: () => !m.recording && go("meetings", m.name) },
      h("div", { class: "main" },
        h("div", {}, m.title || fmt.when(m.started)),
        h("div", { class: "muted small num" }, fmt.when(m.started) + " · " + fmt.long(m.seconds) + " · " + fmt.size(m.size)),
        m.summary ? h("div", { class: "muted small wrap" }, m.summary) : null,
        m.error ? h("div", { class: "err small" }, m.error) : null),
      h("span", { class: "pill " + m.status }, m.status)))
      : [h("div", { class: "empty" }, "No recordings yet")]));
  }).catch((e) => list.replaceChildren(h("div", { class: "empty" }, e.message)));
  load();
  let tick = 0;
  const drawRecBanner = (s, elapsed) => {
    banner.hidden = !s.meeting.active;
    if (s.meeting.active) {
      banner.replaceChildren(h("div", { class: "spread" },
        h("div", {}, h("strong", {}, "Recording "), h("span", { class: "num" }, fmt.dur((s.meeting.seconds || 0) + elapsed))),
        h("button", { class: "btn rec", onclick: act(async () => { await api("POST", "meeting/stop"); pollNow(); }, "Stopped") }, "Stop")));
    }
  };
  listeners.add((s) => {
    drawRecBanner(s, 0);
    if (++tick % 3 === 0) load();
  });
  tickListeners.add((s, elapsed) => {
    if (s.meeting && s.meeting.active) drawRecBanner(s, elapsed);
  });
}

async function meetingOne(v, name) {
  const card = h("div", { class: "card stack" }); v.append(card);
  const draw = async () => {
    const m = await api("GET", "meetings/" + encodeURIComponent(name));
    const base = "/api/meetings/" + encodeURIComponent(name);
    setKids(card,
      cardHead("meetings", m.title || fmt.when(m.started), h("button", { class: "btn ghost small", onclick: () => go("meetings") }, "← All meetings")),
      h("div", { class: "row" },
        h("span", { class: "muted small num" }, fmt.when(m.started) + " · " + fmt.long(m.seconds) + " · " + fmt.size(m.size)),
        h("span", { class: "pill " + (m.status || "none") }, m.status || "no notes")),
      h("audio", { controls: true, preload: "metadata", src: base + "/audio" }),
      m.error ? h("p", { class: "err" }, m.error) : null,
      m.summary ? [h("h3", {}, "Summary"), h("p", {}, m.summary)] : null,
      (m.points || []).length ? [h("h3", {}, "Key points"), h("ul", { class: "clean" }, m.points.map((p) => h("li", {}, p)))] : null,
      (m.decisions || []).length ? [h("h3", {}, "Decisions"), h("ul", { class: "clean" }, m.decisions.map((p) => h("li", {}, p)))] : null,
      (m.actions || []).length ? [h("h3", {}, "Action items"), h("ul", { class: "clean" }, m.actions.map((a) => h("li", {}, a.task, a.who ? h("span", { class: "muted" }, " — " + a.who) : null)))] : null,
      m.transcript != null ? [h("h3", {}, "Transcript"), h("div", { class: "transcript" }, m.transcript || "(nothing made out)")] : null,
      h("div", { class: "row" },
        h("a", { class: "btn small", href: base + "/audio", download: name }, "Download audio"),
        m.status === "done" ? h("a", { class: "btn small", href: base + "/notes.md" }, "Notes (.md)") : null,
        m.transcript != null ? h("a", { class: "btn small", href: base + "/transcript.txt" }, "Transcript (.txt)") : null,
        name.endsWith(".flac") ? h("button", { class: "btn small", onclick: act(async () => { await api("POST", `meetings/${encodeURIComponent(name)}/retry`); draw(); }, "Queued for notes") }, m.status === "done" ? "Redo notes" : "Make notes") : null,
        h("button", { class: "btn small danger", onclick: act(async () => { if (!confirm("Delete this recording, its transcript and notes?")) return;
          await api("DELETE", "meetings/" + encodeURIComponent(name)); go("meetings"); }, "Deleted") }, "Delete")));
    return m.status;
  };
  try {
    let st = await draw();
    const busy = () => ["queued", "transcribing", "summarizing", "waiting"].includes(st);
    let n = 0; listeners.add(async () => { if (busy() && ++n % 3 === 0) st = await draw().catch(() => st); });
  } catch (e) { card.replaceChildren(h("div", { class: "empty" }, e.message)); }
}

// --- Music ------------------------------------------------------------------------------------------------------
function songRow(s, extra, idx) {
  return h("div", { class: "item" },
    idx != null ? h("span", { class: "track-idx" }, idx + 1) : null,
    thumb(s.id),
    h("div", { class: "main" },
      h("div", {}, s.title),
      h("div", { class: "muted small" }, fmt.artist(s.artist) + (s.duration ? " · " + fmt.dur(s.duration) : ""))),
    h("div", { class: "row tight" }, extra));
}
const songActions = (s) => [
  h("button", { class: "btn small", title: "Play now", onclick: act(() => api("POST", "music/play", { song: s }), "Playing") }, "Play"),
  h("button", { class: "btn small", title: "Play after what is lined up", onclick: act(() => api("POST", "music/queue", { songs: [s], replace: false }), "Queued") }, "Queue"),
  h("button", { class: "btn small", title: "Add to a playlist", onclick: act(() => addToPlaylist({ song: s })) }, "+"),
];

function viewMusic(v) {
  const npBanner = h("div", { class: "card", hidden: true });
  const q = h("input", { type: "search", class: "grow", placeholder: "Search a song or artist" }), res = h("div", { class: "list" });
  const go_ = h("button", { class: "btn primary", onclick: act(async () => {
    if (!q.value.trim()) return;
    res.replaceChildren(h("div", { class: "empty" }, "Searching…"));
    const out = await api("GET", "music/search?q=" + encodeURIComponent(q.value));
    setKids(res, ...(out.best ? [h("div", { class: "day" }, "Best match"), songRow(out.best, songActions(out.best)),
      out.more.length ? h("div", { class: "day" }, "More like this") : null, ...out.more.map((s) => songRow(s, songActions(s)))] : [h("div", { class: "empty" }, "Nothing found")]));
  }) }, "Search");
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") go_.click(); });
  const queue = h("div", { class: "list" }), played = h("div", { class: "list" });
  v.append(
    npBanner,
    h("div", { class: "card" }, cardHead("music", "Search"), h("div", { class: "row" }, q, go_), res),
    h("div", { class: "grid-2" },
      h("div", { class: "card" }, cardHead("playlists", "Up next"), queue),
      h("div", { class: "card" }, cardHead("history", "Recently played"), played)));

  const drawWhere = (s) => {
    const w = s && s.music && s.music.where;
    if (!w) { npBanner.hidden = true; return; }
    npBanner.hidden = false;
    const song = w.song || {};
    npBanner.replaceChildren(
      cardHead("phone", w.source + " network play",
        h("button", { class: "btn small " + (w.echo_joined ? "" : "primary"), onclick: act(async () => {
          await api("POST", "music/netplay", { on: !w.echo_joined }); pollNow();
        }, w.echo_joined ? "Moved back to " + w.source : "Playing on the Echo") },
          w.echo_joined ? "Play on " + w.source : "Play on Echo")),
      h("div", { class: "muted small" },
        w.echo_joined ? (song.title ? `Playing on Echo: ${song.title}` + (song.artist ? ` — ${fmt.artist(song.artist)}` : "") : "Echo is joined to " + w.source)
          : `${w.source} is currently playing outside the Echo.`));
  };
  const load = () => {
    api("GET", "music/queue").then((o) => queue.replaceChildren(...(o.queue.length ? o.queue.slice(0, 40).map((s) => songRow(s, [h("button", { class: "btn small", onclick: act(() => addToPlaylist({ song: s })) }, "+")])) : [h("div", { class: "empty" }, o.note || "Nothing lined up")])))
      .catch((e) => queue.replaceChildren(h("div", { class: "empty" }, e.message)));
    api("GET", "music/history").then((o) => played.replaceChildren(...(o.history.length ? o.history.map((s) => songRow(s, songActions(s))) : [h("div", { class: "empty" }, o.note || "Nothing played yet")])))
      .catch((e) => played.replaceChildren(h("div", { class: "empty" }, e.message)));
  };
  load();
  if (S) drawWhere(S);
  let last = null;
  listeners.add((s) => {
    drawWhere(s);
    const id = s.music.playing && s.music.playing.id;
    if (id !== last) { last = id; load(); }
  });
}

// --- Playlists --------------------------------------------------------------------------------------------------
async function addToPlaylist(what) {
  const out = await api("GET", "playlists");
  ask("Add to playlist", (close) => {
    const name = h("input", { type: "text", class: "grow", placeholder: "New playlist name" });
    const add = (pid) => act(async () => { const r = await api("POST", `playlists/${pid}/add`, what); close(); toast(r.added ? `Added to ${r.name}` : `Already in ${r.name}`); });
    return h("div", { class: "stack" },
      h("div", { class: "list" }, out.playlists.map((p) => h("div", { class: "item click", onclick: add(p.id) },
        h("div", { class: "main" }, h("div", {}, p.name), h("div", { class: "muted small num" }, p.songs + " songs"))))),
      h("div", { class: "row" }, name, h("button", { class: "btn primary", onclick: act(async () => { const p = await api("POST", "playlists", { name: name.value }); await add(p.id)(); }) }, "New")));
  });
}

function viewPlaylists(v, id) {
  if (id) return playlistOne(v, id);
  const list = h("div", { class: "list" }), name = h("input", { type: "text", class: "grow", placeholder: "New playlist name", maxlength: 100 });
  const load = () => api("GET", "playlists").then((o) => list.replaceChildren(...(o.playlists.length ? o.playlists.map((p) => h("div", { class: "item click", onclick: () => go("playlists", p.id) },
    h("div", { class: "main" }, h("div", {}, p.name), h("div", { class: "muted small num" }, `${p.songs} songs · ${fmt.long(p.seconds)}`)),
    h("button", { class: "btn small", onclick: act(async (e) => { e.stopPropagation(); await api("POST", `playlists/${p.id}/play`, {}); }, "Playing") }, "Play")))
    : [h("div", { class: "empty" }, "No playlists yet")])));
  const imp = () => ask("Import a playlist", (close) => {
    const nm = h("input", { type: "text", placeholder: "Name (optional)" });
    const txt = h("textarea", { placeholder: "Paste an exported .json, an .m3u, YouTube links, or one “artist - title” per line" });
    const file = h("input", { type: "file", accept: ".json,.m3u,.m3u8,.txt,text/plain,application/json" });
    file.addEventListener("change", () => { const f = file.files[0]; if (!f) return; f.text().then((t) => { txt.value = t; if (!nm.value) nm.value = f.name.replace(/\.[^.]+$/, ""); }); });
    const goBtn = h("button", { class: "btn primary", onclick: act(async () => {
      goBtn.textContent = "Finding songs…";
      try { const r = await api("POST", "playlists/import", { name: nm.value, text: txt.value }); close();
        toast(`Imported ${r.songs.length} songs` + (r.not_found.length ? `, ${r.not_found.length} not found` : "")); go("playlists", r.id); }
      finally { goBtn.textContent = "Import"; }
    }) }, "Import");
    return h("div", { class: "stack" }, nm, file, txt, goBtn);
  });
  v.append(h("div", { class: "card" },
    cardHead("playlists", "Playlists", h("button", { class: "btn small", onclick: imp }, "Import")),
    h("div", { class: "row" }, name, h("button", { class: "btn primary", onclick: act(async () => { const p = await api("POST", "playlists", { name: name.value }); go("playlists", p.id); }) }, "Create")),
    list));
  load();
}

async function playlistOne(v, id) {
  const card = h("div", { class: "card stack" }), recs = h("div", { class: "card" });
  v.append(card, recs);
  let pl;
  const save = async (songs) => { pl = await api("PUT", "playlists/" + id, { songs }); draw(); };
  const draw = () => {
    const name = h("input", { type: "text", class: "grow", value: pl.name, maxlength: 100, "aria-label": "Name" });
    name.addEventListener("change", act(async () => { pl = await api("PUT", "playlists/" + id, { name: name.value }); }, "Renamed"));
    const q = h("input", { type: "search", class: "grow", placeholder: "Add a song: search…" });
    const addBtn = h("button", { class: "btn", onclick: act(async () => {
      if (!q.value.trim()) return;
      const r = await api("POST", `playlists/${id}/add`, { query: q.value });
      q.value = ""; pl = r; draw(); toast(r.added ? "Added" : "Already in it");
    }) }, "Add");
    q.addEventListener("keydown", (e) => { if (e.key === "Enter") addBtn.click(); });
    const total = pl.songs.reduce((a, s) => a + (s.duration || 0), 0);
    card.replaceChildren(
      h("div", { class: "spread" },
        h("button", { class: "btn ghost small", onclick: () => go("playlists") }, "← Playlists"),
        h("button", { class: "btn ghost small danger", onclick: act(async () => { if (!confirm(`Delete "${pl.name}"?`)) return; await api("DELETE", "playlists/" + id); go("playlists"); }, "Deleted") }, "Delete")),
      h("div", { class: "row" }, name),
      h("div", { class: "muted small num" }, `${pl.songs.length} songs · ${fmt.long(total)}`),
      h("div", { class: "row" },
        h("button", { class: "btn primary", onclick: act(() => api("POST", `playlists/${id}/play`, {}), "Playing") }, icon("play"), "Play"),
        h("button", { class: "btn", onclick: act(() => api("POST", `playlists/${id}/play`, { shuffle: true }), "Shuffling") }, "Shuffle"),
        h("button", { class: "btn", onclick: act(() => api("POST", `playlists/${id}/queue`, {}), "Queued") }, "Queue"),
        h("a", { class: "btn", href: `/api/playlists/${id}/export?format=json` }, "Export .json"),
        h("a", { class: "btn", href: `/api/playlists/${id}/export?format=m3u` }, "Export .m3u")),
      h("div", { class: "row" }, q, addBtn,
        h("button", { class: "btn", onclick: act(async () => { const r = await api("POST", `playlists/${id}/add`, { current: true }); pl = r; draw(); toast(r.added ? "Added what's playing" : "Already in it"); }) }, "+ What's playing")),
      h("div", { class: "list" }, pl.songs.length ? pl.songs.map((s, i) => songRow(s, [
        h("button", { class: "btn small", title: "Play from here", onclick: act(() => api("POST", `playlists/${id}/play`, { start: i }), "Playing") }, icon("play")),
        h("button", { class: "btn small", title: "Up", disabled: i === 0, onclick: act(() => { const a = pl.songs.slice(); [a[i - 1], a[i]] = [a[i], a[i - 1]]; return save(a); }) }, "↑"),
        h("button", { class: "btn small", title: "Down", disabled: i === pl.songs.length - 1, onclick: act(() => { const a = pl.songs.slice(); [a[i + 1], a[i]] = [a[i], a[i + 1]]; return save(a); }) }, "↓"),
        h("button", { class: "btn small danger", title: "Remove", onclick: act(() => save(pl.songs.filter((_, j) => j !== i))) }, "✕")], i))
        : h("div", { class: "empty" }, "Empty: add songs above, or from the player and search")));
  };
  const recList = h("div", { class: "list" });
  const loadRecs = act(async () => {
    recList.replaceChildren(h("div", { class: "empty" }, "Finding songs like these…"));
    const out = await api("GET", `playlists/${id}/recommend`);
    recList.replaceChildren(...(out.songs.length ? out.songs.map((s) => songRow(s, [
      h("button", { class: "btn small", onclick: act(async () => { pl = await api("POST", `playlists/${id}/add`, { song: s }); draw(); }, "Added") }, "Add"),
      h("button", { class: "btn small", onclick: act(() => api("POST", "music/play", { song: s }), "Playing") }, icon("play"))]))
      : [h("div", { class: "empty" }, "Add a few songs first")]));
  });
  recs.append(
    cardHead("music", "Recommended", h("button", { class: "btn small", onclick: loadRecs }, "Refresh")),
    h("p", { class: "muted small" }, "Songs that come up with this playlist's songs, most-suggested first."),
    recList
  );
  try {
    pl = await api("GET", "playlists/" + id);
    draw();
    if (pl.songs.length) loadRecs();
    else recList.append(h("div", { class: "empty" }, "Add a few songs first"));
  } catch (e) { card.replaceChildren(h("div", { class: "empty" }, e.message)); }
}

// --- Tasks ------------------------------------------------------------------------------------------------------
function taskForm(t, done) {         // add (t null) or edit
  const text = h("input", { type: "text", class: "grow", placeholder: "What needs doing?", value: t ? t.text : "", maxlength: 300 });
  const due = h("input", { type: "date", value: (t && t.due_date) || "", "aria-label": "Day" });
  const time = h("input", { type: "time", value: (t && t.due_time) || "", "aria-label": "Time" });
  const pr = h("select", { "aria-label": "Priority" }, ["normal", "high", "low"].map((x) => h("option", { value: x, selected: t && t.priority === x }, x)));
  const who = h("input", { type: "text", placeholder: "With (optional)", value: (t && t.person) || "", maxlength: 60, class: "grow" });
  const save = h("button", { class: "btn primary", onclick: act(async () => {
    const body = { text: text.value, due: due.value || null, time: time.value || null, priority: pr.value, person: who.value || null };
    if (t) await api("PUT", "tasks/" + t.id, body); else await api("POST", "tasks", body);
    if (!t) { text.value = ""; time.value = ""; }
    done();
  }, t ? "Saved" : "Added") }, t ? "Save" : "Add");
  text.addEventListener("keydown", (e) => { if (e.key === "Enter") save.click(); });
  return h("div", { class: "stack" }, h("div", { class: "row" }, text, save), h("div", { class: "row" }, due, time, pr, who));
}

function viewTasks(v) {
  const today = h("div", { class: "list" }), upcoming = h("div", { class: "list" }), done = h("div", { class: "list" });
  const chips = h("div", { class: "chips" });
  const todayCount = h("span", { class: "pill" }, "0");
  let who = "", data = null;
  const row = (t) => {
    const late = t.due_date && t.due_date < data.date;
    const isDone = t.status === "done";
    return h("div", { class: "item" + (isDone ? " is-done" : "") },
      h("input", { type: "checkbox", checked: isDone, "aria-label": "Done", onchange: act(async (e) => {
        await api("POST", `tasks/${t.id}/${e.target.checked ? "done" : "reopen"}`); load(); }) }),
      h("div", { class: "main" },
        h("div", { class: "wrap task-text" }, t.text),
        h("div", { class: "muted small" }, [
          t.due_date ? (t.due_date === data.date ? "today" : t.due_date) + (t.due_time ? " " + t.due_time : "") : "no day",
          t.priority !== "normal" ? t.priority : null,
          t.person ? "with " + t.person : null,
          t.source !== "voice" ? "from " + t.source : null].filter(Boolean).join(" · "))),
      t.priority === "high" && !isDone ? h("span", { class: "pill failed" }, "high") : null,
      t.rolled ? h("span", { class: "pill waiting", title: "Carried over from earlier days" }, `↻ ${t.rolled}`) : null,
      late ? h("span", { class: "pill failed" }, "late") : null,
      h("button", { class: "btn small", onclick: () => ask("Edit task", (close) => taskForm(t, () => { close(); load(); })) }, "Edit"),
      t.status === "open" ? h("button", { class: "btn small danger", title: "Drop", onclick: act(async () => { await api("POST", `tasks/${t.id}/drop`); load(); }, "Dropped") }, "✕") : null);
  };
  const fill = (el, list, empty) => {
    const filtered = list.filter((t) => !who || t.person === who);
    el.replaceChildren(...(filtered.length ? filtered.map(row) : [h("div", { class: "empty" }, empty)]));
    return filtered.length;
  };
  async function load() {
    data = await api("GET", "tasks");
    const people = [...new Set([...data.today, ...data.upcoming].map((t) => t.person).filter(Boolean))];
    chips.replaceChildren(...(people.length ? [h("button", { class: "chip" + (!who ? " on" : ""), onclick: () => { who = ""; load(); } }, "Everyone"),
      ...people.map((p) => h("button", { class: "chip" + (who === p ? " on" : ""), onclick: () => { who = p; load(); } }, p))] : []));
    const nToday = fill(today, data.today, "Nothing for today. Say your wake word and \u201cwhat's pending\u201d to plan.");
    todayCount.textContent = String(nToday);
    fill(upcoming, data.upcoming, "Nothing in the next two weeks");
    fill(done, data.done_today, "Nothing ticked off yet today");
  }
  v.append(
    h("div", { class: "card" }, cardHead("plus", "Add a task"), taskForm(null, () => load())),
    h("div", { class: "card" }, cardHead("tasks", "Today", h("div", { class: "row" }, chips, todayCount)), today),
    h("div", { class: "grid-2" },
      h("div", { class: "card" }, cardHead("timer", "Coming up"), upcoming),
      h("div", { class: "card" }, cardHead("tasks", "Done today"), done))
  );
  load().catch((e) => today.replaceChildren(h("div", { class: "empty" }, e.message)));
}

// --- Memory -----------------------------------------------------------------------------------------------------
function viewMemory(v) {
  const q = h("input", { type: "search", class: "grow", placeholder: "Ask the memory: what did Sam promise?" });
  const res = h("div", { class: "list" }), graph = h("div", { class: "stack" }), stats = h("p", { class: "muted small" }), facts = h("div", { class: "list" });
  const goBtn = h("button", { class: "btn primary", onclick: act(async () => {
    if (!q.value.trim()) return;
    const out = await api("GET", "memory/search?q=" + encodeURIComponent(q.value));
    res.replaceChildren(...(out.lines.length ? out.lines.map((l) => h("div", { class: "item" }, h("div", { class: "main" }, h("div", { class: "wrap" }, l)))) : [h("div", { class: "empty" }, "Nothing found")]));
  }) }, "Search");
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") goBtn.click(); });
  const openNode = (id) => ask("Memory", (close) => {
    const box = h("div", { class: "stack" }, "Loading…");
    const draw = () => api("GET", "memory/node/" + id).then((n) => setKids(box,
      h("h3", {}, n.name, h("span", { class: "muted small" }, " · " + n.kind)), n.summary ? h("p", {}, n.summary) : null,
      n.aliases.length ? h("p", { class: "muted small" }, "Also called: " + n.aliases.join(", ")) : null,
      h("div", { class: "list" }, n.links.length ? n.links.map((l) => h("div", { class: "item" }, h("div", { class: "main" },
        h("div", { class: "wrap" }, l.dir === "out" ? `${n.name} ${l.rel} ${l.name}` : `${l.name} ${l.rel} ${n.name}`),
        l.kind === "task" ? h("div", { class: "muted small" }, "task, " + l.summary) : null),
        h("button", { class: "btn small danger", title: "Forget this link", onclick: act(async () => { await api("DELETE", "memory/edge/" + l.edge); draw(); }, "Link forgotten") }, "✕")))
        : h("div", { class: "empty" }, "No links")),
      n.key !== "user" ? h("button", { class: "btn danger", onclick: act(async () => { if (!confirm(`Forget ${n.name} and every link?`)) return;
        await api("DELETE", "memory/node/" + id); close(); loadGraph(); }, "Forgotten") }, "Forget " + n.name) : null)).catch((e) => box.replaceChildren(e.message));
    draw(); return box;
  });
  async function loadGraph() {
    const g = await api("GET", "memory/graph");
    stats.textContent = `${g.passages} passages remembered, ${g.embedded} searchable by meaning` + (g.search_by_meaning ? "" : " (embedding model missing: words only)");
    const byKind = {};
    for (const n of g.nodes) (byKind[n.kind] = byKind[n.kind] || []).push(n);
    const names = { person: "People", project: "Projects", org: "Organisations", place: "Places", thing: "Things" };
    graph.replaceChildren(...(g.nodes.length > 1 ? Object.keys(names).filter((k) => byKind[k]).map((k) => h("div", {},
      h("div", { class: "day" }, names[k]), h("div", { class: "chips" }, byKind[k].map((n) => h("button", { class: "chip", onclick: () => openNode(n.id) }, n.name + (n.links ? ` · ${n.links}` : ""))))))
      : [h("div", { class: "empty" }, "Nothing yet: it learns from live conversations and meetings")]));
  }
  const loadFacts = () => api("GET", "memory/facts").then((out) => facts.replaceChildren(...(out.facts.length ? out.facts.map((f) => h("div", { class: "item" },
    h("div", { class: "main" }, h("div", { class: "wrap" }, f)),
    h("button", { class: "btn ghost small danger", onclick: act(async () => { await api("DELETE", "facts?text=" + encodeURIComponent(f)); loadFacts(); }, "Forgotten") }, "Forget")))
    : [h("div", { class: "empty" }, "Nothing remembered")])));
  v.append(
    h("div", { class: "card" }, cardHead("memory", "Search"),
      h("p", { class: "muted small" }, "What the assistant would find when asked: by meaning, by who is linked to what, and by words."),
      h("div", { class: "row" }, q, goBtn), res),
    h("div", { class: "grid-2" },
      h("div", { class: "card" }, cardHead("memory", "People and things"), stats, graph),
      h("div", { class: "card" }, cardHead("live", "Facts"), facts))
  );
  loadGraph().catch((e) => graph.replaceChildren(h("div", { class: "empty" }, e.message)));
  loadFacts().catch((e) => facts.replaceChildren(h("div", { class: "empty" }, e.message)));
}

const VIEWS = { calls: viewCalls, tasks: viewTasks, memory: viewMemory, now: viewNow, history: viewHistory, live: viewLive, meetings: viewMeetings, music: viewMusic, playlists: viewPlaylists };

// --- start ------------------------------------------------------------------------------------------------------
async function start() {
  $("#login").hidden = true;
  $("#app").hidden = false;
  const [t, arg] = (location.hash.slice(1) || "now").split("/");
  stopPolling();
  await poll();
  tickClock();
  go(VIEWS[t] ? t : "now", arg ? decodeURIComponent(arg) : undefined);
}
api("GET", "me").then((m) => (m.logged_in ? start() : showLogin())).catch(showLogin);
