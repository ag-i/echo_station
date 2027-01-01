#!/usr/bin/env python3
"""integrations/bluetooth.py: the phrases, each answer going to the request it is for, the words for what the Echo says back.
A stand-in Echo answers every hassmic-bt with a hassmic-bt-status, in order, after a delay of its choosing.
Run: .venv/bin/python tests/test_bluetooth.py"""
import asyncio, os, sys, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from integrations.bluetooth import Bluetooth, bt_request
from productivity.quicktask import quick_task_request

CASES = {"bluetooth pairing": "pair", "pair my phone": "pair", "connect my phone": "pair", "turn on bluetooth": "pair",
         "Hey Jarvis, pair my phone": "pair", "can you pair my phone": "pair",
         "find a bluetooth speaker": "speaker-search", "connect a speaker": "speaker-search", "pair my headphones": "speaker-search",
         "play on the speaker": "speaker-on", "switch to the bluetooth speaker": "speaker-on",
         "play on the echo": "speaker-off", "disconnect the speaker": "speaker-off", "back to the echo": "speaker-off",
         "stop pairing": "pair-stop", "stop searching for a speaker": "speaker-stop", "bluetooth status": "status",
         "what's connected": "status", "is my phone connected": "status"}
NOT_BT = ("play some music", "add call Sam tomorrow", "what's pending", "set a timer for five minutes", "let's talk",
          "add headphones to my shopping list", "add a new speaker to buy tomorrow", "remind me to pair my phone with the car",
          "I need to connect my phone to the car later")


class Echo:
    """Answers each hassmic-bt in order; `delay` per answer, `state` what it reports"""
    def __init__(self, bt):
        self.bt, self.sent, self.delay = bt, [], 0.0
        self.state = {"present": True, "pairing": False, "searching": False, "speaker_on": False, "speaker": "None"}
        self.n = 0

    async def write_event(self, ev):
        """Answers in the order asked, as the Echo does (one link, one handler): a slow one holds up the next"""
        self.sent.append(ev.data["do"])
        self.n += 1
        n, do, d = self.n, ev.data["do"], self.delay
        before = getattr(self, "last", None)
        async def answer():
            if before:
                await before
            await asyncio.sleep(d)
            self.bt.on_status(dict(self.state, n=n, do=do))
        self.last = asyncio.ensure_future(answer())


def rig():
    bt = Bluetooth(types.SimpleNamespace(status={"echo": "Echo 2"}))
    echo = Echo(bt)
    bt.client = echo
    return bt, echo


async def t_answers_line_up():
    bt, echo = rig()
    echo.delay = 0.3
    assert await bt.ask("pair", timeout=0.1) is None, "timed out"
    echo.delay = 0.0
    got = await bt.ask("status")
    assert got["do"] == "status" and got["n"] == 2, f"the late answer to 'pair' was taken for 'status': {got}"
    await asyncio.sleep(0.4)                       # the late one lands: it is pair's, nobody else's
    assert not bt.pending


async def t_background_does_not_steal():
    bt, echo = rig()
    echo.delay = 0.05
    bt._background(bt.ask("status"))              # a phone just connected
    await asyncio.sleep(0)
    got = await bt.ask("speaker-on")
    assert got["do"] == "speaker-on", got


async def t_concurrent():
    bt, echo = rig()
    echo.delay = 0.02
    a, b = await asyncio.gather(bt.ask("pair"), bt.ask("speaker-search"))
    assert (a["do"], b["do"]) == ("pair", "speaker-search") and echo.sent == ["pair", "speaker-search"], (a, b)


async def t_command_settles():
    """The status after the command is read once the Echo has acted, not its first answer"""
    bt, echo = rig()
    async def pairing_soon():
        await asyncio.sleep(0.1); echo.state["pairing"] = True
    asyncio.ensure_future(pairing_soon())
    st = await bt.command("pair", settle=0.2)
    assert st["pairing"] and st["do"] == "status" and echo.sent == ["pair", "status"], st
    assert bt.spoken("pair", st).startswith("Bluetooth pairing is on")
    await bt.command("pair-stop", settle=0)
    assert echo.sent[-3:] == ["pair-stop", "speaker-stop", "status"], echo.sent


async def t_no_echo():
    bt, _ = rig()
    bt.detach()
    assert await bt.command("pair") is None
    assert bt.spoken("pair", None).startswith("The Echo did not answer")


async def t_replies():
    bt, _ = rig()
    base = {"present": True, "pairing": False, "searching": False, "speaker_on": False, "speaker": "None"}
    sp = lambda **k: bt.spoken("speaker-on", dict(base, **k))
    assert sp(speaker_on=True, speaker="JBL Flip: playing") == "Playing on JBL Flip."
    assert sp(speaker="JBL Flip: not connected") == "JBL Flip is paired but not connected. Switch it on and I will play on it."
    assert sp(searching=True, speaker="Searching...").startswith("No speaker paired yet. Looking")
    assert sp() == "I could not switch to a speaker."
    assert bt.spoken("speaker-search", dict(base, searching=True)).startswith("Looking for a Bluetooth speaker")
    assert bt.spoken("speaker-search", base) == "I could not start looking for a speaker."
    assert bt.spoken("pair-stop", base) == "Stopped."
    assert bt.spoken("pair-stop", dict(base, pairing=True)).startswith("Could not stop pairing")
    assert bt.spoken("speaker-stop", base) == "Stopped looking for a speaker."
    assert bt.spoken("status", dict(base, present=False)) == "This Echo's Bluetooth is not available."


async def t_devices():
    bt, _ = rig()
    assert bt.on_device({"name": "Pixel", "on": True}) == "Connected to Pixel."
    assert bt.on_device({"name": "Pixel", "on": False}) == "Disconnected from Pixel."
    assert bt.on_device({"name": "Pixel", "on": "false"}) == "Disconnected from Pixel."
    bt.detach()
    bt.client = types.SimpleNamespace(write_event=None)   # a link that breaks: the background ask fails quietly
    bt.on_device({"name": "X", "on": True})
    await asyncio.sleep(0.05)


async def t_phrases():
    for text, do in CASES.items():
        assert bt_request(text) == do, (text, bt_request(text), do)
    for text in NOT_BT:
        assert bt_request(text) is None, text
    assert quick_task_request("add headphones to my shopping list"), "a task, and tasks are checked first"


TESTS = {k[2:]: v for k, v in globals().items() if k.startswith("t_")}
if __name__ == "__main__":
    bad = 0
    for name in sys.argv[1:] or TESTS:
        try:
            asyncio.run(asyncio.wait_for(TESTS[name](), 10)); print(f"ok   {name}")
        except Exception as e:
            bad += 1; import traceback; traceback.print_exc(); print(f"FAIL {name}: {e!r}")
    print("PASS" if not bad else f"{bad} failed"); sys.exit(1 if bad else 0)
