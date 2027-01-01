"""The to-do list in one request: "Hey Jarvis, add buy milk tomorrow", "what's on my list", "I sent the report",
"what's the status": answered at once, as a timer or a song is, without live mode.

The words go to the live model (Groq, as live mode) with only the task tools, up to ROUNDS tool rounds, and its last
words are the spoken reply.  Asking to go through them ("plan my day", "let's talk about my tasks") still starts
live mode (live.TASK_RE): that is a conversation, this is one turn.
"""
import json
import logging
import re
from datetime import datetime

from voice.live import TASK_TOOLS
from productivity.tasks import run_tool

log = logging.getLogger("echo.quicktask")

ROUNDS = 3

# Asked about or for the to-do list.  Timers and alarms are not tasks (productivity/timers.py's own), nor is "remind me in 10
# minutes" (a timer); "remind me to call Sam at 4" is a task with a reminder
QUICK_RE = re.compile(
    r"\b(?:tasks?|to-?dos?|to do list|my list|pending|agenda|errands?)\b"
    r"|\bremind me to\b"
    r"|\b(?:add|put|note down|write down)\b.{1,80}\b(?:to|on) (?:my|the) (?:list|tasks?|to-?do|to do list)\b"
    r"|^\W*(?:add|new task)\b"
    r"|\b(?:mark|tick|cross|check)\b.{1,60}\b(?:done|off|complete|completed|finished)\b"
    r"|\bi(?:'ve| have)? (?:done|finished|completed|sent|called|paid|bought|booked|submitted)\b"
    r"|\b(?:what(?:'?s| is| are)?|how(?:'?s| is)) (?:the |my )?(?:status|plan|left|on (?:for )?(?:today|tomorrow))\b"
    r"|\bwhat (?:do|should|must) i (?:do|have)\b|\bwhat do i need to do\b|\bwhat have i got\b"
    r"|\b(?:move|push|postpone|reschedule)\b.{1,60}\b(?:to|till|until) (?:tomorrow|today|next|mon|tue|wed|thu|fri|sat|sun|\d)"
    r"|\b(?:drop|remove|delete|cancel)\b.{1,60}\b(?:task|from (?:my|the) list)\b",
    re.I)
NOT_RE = re.compile(r"\b(?:timer|alarm|wake me|remind me in|songs?|music|playlist|volume|play)\b", re.I)
# A conversation about them, not one request: live mode (focus "tasks")
TALK_RE = re.compile(r"\b(?:let'?s (?:talk|go) (?:about |through )?(?:what to do|(?:my |the )?tasks|my to-?do|the plan|my day)|"
                     r"plan (?:my|the) day|go through (?:my |the )?(?:tasks|to-?dos?|list)|task mode|daily (?:plan|review))\b", re.I)


def talk_phrase(text: str) -> bool:
    return bool(text) and len(text.split()) <= 12 and bool(TALK_RE.search(text))


def quick_task_request(text: str) -> bool:
    return bool(text) and len(text.split()) <= 30 and bool(QUICK_RE.search(text)) and not NOT_RE.search(text)


def prompt(tasks) -> str:
    now = datetime.now().strftime("%A %d %B %Y, %H:%M")
    up = tasks.upcoming(7)
    soon = ("\nComing up this week:\n" + "\n".join(tasks.line(t) for t in up[:10])) if up else ""
    return ("You manage the user's to-do list, from one spoken request through a speaker. Use the tools to do what "
            "they ask: add, list, mark done, move, drop. Then answer in one or two short sentences of plain spoken "
            "English: no lists, markdown or ids.\n"
            "After an add or a change, confirm it in a few words with its day and time, e.g. 'Added: call Sam, "
            "tomorrow at 4.' or 'Done. Two left today.' For what is pending or the status, say today's open tasks "
            "(at most five, then how many more); if nothing is open today, say so and name the next one coming up. "
            "If a tool says several tasks match, name them and ask which, in one sentence. If the request is not "
            "about tasks, answer it briefly anyway.\n"
            f"Right now it is {now}. Dates for the tools: YYYY-MM-DD or today, tomorrow, friday.\n" + tasks.profile() + soon)


async def answer(svc, tasks, mem, text: str) -> str:
    """What to say back, the tools done along the way"""
    hist = [{"role": "system", "content": prompt(tasks)}, {"role": "user", "content": text}]
    said = ""
    for _ in range(ROUNDS):
        calls, words = [], []
        async for kind, val in svc.llm_stream(hist, TASK_TOOLS):
            if kind == "text":
                words.append(val)
            elif kind == "tool":
                calls.append(val)
        said = "".join(words).strip()
        if not calls:
            break
        results = []
        for c in calls:
            try:
                args = json.loads(c["arguments"] or "{}")
                results.append(run_tool(tasks, mem, c["name"], args))
            except Exception as e:
                results.append(f"error: {e}")
            log.info("quick task: %s %s -> %s", c["name"], c["arguments"], results[-1].splitlines()[0][:80])
        hist.append({"role": "assistant", "content": said or None, "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
            for c in calls]})
        hist.extend({"role": "tool", "tool_call_id": c["id"], "content": r} for c, r in zip(calls, results))
    return said or "Done."
