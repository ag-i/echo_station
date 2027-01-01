"""The phone book and the words that name who to call."""
import difflib, logging
import json
import os
import re

from communication.phone.words import (AI_RE, ASKED_RE, CALL_RE, EXPLICIT_RE, NOT_NAMES, STATUS_RE, TAIL_RE,
                                       normalize_number, spoken_digits)

log = logging.getLogger("echo.phone")


class ContactsMixin:
    """Contacts: kept in a JSON file, matched loosely to what was said."""

    # --- contacts and requests -----------------------------------------------------------------------------------
    def load_contacts(self) -> None:
        path = getattr(self.cfg, "contacts", None)
        try:
            with open(path) as f:
                raw = json.load(f)
            self.contacts = {k.lower().strip(): n for k, v in raw.items() if (n := normalize_number(str(v), self.cfg.country))}
            self.names = {k.lower().strip(): k.strip() for k in raw if k.lower().strip() in self.contacts}
        except (OSError, TypeError, ValueError) as e:
            self.contacts, self.names = {}, {}
            if path and not isinstance(e, FileNotFoundError):
                log.warning("phone: contacts %s: %s", path, e)

    def contact_list(self) -> list[dict]:
        return [{"name": self.names.get(k, k), "number": n} for k, n in sorted(self.contacts.items())]

    def contact_set(self, name: str, number: str, old: str | None = None) -> dict:
        """Add a contact, or change one (old: the name it had).  ValueError says what is wrong, as words"""
        name = " ".join((name or "").split())[:40]
        if not name or not re.fullmatch(r"[^\x00-\x1f]+", name):
            raise ValueError("a contact needs a name")
        num = normalize_number(number or "", self.cfg.country)
        if not num:
            raise ValueError("that is not a number I can call (10 digits, or + and the country code)")
        key = name.lower()
        old_key = (old or "").lower().strip()
        if key in self.contacts and key != old_key:
            raise ValueError(f"{self.names.get(key, name)} is already a contact")
        if old_key and old_key not in self.contacts:
            raise LookupError("no such contact")
        if old_key:
            self.contacts.pop(old_key, None); self.names.pop(old_key, None)
        self.contacts[key], self.names[key] = num, name
        self._save_contacts()
        return {"name": name, "number": num}

    def contact_delete(self, name: str) -> None:
        key = (name or "").lower().strip()
        if key not in self.contacts:
            raise LookupError("no such contact")
        del self.contacts[key]; self.names.pop(key, None)
        self._save_contacts()

    def _save_contacts(self) -> None:
        path = getattr(self.cfg, "contacts", None)
        if not path:
            raise ValueError("no contacts file (--phone-contacts)")
        tmp = path + ".part"
        with open(tmp, "w") as f:
            json.dump({self.names.get(k, k): n for k, n in sorted(self.contacts.items())}, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)

    def name_of(self, number: str) -> str:
        tail = re.sub(r"\D", "", number)[-10:]
        for k, v in self.contacts.items():
            if tail and re.sub(r"\D", "", v)[-10:] == tail:
                return self.names.get(k, k)
        return ""

    def _contact_in(self, target: str) -> str | None:
        """The contact a few words name: exactly, as whole words in them ("my mom now"), or nearly (speech to text hears
        names badly: "Admen" for "Admin")"""
        if target in self.contacts:
            return target
        firsts: dict[str, list[str]] = {}
        for k in self.contacts:                                   # "Rahul" for "Rahul Sharma", when no other Rahul is there
            firsts.setdefault(k.split()[0], []).append(k)
        if len(firsts.get(target, [])) == 1:
            return firsts[target][0]
        for k in sorted(self.contacts, key=len, reverse=True):
            if re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", target):
                return k
        near = self._near(target, 0.62)
        return near[0] if near else None

    def _near(self, target: str, cutoff: float) -> list[str]:
        """Contacts that sound like these words, best first: speech to text writes "Admin" as "Aur Main" (ratio 0.67).  Only
        a clear winner counts (the next best well behind), so two names that both fit are not guessed between"""
        flat = re.sub(r"[^a-z]", "", target.lower())
        if not flat:
            return []
        scored = {}
        for k in self.contacts:
            first = k.split()[0]
            scored[k] = max(difflib.SequenceMatcher(None, flat, re.sub(r"[^a-z]", "", k)).ratio(),
                            difflib.SequenceMatcher(None, flat, re.sub(r"[^a-z]", "", first)).ratio())
        ranked = sorted((k for k in scored if scored[k] >= cutoff), key=lambda k: -scored[k])
        if len(ranked) > 1 and scored[ranked[0]] - scored[ranked[1]] < 0.1:
            return []
        return ranked

    def unknown_words(self, target: str) -> str:
        """What is said when a name is nobody's: the nearest contact as a question, else who there is"""
        same = [k for k in sorted(self.contacts) if k.split()[0] == target.lower().strip()]
        if len(same) > 1:                                         # a first name that two contacts have
            names = [self.names.get(k, k) for k in same]
            return f"You have {len(same)} contacts called {target}: {', '.join(names[:-1])} and {names[-1]}. Say the whole request again with the full name."
        near = self._near(target, 0.4)
        if near:
            return f"I don't have {target} in your contacts. Did you mean {self.names.get(near[0], near[0])}? Say the whole request again with that name."
        names = [self.names.get(k, k) for k in sorted(self.contacts)][:5]
        return f"I don't have {target} in your contacts." + (f" You have {', '.join(names)}." if names else " Add them on the dashboard, or say the number.")

    def contact_hint(self) -> str:
        """The contacts' names, as a spelling hint for the speech recogniser (server.py transcribe)"""
        names = []
        for k in sorted(self.contacts):
            for n in (self.names.get(k, k), k.split()[0].title()):
                if n and n not in names:
                    names.append(n)
        return ("Contacts: " + ", ".join(names[:30]) + ".") if names else ""

    def request(self, text: str):
        """What was asked to call, in words after the wake word's remains: ("call", number, name) for "call mom", "make a
        call to admin", "dial 90000 12345", "phone nine eight ..."; ("unknown", words) for a clear "make a call to X"
        that names no contact or number; None when it is no call (the words are then somebody else's: "call it a night",
        "turn the phone off"), or a question about one ("did you call Arjun?": status())"""
        if ASKED_RE.match(text):
            return None
        ai = AI_RE.match(text)
        if ai:                                                    # "call X and tell him ...": the assistant does the talking
            target = re.sub(r"^(?:my|the|to|up)\s+", "", TAIL_RE.sub("", ai.group(1).strip().lower()))
            key = self._contact_in(target)
            digits = spoken_digits(target) or (target if re.fullmatch(r"[+\d\s\-().]{10,}", target) else None)
            num = self.contacts[key] if key else (normalize_number(digits, self.cfg.country) if digits else None)
            if num:
                what = TAIL_RE.sub("", ai.group(2).strip())
                return ("ai", num, self.names.get(key, key) if key else self.name_of(num), what)
            if target.split() and target.split()[0] not in NOT_NAMES and len(target.split()) <= 4:
                return ("unknown", target)                        # "call X and tell him ...": X is nobody I know: say so
        explicit = EXPLICIT_RE.match(text)
        m = explicit or CALL_RE.match(text)
        if not m:
            return None
        target = TAIL_RE.sub("", m.group(1).strip().lower())
        target = re.sub(r"^(?:my|the|to|up)\s+", "", target)
        key = self._contact_in(target)
        if key:
            return ("call", self.contacts[key], self.names.get(key, key))
        digits = spoken_digits(target) or (target if re.fullmatch(r"[+\d\s\-().]{10,}", target) else None)
        num = normalize_number(digits, self.cfg.country) if digits else None
        if num:
            return ("call", num, self.name_of(num))
        return ("unknown", target) if explicit else None
