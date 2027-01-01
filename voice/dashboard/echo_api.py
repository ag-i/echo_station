"""Dashboard routes for the Echo itself: its controls, timers, alarms, live and meeting mode, light ring, wake word,
Bluetooth, and phone calls."""
import logging
from urllib.parse import unquote

from dashboard.core import say_secs

log = logging.getLogger("echo.dashboard")


class EchoApi:
    # --- the Echo ------------------------------------------------------------------------------------------------
    def api_post_echo(self, p, q, d):
        c, b = self.ctx, self.ctx.brain
        what = p[0] if p else ""
        if what == "announce":
            words = " ".join(str(d.get("text") or "").split())[:500]
            if not words:
                raise ValueError("no text")
            c.run(b.timers.ring(words), 90)
            return {"ok": True}
        if what == "volume":
            body = {k: d[k] for k in ("percent", "delta", "mute") if k in d}
            out = c.bridge("/volume", body)
            c.store.add_event("volume", f"volume {out.get('volume', '')}{' muted' if out.get('muted') else ''} (dashboard)".strip())
            return out
        raise LookupError("no such path")

    def api_post_timers(self, p, q, d):
        b = self.ctx.brain
        if p and p[0] == "cancel":
            async def cancel():                             # on the loop: the timers are its tasks
                return b.timers.cancel_all()
            n = self.ctx.run(cancel(), 5)
            self.ctx.store.add_event("timer", f"cancelled {n} timer(s) (dashboard)")
            return {"ok": True, "cancelled": n}
        secs = float(d.get("seconds") or 0)
        if secs <= 0:
            raise ValueError("seconds must be positive")
        said = str(d.get("label") or "").strip()[:60] or say_secs(secs)
        self.ctx.call(b.timers.add_seconds, secs, said)
        self.ctx.store.add_event("timer", f"timer set for {said} (dashboard)")
        return {"ok": True, "for": said}

    # --- alarms: a time of day, a label, the days it repeats on, on or off (productivity/alarms.py) ----------------------------
    def _alarms(self):
        a = getattr(self.ctx.brain, "alarms", None)
        if a is None:
            raise LookupError("no alarms here")
        return a

    def api_get_alarms(self, p, q, d):
        return {"alarms": self._alarms().all()}

    def api_post_alarms(self, p, q, d):
        if p and p[0] == "stop":                        # the one ringing now
            b = self.ctx.brain
            async def stop():                             # on the loop, as productivity/alarm_ring.py's stop_alarm
                st = getattr(b, "alarm_stop", None)
                if st is None or st.is_set():
                    return False
                st.why = "dashboard"
                st.set()
                return True
            return {"ok": True, "stopped": self.ctx.run(stop(), 5)}
        if len(p) == 2 and p[1] == "skip":              # a repeating one leaves out its next ring
            got = self._alarms().skip(p[0])
            self.ctx.store.add_event("timer", f"alarm {got['said']}: next ring skipped (dashboard)")
            return got
        if not d.get("time"):
            raise ValueError("no time")
        got = self._alarms().add(d["time"], d.get("label") or "", d.get("days") or [], d.get("enabled", True))
        self.ctx.store.add_event("timer", f"alarm set for {got['said']}{' ' + got['label'] if got['label'] else ''} (dashboard)")
        return got

    def api_put_alarms(self, p, q, d):
        if not p:
            raise LookupError("no such alarm")
        f = {k: d[k] for k in ("time", "label", "days", "enabled") if k in d}
        got = self._alarms().update(p[0], f)
        self.ctx.store.add_event("timer", f"alarm {got['said']} changed{'' if got['enabled'] else ' (off)'} (dashboard)")
        return got

    def api_delete_alarms(self, p, q, d):
        if not p:
            raise LookupError("no such alarm")
        self._alarms().delete(p[0])
        self.ctx.store.add_event("timer", "alarm deleted (dashboard)")
        return {"ok": True}

    def api_post_live(self, p, q, d):
        h = self.ctx.brain.live
        if h is None:
            raise LookupError("live mode is off (--no-live or no Groq keys)")
        if p and p[0] == "stop":
            self.ctx.call(h.stop, "dashboard")
            return {"ok": True}
        if p and p[0] == "start":
            if self.ctx.brain.meeting and self.ctx.brain.meeting.active():
                raise ValueError("a meeting is being recorded")
            ok = self.ctx.run(h.trigger(), 10)
            return {"ok": ok} if ok else self.send(409, {"error": "the Echo is not connected"})
        raise LookupError("no such path")

    def api_post_meeting(self, p, q, d):
        m = self.ctx.brain.meeting
        if m is None:
            raise LookupError("meeting mode is off (--no-meeting)")
        if p and p[0] == "stop":
            if not m.active():
                return self.send(409, {"error": "nothing is being recorded"})
            self.ctx.call(m.stop, "dashboard")
            return {"ok": True}
        if p and p[0] == "start":
            if self.ctx.brain.live and self.ctx.brain.live.active():
                raise ValueError("a live session is running")
            ok = self.ctx.run(m.trigger(), 10)
            return {"ok": ok} if ok else self.send(409, {"error": "the Echo is not connected, or it records already"})
        raise LookupError("no such path")

    # --- light ring ----------------------------------------------------------------------------------------------
    def api_get_ring(self, p, q, d):
        r = self.ctx.brain.ring
        st = self.ctx.run(r.ask(do="status"), 8) if r else None
        if st is None:
            return self.send(503, {"error": "the Echo did not answer (not linked, or an older hassmic)"})
        return dict(st, shown=r.shown, user=r.user, settings_url=f"http://{self.ctx.a.host}:28931/#/lights")

    def api_post_ring(self, p, q, d):
        r = self.ctx.brain.ring
        if r is None:
            raise LookupError("no light ring control here")
        kind = str(d.get("kind") or "")
        if kind == "live":
            st = self.ctx.run(r.ask(do="live", on=bool(d.get("on", True))), 8)
            if st is None:
                return self.send(503, {"error": "the Echo did not answer"})
            r.shown = None
            self.ctx.run(r.apply(), 8)
            return {"status": st, "said": "Light ring live " + ("on." if st.get("live") else "off.")}
        if kind not in ("off", "brighter", "dimmer", "color", "effect", "design", "light"):
            raise ValueError("kind: off, brighter, dimmer, color, effect, design, light, live")
        if kind == "light":                       # colour, effect and brightness at once, from the card
            r.user = {"do": "light", "on": True, "color": str(d.get("color") or "#ffffff"),
                      "effect": str(d.get("effect") or "None"), "brightness": max(0.05, min(1.0, float(d.get("brightness") or 1)))}
            r.shown = None
            self.ctx.run(r.apply(), 10)
            st = self.ctx.run(r.ask(do="status"), 8)
            said = "Done." + (" It shows once the system's light is over." if r.top() else "")
        else:
            st, said = self.ctx.run(r.choose(kind, d.get("value")), 15)
        self.ctx.store.add_event("ring", f"{kind} {d.get('value') or ''}: {said} (dashboard)")
        return {"status": st, "said": said}

    # --- wake word -----------------------------------------------------------------------------------------------
    def api_get_wake(self, p, q, d):
        w = self.ctx.brain.wake
        st = self.ctx.run(w.ask(), 8) if w else None
        if st is None:
            return self.send(503, {"error": "the Echo did not answer (not linked, or an older hassmic)"})
        return st

    def api_post_wake(self, p, q, d):
        w = self.ctx.brain.wake
        if w is None:
            raise LookupError("no wake word control here")
        engine, word = str(d.get("engine") or ""), str(d.get("set") or "")
        if engine and engine not in ("amazon", "microwakeword"):
            raise ValueError("engine: amazon or microwakeword")
        second = {"second": str(d["second"] or "")} if "second" in d else {}         # "" for none
        st = self.ctx.run(w.ask(**({"engine": engine} if engine else {}), **({"set": word} if word else {}), **second), 10)
        if st is None:
            return self.send(503, {"error": "the Echo did not answer"})
        self.ctx.store.add_event("wake word", f"{engine or ''} {word or ''}{' second: ' + (second['second'] or 'none') if second else ''} (dashboard)".strip())
        return st

    # --- bluetooth -----------------------------------------------------------------------------------------------
    def api_get_bluetooth(self, p, q, d):
        bt = self.ctx.brain.bt
        if bt is None:
            raise LookupError("no Bluetooth here")
        st = self.ctx.run(bt.command("status"), 6) if q.get("fresh") else bt.status
        return {"status": st, "at": bt.at, "echo": self.ctx.brain.status.get("echo"),
                "devices": [{"ts": t, "name": n, "on": o} for t, n, o in reversed(bt.devices)]}

    def api_post_bluetooth(self, p, q, d):
        bt = self.ctx.brain.bt
        do = str(d.get("do") or "")
        from integrations.bluetooth import COMMANDS
        if bt is None:
            raise LookupError("no Bluetooth here")
        if do not in COMMANDS:
            raise ValueError(", ".join(COMMANDS))
        st = self.ctx.run(bt.command(do), 10)
        if st is None:
            return self.send(503, {"error": "the Echo did not answer (not linked, or an older hassmic)"})
        self.ctx.store.add_event("bluetooth", f"{do} (dashboard)")
        return {"status": st, "said": bt.spoken(do, st), "echo": self.ctx.brain.status.get("echo")}

    # --- phone calls (communication/phone) ----------------------------------------------------------------------------------
    def _phone(self):
        ph = getattr(self.ctx.brain, "phone", None)
        if ph is None:
            raise LookupError("phone calls are off (start the voice server with --phone-listen)")
        return ph

    def api_get_phone(self, p, q, d):
        ph = self._phone()
        if p and p[0] == "calls":
            return {"calls": self.ctx.store.calls(q.get("before"), q.get("kind") or "", int(q.get("limit", 100)))}
        if p and p[0] == "ai":                          # the assistant's own calls: messages waiting, and one in full
            st = self.ctx.store
            if len(p) > 1:
                t = st.ai_get(int(p[1]))
                if not t:
                    raise LookupError("no such message")
                return t
            st.ai_expire()
            return {"tasks": st.ai_list(open_only=q.get("open") == "1", limit=int(q.get("limit", 100)))}
        why = ph.ai_ready()
        return {"status": ph.status(), "contacts": ph.contact_list(), "can_dial": ph.ami is not None,
                "ai": {"ready": not why, "why": why, "owner": ph.cfg.owner if hasattr(ph.cfg, "owner") else "", "alias": getattr(ph.cfg, "alias", "")}}

    def api_post_phone(self, p, q, d):
        ph = self._phone()
        what = p[0] if p else ""
        if what == "call":
            to = str(d.get("to") or "").strip()
            if not to:
                raise ValueError("who should I call?")
            name = ph.names.get(to.lower(), "") if to.lower() in ph.contacts else ""
            ok, why = self.ctx.run(ph.dial(ph.contacts.get(to.lower()) or to, name), 25)
            if not ok:
                raise ValueError(why)
            return {"ok": True}
        if what == "ai":                                # "call X and deliver this", or another try for a waiting message
            if len(p) == 3 and p[2] == "retry":
                ok, why = self.ctx.run(ph.dial_ai("", "", "", task_id=int(p[1])), 25)
            else:
                to, msg = str(d.get("to") or "").strip(), " ".join(str(d.get("message") or "").split())
                if not to or not msg:
                    raise ValueError("who should I call, and what should I tell them?")
                name = ph.names.get(to.lower(), "") if to.lower() in ph.contacts else ""
                ok, why = self.ctx.run(ph.dial_ai(ph.contacts.get(to.lower()) or to, name, msg), 25)
            if not ok:
                raise ValueError(why)
            return {"ok": True}
        if what == "answer":
            if not self.ctx.run(ph.answer(), 10):
                raise ValueError("nothing is ringing")
            return {"ok": True}
        if what == "hangup":
            self.ctx.call(ph.stop, "dashboard")
            return {"ok": True}
        if what == "contacts":
            got = ph.contact_set(d.get("name"), d.get("number"))
            self.ctx.store.add_event("dashboard", f"contact {got['name']} saved")
            return got
        raise LookupError("no such path")

    def api_put_phone(self, p, q, d):
        ph = self._phone()
        if len(p) != 2 or p[0] != "contacts":
            raise LookupError("no such path")
        got = ph.contact_set(d.get("name"), d.get("number"), old=unquote(p[1]))
        self.ctx.store.add_event("dashboard", f"contact {got['name']} changed")
        return got

    def api_delete_phone(self, p, q, d):
        ph = self._phone()
        if p and p[0] == "contacts" and len(p) == 2:
            ph.contact_delete(unquote(p[1]))
            self.ctx.store.add_event("dashboard", f"contact {unquote(p[1])} deleted")
            return {"ok": True}
        if p and p[0] == "ai" and len(p) == 2:           # stop waiting for a call back (and end the call if it is that one)
            t = self.ctx.store.ai_get(int(p[1]))
            if not t or t["status"] not in self.ctx.store.AI_OPEN:
                raise LookupError("no such message waiting")
            self.ctx.store.ai_update(t["id"], status="cancelled")
            if ph.call and ph.call.ai_id == t["id"]:
                self.ctx.call(ph.stop, "dashboard")
            return {"ok": True}
        if p and p[0] == "calls":
            return {"ok": True, "deleted": self.ctx.store.call_delete(int(p[1]) if len(p) > 1 else None)}
        raise LookupError("no such path")
