"""Speaking on the Echo: a plain sentence, or a transcript and the reply with its audio."""
import asyncio, logging

from wyoming.asr import Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop

from core.brain import Brain

log = logging.getLogger("echo")


async def speak_plain(client, brain: Brain, words: str):
    """Words on the Echo without a request and without announce()'s beeps (the Echo's own chime came already)"""
    try:
        rate, pcm = await asyncio.to_thread(brain.speak, words)
        await client.write_event(AudioStart(rate=rate, width=2, channels=1).event())
        for i in range(0, len(pcm), 2048):
            await client.write_event(AudioChunk(rate=rate, width=2, channels=1, audio=pcm[i:i + 2048]).event())
        await client.write_event(AudioStop().event())
    except Exception as e:
        log.warning("could not say %r: %s", words, e)


async def send_reply(client, brain: Brain, text: str, reply: str):
    """What Home Assistant sends back: the transcript, then the spoken answer."""
    await client.write_event(Transcript(text=text).event())
    rate, pcm = brain.speak(reply) if reply else (22050, b"\0" * 4410)   # 100 ms, so the run ends
    brain.set_state("speaking", idle_after=len(pcm) / (rate * 2) + 0.5, last_reply=reply or brain.status["last_reply"])
    if text or reply:
        brain.event("request", text or "(the action button)", reply=reply)
    await client.write_event(AudioStart(rate=rate, width=2, channels=1).event())
    for i in range(0, len(pcm), 2048):
        await client.write_event(AudioChunk(rate=rate, width=2, channels=1,
                                            audio=pcm[i:i + 2048]).event())
    await client.write_event(AudioStop().event())
    return len(pcm) / (rate * 2)
