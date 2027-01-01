# The light ring

Three things share the Echo's ring, the first that has something to show wins:

1. **The Echo's own lights**: listening, thinking, its timers, the red ring of muted microphones, Bluetooth pairing.
   Always first. Their look is yours to design (below).
2. **This system's lights**, drawn live from the PC:

   | When | Light |
   |---|---|
   | a smoke/CO alarm or glass breaking is heard | red blink, 10 s |
   | an announcement or reminder is spoken | amber pulse while it plays |
   | a meeting is being recorded | slow red breathe, the whole time |
   | live mode | violet breathe |

   Off with `--no-ring-lights`. While one shows, a colour you pick waits and shows after it.
3. **Your own choice**: a colour, an effect, or a design, until you turn it off.

## Pick a light

| Say ("Echo, …") | It does |
|---|---|
| "light ring blue", "lights warm white", "make the ring purple", "red lights" | that colour |
| "music lights" / "party lights" | follows the music (Music beat) |
| "aurora lights", "spectrum mode", "VU meter lights", "orbit lights", "drums lights" | the other music effects |
| "rainbow lights", "ring to fire", "breathe lights", "comet lights", "sparkle lights" | effects |
| "play design Sunrise", "show the animation Party spin" | a design of the Echo's library, at once, looping |
| "ring brighter", "dim the lights" | brightness |
| "lights off", "turn off the light ring" | off (the system's lights still come) |

Or the dashboard's **Light ring** card (Now tab): Live on/off, colour, effect (music ones grouped), brightness, Show,
Off, and Play beside each design. Or `curl -X POST 127.0.0.1:4302/ring -d '{"kind":"color","value":"#00ff00"}'`
(`kind`: `color`, `effect`, `design`, `brighter`, `dimmer`, `off`; or the raw `{"do": ...}` of [API.md](API.md)).

The music effects follow what comes out of the Echo's speaker (the bridge's music, a phone over Bluetooth), not the
volume; with nothing playing they breathe quietly.

## Design your own

On the Echo's settings page, `http://172.16.99.114:28931` → **Lights** (log in with the action button):

1. **New design** opens the designer: 12 LEDs round a ring, frames below. Paint LEDs with the brush or fill the whole
   ring; add frames, set each one's time (ms); spin, fade, breathe and mirror make frames for you; turn the hue of a
   frame or the design; undo. **Loop**: the whole design repeats, or an opening then a loop from a frame, or once.
   "Start from Amazon's" begins from the Echo's own animation; "Recolour Amazon's…" is the quick way to new colours.
2. **Preview** plays it on screen; **Show on the Echo** plays it on the ring at once (live), saved or not.
3. **Use for…** picks which of the Echo's moments it replaces: listening, its end, thinking, speaking, not
   understood, timers, volume, microphones off/on, do not disturb, identify, pairing, Drop In, setup, reset, login.
   **Listening and its end turn towards whoever speaks**: draw them with the talker at the arrow, the Echo makes the
   turned copies itself.
4. Nothing changes on the ring until **Apply** (the Echo writes them to its system partition and restarts the ring: a
   second without light).

Any design in the library can also be played on demand from here, without Apply ("play design …", the dashboard).

## The starter pack: Echo Assist

`voice/ring/echo-assist.ringpack`: teal and violet for the Echo's own moments, amber timers, red only for errors and
the mute.

| Design | Replaces |
|---|---|
| EA Listen (opens from the talker, then holds) · EA End | listening and its end |
| EA Think (two comets chasing) · EA Talk (breathing, odd and even LEDs apart) | thinking, speaking |
| EA Timer (amber pulse) · EA Error (two red flashes) | timers, not understood |
| EA Mute (red) · EA Unmute (teal sweep) · EA Do not disturb (violet pulse) | microphones off/on, do not disturb |
| Recording · Live · Aurora calm · Party spin · Sunrise | nothing: to play on demand |

To use it: Lights → **Designs** → **Import** → pick the file → open the pack → **Use** → **Apply**. To change it, edit
`tools/make_ringpack.py` and run `.venv/bin/python tools/make_ringpack.py` (it checks the pack as the page does), or
change the designs on the page after importing. A design or the pack goes to another Echo with Export / Import or
"Copy models".

## Needs

hassmic from 2026-11-22 (`hassmic-ring`, client-drawn streams) and "Light ring live" on (the voice server switches it
on at each link; the dashboard's Live box switches it off). Echo 2 draws live: checked on its LED driver
(`/sys/bus/i2c/devices/0-003f/frame`).
