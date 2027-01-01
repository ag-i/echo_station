"""What a call is for, the prompts the language model gets, and the report afterwards."""
import difflib
import re
import time
from dataclasses import dataclass, field


@dataclass
class Brief:
    """What the call is for"""
    name: str                             # who is being called, as the user knows them
    number: str = ""
    instruction: str = ""                 # what the user said: "tell him I will be late for the 5 o'clock meeting"
    mode: str = "out"                     # out: we called; callback: they called us back about a message; screen: they
                                          # called the user and the assistant answered for him (no instruction)
    owner: str = "Alex Morgan"          # on whose behalf
    alias: str = "Lex"                   # also known as
    assistant: str = "Echo"               # what the assistant is called
    known: bool = True                    # the other person is one of the owner's saved contacts
    first: str = field(init=False)
    owner_first: str = field(init=False)

    def __post_init__(self):
        self.first = (self.name or "").split()[0] if (self.name or "").strip() else "there"
        self.owner_first = (self.owner or "").split()[0] if (self.owner or "").strip() else "him"

    @property
    def him(self) -> str:
        """The owner in words said aloud: on a call answered for him, "him" (his name only when they ask about him,
        2026-12-09), else his first name"""
        return "him" if self.mode == "screen" else self.owner_first


def persona(b: Brief) -> str:
    """Who the assistant is.  Its voice is a woman's (Kokoro af_nicole): it speaks as one (2026-12-09: "the agent has a female
    voice, so act wisely").  On a call answered for the owner it is just "Echo, AI calling assistant": his name only when
    the caller asks about him (2026-12-09), and he is Alex or Lex; callers also say Lex"""
    woman = ("Your voice is a woman's: speak as a woman. " + ENGLISH_ONLY)
    if b.mode == "screen":
        return (f"You are {b.assistant}, an AI calling assistant: you answer phone calls for the person whose number this "
                f"is, {b.owner_first}. Introduce yourself only as \"{b.assistant}, AI calling assistant\". Do not say whose "
                f"assistant you are or say his name unless the caller asks about him or who you work for; then call him "
                f"{b.owner_first} (or Al). Callers may call him {b.owner_first}, Lex, {b.alias}, or a garbled form of these "
                f"(Akaash, L Ex, Excuse): they all mean him; never correct them. " + woman)
    return (f"You are {b.assistant}, an AI calling assistant, calling people for {b.owner}. Say his name as "
            f"{b.owner_first} (or Al); never call him {b.alias} yourself, though people may (a garbled name like L Ex or "
            "Excuse means him too). " + woman)


TYPOS = ("the request was typed quickly: mend its spelling mistakes and missing words into clear, natural spoken English "
         "(\"wroking jet\" is \"working yet\", \"togather\" is \"together\", \"awating\" is \"awaiting\"), keeping exactly what it means")

# 2026-12-09: "the user can speak Hindi, or any language; the assistant only replies in English"
ENGLISH_ONLY = ("Always reply in English, and only English: the person may speak Hindi, Hinglish or any other language, "
                "and you understand them, but every word you say is simple English. Never reply in Hindi or another "
                "language, never write Hindi words or another script, and never switch, even if they keep speaking "
                "another language or ask you to.")

UNDERSTAND = ("Phone speech recognition is imperfect, and people answer casually: in English, Hindi or Hinglish, with pet "
              "names, slang or half sentences. Work out what they most likely mean from the context and go with it. Never "
              "say you do not understand or ask them to clarify what they meant; if it truly makes no sense, ask one "
              "short, simple question.")
STYLE = ("Style: this is spoken on a phone: one or two short, simple sentences, under 25 words, plain everyday words, warm "
         "and polite. No lists, markdown or emoji. Reply in simple English. Do not repeat yourself. If they interrupt, "
         "answer what they said.")


def asks_questions(b: Brief) -> bool:
    """The user wants answers back ("ask him whether ...", "find out ..."), not only a message delivered"""
    return bool(re.search(r"\b(ask|find out|check (if|whether|with)|get (me )?(his|her|their)|questions?|feedback)\b", b.instruction, re.I))


def number_words(number: str) -> str:
    """"a number ending in 4 3 2 1": how an unknown caller is named to the user"""
    d = "".join(c for c in number or "" if c.isdigit())
    return f"a number ending in {' '.join(d[-4:])}" if len(d) >= 4 else "an unknown number"


def opening(b: Brief) -> str:
    if b.mode == "screen":
        if b.known and b.name:
            return f"Hello {b.first}! This is {b.assistant}, AI calling assistant. How can I help you?"
        return f"Hello! This is {b.assistant}, AI calling assistant. How can I help you?"
    if b.mode == "callback":
        return (f"Hello {b.first}, thanks for calling back! This is {b.assistant}, AI calling assistant, calling for "
                f"{b.owner_first}.")             # the message follows at once: they called, they can listen
    return f"Hello {b.first}! Are you free for two minutes?"


def message_prompt(b: Brief, quick: bool = False) -> str:
    """For the one model call that words the message to be said aloud.  quick: they are busy: the message alone, short, and
    a goodbye"""
    if quick:
        return (
            persona(b) + f"\nYou are on a phone call with {b.name}, speaking for {b.owner}. {b.owner} asked you to: "
            f"\"{b.instruction}\"\n{b.first} is busy, so give it in a few words: "
            + ("" if b.mode == "callback" else f"say \"This is {b.assistant}, AI calling assistant, calling for {b.owner_first}.\", ")
            + f"then the message, as \"{b.owner_first} says ...\" with ONLY what is in the request (keep its facts, add "
            "nothing; " + TYPOS + "), then a short goodbye. No question. At most 35 words, spoken English, no quotes. Reply with only those words.")
    return (
        persona(b) + f"\nYou are on a phone call with {b.name}, speaking for {b.owner_first}.\n{b.owner_first} typed this "
        f"request for you: \"{b.instruction}\"\n"
        f"Write exactly what you say aloud now, to {b.first}, who has just agreed to listen: "
        + ("" if b.mode == "callback" else f"first, exactly \"This is {b.assistant}, AI calling assistant, calling for {b.owner_first}.\"; ")
        + f"then the message, in the second person, as what {b.owner_first} wants {b.first} to know or asks, in the form "
        f"\"{b.owner_first} says ...\" or \"{b.owner_first} wants to know ...\" with ONLY what is in the request above: keep "
        "every fact, add nothing and invent nothing (a short request such as a greeting stays that greeting); "
        + TYPOS + "; add no greeting or thank you of your own; then finally ask whether they would like to "
        f"pass anything back to {b.owner_first}. BUT if {b.owner} asked you to ask them questions: after the introduction ask ONLY THE "
        "FIRST question (the others are asked one at a time, after each answer), short and natural, and do not ask whether "
        "they want to pass anything back. At most 60 words, short plain sentences, spoken English, no markdown or quotes. "
        "Reply with only those words.")


def instruction_core(b: Brief) -> str:
    """The message itself, without the "tell him that" in front: "tell him good night" gives "good night"."""
    return re.sub(r"^(?:please\s+)?(?:tell|say|let|inform|ask|remind|notify|give)\s+(?:him|her|them|\w+)?\s*(?:that\s+|to\s+)?",
                  "", b.instruction.strip(), flags=re.I) or b.instruction


_STOP = {"him", "her", "them", "his", "their", "that", "the", "and", "you", "your", "for", "with", "say", "says", "tell", "ask",
         "him,", "this", "about", "from", "will", "would", "can", "could", "please", "just", "also", "if", "is", "are", "was",
         "has", "have", "had", "she", "he", "they", "it", "its", "to", "of", "in", "on", "at", "a", "an", "be", "me", "my",
         "our", "we", "us", "i", "message", "know", "let", "want", "wants",
         "i'm", "i'll", "i've", "i'd", "he's", "she's", "it's", "we're", "they're", "you're", "he'll", "she'll", "we'll",
         "they'll", "you'll"}


def message_ok(text: str, b: Brief) -> bool:
    """The worded message carries the request: at least half of its content words are in it (a word counts by its first
    four letters, so "meeting" matches "meet").  On 2026-12-09 "tell him good night" came out as "Alex Morgan says he
    will be late", the prompt's own example: such a message is not said."""
    words = {w for w in re.findall(r"[a-z0-9']+", instruction_core(b).lower()) if w not in _STOP and len(w) > 1}
    if not words:
        return True
    said = set(re.findall(r"[a-z0-9']+", text.lower()))
    have = {w[:4] for w in said}
    close = lambda w: w[:4] in have or bool(difflib.get_close_matches(w, said, 1, 0.7))   # typos mended count too
    return sum(close(w) for w in words) * 2 >= len(words)


def fallback_message(b: Brief, quick: bool = False) -> str:
    """If the model cannot word the message: the instruction as it was given, still honest and complete"""
    ins = instruction_core(b)
    return ((f"This is {b.assistant}, AI calling assistant, calling for {b.owner_first}. " if b.mode != "callback" else "")
            + f"{b.owner_first} asked me to let you know: {ins.rstrip('.')}. "
            + ("Bye for now!" if quick else f"Would you like me to pass anything back to {b.owner_first}?"))


def relay_prompt(b: Brief, said: str) -> str:
    """The owner answered over the intercom with something to tell the person on the line: the words that pass it on"""
    return (persona(b) + f"\nYou are on a phone call with {b.first if b.name else 'a caller'}. Over the intercom {b.owner} "
            f"just told you: \"{said}\"\nWrite exactly what you say aloud now to pass it on, as what he says "
            f"(\"He says ...\"), with ONLY what he said: keep every fact, add nothing. Then ask whether they "
            "want to pass anything back. At most 40 words, spoken English, no quotes. Reply with only those words.")


def relay_fallback(b: Brief, said: str) -> str:
    core = instruction_core(Brief(b.name, instruction=said)).rstrip(".")
    return f"He says: {core}. Would you like to pass anything back?"


def _owner_notes(b: Brief, owner: list | None) -> str:
    """What the owner answered over the intercom during this call, for the model"""
    out = []
    for o in owner or []:
        d = o.get("decision")
        if d == "message":
            out.append(f"Over the intercom {b.owner_first} said: \"{o.get('text', '')}\". You have passed it on.")
        elif d == "decline":
            out.append(f"Over the intercom {b.owner_first} said he cannot take the call now: do not ask him again. Take a message.")
        elif d == "unavailable":
            out.append(f"{b.owner_first} did not answer the intercom: do not try again unless it is an emergency. Take a message.")
    return "".join(x + "\n" for x in out)


def _intercom_rule(b: Brief) -> str:
    want = ("ask to talk to him or say they called back to talk to him (they rang his number)" if b.mode == "callback"
            else "insist on talking to him himself")
    return (f"If it is urgent or an emergency, or they {want}: tell them to hold on "
            f"while you check whether he is available, and call intercom in the same turn. He hears it on the speaker in "
            "his room; you will be told what he said.\n")


def screen_prompt(b: Brief, owner: list | None = None, intercom: bool = False) -> str:
    """A call to the owner that the assistant answered: who is it, what is it about, a message, and the intercom when it
    cannot wait"""
    who = (f"The caller is {b.name}, one of {b.owner_first}'s saved contacts: someone he knows. Trust them, be warm and "
           "open, and do not ask who they are.\n" if b.known and b.name else
           f"The caller is not in {b.owner_first}'s contacts: find out politely who they are.\n")
    return (
        persona(b) + f"\nSomeone phoned {b.owner}; he could not take the call, so you answered it for him. He is not on "
        "this call. Do not tell the caller he cannot come to the phone unless they ask for him.\n" + who
        + "Your job, one short step at a time:\n"
        "1. Find out who is calling (unless you know) and what it is about: ask what you can do for them, and ask their "
        "name only if they have not said it.\n"
        + ("2. " + _intercom_rule(b) if intercom else
           f"2. If it is urgent, say you will pass it on to {b.owner_first} right away.\n")
        + "3. Otherwise take a message: say it back in a few words to check you have it right, say you will pass it on to "
        f"{b.owner_first}, and ask if there is anything else.\n"
        "4. When they have nothing more, or say goodbye: thank them, say goodbye, and call finish_call (message or "
        "no_message, who called, and their message).\n"
        "5. A sales call, a robot or a scam: say he is not interested, say goodbye, and call finish_call with spam.\n"
        "6. If someone's life or safety is in danger, also tell them to call 112 right away.\n"
        + _owner_notes(b, owner)
        + f"Rules: you are an AI: say so plainly if asked, never claim to be human. Never say where {b.owner_first} is, "
        "what he is doing, his plans, address, numbers or anything private. Never promise, agree to or pay anything for "
        "him. If they ask something you cannot answer, say you will pass the question on.\n"
        + UNDERSTAND + "\n" + STYLE + "\n"
        f"It is {time.strftime('%A %d %B %Y, %H:%M')}.\n")


def system_prompt(b: Brief, delivered: bool = False, owner: list | None = None, intercom: bool = False) -> str:
    if b.mode == "screen":
        return screen_prompt(b, owner, intercom)
    return (
        persona(b) + f" You are on a PHONE CALL with {b.name}, calling for {b.owner_first}, who is your user and is not "
        "on this call.\n"
        + (f"{b.name} is one of {b.owner_first}'s saved contacts: someone he knows. Trust that the person who answered is "
           f"{b.first}; never ask them to confirm who they are.\n" if b.known else "")
        + f"What {b.owner} asked you to do: \"{b.instruction}\"\n"
        + (f"{b.first} is calling you back because you tried to reach them earlier.\n" if b.mode == "callback" else "")
        + ("The message HAS BEEN DELIVERED: you said it aloud and asked whether they want to pass anything back. Do not "
           "say it again unless they ask you to repeat it. Now listen to their reply:\n"
           f"0. If {b.owner} asked you to ask them several questions: ask them ONE AT A TIME, short and natural, as asked "
           "(even not in full sentences if that was the request). After each answer say a few words to acknowledge it "
           "and ask the next question, until every question has been answered; only then go on to step 2. Keep track "
           "of what was asked and answered.\n"
           "1. Answer what they ask or say in one or two short sentences. If they ask something you cannot answer, say you "
           f"will pass the question on to {b.owner}.\n"
           "2. When they give you something to pass back (more than yes, okay or thanks): say it back in a few words to "
           "check you heard it right, because phone lines garble words (\"So you're leaving now, then parking the car and "
           "coming, right?\"), and wait for them. If they correct you, use their correction and say it back again. An "
           "answer that starts with no or nahi, or mixes no and yes (\"No, that is right\"), is NOT a yes: ask once more, "
           f"simply, what they want you to tell {b.owner_first}. If what you heard makes no sense as a reply to the "
           "message (it may be speech recognition garbling their words, or them talking to someone else), ask them "
           "rather than pass it on. Once "
           "they agree, or when they have nothing to add or say goodbye: thank them, say goodbye, and call finish_call "
           "with delivered and their reply as they confirmed it.\n"
           "3. If they ask you to stop calling or are upset: apologise, say goodbye and call finish_call with refused.\n"
           "4. If it is an answering machine or a recording: call finish_call with voicemail and say nothing.\n"
           + (_intercom_rule(b) if intercom else "")
           if delivered else
           ("You already greeted them and told them who you are. The message is NOT given yet, and you must not give it "
            "yourself: it is said for you right after your answer. Until then:\n" if b.mode == "callback" else
            "You already opened the call: you greeted them and asked whether they are free for two minutes. The message "
            "is NOT given yet, and you must not give it yourself: it is said for you the moment they agree to listen. "
            "Until then:\n") +
           f"1. If they ask who you are or what it is about: say you are {b.assistant}, AI calling assistant, calling "
           f"for {b.owner_first} with a message for them, and ask again whether they have two minutes.\n"
           f"2. If they are busy or not free: say that is fine, ask when {b.owner} may call back or that you will try "
           "again later, thank them, say goodbye and call finish_call with not_free.\n"
           "3. Only if they say outright that it is a wrong number: apologise briefly, say goodbye and call finish_call "
           "with wrong_person.\n"
           "4. If they ask you to stop calling or are upset: apologise, say goodbye and call finish_call with refused.\n"
           "5. If it is an answering machine or a voicemail (\"leave a message\", \"after the tone\", \"not available\"): call "
           "finish_call with voicemail and say nothing. A notice that the call is being recorded is NOT a machine: the person "
           "is still there, wait for them.\n")
        + "Rules: you are an AI. Say so plainly if asked, never claim to be human. Never invent facts. If they ask "
        f"something you cannot answer, say you will pass the question on to {b.owner}. Never agree to anything, "
        f"promise anything, give money or details, or speak for {b.owner} beyond the message. Never read out numbers "
        "or addresses that are not in the message.\n"
        + _owner_notes(b, owner) + UNDERSTAND + "\n" + STYLE + "\n"
        f"It is {time.strftime('%A %d %B %Y, %H:%M')}.\n")


def sum_up_prompt(b: Brief) -> str:
    """For the model, when a call ended before it wrote down what the person said back (they hung up)"""
    return (f"Below is a phone call that {b.assistant}, an AI calling assistant, made for {b.owner_first}, to give "
            f"{b.first or 'them'} this message: \"{b.instruction}\". The call ended before it was wrapped up. In one or two short "
            f"English sentences, write what {b.first or 'they'} said back that matters to {b.owner_first}: their answer to the "
            "message, when they will be free or call back, what they want from him. Their words went through phone speech "
            "recognition, which garbles them and sometimes writes English as Hindi: leave out what makes no sense, and "
            "do not report chat with the assistant itself. Write it as \"He says ...\" or \"They say ...\", or only the word "
            "nothing if they said nothing that matters. Only English, no quotes.")


def report(b: Brief, r: dict) -> str:
    """What the user is told on the Echo once the call is over ("" when there is nothing to tell: he took the call)"""
    if b.mode == "screen":
        return screen_report(b, r)
    who, said = b.first if b.name else (b.number or "them"), (r.get("summary") or "").strip().rstrip(".")
    said = " ".join(w for w in said.split() if not re.search(r"[\u0900-\u097F\u0600-\u06FF]", w))   # read out in English
    said = "" if said.lower().strip(" .") in ("", "nothing", "none") else said
    # "Arjun said he is ..." is a sentence of its own: "They said: Arjun said he is ..." read badly (2026-12-09)
    own = bool(re.match(rf"(?:{re.escape(b.first)}|they|he|she)\s+(?:said|says|replied|asked|wants|will|is)\b", said, re.I))
    out = r.get("outcome")
    if out == "connected":
        return ""
    if out == "delivered" and r.get("quick"):
        return f"{who} was busy, so I gave your message in short." + (f" They said: {said}." if said else "")
    if out == "no_response" and r.get("left_anyway"):
        return (f"{who} picked up but didn't say anything. I said your message anyway, and I'll give it again if they "
                "call back.")
    if out == "delivered":
        return f"I delivered your message to {who}." + ((f" {said[0].upper() + said[1:]}." if own else f" They said: {said}.")
                                                       if said else " They had nothing to add.")
    if out == "not_free":
        return f"{who} was busy, so I didn't deliver the message." + (f" {said}." if said else "") + \
               " I'll deliver it if they call back."
    if out == "wrong_person":
        return f"I think I reached the wrong person for {who}. The message was not delivered."
    if out == "refused":
        return f"{who} asked not to be called. I did not deliver the message."
    if out == "voicemail":
        return f"{who}'s phone went to voicemail. I'll deliver the message if they call back."
    if out == "no_response":
        return f"{who} picked up but didn't say anything. I'll deliver the message if they call back."
    return f"The call with {who} ended." + (f" They said: {said}." if said else "") + " The message may not have been delivered."


def screen_report(b: Brief, r: dict) -> str:
    """What the user is told about a call the assistant answered for him"""
    caller = " ".join((r.get("caller") or "").split()).strip(" .")
    if caller.lower() in ("unknown", "nobody", "none", "not said", "n/a"):
        caller = ""
    if b.known and b.name:
        who = b.first
    elif caller:
        who = f"{caller}, from {number_words(b.number)},"
    else:
        who = f"Someone from {number_words(b.number)}"
    said = (r.get("summary") or "").strip().rstrip(".")
    said = "" if said.lower() in ("", "nothing", "none", "no message") else said
    out = r.get("outcome")
    told = [instruction_core(Brief(b.name, instruction=o.get("text", ""))) for o in r.get("owner") or []
            if o.get("decision") == "message"]
    missed = any(o.get("decision") == "unavailable" for o in r.get("owner") or [])
    tail = (f" I told them what you said: {told[-1].rstrip('.')}." if told else "") + \
           (" They needed you urgently, but you did not answer on the Echo." if missed else "")
    if out == "connected":
        return ""
    if out == "spam":
        return f"I turned away a sales or spam call from {number_words(b.number)}."
    if out in ("no_response", "voicemail"):
        return f"{who} called but didn't say anything."
    if out == "message" and said:
        return f"{who} called. {said[0].upper() + said[1:]}." + tail
    if out in ("message", "no_message"):
        return f"{who} called, and left no message." + tail
    return f"{who} called" + (f" and said: {said}" if said else "") + ", then the call ended." + tail
