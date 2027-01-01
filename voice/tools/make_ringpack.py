#!/usr/bin/env python3
"""Makes voice/ring/echo-assist.ringpack: a starter theme for the Echo's light ring, in the settings page's own shared
format (web/ring.js packCarryText, "hassmic ring pack 1": the designs inside, "use <slot> <n>" naming the n-th).

Import it on the Echo's settings page: Lights -> Designs -> Import -> the pack -> Use -> Apply.

The theme "Echo Assist": teal and violet, warm amber for timers, red only for errors and the muted microphones.
Nine designs for the Echo's own moments, five more to play on demand (dashboard, "play design Sunrise").
Listening is drawn with the talker at LED 0 (the arrow on the designer's stage): the Echo turns copies itself.

    .venv/bin/python tools/make_ringpack.py          # writes the pack, checks it as the page would
"""
import math
import os
import sys

LEDS = 12
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "ring", "echo-assist.ringpack")

TEAL, VIOLET, AMBER, RED, WHITE, BLACK = (0, 220, 200), (130, 60, 255), (255, 150, 20), (255, 20, 0), (255, 255, 255), (0, 0, 0)


def mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def dim(c, k):
    return tuple(max(0, min(255, round(v * k))) for v in c)


def hx(c):
    return "%02X%02X%02X" % c


class Design:
    def __init__(self, name, loop=0):
        self.name, self.loop, self.frames = name, loop, []      # loop: frame the repeat starts at; -1: once

    def frame(self, ms, px):
        assert len(px) == LEDS
        self.frames.append((int(ms), [hx(p) for p in px]))
        return self

    def text(self):
        loop = "once" if self.loop < 0 else str(self.loop)
        return f"name {self.name}\nleds {LEDS}\nloop {loop}\n" + "".join(f"{ms}:{','.join(px)}\n" for ms, px in self.frames)


def around(i):                     # distance of LED i from LED 0, either way round
    return min(i, LEDS - i)


# --- the Echo's own moments ---------------------------------------------------------------------------------------
def listen():
    """opens from the talker outward, then holds: teal at the talker, violet glow round the back"""
    d = Design("EA Listen", loop=4)
    for step in range(4):
        d.frame(45, [mix(dim(VIOLET, 0.25), TEAL, max(0.0, 1 - around(i) / (step * 2 + 1))) if around(i) <= step * 2 + 1
                     else dim(VIOLET, 0.08 * step) for i in range(LEDS)])
    d.frame(600, [mix(dim(VIOLET, 0.3), TEAL, max(0.0, 1 - around(i) / 3)) for i in range(LEDS)])
    return d


def end():
    d = Design("EA End", loop=-1)
    for k in (0.7, 0.45, 0.25, 0.1):
        d.frame(60, [dim(mix(dim(VIOLET, 0.3), TEAL, max(0.0, 1 - around(i) / 3)), k) for i in range(LEDS)])
    d.frame(40, [BLACK] * LEDS)
    return d


def think():
    """two comets chasing, teal and violet"""
    d = Design("EA Think")
    for s in range(LEDS):
        px = []
        for i in range(LEDS):
            a, b = (i - s) % LEDS, (i - s - 6) % LEDS
            ka = max(0.0, 1 - a / 4) if a < 4 else 0
            kb = max(0.0, 1 - b / 4) if b < 4 else 0
            px.append(mix(dim(TEAL, ka), dim(VIOLET, kb), kb / (ka + kb) if ka + kb else 0) if ka or kb else dim(VIOLET, 0.05))
        d.frame(70, px)
    return d


def talk():
    """breathing, odd and even LEDs a half-beat apart"""
    d = Design("EA Talk")
    n = 12
    for s in range(n):
        t = s / n
        k1, k2 = 0.35 + 0.65 * (0.5 - 0.5 * math.cos(2 * math.pi * t)), 0.35 + 0.65 * (0.5 + 0.5 * math.cos(2 * math.pi * t))
        d.frame(60, [dim(TEAL, k1) if i % 2 else dim(VIOLET, k2) for i in range(LEDS)])
    return d


def timer():
    d = Design("EA Timer")
    for k in (1.0, 0.6, 0.25, 0.6):
        d.frame(150, [dim(AMBER, k)] * LEDS)
    return d


def error():
    d = Design("EA Error", loop=-1)
    for _ in range(2):
        d.frame(180, [dim(RED, 0.9)] * LEDS).frame(140, [BLACK] * LEDS)
    return d


def mute():
    return Design("EA Mute").frame(1000, [RED] * LEDS)


def unmute():
    d = Design("EA Unmute", loop=-1)
    for s in range(LEDS):
        d.frame(30, [TEAL if i <= s else BLACK for i in range(LEDS)])
    d.frame(120, [TEAL] * LEDS).frame(60, [BLACK] * LEDS)
    return d


def dnd():
    d = Design("EA Do not disturb", loop=-1)
    for k in (0.2, 0.5, 0.8, 0.5, 0.2):
        d.frame(150, [dim(VIOLET, k)] * LEDS)
    d.frame(60, [BLACK] * LEDS)
    return d


# --- to play on demand --------------------------------------------------------------------------------------------
def recording():
    d = Design("Recording")
    for s in range(16):
        k = 0.1 + 0.9 * (0.5 - 0.5 * math.cos(2 * math.pi * s / 16))
        d.frame(160, [dim(RED, k if i in (0, 6) else k * 0.25) for i in range(LEDS)])
    return d


def live():
    d = Design("Live")
    for s in range(LEDS):
        d.frame(120, [mix(dim(VIOLET, 0.25), TEAL, max(0.0, 1 - ((i - s) % LEDS) / 3)) if (i - s) % LEDS < 3 else dim(VIOLET, 0.25)
                      for i in range(LEDS)])
    return d


def aurora():
    d = Design("Aurora calm")
    for s in range(24):
        d.frame(140, [mix(TEAL, VIOLET, 0.5 + 0.5 * math.sin(2 * math.pi * (i / LEDS + s / 24))) for i in range(LEDS)])
    return d


def party():
    d = Design("Party spin")
    hues = [(255, 0, 80), (255, 140, 0), (255, 230, 0), (0, 220, 120), (0, 140, 255), (160, 0, 255)]
    for s in range(LEDS):
        d.frame(70, [hues[((i + s) // 2) % len(hues)] for i in range(LEDS)])
    return d


def sunrise():
    d = Design("Sunrise", loop=19)
    for s in range(20):
        t = s / 19
        d.frame(300, [mix(dim((255, 60, 0), 0.15 + 0.85 * t), (255, 230, 170), max(0.0, t - around((i + 6) % LEDS) / 12)) for i in range(LEDS)])
    return d


USES = [("listen", listen), ("end", end), ("think", think), ("talk", talk), ("timer", timer), ("error", error),
        ("mute", mute), ("unmute", unmute), ("dnd", dnd)]
EXTRA = [recording, live, aurora, party, sunrise]


def pack_text() -> str:
    designs = [f() for _, f in USES] + [f() for f in EXTRA]
    head = ("hassmic ring pack 1\nname Echo Assist\nauthor echo-assist\n"
            "about Teal and violet for the Echo's own moments, amber timers, red only for errors and the mute; "
            "five more to play: Recording, Live, Aurora calm, Party spin, Sunrise\nshot halo\n")
    body = "".join(f"design\n{d.text()}end\n" for d in designs)
    uses = "".join(f"use {slot} {n + 1}\n" for n, (slot, _) in enumerate(USES))
    return head + body + uses


def check(text: str) -> list[str]:
    """What the page would refuse (web/ring.js designBad / packBad, ringdesign.c's limits): [] when all is well"""
    bad, lines = [], text.split("\n")
    if lines[0] != "hassmic ring pack 1":
        bad.append("not a version 1 pack")
    n = 0
    i = 1
    while i < len(lines):
        if lines[i] == "design":
            j = lines.index("end", i + 1)
            block = lines[i + 1:j]
            name = block[0][5:]
            frames = [l for l in block[3:] if l]
            loop = block[2][5:]
            n += 1
            if len(name.encode()) > 47: bad.append(f"{name}: name too long")
            if block[1] != f"leds {LEDS}": bad.append(f"{name}: leds")
            if not 1 <= len(frames) <= 1000: bad.append(f"{name}: {len(frames)} frames")
            if loop != "once" and not (loop.isdigit() and int(loop) < len(frames)): bad.append(f"{name}: loop {loop}")
            for f in frames:
                ms, px = f.split(":")
                if not 1 <= int(ms) <= 60000 or len(px.split(",")) != LEDS or any(len(p) != 6 for p in px.split(",")):
                    bad.append(f"{name}: frame {f[:30]}")
            i = j
        elif lines[i].startswith("use "):
            _, slot, w = lines[i].split(" ")
            if w != "stock" and not 1 <= int(w) <= n: bad.append(f"use {slot} {w}: no such design")
        i += 1
    return bad


if __name__ == "__main__":
    text = pack_text()
    problems = check(text)
    if problems:
        sys.exit("refused: " + "; ".join(problems))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        f.write(text)
    print(f"{OUT}: {text.count(chr(10) + 'design' + chr(10)) + text.startswith('design')} designs, {len(text)} bytes, checks out")
