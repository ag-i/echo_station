"""The house's power and the server room's climate, from MQTT (the broker at 172.16.99.200:1833).

power/power/state (an ESP32 on the UPS, every ~2 s, retained): JSON with mains (0: a power cut), online (0: the ESP32's
last will, it is gone), batt_pct, runtime_s, outages, last_outage_s ...  sensors/server_room/climate (retained):
{"temperature", "humidity"}; sensors/server_room/status: online / offline.

What is said on the Echo, uninvited (brain.timers.ring: the beeps, at the alarm volume):
  - "Power cut.", once mains has read 0 for ALERT_AFTER_S (the mains sense flickers: a blip of a second is not told);
  - "Power is back. It was down for N minutes.", only after a cut that was told;
  - the power monitor going offline / coming back (its last will), once each.
Asked ("Echo, what's the temperature", "is the power on"), it answers from the last values: power_words().
paho runs its own thread; every message is handed to the asyncio loop, so the state is only touched there.
"""
import asyncio, json, logging, re, time

log = logging.getLogger("echo.power")

ALERT_AFTER_S = 5.0
STALE_S = 600.0                      # a climate reading older than this is said with its age


def _mins(secs) -> str:
    m = round((secs or 0) / 60)
    if m < 1:
        return "under a minute"
    if m < 90:
        return f"{m} minute{'s' if m != 1 else ''}"
    h, m = divmod(m, 60)
    return f"{h} hour{'s' if h != 1 else ''}" + (f" {m} minutes" if m else "")


def _deg(x) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".")


class PowerWatch:
    def __init__(self, brain, host: str, port: int, user: str, password: str,
                 power_topic="power/power/state", climate_topic="sensors/server_room/climate",
                 climate_status_topic="sensors/server_room/status", alert_after=ALERT_AFTER_S):
        self.brain, self.host, self.port, self.user, self.password = brain, host, port, user, password
        self.topics = {"power": power_topic, "climate": climate_topic, "climate_status": climate_status_topic}
        self.alert_after = alert_after
        self.loop = None
        self.client = None
        self.connected = False
        self.power = None             # the last power/power/state, and when it came
        self.power_at = 0.0
        self.climate = None
        self.climate_at = 0.0
        self.climate_online = None
        self.cut_since = None         # monotonic time mains first read 0 in this cut
        self.cut_wall = None          # its wall-clock time
        self.cut_told = False
        self.monitor_gone = False

    # ---- the MQTT side (paho's thread) ----
    def start(self, loop):
        import paho.mqtt.client as mqtt
        self.loop = loop
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"echo-voice-{int(time.time())}")
        c.username_pw_set(self.user, self.password)
        c.reconnect_delay_set(2, 60)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = lambda _c, _u, m: loop.call_soon_threadsafe(self._message, m.topic, bytes(m.payload))
        c.connect_async(self.host, self.port, 60)
        c.loop_start()                 # reconnects by itself
        self.client = c
        asyncio.ensure_future(self._tick())
        log.info("power and climate: MQTT %s:%d (%s)", self.host, self.port, ", ".join(self.topics.values()))

    def stop(self):
        if self.client:
            self.client.loop_stop()
            self.client.disconnect()

    def _on_connect(self, c, _u, _flags, rc, _props=None):
        if rc != 0:
            log.warning("MQTT %s:%d refused: %s", self.host, self.port, rc)
            return
        self.connected = True
        c.subscribe([(t, 0) for t in self.topics.values()])
        log.info("MQTT connected to %s:%d", self.host, self.port)

    def _on_disconnect(self, _c, _u, _flags, rc, _props=None):
        self.connected = False
        log.warning("MQTT disconnected (%s): retrying", rc)

    # ---- the asyncio side ----
    def _message(self, topic: str, payload: bytes):
        try:
            if topic == self.topics["power"]:
                self.on_power(json.loads(payload))
            elif topic == self.topics["climate"]:
                self.climate, self.climate_at = json.loads(payload), time.time()
            elif topic == self.topics["climate_status"]:
                self.climate_online = payload.decode(errors="replace").strip() == "online"
        except Exception as e:
            log.warning("MQTT %s: %s (%r)", topic, e, payload[:200])

    def on_power(self, d: dict):
        now = time.monotonic()
        self.power, self.power_at = d, time.time()
        if not d.get("online", 1):                       # the ESP32's last will: nothing about the mains is known
            if not self.monitor_gone:
                self.monitor_gone = True
                self._say("The power monitor has gone offline.")
            return
        if self.monitor_gone:
            self.monitor_gone = False
            self._say("The power monitor is back online.")
        if d.get("mains", 1) == 0:
            if self.cut_since is None:
                self.cut_since, self.cut_wall = now, time.time()
                log.info("power: mains 0 (battery %s%%)", d.get("batt_pct"))
            self._check_cut(now)
        elif self.cut_since is not None:
            lasted = time.time() - self.cut_wall
            log.info("power: mains back after %.0f s%s", lasted, "" if self.cut_told else " (not told: a blip)")
            if self.cut_told:
                self._say(f"Power is back. It was down for {_mins(lasted)}.")
            self.cut_since = self.cut_wall = None
            self.cut_told = False

    def _check_cut(self, now):
        if self.cut_since is None or self.cut_told or now - self.cut_since < self.alert_after:
            return
        self.cut_told = True
        self._say("Power cut.")

    async def _tick(self):                               # a cut is told even if the messages stop coming
        while True:
            await asyncio.sleep(1)
            if self.cut_since is not None:
                self._check_cut(time.monotonic())

    def _say(self, words: str):
        log.info("power: %s", words)
        self.brain.event("power", words)
        timers = getattr(self.brain, "timers", None)
        if timers is None:
            log.warning("power: not said, the Echo is not linked yet: %s", words)
            return
        asyncio.ensure_future(timers.ring(words))

    # ---- what is asked ----
    def status(self) -> dict:
        return {"connected": self.connected, "power": self.power, "power_at": self.power_at or None,
                "outage": self.cut_since is not None, "outage_told": self.cut_told,
                "climate": self.climate, "climate_at": self.climate_at or None, "climate_online": self.climate_online}

    def power_said(self) -> str:
        d = self.power
        if not d or time.time() - self.power_at > 60:
            return "I have not heard from the power monitor lately."
        if not d.get("online", 1):
            return "The power monitor is offline, so I can't tell."
        if d.get("mains", 1) == 0:
            return "The power is out" + (f", for {_mins(time.time() - self.cut_wall)} now." if self.cut_wall else ".")
        return "The power is on."

    def climate_said(self, want: str = "both") -> str:
        c = self.climate
        if not c:
            return "I have no reading from the server room sensor."
        t, h = c.get("temperature"), c.get("humidity")
        parts = []
        if want in ("both", "temperature") and t is not None:
            parts.append(f"{_deg(t)} degrees")
        if want in ("both", "humidity") and h is not None:
            parts.append(f"{round(h)} percent humidity")
        if not parts:
            return "The server room sensor did not send that."
        s = "The server room is at " + " and ".join(parts) + "."
        age = time.time() - self.climate_at
        if self.climate_online is False or age > STALE_S:
            s += f" That reading is {_mins(age)} old; the sensor seems offline."
        return s


_TEMP_RE = re.compile(r"\b(temperature|temp|how (hot|warm|cold) is it|degrees)\b")
_HUM_RE = re.compile(r"\b(humidity|humid)\b")
_CLIMATE_RE = re.compile(r"\b(server room|climate)\b")
_WEATHER_RE = re.compile(r"\b(outside|weather|tomorrow|forecast|in [a-z]+ city)\b")
_POWER_RE = re.compile(r"\b(power (status|cut|outage|failure|is|on|back|out|gone|there)|is there (power|electricity)"
                       r"|(is|has) the (power|electricity)|electricity|light(s)? (gone|cut|back)|(the )?ups (battery|status)|on (the )?ups|battery (level|status))\b")
_COOK_RE = re.compile(r"\b(oven|cook|bake|set (a|the)? ?timer)\b")


def power_words(text: str):
    """("power" | "temperature" | "humidity" | "both") for a question about them, else None."""
    low = text.lower()
    if _COOK_RE.search(low) or _WEATHER_RE.search(low):
        return None
    t, h = bool(_TEMP_RE.search(low)), bool(_HUM_RE.search(low))
    if t and h or (_CLIMATE_RE.search(low) and not (t or h)):
        return "both"
    if t:
        return "temperature"
    if h:
        return "humidity"
    if _POWER_RE.search(low):
        return "power"
    return None
