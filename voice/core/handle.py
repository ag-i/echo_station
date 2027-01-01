"""What happens to one request once the person has stopped speaking: heard, matched to a command or answered, and spoken."""
import asyncio, logging, time

from wyoming.event import Event

from voice.live import live_phrase
from productivity.quicktask import answer as quick_answer, quick_task_request, talk_phrase
from agents.meeting import meeting_phrase

from core import actions
from core.brain import Brain
from core.config import MIN_SPEECH_MS, PLAY_REPLY_RE
from core.reply import send_reply
from core.turn import Turn
from productivity.alarm_ring import alarm_words

log = logging.getLogger("echo")


async def handle(client, brain: Brain, turn: Turn):
    if turn.speech_ms < MIN_SPEECH_MS:          # a beep or a cough, not a request
        log.info("nothing said (%.1fs, %d ms of speech)", turn.seconds(), turn.speech_ms)
        await client.write_event(Event(type="stt-no-text-recognized"))
        return
    t = time.monotonic()
    try:
        words = asyncio.ensure_future(asyncio.to_thread(brain.transcribe, turn))
        if brain.voice and brain.voice.guarding:                # whose voice, while the words are on their way
            v = await asyncio.to_thread(brain.voice.judge, bytes(turn.pcm))
            if not v.mine:
                words.add_done_callback(lambda w: w.cancelled() or w.exception())
                log.info("someone else's voice: not for me")
                await client.write_event(Event(type="stt-no-text-recognized"))
                return
            if v.pcm:                                           # somebody was talking over them: their voice alone
                await asyncio.wait({words})
                words.exception()
                turn.pcm = bytearray(v.pcm)
                words = asyncio.to_thread(brain.transcribe, turn)
        text = await words
    except Exception as e:      # the speech-to-text service said no (2026-12-18: its 401): one lost turn, not a dead server
        log.error("speech to text failed: %s", e)
        brain.event("stt", f"speech recognition failed: {e}")
        await client.write_event(Event(type="stt-no-text-recognized"))
        return
    t_stt = time.monotonic() - t
    if not text:
        log.info("heard %.1fs, no words (stt %.2fs)", turn.seconds(), t_stt)
        await client.write_event(Event(type="stt-no-text-recognized"))
        return
    log.info('heard "%s" (%.1fs audio, %d ms speech, stt %.2fs)', text, turn.seconds(),
             turn.speech_ms, t_stt)
    text = await asyncio.to_thread(brain.fix_heard, text)
    brain.set_state("thinking", last_heard=text)

    said = alarm_words(brain, text)                   # "stop" / "snooze" after a wake word cut the alarm's tone
    if said is not None:
        log.info('alarm: "%s" -> "%s"', text, said)
        await send_reply(client, brain, text, said)
        return

    sreq = brain.phone.screen_request(text) if brain.phone else None
    if sreq:
        # "put him through", "tell him I'm coming", "who is it?" while the assistant is on a call: about that call
        said = await brain.phone.screen_voice(sreq)
        log.info("phone: %r about the call the assistant is on: %s", text, sreq[0])
        if said is None:
            return
        await send_reply(client, brain, text, said)
        return

    status = brain.phone.call_status(text) if brain.phone else None
    if status:
        # "Did you call Arjun?": what came of it, from the calls kept; never a new call (2026-12-09: the question rang him)
        log.info("phone: %r: %s", text, status)
        await send_reply(client, brain, text, status)
        return

    req = brain.phone.request(text) if brain.phone else None
    if req:
        # "Call mom", "dial 90000 12345": its stream continues this run (no transcript event: it would stop the microphone)
        said = await brain.phone.voice(req)
        if said is None:
            return
        await send_reply(client, brain, text, said)
        return

    if brain.meeting and meeting_phrase(text):
        # No transcript event to the Echo: it would stop the microphone, and the recording needs it open (as live mode)
        if await brain.meeting.start():
            return

    if brain.live and brain.live.tasks and talk_phrase(text):
        # "Plan my day", "let's talk what to do": live mode about the to-do list, opening with today's list as it is
        if await brain.live.start(await asyncio.to_thread(brain.live.tasks.greeting), focus="tasks"):
            return

    if brain.live and brain.live.tasks and quick_task_request(text):
        # "Add buy milk tomorrow", "what's pending", "I sent the report": one request, one answer, no live mode
        t = time.monotonic()
        try:
            said = await quick_answer(brain.live.svc, brain.live.tasks, brain.live.mem, text)
        except Exception as e:
            log.error("quick task: %s", e)
            said = "Sorry, I could not get to your list just now."
        log.info('tasks: "%s" -> "%s" (%.1f s)', text, said, time.monotonic() - t)
        await send_reply(client, brain, text, said)
        return

    done = await actions.command(brain, text, actions.FIRST)
    if done and done.kind == "voice" and done.what == "learn" and done.ok:
        if await brain.live.start(None, learn=True):            # as live mode below: no transcript event
            return
    if done:
        await send_reply(client, brain, text, done.words)
        return

    if brain.live and live_phrase(text):
        # No transcript event to the Echo: it would stop the microphone, and live mode needs it open
        if await brain.live.start("Live mode. Go ahead."):
            return

    done = await actions.command(brain, text, actions.THEN)
    if done:
        await send_reply(client, brain, text, done.words)
        return

    # A bare "stop" is the Echo's own: it stops music or a ringing timer (main.c stop_word).
    if text.strip(" .!").lower() in ("stop", "cancel", "never mind", "nevermind"):
        await send_reply(client, brain, text, "")
        return

    t = time.monotonic()
    try:
        reply = await brain.answer(text)
    except Exception as e:                      # the model is down or slow: say so, keep running
        log.error("ollama: %s", e)
        reply = "Sorry, the language model did not answer."
    t_llm = time.monotonic() - t
    m = PLAY_REPLY_RE.match(reply) if brain.a.music else None
    if m:                                       # a song asked for in words the parser missed
        query = m.group(1).strip(" .!?\"'")
        log.info('llm heard a song in "%s": %s (llm %.2fs)', text, query, t_llm)
        await send_reply(client, brain, text, (await actions.try_song(brain, query)).words)
        return
    t = time.monotonic()
    secs = await send_reply(client, brain, text, reply)
    log.info('reply "%s" (llm %.2fs, tts %.2fs, %.1fs of audio)', reply, t_llm,
             time.monotonic() - t, secs)
