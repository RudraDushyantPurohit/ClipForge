"""Pacific planning times and date-checked US earnings discovery."""

import re
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

PACIFIC = ZoneInfo("America/Los_Angeles")
CALENDAR_URL = "https://finance.yahoo.com/calendar/earnings"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


@lru_cache
def exchange():
    import exchange_calendars
    return exchange_calendars.get_calendar("XNYS")


def windows(day):
    close = exchange().session_close(day.isoformat()).to_pydatetime().astimezone(PACIFIC)
    return {
        "refresh": datetime.combine(day, time(4), PACIFIC),
        "BMO": datetime.combine(day, time(5), PACIFIC),
        "before_close": close - timedelta(minutes=30),
        "AMC": close,
    }


def plan(now):
    today = now.astimezone(PACIFIC).date()
    tomorrow = today + timedelta(days=1)
    day = exchange().date_to_session(tomorrow.isoformat(), direction="next").date()
    next_evening = datetime.combine(tomorrow, time(20), PACIFIC)
    return {
        "trading_day": day,
        "plan_tonight": day == tomorrow,
        "next_evening_utc": next_evening.astimezone(timezone.utc).strftime("%H:%M"),
        **windows(day),
    }


def parse_page(html, day: date):
    page = BeautifulSoup(html, "html.parser")
    selected = page.select_one('[data-testid="calendar-event-pill"].selected')
    if not selected or not selected.select_one(f'a[href$="day={day}"]'):
        raise ValueError(f"Calendar did not confirm {day}. Check another dated source.")
    count = re.search(r"([\d,]+) Earnings?", selected.get_text(" ", strip=True))
    if not count:
        raise ValueError("Calendar count unavailable. Verify the day independently.")
    rows = []
    for tr in page.select('tr[data-testid="data-table-v2-row"]'):
        fields = {td["data-testid-cell"]: td.get_text(" ", strip=True)
                  for td in tr.select("td[data-testid-cell]")}
        rows.append({
            "ticker": fields["ticker"], "company": fields["companyshortname"],
            "event": fields["eventname"], "session": fields["startdatetimetype"],
            "cap": fields["intradaymarketcap"],
        })
    return int(count[1].replace(",", "")), rows


def discover(day):
    rows = []
    expected = None
    while expected is None or len(rows) < expected:
        response = requests.get(CALENDAR_URL, params={"day": day, "offset": len(rows), "size": 100},
                                headers={"User-Agent": USER_AGENT}, timeout=20)
        response.raise_for_status()
        count, batch = parse_page(response.text, day)
        if expected is not None and expected != count:
            raise ValueError("Earnings calendar changed during pagination. Refresh it.")
        if not batch or any(row in rows for row in batch) or len(rows) + len(batch) > count:
            raise ValueError("Calendar incomplete or repeated. Verify another source.")
        expected = count
        rows.extend(batch)
    return rows
