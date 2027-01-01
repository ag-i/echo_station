# Phone calls (Asterisk, the carrier)

The Echo as a handset: places calls by voice ("Echo, call mom"), makes calls for you ("call Rahul and tell him ...",
section 3), and answers your calls for you (section 3b): the assistant finds out who is calling and why and takes a
message, and when it cannot wait it asks you on the Echo (the intercom) and puts the call through if you want it.  With
`--phone-screen off` the Echo rings instead, and the action button or your voice answers.  Code: `communication/phone/`;
tests: `tests/test_phone.py`, `tests/test_phone_ai.py`, `tests/test_phone_screen.py`.

```
the carrier <-> Asterisk (PJSIP, on uplink) <-> AudioSocket (tcp, 8 kHz) <-> server.py (phone.py) <-> Echo (Wyoming, 16 kHz)
                                      \-- AMI (tcp 5038): calls out, the caller's number
```

The audio rides the Echo's held-open Wyoming stream, as live mode and meeting mode do, so the Echo needs `-D` in its
`ARGS` ([LIVE.md](LIVE.md), "Set up the Echo once").  One call at a time; not while live mode or a recording runs
(an incoming call then gets a hang-up).

Two things about the Echo that the code works around (found on the first real calls, 2026-11-27):

- **The microphone flows only inside a run** (a wake word, the button, or a `run-pipeline` from here).  A call that
  arrives while the Echo is idle first sends `run-pipeline` and opens its stream when the run begins; a call placed by
  voice is already inside one.  Without this the stream opens with no microphone and the call is cut after 4 s
  (`no-mic`).
- **The action button is a barge-in**: pressed while the Echo speaks, hassmic drops everything sent to it up to the next
  `audio-stop`, then begins a run of its own.  So answering with the button sends `audio-stop`, waits for that run (asks
  for one if it does not come within 2 s) and opens the call's stream again: a short gap after the press.  Answering by
  voice or by `POST /phone/answer` does not flush, so it needs none of this.

## 1. Switch it on

`server.py` takes (`start-all.sh` passes the same to it):

| Flag | What |
|---|---|
| `--phone-listen HOST:PORT` | where Asterisk's AudioSocket connects.  **Off when empty.**  Bind it to the one address Asterisk reaches this PC on, not 0.0.0.0 |
| `--phone-allow IP,IP` | only these may connect (put uplink's address here) |
| `--phone-advertise HOST:PORT` | the address Asterisk is told to connect to for calls out (default: `--phone-listen`; set it if that is 0.0.0.0 or behind NAT) |
| `--phone-ami HOST[:PORT]`, `--phone-ami-user`, `--phone-ami-secret-file` (or env `PHONE_AMI_SECRET`) | the manager interface: needed for calls out, and to learn who is calling |
| `--phone-dial` | the channel, `{number}` as E.164: default `PJSIP/trunk-endpoint/sip:{number}@sip.example.net` |
| `--phone-callerid` | e.g. `"Echo <+911140000001>"` |
| `--phone-mic-target` (-20), `--phone-mic-max-db` (45) | the microphone boost for the caller, below.  **Locked at these values in `phone.args`** |
| `--phone-screen all\|unknown\|off` | who the assistant answers for you (section 3b): every call (**all**, the default), numbers that are no contact (unknown: contacts ring the Echo), or nobody (off: the Echo rings).  Needs live mode's speech services; without them the Echo rings |
| `--phone-no-intercom` | the assistant never asks you on the Echo about a call it is on: it takes a message instead |
| `--smart-turn PATH\|off` | the turn-taking model (section 3c), default `models/smart-turn-v3.2-cpu.onnx`; `off`: a person's turn ends after a fixed 600 ms of quiet |
| `--phone-stt-chunks on\|off` | send the person's speech to speech-to-text in pieces at their pauses while they talk (section 3c); default on |
| `--phone-stt-readings two\|one` | each piece asked twice at once (the API's own language guess and English) and the reading that makes sense kept (section 3c, "Two readings"); default two |
| `--cloud` | (not a phone flag) the assistant's calls and live mode think on Groq, Groq is the speech-to-text fallback, and ElevenLabs may voice calls.  **Off by default**: everything thinks on Ollama (`--llm`, gemma4:12b) |
| `--phone-auto-answer` | an incoming call is answered at once: the Echo does not ring, nobody presses anything (off; only with `--phone-screen off`) |
| `--phone-limit-s N` | hang up N seconds after a call connects, in or out (0: none) |
| `--phone-owner` (Alex Morgan), `--phone-alias` (Lex), `--phone-ai-max-per-day` (20), `--phone-ai-ttl-h` (48), `--phone-ai-max-s` (240) | the assistant's own calls, section 3 |
| `--phone-country` (91), `--phone-ring-s` (30), `--phone-max-min` (120), `--phone-contacts` | |

The flags the running server uses are in `phone.args` (read by `start-all.sh` together with `.phone_ami_secret`; one
line, no quotes: a value with spaces would split).  Change it, then `./start-all.sh restart voice`.

Contacts, for "call mom": `phone_contacts.json` beside `server.py`, `{"mom": "90000 12345", "office": "+911234567890"}`.
Read at start, and written by the dashboard's Calls tab (add, change, delete: the voice knows at once, no restart).

## 2. Asterisk (on uplink)

`manager.conf`: a user for this PC only, and nothing but what it needs.

```ini
[echo]
secret = <a new secret: keep it in a file, mode 600, and give that to --phone-ami-secret-file>
deny = 0.0.0.0/0.0.0.0
permit = <this PC's address>/255.255.255.255
read = call,user                  ; "user": the dialplan's UserEvent, how an unanswered call is announced
write = call,originate
```

`extensions.conf`: replace the hello-world in `from-trunk`.  the carrier sends the DID with or without a `+`:

```ini
[from-trunk]
exten => _X.,1,Gosub(echo-in,s,1)
exten => _+X.,1,Gosub(echo-in,s,1)

[echo-in]
; The caller is NOT answered here: the carrier plays its own ringback while the Echo rings, and the call is answered (and
; billed as connected) only once it is picked up on the Echo.
exten => s,1,Set(U=${UUID()})
 same => n,Set(PAI=${FILTER(+0-9,${CUT(CUT(CUT(PJSIP_HEADER(read,P-Asserted-Identity),<,2),@,1),:,2)})})
 same => n,Set(FRM=${FILTER(+0-9,${CUT(CUT(CUT(PJSIP_HEADER(read,From),<,2),@,1),:,2)})})
 same => n,Set(GLOBAL(CID_${U})=${IF($["${PAI}" != ""]?${PAI}:${IF($["${FRM}" != ""]?${FRM}:${CALLERID(num)})})})
 same => n,Set(GLOBAL(CNM_${U})=${CALLERID(name)})         ; the network's calling name (CNAP), when it sends one
 same => n,Set(GLOBAL(ANS_${U})=)
 same => n,Ringing()                                       ; 180: ringing, not answered
 same => n,UserEvent(EchoIncoming,Uuid: ${U})              ; phone.py hears it over AMI and rings the Echo
 same => n,Set(N=0)
 same => n,While($[${N} < 300 & "${GLOBAL(ANS_${U})}" = ""])   ; up to 30 s for the Echo to be picked up (or turned away)
 same => n,Wait(0.1)
 same => n,Set(N=$[${N} + 1])
 same => n,EndWhile()
 same => n,GotoIf($["${GLOBAL(ANS_${U})}" = "1"]?go)
 same => n,Hangup(21)                                      ; declined, missed or the Echo is busy: 603 Decline
 same => n(go),Answer()
 same => n,AudioSocket(${U},<this PC>:4010)
 same => n,Hangup()

exten => h,1,UserEvent(EchoEnded,Uuid: ${U})              ; the caller hung up (also tells phone.py to stop ringing)
 same => n,Set(GLOBAL(CID_${U})=)
 same => n,Set(GLOBAL(CNM_${U})=)
 same => n,Set(GLOBAL(ANS_${U})=)
```

The caller's number comes from the P-Asserted-Identity, else the From user, else `CALLERID(num)` (adjust the header
parsing to the INVITE: `pjsip set logger on`).  The endpoint needs `trust_id_inbound = yes` to take the network's caller
id, and no `callerid=` of its own that replaces it: on 2026-11-27 every call arrived as the number's own DID, so no
contact could match.  A caller whose number is no contact is announced by the network's name when it sends one
(CNAP, `CALLERID(name)`, shown in capitals as a name), else as "an unknown number"; a number equal to `--phone-callerid`
is not taken for the caller's.

How an incoming call goes: the dialplan rings the caller (`Ringing()`), tells phone.py with `UserEvent(EchoIncoming)`, and
waits.  phone.py rings the Echo.  Picked up: it sets the global `ANS_<uuid>` to 1 over AMI (`Setvar`), the dialplan
answers and runs AudioSocket, which connects back with the same uuid.  Declined, missed, busy: `ANS_<uuid>` = 0, the
dialplan hangs up with cause 21.  The caller hanging up first sends `EchoEnded`, which stops the ringing.  Nobody is
billed for a call that was never answered.  (The first version answered first, so a declined call still counted as
answered and the caller heard silence; a dialplan of that kind still works with phone.py, it just does that.)  Needs
`read = call,user` for the AMI user; phone.py keeps one AMI connection open for the events and says
`phone: AMI events on` when it has it.  An open AMI session keeps the permissions it logged in with: after changing the
user's `read`, restart the voice server (`./start-all.sh restart voice`), or no event arrives and the caller is turned
away after 30 s without the Echo ringing.

Calls out use no dialplan: the Originate names
`Application=AudioSocket`, which starts when the callee answers.

Network: uplink must reach `<this PC>:4010`, and this PC must reach `192.168.10.1:5038` (AMI's ACL, `permit` above, and
the nft rule on uplink: it currently lets only tuxstation in).

## 3. The assistant calls for you

After the wake word: "call Rahul and tell him I will be late", "make a call to mom and say happy birthday", "phone Dr Rao
and ask him if he is free tomorrow".  The Echo says "Okay, calling Rahul now. I'll tell you what they say."; the
Echo itself is **not** used for the call (it stays yours: music, timers, anything), the assistant does the talking
(`agents/callagent/`, with live mode's services: the model is `--llm` on Ollama (gemma4:12b, thinking off), speech to
text is `--stt`, the voice `--tts`; no public AI API unless `--cloud`, 2026-12-09):

1. When they pick up it greets them by first name and asks if they are free for two minutes.
2. **Whatever they answer, the message is given** (`classify.before_message`): the people called are your saved
   contacts, so the assistant trusts that the person who answered is them and never asks them to confirm it, and on a
   phone people answer anything ("Yes baby.", "Haan bolo", "Kaun?", "What, me, Daddy?" on a bad line).  The code itself
   says "This is Echo, AI calling assistant, calling for Alex." (never "Lex": callers may say it, the assistant does
   not; 2026-12-09), gives the message in the model's wording (second person, every fact as you said it, your typing
   mistakes mended: "wroking jet ... togather" is said as "working yet ... together"; checked against your words, close
   spellings counting: a wording that drops them is replaced by your own words), then asks if they want to pass
   anything back.  The exceptions: a plain "hello?" is asked
   again once; "hold on" / "one second" waits for their next words; "stop calling me" or an outright "wrong number" goes
   to the model, which may end the call; **busy** ("I'm driving", "call me later", "no") gets the message in short and a
   goodbye ("No problem, I'll be quick. ...") — unless you asked for answers ("ask him if ..."), then it asks when to
   call back and ends as busy.  The message is never left to the model's judgement: the model cannot end a call as
   delivered before it was said, nor end it early without the person's words for a reason (2026-11-27: it answered
   "Yes." with a goodbye).
3. It listens, answers in one or two short sentences (it works out what loose or garbled words most likely mean
   instead of saying it does not understand).  **Their reply is said back to them before the goodbye** ("So you're leaving
   now, then parking the car and coming, right?"), so a word the phone line or the speech-to-text garbled can be put
   right (a garbled word was once reported as heard).  Then it thanks them, says goodbye
   and hangs up.  "Are you still there?" comes 12 s after it stopped talking (it came the moment a long message ended).  **The call is not cut before the
   message is given**: if nobody talks it asks "are you still there?", then says the message anyway ("In case you can
   hear me: ...") before its goodbye; at the time limit it gives the message in short first.  A refusal or a voicemail
   ends it (nothing is left on a machine).  If they say it is urgent or want to talk to you, the intercom asks you
   (section 3b).
4. Its voice is a woman's (Kokoro `af_nicole(1)+af_aoede(1)`), and it speaks as one, in English only.
5. **You are told on the Echo** how it went: "I delivered your message to Rahul. They said: he will bring the files.",
   "Rahul was busy ...", "Rahul didn't pick up. I'll deliver your message if they call back."  (An Echo that is offline
   hears it when it is back.)

**Not picked up** (or busy, voicemail): the message is kept for 48 h (`--phone-ai-ttl-h`).  When that number calls back,
the assistant answers (the Echo does not ring), says "Hello Arjun, thanks for calling back! This is Echo, AI calling
assistant, calling for Alex." and gives the message straight away (not "are you free?" first: they called); if they ask to talk to you, the intercom asks you; you are told how that went.  Matching is by the last ten digits.  Nothing is called without
your request: no retries by itself; "Call again" in the dashboard tries a waiting message once more (at least a minute
apart, five tries at most).

It is honest about being an AI whenever asked, never claims to be human, invents nothing, makes no promises or
agreements for you and passes questions on to you; it hangs up after 4 minutes (`--phone-ai-max-s`), after 12 s of
silence, and on a refusal.  At most 20 calls a day (`--phone-ai-max-per-day`).  Names: `--phone-owner` (Alex
Morgan), `--phone-alias` (Lex); the assistant's own name is `--live-name` (Echo).

**Logs**: the dashboard's Calls tab (below).  Each call that rang is a row; the assistant's are highlighted with an "AI"
pill, the message in quotes, what they said and how it ended.  **Details** has the whole story: what you asked, how it
went, what they said, what you were told, the tries, and the **conversation line by line** (the assistant's and theirs,
with times).  Only text is kept, never audio; the person is told it is an AI, but tell people who matter that calls may
be logged.

Needs a speech language the services handle: it speaks English (and understands Hindi and Hinglish answers as well
as the speech to text does).

## 3b. The assistant answers for you, and the intercom

With `--phone-screen all` (the default) **every call to your number is answered by the assistant**, not rung on the
Echo; with `unknown`, only numbers that are no contact.  The Echo stays yours meanwhile (music, timers, anything).

```
caller -> Asterisk -> the assistant: "Hello Rahul! This is Echo, AI calling assistant. How can I help you?"   (a number
                      nobody knows: "Hello! This is Echo, ...").  Your name only if they ask about you or whom it works
                      for: Alex (or Al); "Lex", "L Ex" from the caller mean you too.  Its own lines say "him".
          ordinary  -> it takes the message, says it back, "anything else?", goodbye; then you hear on the Echo:
                       "Rahul called. The meeting moved to six."
          urgent    -> "Please hold on, let me check if he's available."  The caller holds ("Thanks for holding, I'm still
                       checking" every 14 s) and the Echo opens a duplex stream to you: a chime, then
                       "Alex, sorry to disturb you. An urgent call from Rahul. <why>. Should I put them through, or give
                       them a message?"
```

What counts as urgent: the model decides (an emergency, someone hurt or ill, a deadline, "it's urgent", or a contact
who insists on talking to you), and some words do not wait for it: "emergency", "accident", "hospital", "ambulance",
"police", "urgent", "immediately", "help me", "zaroori", "jaldi"... put the caller on hold at once.  Someone who is not a
contact is put to you only when it is urgent in their own words; sales calls are turned away.  When someone is in
danger the caller is also told to call 112.

**Your answer on the intercom** (just speak, no wake word needed; it listens 12 s, asks once more, then gives up):

| You say | What happens |
|---|---|
| "put him through", "yes", "I'll talk", "connect", or **the action button** | the assistant says "I'm putting you through to Alex now" and leaves the line; the call is on the Echo, as any call (button or "<wake word>, hang up" ends it) |
| "tell him I'll call back in ten minutes" (also "give him a message" ... "what should I tell them?") | it says on the line "Alex says he'll call you back in ten minutes. Would you like to pass anything back?" in your words; the Echo says "Okay, I'll tell them." and lets go |
| "no", "not now", "I'm busy", "take a message" | the caller hears that you can't come to the phone; a message is taken |
| "who is it?", "what does he want?" | the Echo answers from what the caller said, and asks again |
| nothing | the caller hears that you could not be reached (and to call 112 if someone is in danger); a message is taken, and you are told afterwards that it was urgent |

You are asked once per call.  The intercom needs the Echo free (not in a meeting recording or live mode; a request of
yours in progress is waited for, up to 8 s) and `-D` (duplex), as calls do.  It pauses the music and resumes it when it
lets go.  If the caller hangs up meanwhile the Echo says so.

**While the assistant is on a call, you can also say to the Echo** (wake word first, as any request): "who is
calling?", "tell him I'm on my way", "put him through" / "take the call" (on the Echo at once, in that same request), "I'm
busy" / "take a message", "hang up".  These are only about the call: with no call going they are ordinary requests.

Each answered call is a row in the Calls tab (the "AI" pill, "answered by the assistant"); **Details** has the
conversation line by line, with the intercom's moments in italics (on hold, what you said).  Statuses: Assistant on the
line, Answered by the assistant, Put through to you.  Tests: `tests/test_phone_screen.py` (the whole flows on a fake
Asterisk and a fake Echo: a message, an emergency put through, your message passed on, no answer, what you say to the
Echo, the caller hanging up, a run of the Echo's own), `tests/test_callagent.py` (the agent alone).

**English only** (2026-12-09): on every call the assistant speaks English and only English. The person may speak
Hindi, Hinglish or any language and is understood, but every reply is English, even if they ask for Hindi ("I'm sorry,
I can only speak in English. How can I help you?"). A sentence the model writes in another script (Devanagari, Urdu) is
not said (`respond.english`); if that was all it had, it asks "Sorry, could you say that once more?".

## 3c. Turn-taking on a call: when the person has finished, being talked over

`voice/turns.py` and `voice/smart_turn.py` (2026-12-09, "add Smart Turn, interruptible, send small chunks for speech to
text").  Measured that day: the speech-to-text API at 172.16.99.200:8899 (a proxy to Wispr Flow's cloud) costs about
1.5 s per request whatever its length, plus about 0.1 s per second of speech; the old fixed 600 ms of quiet came first.

- **When the turn ends: Smart Turn v3.2** (pipecat-ai/smart-turn-v3, BSD-2, 8.7 MB int8 ONNX, about 50 ms a check on this
  PC's CPU, 23 languages with Hindi).  At the first 200 ms of quiet it is asked, from the sound of the whole turn, whether
  the person sounds finished.  Yes (≥ 0.4): the turn ends there.  No ("I want to talk to... umm"): asked again at 600 ms,
  and the turn ends after 1 s of quiet at most (first 0.5 / 1.6 s: on the first real calls the model scored finished
  phone questions 0.11-0.52, and the wait made replies slow).  The features are Whisper's log-mel spectrogram in numpy, held to
  transformers' own by `tests/test_turns.py`.
- **Speech-to-text in pieces**: at every pause the speech since the last piece (0.9 s of it at least) is sent at once,
  while the person goes on talking; the turn's words are its pieces' words in order.  When the turn ends only its last
  piece is outstanding, so a long turn costs no more than a short one.
- **Talked over**: when the person starts speaking while the assistant talks (or while it is working out an answer), its
  voice is **held** at once.  After 500 ms of their speech what it was saying is dropped and they are answered.  Shorter:
  it carries on where it stopped, and once the words are in, a backchannel ("mm-hmm", "okay", "haan ji", "accha") is not
  answered while a short "no" / "wait" stops it then.  It never starts an answer while they are talking.
- **A pause between sentences** ("Hi, this is Rahul. ... I wanted to talk to Alex..."): Smart Turn may end the turn at
  the first full stop.  If they are already talking again when its words come back, it is not answered on its own: the
  next turn's answer covers both (and if that turns out to be no words, the first is answered then).
- A rehearsal on the real services (a synthetic caller through an 8 kHz line, 2026-12-09): the words back 1.4–2.0 s after
  the person stopped, the first spoken words 2.4–3.1 s after (against about 3.3 s and more before, with Groq's model).
  What is left is mostly the speech-to-text API's fixed cost.
- `server.log` shows each turn: `turn: smart turn 0.97 after 200 ms of quiet (2.1 s of speech)`, `callagent: heard "..."
  (1.5 s after they stopped: model, smart turn 0.97, 1 piece)`, `callagent: first words 2.7 s after they stopped`,
  `callagent: barge-in, 3.1 s of speech dropped`, `callagent: "Okay." over us: a backchannel, going on`.
- **The line's audio** (2026-12-09): the 8 kHz call audio is converted to 16 kHz (for the assistant and Smart Turn) and
  the voice from 24 kHz to 8 kHz through real low-pass filters whose state carries across the 20 ms frames
  (`communication/phone/audio.Rate`); before, each frame was stretched on its own (a step 50 times a second, about
  -19 dB of artefacts) and the voice was cut down by averaging (its top end folded back as hiss, -14 dB); now -75 dB.
- **Speech to text** (tested 2026-12-09 on phone-quality clips): the Wispr proxy rewrites what it hears into tidy
  dictation ("Ohhh, I said" came back "I would like to say") and is poor at Hindi (Urdu or Thai script, "Haan bolo" as
  "Han boiler").  gemma4:12b can transcribe audio through Ollama (`images`: a WAV) in about 1 s, word for word on full
  sentences, but it made up words for silence ("Hello, how are you?") and for "Yes." ("हाँ, मैं समझ सकती हूँ"), so it
  is not used.  A local Whisper large-v3-turbo (tried on recorded call pieces, on this PC's CPU) got
  his English right but looped or wrote nonsense on his Hindi, and took
  seconds per piece: no better.
- **Two readings of each piece** (2026-12-09, `agents/callagent/readings.py`, `--phone-stt-readings two`): Wispr, left
  to guess the language, could write Indian English as Hindi that sounds alike; told the speech is English, it
  wrote Hindi as nonsense.  So each piece is sent twice at
  once (no extra wait), with no language and with `en`; rules keep the right one where they can tell (Devanagari,
  accented letters or "40.344" in the English reading mean it was Hindi), and otherwise gemma4 picks, given what the
  assistant had just said (about 0.2 s).  Both readings go in `recording-metadata.jsonl` (`text`, `en`).
- **Talked over the message**: what of it went out is known (the playout counts the sentences sent).  If they cut in
  before the request itself was heard ("Alex says if you are fr-"), it is not counted as given and is said again once
  they stop ("As I was saying: ...").  A call they hang up after hearing it is reported as delivered, with what they
  said summed up in English by gemma4 (never their words run together in Hindi script for the Echo to read out).
- **A "no" to the read-back** ("नहीं, that is right.") is not a yes: the call is not ended on it, and they are asked
  once more what to pass on.
- **"Did you call Arjun?"** to the Echo is answered from the calls kept ("Yes, at 10:38 PM. I delivered ..."); it used
  to match "call Arjun" and ring him.  Every try's transcript is kept on the dashboard (a call back no longer writes
  over the first), and each line the assistant says is in `server.log`.
- gemma4 sometimes says "I'll get Alex for you" without calling the intercom (one answer in four in a test): on a call
  answered for you the intercom is then started for it (`FETCH_RE`), so the caller does not hold for nothing.

## 4. Using it

| | |
|---|---|
| Incoming | the assistant answers (section 3b).  With `--phone-screen off` (or a contact with `unknown`): the Echo rings and says "Call from <name or digits>".  The action button, or the wake word then "answer", picks up; the wake word then "decline" (or 30 s) hangs up and says "Missed call from ...".  With `--phone-auto-answer` it does not ring: it connects at once |
| In a call | the action button, or the wake word then "hang up", ends it |
| Out | After the wake word: "call mom", "make a call to admin", "can you call Dr Rao", "dial 90000 12345", "phone nine zero zero zero ...".  The contact is matched by name, by a name inside the words ("my mom now") or nearly (speech to text hears names badly); a clear "make a call to X" with no such contact is answered with "I don't have X in your contacts".  A number that is not 10 digits (or +country) is refused: no 100 or 112 from here |
| API | `POST 127.0.0.1:4302/phone/call {"to": "mom"|"90000 12345"}`, `/phone/answer`, `/phone/hangup`, `GET /phone` |
| Dashboard | the **Calls** tab ([DASHBOARD.md](DASHBOARD.md)): the call now with Answer / Hang up, a dial box, **Ask the assistant to call** (who and what to tell them), **Messages waiting**, contacts (add, edit, delete: the same `phone_contacts.json` as above) and the call history (who, how long, how it ended; call back, save a number; the assistant's calls highlighted, with Details) |
| History | each call is also a `phone` event in the dashboard's History tab, and a row in `history.db`'s `calls` table (what the Calls tab lists) |

The ring is green while a call is up (`integrations/ring.py`, layer `phone`).  Music pauses for the call (not resumed
after it); the intercom resumes it when it lets go without putting a call through.

### The Echo's voice for the caller (locked: -20 dBFS target, 45 dB at most)

During a held stream hassmic keeps its microphone gain where the wake sound left it (main.c `mic_gain.hold`), so a call
hears you very quietly: on 2026-11-27 the Echo's microphone gave the caller a voice at about -60 dBFS (rms 30-40) over
a room at -77 dBFS.  `phone.Agc` lifts it on the way to Asterisk:

- speech (over 4x the room's level, found as the quietest of what comes) is brought towards the target, at once down
  and slowly up (4 % a chunk), at most 45 dB; the room's level is not raised in the gaps (turned down 10 dB, opening at once);
- a soft limiter keeps peaks inside 16 bits; each call starts at 0 dB.

While a call is up the log says every 2 s: `phone: mic peak -41 dBFS (rms ...), room -77 dBFS, gain 38.2 dB`.  Gain
at its 45 dB limit with a peak still far under -20 dBFS means the voice is too quiet for software to mend: raise the Echo's
`Mic level` setting (settings page, -35 to -15 dBFS) or speak closer.  Hiss between words: lower `--phone-mic-max-db`.
Test: `tests/test_phone.py` ("the microphone's gain").  The assistant's own calls: `tests/test_callagent.py` (the
agent on fake services), `tests/test_phone_ai.py` (the whole flows on a fake Asterisk: delivered, not answered, call
back).

## 5. Limits

- Tried on a real inbound call (2026-11-27): rings, answered by the button, audio both ways.  Calls out are tested only
  against `tests/test_phone.py`'s Asterisk and AMI so far.  Trouble: `pjsip set logger on`, `core set verbose 5` and
  `server.log` (every call logs `phone: ...`, with the audio counted at its end).
- Answering for you and the intercom worked on real calls on 2026-12-09 (an urgent caller held, the user asked on the
  Echo and put through).  The first incoming call that day was dropped at once: the dialplan's
  `AudioSocket(${U},<this PC>:4010)` (section 2) must name this PC (172.16.99.130).
- The turn-taking of section 3c (Smart Turn, pieces, being talked over) and gemma4 on calls have run on stand-ins and on
  a rehearsal with a synthetic caller and the first real calls.  Its thresholds (200 ms, 0.4, 1 s, 500 ms) are guesses for a
  phone line: `server.log`'s `turn:` and `callagent:` lines are what to tune them from.
- The caller id has come through as the number's own DID (+911140000001) for a call from another phone: the Echo then
  says that.  Check `CALLERID(num)` / the PAI header on uplink.
- The Echo's own echo canceller is all there is against the caller hearing themselves; a loud speaker or a hard room
  will echo.  Turn the Echo's volume down for a call first if so.
- A wake word said by the caller's voice from the speaker can start a command: only "answer", "decline" and "hang up"
  do anything, and only in as many as six words.
- The AMI secret and AudioSocket port are the whole security: anyone who reaches the port can ring the Echo, so keep
  `--phone-allow` set.
