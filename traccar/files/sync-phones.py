"""Keep each company's phones equal to its staff records.

Every active staff record with a login gets a random phone code in ERPNext's own
field `attendance_device_id`, and a phone in Traccar with that code. Clearing the
field gives a new code; a person who leaves loses theirs. A phone whose code is no
longer on a staff record is switched off at once and deleted a week later, so a
mistake in ERPNext can be undone without losing anything.

The app sends day and night. Each phone therefore has a calendar of its person's
working days and hours in ERPNext (Shift Schedule Assignment), without the days they
are away or on holiday, and Traccar drops every location outside it before storing it
(FILTER_CALENDAR). A phone is never added without its calendar. When a calendar
changes, as when someone turns out to have been away, what was stored outside it is
deleted.

COMPANIES is base64 of a JSON list of {"erpnext": <site address>, "login": <its
Authorization value>, "traccar": <its Authorization value>}. Names, codes and
addresses never reach the log.
"""

import base64
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as clock, timedelta, timezone
from zoneinfo import ZoneInfo

TRACCAR = "http://traccar:8082/api"
EVERY = 120
KEEP_SWITCHED_OFF = timedelta(days=7)
CODE = "attendance_device_id"
# As far back as locations are kept (KEEP_DAYS of forget-locations).
KEPT = timedelta(days=62)
WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def call(method, url, login, body=None):
    request = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": login, "Accept": "application/json", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"null")


def records(company, doctype, fields, filters):
    query = urllib.parse.urlencode(
        {"filters": json.dumps(filters), "fields": json.dumps(fields), "limit_page_length": 0}
    )
    url = f"{company['erpnext'].rstrip('/')}/api/resource/{urllib.parse.quote(doctype)}"
    return call("GET", f"{url}?{query}", company["login"])["data"]


def record(company, doctype, name):
    url = f"{company['erpnext'].rstrip('/')}/api/resource/{urllib.parse.quote(doctype)}/{urllib.parse.quote(name, safe='')}"
    return call("GET", url, company["login"])["data"]


def staff(company):
    people = records(
        company,
        "Employee",
        ["name", "company", "holiday_list", CODE],
        [["status", "=", "Active"], ["user_id", "is", "set"]],
    )
    for person in people:
        if not person[CODE]:
            code = secrets.token_hex(12)
            url = f"{company['erpnext'].rstrip('/')}/api/resource/Employee/{urllib.parse.quote(person['name'])}"
            call("PUT", url, company["login"], {CODE: code})
            person[CODE] = code
            print("gave a code", flush=True)
    return people


def days_off(company, people, now):
    """The days each person does not work: whole days away, and their holidays."""
    since = (now - KEPT).date()
    off = {person["name"]: set() for person in people}
    leave = records(
        company,
        "Leave Application",
        ["employee", "from_date", "to_date"],
        [["status", "in", ["Open", "Approved"]], ["half_day", "=", 0], ["to_date", ">=", since.isoformat()]],
    )
    for absence in leave:
        first, last = (date.fromisoformat(absence[end]) for end in ("from_date", "to_date"))
        if absence["employee"] in off:
            off[absence["employee"]] |= {first + timedelta(days=n) for n in range((last - first).days + 1)}
    companies = records(company, "Company", ["name", "default_holiday_list"], [])
    defaults = {entry["name"]: entry["default_holiday_list"] for entry in companies}
    for person in people:
        name = person["holiday_list"] or defaults.get(person["company"])
        if name:
            holidays = record(company, "Holiday List", name)["holidays"]
            off[person["name"]] |= {date.fromisoformat(day["holiday_date"]) for day in holidays}
    return {name: sorted(day for day in days if day >= since) for name, days in off.items()}


def working_weeks(company, people):
    """Each person's shifts as (weekdays, start, end); the usual ones until ERPNext has theirs."""
    usual = (
        [day for day in WEEK if day[:2].upper() in os.environ["WORK_DAYS"].split(",")],
        clock.fromisoformat(os.environ["WORK_STARTS"]),
        clock.fromisoformat(os.environ["WORK_ENDS"]),
    )
    found = {person["name"]: [] for person in people}
    fields, enabled = ["employee", "shift_schedule"], [["enabled", "=", 1], ["shift_status", "=", "Active"]]
    for assigned in records(company, "Shift Schedule Assignment", fields, enabled):
        if assigned["employee"] in found:
            schedule = record(company, "Shift Schedule", assigned["shift_schedule"])
            shift = record(company, "Shift Type", schedule["shift_type"])
            # ERPNext writes 7:00:00 for a time before ten.
            start, end = (clock.fromisoformat(shift[at].split(".")[0].zfill(8)) for at in ("start_time", "end_time"))
            days = {row["day"] for row in schedule["repeat_on_days"]}
            found[assigned["employee"]].append(([day for day in WEEK if day in days], start, end))
    return {person: sorted(shifts) or [usual] for person, shifts in found.items()}


def calendar(shifts, off):
    zone = os.environ["WORK_TIMEZONE"]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//sync-phones//EN"]
    for number, (days, start, end) in enumerate(shifts):
        first = date(2026, 1, 5) + timedelta(days=WEEK.index(days[0]))  # counted from a Monday
        last = first + timedelta(days=end <= start)  # a night shift ends the next day
        lines += [
            "BEGIN:VEVENT",
            f"UID:shift-{number}",
            "DTSTAMP:20260101T000000Z",
            f"DTSTART;TZID={zone}:{first:%Y%m%d}T{start:%H%M%S}",
            f"DTEND;TZID={zone}:{last:%Y%m%d}T{end:%H%M%S}",
            f"RRULE:FREQ=WEEKLY;BYDAY={','.join(day[:2].upper() for day in days)}",
            *(f"EXDATE;TZID={zone}:{day:%Y%m%d}T{start:%H%M%S}" for day in off),
            "END:VEVENT",
        ]
    return base64.b64encode("\r\n".join([*lines, "END:VCALENDAR", ""]).encode()).decode()


def outside(shifts, off, now):
    """The periods without work, as far back as locations are kept."""
    zone, start, away = ZoneInfo(os.environ["WORK_TIMEZONE"]), now - KEPT, set(off)
    working = []
    for back in range(KEPT.days + 1, -1, -1):
        day = now.date() - timedelta(days=back)
        for days, begins, ends in shifts:
            if WEEK[day.weekday()] in days and day not in away:
                until = day + timedelta(days=ends <= begins)
                working.append((datetime.combine(day, begins, zone), datetime.combine(until, ends, zone)))
    for begins, ends in sorted(working):
        if begins > start:
            yield start, min(begins, now)
        start = max(start, ends)
        if start >= now:
            return
    yield start, now


def sync_calendars(company, people, now):
    """The Traccar calendar of each person, by staff record."""
    login, off, weeks = company["traccar"], days_off(company, people, now), working_weeks(company, people)
    known = {entry["name"]: entry for entry in call("GET", f"{TRACCAR}/calendars", login)}
    phones = {phone["calendarId"]: phone["id"] for phone in call("GET", f"{TRACCAR}/devices", login)}
    ids = {}
    for person, shifts in weeks.items():
        entry, data = known.get(person), calendar(shifts, off[person])
        if entry is None:
            entry = call("POST", f"{TRACCAR}/calendars", login, {"name": person, "data": data})
            print("added working hours", flush=True)
        elif entry["data"] != data:
            entry = {**entry, "data": data, "attributes": {}}
            call("PUT", f"{TRACCAR}/calendars/{entry['id']}", login, entry)
            print("changed working hours", flush=True)
        # Once the phone follows this calendar, and until it has succeeded.
        if entry["id"] in phones and not entry["attributes"].get("cleaned"):
            for begins, ends in outside(shifts, off[person], now):
                begins, ends = (f"{at.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}" for at in (begins, ends))
                query = urllib.parse.urlencode({"deviceId": phones[entry["id"]], "from": begins, "to": ends})
                call("DELETE", f"{TRACCAR}/positions?{query}", login)
            call("PUT", f"{TRACCAR}/calendars/{entry['id']}", login, {**entry, "attributes": {"cleaned": True}})
            print("deleted what was stored outside working hours", flush=True)
        ids[person] = entry["id"]
    return ids


def expired(phone, now):
    heard = phone["lastUpdate"]
    return not heard or now - datetime.fromisoformat(heard) > KEEP_SWITCHED_OFF


def sync(company, now):
    people, login = staff(company), company["traccar"]
    wanted = {person[CODE]: person["name"] for person in people}
    calendars = sync_calendars(company, people, now)
    phones = {phone["uniqueId"]: phone for phone in call("GET", f"{TRACCAR}/devices", login)}
    for code, person in wanted.items():
        phone = phones.get(code)
        if phone is None:
            call("POST", f"{TRACCAR}/devices", login, {"name": person, "uniqueId": code, "calendarId": calendars[person]})
            print("added a phone", flush=True)
        elif phone["disabled"] or phone["name"] != person or phone["calendarId"] != calendars[person]:
            right = {"disabled": False, "name": person, "calendarId": calendars[person]}
            call("PUT", f"{TRACCAR}/devices/{phone['id']}", login, {**phone, **right})
            print("corrected a phone", flush=True)
    for code, phone in phones.items():
        if code in wanted:
            continue
        if not phone["disabled"]:
            call("PUT", f"{TRACCAR}/devices/{phone['id']}", login, {**phone, "disabled": True})
            print("switched off a phone", flush=True)
        elif expired(phone, now):
            call("DELETE", f"{TRACCAR}/devices/{phone['id']}", login)
            if phone["calendarId"] and phone["name"] not in calendars:
                call("DELETE", f"{TRACCAR}/calendars/{phone['calendarId']}", login)
            print("deleted a phone", flush=True)


def main():
    companies = json.loads(base64.b64decode(os.environ["COMPANIES"]))
    while True:
        failed = False
        for number, company in enumerate(companies, 1):
            try:
                sync(company, datetime.now(timezone.utc))
            except (OSError, ValueError, KeyError) as error:
                # An HTTP error names its address, which can hold a staff record's ID.
                status = getattr(error, "code", "")
                print(f"company {number} failed: {type(error).__name__} {status}", file=sys.stderr, flush=True)
                failed = True
        time.sleep(EVERY)
        if failed:
            # Ends the container, so a lasting failure shows up as restarting.
            sys.exit(1)


if __name__ == "__main__":
    main()
