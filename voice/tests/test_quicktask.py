#!/usr/bin/env python3
"""productivity/quicktask.py: which requests it takes, and one turn with the tools on a model stand-in.
Run: .venv/bin/python tests/test_quicktask.py"""
import asyncio, json, os, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from memory.facts import Memory
from productivity.quicktask import answer, quick_task_request, talk_phrase
from productivity.tasks import Tasks

TAKES = ["add buy milk tomorrow", "Add call Sam at 4 pm", "what's pending", "what's on my to-do list", "what are my tasks",
         "what's the status", "what's left", "what's on for tomorrow", "what do I have to do today", "remind me to call mom at 6",
         "mark the report done", "I've sent the report", "move the dentist to friday", "remove the gym task",
         "put eggs on my list", "how's my list"]
LEAVES = ["set a timer for ten minutes", "remind me in 10 minutes", "play some music", "add this song to my playlist",
          "what time is it", "volume 5", "what's the weather", "tell me a joke", "stop", "set an alarm for 7"]


class Svc:
    """A model that adds or lists, then reads the tool's answer back"""
    def __init__(self): self.calls = []

    async def llm_stream(self, messages, tools):
        assert {t["function"]["name"] for t in tools} >= {"add_task", "list_tasks", "complete_task"}
        last = messages[-1]
        if last["role"] == "tool":
            yield "text", "OK: " + last["content"].splitlines()[0]
            return
        text = last["content"].lower()
        if text.startswith("add"):
            call = ("add_task", {"text": "Buy milk", "due": "tomorrow"})
        elif "pending" in text:
            call = ("list_tasks", {"which": "today"})
        elif "done" in text:
            call = ("complete_task", {"which": "report"})
        else:
            yield "text", "Hello."; return
        self.calls.append(call)
        yield "tool", {"id": "c1", "name": call[0], "arguments": json.dumps(call[1])}


async def main():
    for s in TAKES:
        assert quick_task_request(s), s
    for s in LEAVES:
        assert not quick_task_request(s), s
    assert talk_phrase("plan my day") and talk_phrase("let's talk about my tasks") and talk_phrase("let's go through my tasks")
    assert not talk_phrase("what's pending") and not talk_phrase("add milk")
    print("ok   phrases: task requests taken, timers, alarms, music and chat left alone; conversations go to live mode")

    d = tempfile.mkdtemp()
    try:
        mem = Memory(os.path.join(d, "m.db")); tasks = Tasks(mem); svc = Svc()
        said = await answer(svc, tasks, mem, "add buy milk tomorrow")
        assert said.startswith("OK: added: [1] Buy milk, tomorrow") and tasks.get(1)["due_date"], said
        tasks.add("Send the report")
        said = await answer(svc, tasks, mem, "what's pending")
        assert said == "OK: [2] Send the report", said
        said = await answer(svc, tasks, mem, "mark the report done")
        assert said.startswith("OK: done: Send the report") and tasks.get(2)["status"] == "done", said
        assert await answer(svc, tasks, mem, "hi there") == "Hello."
        print("ok   one turn: add, list, done through the tools, the model's words back")
        print("PASS")
    finally:
        shutil.rmtree(d, ignore_errors=True)

asyncio.run(main())
