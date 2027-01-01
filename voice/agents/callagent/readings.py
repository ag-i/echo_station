"""Two readings of what the person said on a call: the speech-to-text's own guess of the language, and English.

Wispr, left to guess, can take Indian English for Hindi and write Hindi words that sound alike; told the speech is
English, it turns Hindi into nonsense.
So both are asked at once (no extra wait), and the one that makes sense is kept: mostly by rule, and when both are
plausible text, by the model with what the assistant had just said."""
import logging
import re

log = logging.getLogger("echo.callagent")

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
FOREIGN_LATIN = re.compile(r"[À-ÖØ-öø-ÿĀ-ſ]")            # é, è, á, ő: English has none ("Értem", "No è dai 30 anni")
ODD_NUMBER = re.compile(r"\d+\.\d{2,}")                     # "40.344": not something people say
FILLER = {"hm", "hmm", "mm", "mhm", "and", "the", "a", "uh", "um", "ah", "oh", "so", "you"}

PICK = ("On a phone call, the assistant had just said: \"{said}\"\n"
        "The caller's answer went through speech recognition twice, once as English and once as Hindi. The wrong one is "
        "usually words that sound alike but make no sense here.\n"
        "A: \"{en}\"\nB: \"{auto}\"\n"
        "Which is what the caller most likely said? If both say the same thing, answer B. Answer with the letter only.")


def _words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def choose(auto: str, en: str) -> str | None:
    """"auto" or "en" when a rule can tell which reading is right; None when only the model can"""
    a, e = (auto or "").strip(), (en or "").strip()
    if not e:
        return "auto"
    if not a:                                               # nothing by its own guess: English words only if real ones
        return "auto" if all(w in FILLER for w in _words(e)) else "en"
    if not DEVANAGARI.search(a):
        return "auto"                                       # it heard English (or Hinglish in Latin letters) by itself
    if DEVANAGARI.search(e) or FOREIGN_LATIN.search(e) or ODD_NUMBER.search(e):
        return "auto"                                       # Hindi for sure: the English reading is not English
    if all(w in FILLER for w in _words(e)):
        return "auto"                                       # "हाँ" vs "Hm."
    if len(_words(e)) < 0.6 * len(_words(a)):
        return "auto"                                       # the English reading lost half the words
    return None


async def pick(complete, auto: str, en: str, said: str) -> str:
    """The reading to go on with.  complete(system, user, max_tokens) is the model (OllamaServices._complete); if it
    fails, the speech-to-text's own guess stands"""
    which = choose(auto, en)
    if which is None:
        try:
            ans = await complete("You pick the right transcript. Answer with one letter.",
                                 PICK.format(said=said or "(nothing yet)", en=en.strip(), auto=auto.strip()), 3)
            which = "en" if ans.strip().upper().startswith("A") else "auto"
        except Exception as e:
            log.warning("callagent: could not pick a reading (%s): the first stands", e)
            which = "auto"
        log.info("callagent: heard as %r or %r: %s", auto, en, "the English one" if which == "en" else "the first")
    return en.strip() if which == "en" else auto.strip()
