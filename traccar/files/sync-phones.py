"""Keep each company's phones equal to its staff records.

Every active staff record with a login gets a random phone code in ERPNext's own
field `attendance_device_id`, and a phone in Traccar with that code. Clearing the
field gives a new code; a person who leaves loses theirs. A phone whose code is no
longer on a staff record is switched off at once and deleted a week later, so a
mistake in ERPNext can be undone without losing anything.

The app sends day and night. Each phone therefore has a calendar of its person's
working hours, and Traccar drops every location outside it before storing it
(FILTER_CALENDAR). They come from the person's Shift Assignments in ERPNext, which say
what applied on which day, without the time they are away or on holiday. A phone is never
added without its calendar. When a calendar has changed, as when someone turns out to have
been away, what was stored outside it is deleted.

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
# How far ahead a calendar reaches; ERPNext plans shifts 90 days ahead.
AHEAD = timedelta(days=91)
WEEK = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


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


def staff(company):
    people = records(
        company,
        "Employee",
        ["name", CODE, "date_of_joining"],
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


def days_from(first, last):
    return {first + timedelta(days=n) for n in range((last - first).days + 1)}


def absences(company, people):
    """When each person does not work: whole days away or on holiday, and parts of a day."""
    zone = ZoneInfo(os.environ["WORK_TIMEZONE"])
    off = {person["name"]: set() for person in people}
    parts = {person["name"]: [] for person in people}
    # Half a day of leave is a whole one here: ERPNext does not say which half.
    leave = records(
        company,
        "Leave Application",
        ["employee", "from_date", "to_date"],
        [["status", "in", ["Open", "Approved"]], ["docstatus", "<", 2]],
    )
    for absence in leave:
        if absence["employee"] in off:
            off[absence["employee"]] |= days_from(*(date.fromisoformat(absence[end]) for end in ("from_date", "to_date")))
    # An absence recorded as a calendar entry (erpnext/procedure/record-absence).
    entries = records(
        company,
        "Event",
        ["all_day", "starts_on", "ends_on", "event_participants.reference_docname as employee"],
        [
            ["event_type", "=", "Public"],
            ["event_category", "=", "Other"],
            ["status", "!=", "Cancelled"],
            ["Event Participants", "reference_doctype", "=", "Employee"],
        ],
    )
    for entry in entries:
        if entry["employee"] in off:
            begins, ends = (datetime.fromisoformat(at) for at in (entry["starts_on"], entry["ends_on"] or entry["starts_on"]))
            if entry["all_day"] or not entry["ends_on"]:
                off[entry["employee"]] |= days_from(begins.date(), ends.date())
            else:
                parts[entry["employee"]].append((begins.replace(tzinfo=zone), ends.replace(tzinfo=zone)))
    for person in people:
        url = f"{company['erpnext'].rstrip('/')}/api/method/hrms.api.get_holidays_for_employee"
        query = urllib.parse.urlencode({"employee": person["name"]})
        holidays = call("GET", f"{url}?{query}", company["login"])["message"]
        off[person["name"]] |= {date.fromisoformat(day["holiday_date"]) for day in holidays}
    return off, parts


def without(working, parts):
    """The working periods with parts of them taken out."""
    for gone, back in parts:
        pieces = [piece for begins, ends in working for piece in ((begins, min(ends, gone)), (max(begins, back), ends))]
        working = [(begins, ends) for begins, ends in pieces if begins < ends]
    return working


def working_hours(company, people, now):
    """Each person's working periods, from as far back as locations are kept."""
    zone = ZoneInfo(os.environ["WORK_TIMEZONE"])
    usual_days = os.environ["WORK_DAYS"].split(",")
    usual = tuple(clock.fromisoformat(os.environ[at]) for at in ("WORK_STARTS", "WORK_ENDS"))
    # ERPNext writes 7:00:00 for a time before ten.
    hours = {
        shift["name"]: tuple(clock.fromisoformat(shift[at].split(".")[0].zfill(8)) for at in ("start_time", "end_time"))
        for shift in records(company, "Shift Type", ["name", "start_time", "end_time"], [])
    }
    # Whole weeks, so that a calendar changes once a week and not every day.
    monday = now.date() - timedelta(days=now.weekday())
    first, last = monday - KEPT - timedelta(days=7), monday + AHEAD
    joined = {person["name"]: date.fromisoformat(person["date_of_joining"]) for person in people}
    planned = {}
    fields = ["employee", "shift_type", "start_date", "end_date", "status"]
    for shift in records(company, "Shift Assignment", fields, [["docstatus", "=", 1]]):
        person, begins = shift["employee"], date.fromisoformat(shift["start_date"])
        ends = date.fromisoformat(shift["end_date"]) if shift["end_date"] else last
        # ERPNext sets a shift that is over to Inactive; one still to come was switched off.
        if person not in joined or (shift["status"] == "Inactive" and ends >= now.date()):
            continue
        days = planned.setdefault(person, {})
        for day in days_from(max(first, begins), min(last, ends)):
            days.setdefault(day, set()).add(hours[shift["shift_type"]])
    (off, parts), found = absences(company, people), {}
    for person, start in joined.items():
        found[person] = []
        for day in sorted(day for day in days_from(first, last) - off[person] if day >= start):
            if person in planned:
                today = planned[person].get(day, set())
            else:  # the usual hours, until ERPNext has someone's own
                today = {usual} if WEEK[day.weekday()] in usual_days else set()
            for begins, ends in sorted(today):
                until = day + timedelta(days=ends <= begins)  # a night shift ends the next day
                found[person].append((datetime.combine(day, begins, zone), datetime.combine(until, ends, zone)))
        found[person] = without(found[person], parts[person])
    return found


def utc(at, form):
    return at.astimezone(timezone.utc).strftime(form)


def calendar(working):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//sync-phones//EN"]
    for begins, ends in working:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{utc(begins, '%Y%m%dT%H%M%SZ')}-{utc(ends, '%Y%m%dT%H%M%SZ')}",
            "DTSTAMP:20260101T000000Z",
            f"DTSTART:{utc(begins, '%Y%m%dT%H%M%SZ')}",
            f"DTEND:{utc(ends, '%Y%m%dT%H%M%SZ')}",
            "END:VEVENT",
        ]
    return base64.b64encode("\r\n".join([*lines, "END:VCALENDAR", ""]).encode()).decode()


def outside(working, now):
    """The periods without work, as far back as locations are kept."""
    start = now - KEPT
    for begins, ends in sorted(working):
        if begins > start:
            yield start, min(begins, now)
        start = max(start, ends)
        if start >= now:
            return
    yield start, now


def sync_calendars(company, people, now):
    """The Traccar calendar of each person, by staff record."""
    login = company["traccar"]
    known = {entry["name"]: entry for entry in call("GET", f"{TRACCAR}/calendars", login)}
    phones = {}  # a person who got a new code has two for a while
    for phone in call("GET", f"{TRACCAR}/devices", login):
        phones.setdefault(phone["calendarId"], []).append(phone["id"])
    ids = {}
    for person, working in working_hours(company, people, now).items():
        entry, data = known.get(person), calendar(working)
        if entry is None:
            entry = call("POST", f"{TRACCAR}/calendars", login, {"name": person, "data": data})
            print("added working hours", flush=True)
        elif entry["data"] != data:
            entry = {**entry, "data": data, "attributes": {}}
            call("PUT", f"{TRACCAR}/calendars/{entry['id']}", login, entry)
            print("changed working hours", flush=True)
        # A round after a change, when the phone follows the calendar and hours that are
        # recorded one after another are all there, and until it has succeeded.
        elif entry["id"] in phones and not entry["attributes"].get("cleaned"):
            for begins, ends in outside(working, now):
                begins, ends = (utc(at, "%Y-%m-%dT%H:%M:%SZ") for at in (begins, ends))
                for phone in phones[entry["id"]]:
                    query = urllib.parse.urlencode({"deviceId": phone, "from": begins, "to": ends})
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
