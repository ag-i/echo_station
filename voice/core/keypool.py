"""Groq's API keys: one is used until it is rate limited, then the next."""
import logging, time

log = logging.getLogger("echo")


class KeyPool:
    """Round robin over several Groq keys, so one key's rate limit is not the whole assistant's.

    A key that answers 429 (or is refused) is put aside for COOLDOWN_S and the next one is tried at
    once; the request only fails once every key has been tried.  Keys are never written to the log:
    the label from the file is used instead.
    """

    COOLDOWN_S = 60.0

    def __init__(self, entries, timeout):
        from groq import Groq
        self.clients = [(label, Groq(api_key=key, timeout=timeout)) for key, label in entries]
        self.until = [0.0] * len(self.clients)          # cooling down until this time
        self.at = 0

    def __len__(self):
        return len(self.clients)

    def _order(self):
        """Every key once, starting after the last one used, those not cooling down first."""
        n = len(self.clients)
        turn = [(self.at + i) % n for i in range(n)]
        now = time.monotonic()
        return [i for i in turn if self.until[i] <= now] + [i for i in turn if self.until[i] > now]

    def call(self, what: str, fn):
        """fn(client) -> result, over the pool.  `what` only names the call in the log."""
        last = None
        for i in self._order():
            label, client = self.clients[i]
            self.at = (i + 1) % len(self.clients)
            try:
                out = fn(client)
                log.debug("%s on key %s", what, label)
                return out
            except Exception as e:
                last = e
                cooling = any(w in str(e).lower() for w in ("rate limit", "429", "quota",
                                                            "too many requests"))
                refused = any(w in str(e).lower() for w in ("invalid api key", "401",
                                                            "unauthorized", "403"))
                if cooling or refused:
                    self.until[i] = time.monotonic() + (self.COOLDOWN_S if cooling else 3600.0)
                    log.warning("%s: key %s %s - next key", what, label,
                                "rate limited" if cooling else "refused")
                    continue
                raise                                    # a real error: do not burn the other keys
        raise last if last else RuntimeError(f"{what}: no keys")
