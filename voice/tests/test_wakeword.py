#!/usr/bin/env python3
"""voice/wakeword.py: the phrases, finding a word by its name, switching engine for the other one's word, on a stand-in
Echo that answers hassmic-wake-word as proto_wyoming.c does.  Run: .venv/bin/python tests/test_wakeword.py"""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice.wakeword import WakeWords, change_request, list_request, second_request

ENGINES = {"amazon": [("alexa", "Alexa", "en"), ("computer-en-GB", "Computer", "en"), ("alexa-en-GB", "Alexa (en-GB)", "en"),
                      ("echo-en-GB", "Echo", "en"), ("ziggy-en-US", "Ziggy (en-US)", "en"), ("ziggy-en-GB", "Ziggy (en-GB)", "en")],
           "microwakeword": [("hey_jarvis", "Hey Jarvis", "en")]}


class Echo:
    def __init__(self, w):
        self.w, self.engine, self.active = w, "amazon", {"amazon": "echo-en-GB", "microwakeword": "hey_jarvis"}
        self.second, self.old = {"amazon": "", "microwakeword": ""}, False       # old: a hassmic without a second one

    async def write_event(self, ev):
        d = ev.data
        if d.get("engine") in ENGINES: self.engine = d["engine"]
        ids = [i for i, _, _ in ENGINES[self.engine]]
        if d.get("set") in ids: self.active[self.engine] = d["set"]
        if d.get("second") in ids + [""] and d.get("second") != self.active[self.engine]: self.second[self.engine] = d["second"]
        st = {"engine": self.engine, "refused": "", "active": self.active[self.engine],
              "words": [{"id": i, "name": n, "lang": l} for i, n, l in ENGINES[self.engine]]}
        if not self.old: st["second"] = self.second[self.engine]
        asyncio.get_running_loop().call_soon(self.w.on_words, st)


async def main():
    assert change_request("change the wake word to Computer") == "Computer"
    assert change_request("Echo, switch the wakeword to hey jarvis.") == "hey jarvis"
    assert change_request("use Alexa as the wake word") == "Alexa"
    assert change_request("play some music") is None and change_request("change the volume to 5") is None
    assert list_request("what's the wake word") and list_request("which wake words do you have") and not list_request("wake me up")
    for t, want in (("make Ziggy the second wake word", "Ziggy"), ("Alexa, use Ziggy as the second wake word.", "Ziggy"),
                    ("add computer as a second wakeword", "computer"), ("change the second wake word to Ziggy", "Ziggy"),
                    ("set my second wake word to hey jarvis.", "hey jarvis"), ("remove the second wake word", ""),
                    ("turn off my second wake word", ""), ("use only one wake word", ""), ("change the wake word to Computer", None),
                    ("what's the wake word", None), ("wake me in a second", None), ("play some music", None)):
        assert second_request(t) == want, (t, second_request(t))
    w = WakeWords(); echo = Echo(w); w.attach(echo)
    st, said = await w.choose("computer")
    assert said == "Done. From now on, say Computer." and echo.active["amazon"] == "computer-en-GB", said
    st, said = await w.choose("Hey Jarvis")
    assert echo.engine == "microwakeword" and said == "Done. From now on, say Hey Jarvis.", said
    st, said = await w.choose("echo")
    assert echo.engine == "amazon" and echo.active["amazon"] == "echo-en-GB", said
    st, said = await w.choose("banana")
    assert said.startswith("I don't have a wake word called banana. I have: Alexa, Computer") and echo.engine == "amazon", said
    assert w.spoken_list(await w.ask()).startswith("The wake word is Echo, on Amazon's engine. Also available: Alexa, Computer")
    st, said = await w.choose("alexa")
    st, said = await w.choose_second("Ziggy")
    assert echo.second["amazon"] == "ziggy-en-GB" and said == "Done. Alexa is for requests, and Ziggy (en-GB) starts a live conversation.", said
    assert "Ziggy (en-GB) starts a live conversation." in w.spoken_list(await w.ask()) and "available: Computer" in w.spoken_list(await w.ask())
    assert (await w.choose_second("Alexa"))[1] == "Alexa is the first wake word already."
    st, said = await w.choose_second("Hey Jarvis")
    assert said.startswith("I can't use Hey Jarvis beside Alexa. Both") and echo.engine == "amazon" and echo.second["amazon"] == "ziggy-en-GB", said
    assert (await w.choose_second(""))[1] == "Done. Only Alexa wakes me now." and echo.second["amazon"] == ""
    echo.old = True
    assert "needs an update" in (await w.choose_second("Ziggy"))[1]
    w.detach()
    assert (await w.choose("echo"))[1].startswith("The Echo did not answer")
    print("ok   phrases, by name, the other engine's word, unknown words, the list, a second word\nPASS")

asyncio.run(main())
