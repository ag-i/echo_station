#!/usr/bin/env python3
"""actions.py's play_where: "play on the echo" joins the phone's stream (POST /netplay on), "play on DeskStation" leaves it
so the phone plays at the desk alone, a song asked for on the Echo is played, one asked for on DeskStation is explained,
and a Bluetooth speaker in use keeps "play on the echo" for itself.  Against a stand-in music bridge, no Echo.
Run: .venv/bin/python tests/test_play_where.py"""
import asyncio, os, sys, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core.actions as actions
from core.music_words import output_request

said, played = [], []


async def fake_play(brain, query, where="echo"):
    played.append(query if where == "echo" else (query, where))
    return actions.Said(f"Playing {query}.", "music", "play")


actions.play_song = fake_play


class Bridge:
    def __init__(self, netplay=None, reachable=True):
        self.netplay, self.reachable, self.calls = netplay, reachable, []

    paused = False

    def get(self, path):
        return {"playing": None, "netplay": self.netplay, "paused": self.paused}

    def post(self, path, body):
        self.calls.append((path, body))
        if path == "/netplay" and body.get("on") and not self.reachable:
            raise RuntimeError("500 could not reach the phone")
        if path == "/netplay":
            self.netplay = {"group": "DeskStation", "streaming": True, "state": "playing"} if body.get("on") else None
        if path == "/pause":
            self.paused = body["on"]
        return {"ok": True}


def brain_with(bridge, speaker_on=False):
    return types.SimpleNamespace(music_call=bridge.post, music_call_get=bridge.get, event=lambda *a: None,
                                 bt=types.SimpleNamespace(status={"speaker_on": speaker_on}))


async def say(brain, words):
    out = output_request(words)
    assert out, words
    done = await actions.play_where(brain, *out)
    if done:
        said.append(done.words)
    return done


async def main():
    b = Bridge()
    assert await say(brain_with(b), "play on the echo")
    assert b.calls == [("/netplay", {"on": True})] and said[-1] == "Playing Music Station on the Echo.", (b.calls, said)
    assert await say(brain_with(b), "switch it to the echo") and said[-1] == "Music Station is already playing on the Echo."
    print("ok   \"play on the echo\": the Echo joins the phone's stream (once)")

    b.paused = True
    assert await say(brain_with(b), "play on echo") and b.calls[-1] == ("/pause", {"on": False}) and not b.paused
    assert said[-1] == "Playing Music Station on the Echo again.", said
    b.netplay["state"] = "stopped"
    assert await say(brain_with(b), "play on echo") and "is not playing. Press play on it." in said[-1], said
    b.netplay["state"] = "playing"
    print("ok   joined but paused here: \"play on echo\" lets it play; DeskStation stopped: said so")

    assert await say(brain_with(b), "play on desk station")
    assert b.calls[-1] == ("/netplay", {"on": False}) and said[-1] == "Moved to DeskStation.", (b.calls, said)
    assert await say(brain_with(b), "switch to my system") and said[-1] == "The Echo is not playing Music Station. It plays on DeskStation."
    print("ok   \"play on DeskStation\" / \"my system\": the Echo leaves it, so it plays at the desk alone")

    assert await say(brain_with(b), "play Tum Hi Ho on the Echo") and played == ["Tum Hi Ho"]
    assert await say(brain_with(b), "play Kesariya on deskstation") and played[-1] == ("Kesariya", "desk"), played
    print("ok   a song is played on the Echo, or on DeskStation when asked for there")

    n = len(b.calls)
    assert not await say(brain_with(b, speaker_on=True), "play on the echo"), "Bluetooth's to bring back"
    assert len(b.calls) == n
    print("ok   with a Bluetooth speaker in use, \"play on the echo\" is left to Bluetooth (sound back from it)")

    on = {"source": "DeskStation", "echo_joined": True, "paused_here": False, "song": None}
    assert actions.where_words({}, on, "what") == "DeskStation is playing on the Echo."
    named = dict(on, song={"title": "Tum Hi Ho", "artist": "Arijit Singh"})
    assert actions.where_words({}, named, "where") == "Tum Hi Ho, by Arijit Singh, from DeskStation, on the Echo."
    away = {"source": "DeskStation", "echo_joined": False, "song": None}
    assert "other players or its own speaker" in actions.where_words({"playing": None}, away, "where")
    own = {"playing": {"title": "Kesariya", "artist": "Arijit Singh - Topic"}}
    assert actions.where_words(own, away, "what") == "Kesariya, by Arijit Singh, on the Echo."
    print("ok   what plays where, said: DeskStation on the Echo (with its song when known), on its own, or a song here")

    off = Bridge(reachable=False)
    assert await say(brain_with(off), "play it on the echo") and "Is it paired and on?" in said[-1]
    print("ok   no phone stream to join: said so")

    # The Echo linked to the bridge without a player role (its "Music Assistant without pairing" off): the phone has
    # the Echo chosen and the bridge takes the audio, but the Echo plays none of it.  The bridge answers 503 + reason.
    note = ('the Echo refuses music servers that are not paired with it: turn on "Music Assistant without pairing" '
            '(sendspin_unpaired) in the Echo\'s settings')
    refused = Refusing(note, netplay={"group": "DeskStation", "streaming": False, "state": "playing"})
    assert await say(brain_with(refused), "play on echo")
    assert refused.calls == [("/netplay", {"on": True})], refused.calls
    assert said[-1] == "The Echo is refusing the music. Turn on Music Assistant without pairing in the Echo's settings."
    refused = Refusing(note)
    assert await say(brain_with(refused), "play on the echo") and "Music Assistant without pairing" in said[-1], said
    held = Refusing("the Echo's music player is held by another Sendspin server (it takes one at a time)")
    assert await say(brain_with(held), "play on the echo") and said[-1].startswith("Another music server"), said
    print("ok   the Echo refusing the music (setting off, another server): said why, not \"already playing\"")

    deaf = {"source": "DeskStation", "echo_joined": True, "echo_linked": False, "echo_note": note,
            "paused_here": False, "song": {"title": "Dil Hi Toh Hai", "artist": "Pritam"}}
    w = actions.where_words({}, deaf, "where")
    assert w.startswith("DeskStation is set to play on the Echo, but the Echo is not playing it.") and \
        "Music Assistant without pairing" in w, w
    print("ok   where it plays: chosen on the phone but refused by the Echo, said so")


class HTTP503(Exception):
    """httpx.HTTPStatusError as brain.music_call raises it: the bridge's JSON body on .response"""

    def __init__(self, body):
        super().__init__("503 Service Unavailable")
        self.response = types.SimpleNamespace(json=lambda: body)


class Refusing(Bridge):
    """The bridge with the Echo linked but refusing (netplay.py: echo_linked false, POST /netplay on -> 503 + reason)."""

    def __init__(self, reason, netplay=None):
        super().__init__(netplay)
        self.reason = reason

    def get(self, path):
        return {**super().get(path), "echo_connected": False}

    def post(self, path, body):
        self.calls.append((path, body))
        if path == "/netplay" and body.get("on"):
            raise HTTP503({"ok": False, "reason": self.reason})
        return {"ok": True}


asyncio.run(main())
print("PASS")
