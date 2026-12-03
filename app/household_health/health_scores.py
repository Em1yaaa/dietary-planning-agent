"""Daily dashboard observations shared by family cards and dated report snapshots."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from math import cos, floor, sin
from zoneinfo import ZoneInfo


def health_date() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def health_history(member_id: str, today: date | None = None, *, days: int = 30) -> list[dict[str, int | str]]:
    today = today or health_date()
    seed = 7
    for char in member_id:
        # Retain the dashboard's unsigned 32-bit identifier and rounding conventions.
        code = ord(char)
        first_utf16_unit = code if code <= 0xffff else 0xd800 + ((code - 0x10000) >> 10)
        seed = (seed * 31 + first_utf16_unit) & 0xffffffff
    history = []
    for offset in range(days - 1, -1, -1):
        day = today - timedelta(days=offset)
        index = (day - date(1970, 1, 1)).days
        baseline = 79 + seed % 12 + 5 * sin(index * .33 + seed % 73)
        rates = [floor(max(48, min(100, baseline + 6 * sin(index * .21 + channel * 1.7 + seed % 37)
                         + 5 * cos(index * .81 + channel * .52 + seed % 53))) + .5) for channel in range(20)]
        nutrition = floor(sum(rates[:5]) / 5 + .5)
        exercise = floor(sum(rates[5:8]) / 3 + .5)
        sleep = floor(.5 * rates[8] + .3 * rates[9] + .2 * rates[10] + .5)
        body = floor(sum(rates[11:16]) / 5 + .5)
        habits = floor((exercise + sleep) / 2 + .5)
        score = floor(.4 * nutrition + .2 * body + .3 * habits + .1 * rates[16] + .5)
        history.append({"date": day.isoformat(), "score": score, "nutrition": nutrition, "exercise": exercise,
                        "sleep": sleep, "body": body, "habits": habits, "coordination": rates[16],
                        "chronic": floor((rates[14] + rates[15] + rates[17] + rates[18]) / 4 + .5),
                        "growth": floor((rates[19] + nutrition + exercise + sleep) / 4 + .5)})
    return history
