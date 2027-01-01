"""Phone calls on the Echo: Asterisk's AudioSocket on one side, the Echo's held-open Wyoming stream on the other.

    the carrier <-> Asterisk (PJSIP) <-> AudioSocket (TCP, 8 kHz s16le, 20 ms frames) <-> PhoneHost <-> the Echo (16 kHz)

Incoming: the dialplan answers and runs AudioSocket(<uuid>,<this PC>:4010).  The Echo rings (a tone and the caller's
number said), the caller hears a ringback tone, and the action button or "<wake word>, answer" picks up; "decline" or an
unanswered ring hangs up.  Outgoing: "call mom" / "call 98xxxxxxxx" / POST /phone/call asks Asterisk over AMI to
originate the call with Application=AudioSocket, so the audio comes back to this PC once the callee answers.

The Echo's side is the one live mode and meeting mode use (voice/live_echo.py, agents/meeting.py): one audio stream held open for the
whole call and fed digital silence at real time by live.Playout, the microphone flowing in meanwhile (hassmic -D).
Under -D the wake word and the action button arrive as events (hassmic-wake, hassmic-button), which is how a call is
answered and ended by hand.

Setup and the dialplan: PHONE.md.
"""
