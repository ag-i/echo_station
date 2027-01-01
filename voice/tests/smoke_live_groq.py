#!/usr/bin/env python3
"""The real services, once each: Groq's model list, a streamed answer with a tool call, Orpheus's voice, speech to
text on that voice, the search-and-brief, a summary.  A few API calls on the key pool; keys are never printed.
Run: .venv/bin/python tests/smoke_live_groq.py"""
import asyncio, os, sys, time, types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
from voice.live import OUT_RATE, TOOLS, resample, system_prompt
from voice.live_groq import GroqServices

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


async def main():
    a = types.SimpleNamespace(
        stt="groq", tts="groq", stt_model="whisper-large-v3-turbo", stt_language="en", tts_model="canopylabs/orpheus-v1-english",
        tts_voice="troy", groq_key=None, groq_key_file=f"{HERE}/.groq_key", groq_keys_file=f"{HERE}/.groq_keys",
        groq_timeout=30.0, voice=f"{HERE}/voices/en_US-amy-medium.onnx", whisper="small.en", device="cpu",
        compute_type="int8", models=f"{HERE}/models", live_llm="auto")
    brain = server.Brain(a)
    svc = GroqServices(brain, a)

    t = time.monotonic(); model = await svc.pick_model(); print(f"model        {model} ({time.monotonic() - t:.2f}s)")

    for question in ("Who won the football match last night?", "Hi! What's a good name for a cat?"):
        t = time.monotonic(); first = None; text, calls = "", []
        msgs = [{"role": "system", "content": system_prompt("Echo", "")}, {"role": "user", "content": question}]
        async for kind, val in svc.llm_stream(msgs, TOOLS):
            first = first or time.monotonic() - t
            if kind == "text": text += val
            else: calls.append(val)
        print(f"llm          {question!r}\n             first token {first:.2f}s, total {time.monotonic() - t:.2f}s"
              f"\n             said {text!r}\n             tools {[(c['name'], c['arguments']) for c in calls]}")

    # the model went straight to the tool: what does it say once told the search runs in the background?
    msgs = [{"role": "system", "content": system_prompt("Echo", "")}, {"role": "user", "content": "Who won the football match last night?"},
            {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "search", "arguments": "{\"query\": \"football match last night winner\"}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "searching in the background; the result will reach you as a message starting with [search result]. Do not wait: say a few words and carry on."}]
    text = ""
    async for kind, val in svc.llm_stream(msgs, TOOLS):
        if kind == "text": text += val
    print(f"round 2      {text!r}")
    t = time.monotonic(); pcm = await svc.speak("Let me check that for you."); dt = time.monotonic() - t
    print(f"tts          {len(pcm) / 2 / OUT_RATE:.2f}s of audio at {OUT_RATE} Hz in {dt:.2f}s")

    t = time.monotonic()
    heard = await svc.transcribe(resample(pcm, OUT_RATE, 16000))
    print(f"stt          {heard!r} ({time.monotonic() - t:.2f}s)")

    t = time.monotonic(); print(f"brief        {await svc.brief('who is the prime minister of canada')!r} ({time.monotonic() - t:.1f}s)")
    t = time.monotonic()
    print("summary      " + repr(await svc.summarise("User: my sister Mira's birthday is on the 3rd of March.\n"
                                                      "Assistant: Got it.\nUser: remind me to buy a gift.\n"
                                                      "Assistant: Sure, I'll remember.")) + f" ({time.monotonic() - t:.2f}s)")


asyncio.run(main())
