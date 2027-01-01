"""The clock the Echo is given: its time zone as a POSIX string, and the time sent at connect and every so often."""
import asyncio, time

from wyoming.event import Event


def posix_tz() -> str:
    """This PC's time zone as a POSIX rule ("IST-5:30"): the footer of /etc/localtime (TZif v2+), what Home
    Assistant's GetTimeResponse carries; "" when there is none"""
    try:
        with open("/etc/localtime", "rb") as f:
            tail = f.read()[-200:]
        lines = [l for l in tail.split(b"\n") if l.strip()]
        return lines[-1].decode() if lines and len(lines[-1]) < 60 else ""
    except OSError:
        return ""


async def keep_time(client, every: float = 6 * 3600):
    """The Echo's clock: with Wyoming nothing else sets it (hassmic-time, proto_wyoming.c), and at its 2010 start every
    HTTPS certificate is not yet valid (Download from Amazon).  At each link, then every 6 h as Home Assistant does"""
    while True:
        try:
            await client.write_event(Event(type="hassmic-time", data={"epoch": int(time.time()), "tz": posix_tz()}))
        except Exception:
            return
        await asyncio.sleep(every)
