# Tasks, memory and the Echo speaking up

## Talk about what to do

**One request, one answer** (no live mode): say the wake word ("Echo" on this Echo), then just ask.

| Say | It answers |
|---|---|
| "Add buy milk" / "add call Sam tomorrow at 4" | "Added: call Sam, tomorrow at 4." (a time is a reminder) |
| "Remind me to pay rent on Friday" | a task on Friday ("remind me in 10 minutes" stays a timer) |
| "What's pending" / "what's the status" / "what's on my list" / "what do I have to do today" | today's open tasks, or the next one coming up |
| "What's on for tomorrow" | tomorrow's |
| "I sent the report" / "mark the report done" | "Done. Two left today." If several match, it asks which. |
| "Move the dentist to Friday" / "remove the gym task" | moves it / drops it |

Timers, alarms and music requests are left to their own handlers.

**A conversation about them** (live mode, on your tasks): "plan my day", "let's talk about my tasks", "let's go
through my tasks", "let's talk what to do". It reads today's list and you go through it, one thing at a time, until
"that's all". Any live conversation ("let's talk") can also add and tick off tasks, and so can the dashboard's
**Tasks** tab. "Note: the door code is 4512" keeps a note there.

**Rollover:** a task not done on its day moves to the next one by itself (at midnight, and at start). It shows how
many days it has carried over (↻ 2), and the briefing names those first. Undated tasks stay on today until done.

Meeting action items become tasks too (from the meeting's notes, with the person). Off with `--no-meeting-tasks`.

## The Echo speaks up

| When | What |
|---|---|
| **08:00** (`--briefing-time`) | "Good morning. You have 4 things to do today, 1 carried over from before: …". Nothing due: silent. |
| **A task's time** | "Reminder: call Sam." (up to 15 min late, if the Echo was busy) |
| **21:00** (`--review-time`) | What got done, then it goes through what is left, one at a time: done, move it, or drop it. Silence ends it; what is left rolls over at midnight. |

None of them interrupt: they wait while a meeting records, live mode runs or a request is being answered (the
review also waits for music). Each happens once a day, even across restarts. Off with `--no-briefing`,
`--no-reminders`, `--no-review`.

## Memory: by meaning, and who is linked to what

Besides the facts and conversation summaries it had, the assistant now keeps (in `memory.db`, on this PC):

- **Passages** of everything said, meeting transcripts and notes, facts and tasks, each with an embedding from the local
  model `embeddinggemma` (ollama, `--embed-model`). "When is my sister's party?" finds "Mira's birthday is March 3"
  without a word in common.
- **A graph** of the people, projects, places and things in your life and how they link ("Mira, sister of you", "Sam,
  works on the budget", Sam's open tasks). The local model (`--llm`, gemma4:12b) reads each conversation after it
  ends and each meeting's notes.

When live mode recalls something, it gets what the question names from the graph first, then the passages closest in
meaning, then word matches. Its prompt starts with the people and projects most linked to.

The dashboard's **Memory** tab searches the same way, so you see what it would find. You can open a person to see
their links and tasks, and forget a link, a person or a fact.

Without the embedding model (`ollama pull embeddinggemma`, ~620 MB) it falls back to the graph and words.

## Tests

```
.venv/bin/python tests/test_tasks.py      # days and times, finding by words, rollover on a fake clock
.venv/bin/python tests/test_recall.py     # search by meaning, the graph and its merges, tasks in it, no-model fallback
.venv/bin/python tests/test_planner.py    # briefing, reminders, review, waiting while busy, once a day
.venv/bin/python tests/test_live.py       # the task tools in live mode
.venv/bin/python tests/test_quicktask.py  # one-request tasks: which phrases, one turn with the tools
```
