#!/usr/bin/env python3
"""A whole conversation on the real services: Orpheus speaks the user's lines, they go into a LiveSession as microphone
audio at real-time pace, Groq hears them, answers, searches, remembers.  No Echo; its audio goes to a list.  About 25
API calls.  Prints each turn with the time from the end of the user's speech to the first sound back.
Run: .venv/bin/python tests/smoke_live_session.py"""
import asyncio, os, sys, tempfile, time, types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
from voice.live import IN_FRAME, OUT_RATE, LiveSession, resample
from voice.live_groq import GroqServices
from memory.facts import Memory

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUIET = bytes(IN_FRAME)


async def main():
    a = types.SimpleNamespace(
        stt="groq", tts="groq", stt_model="whisper-large-v3-turbo", stt_language="en", tts_model="canopylabs/orpheus-v1-english",
        tts_voice="hannah", groq_key=None, groq_key_file=f"{HERE}/.groq_key", groq_keys_file=f"{HERE}/.groq_keys",
        groq_timeout=40.0, voice=f"{HERE}/voices/en_US-amy-medium.onnx", whisper="small.en", device="cpu",
        compute_type="int8", models=f"{HERE}/models", live_llm="auto")
    brain = server.Brain(a)
    svc = GroqServices(brain, a)
    mem = Memory(os.path.join(tempfile.mkdtemp(), "m.db"))
    sent, stopped = [], []

    async def send(b): sent.append((time.monotonic(), b))
    async def stop(): stopped.append(time.monotonic())

    s = LiveSession(svc, mem, send, stop, name="Echo", idle_s=40, mic_wait_s=60)
    task = asyncio.ensure_future(s.run())

    async def feed(pcm):
        for i in range(0, len(pcm) - IN_FRAME + 1, IN_FRAME):
            s.on_mic(pcm[i:i + IN_FRAME]); await asyncio.sleep(0.02)

    async def say(text, listen_s=14):
        pcm16 = resample(await svc.speak(text), OUT_RATE, 16000)
        n0 = len(svc_spoken)
        await feed(pcm16)
        t_end = time.monotonic()
        end = t_end + listen_s
        while time.monotonic() < end and not s._ended.is_set():
            s.on_mic(QUIET); await asyncio.sleep(0.02)
            back = any(t > t_end and any(b) for t, b in sent)
            if back and s._idle() and not s.searches and not s.notes and time.monotonic() - t_end > 2.0:
                break
        first = next((t for t, b in sent if t > t_end and any(b)), None)
        said = " | ".join(svc_spoken[n0:])                   # n0 is taken after the user's own line was spoken
        print(f"\nuser   {text!r}\nassist {said!r}")
        print(f"       first sound {'%.2f s' % (first - t_end) if first else 'never'} after the user stopped "
              f"(of which {0.7:.1f} s is the end-of-speech wait)")

    # record everything speak() is asked to say, to print the assistant's side
    svc_spoken = []
    real_speak = svc.speak
    async def speak(text): svc_spoken.append(text); return await real_speak(text)
    svc.speak = speak

    for _ in range(50): s.on_mic(QUIET); await asyncio.sleep(0.02)          # the room's floor
    await say("Hey, my name is Sam, and my sister Mira's birthday is on the third of March.")
    await say("Who is the prime minister of Canada right now?", 20)
    await say("What was my sister's name again?")
    await say("That's all, thanks.", 12)
    await asyncio.wait_for(task, 20)
    await asyncio.sleep(3)                                                    # the summary, written after the run
    print(f"\nended: {s.reason}; audio-stop sent: {bool(stopped)}")
    print("facts:", mem.facts())
    print("profile for next time:\n" + mem.profile())


asyncio.run(main())
