"""Keep each company's phones equal to its staff records.

Every active staff record with a login gets a random phone code in ERPNext's own
field `attendance_device_id`, and a phone in Traccar with that code. Clearing the
field gives a new code; a person who leaves loses theirs. A phone whose code is no
longer on a staff record is switched off at once and deleted a week later, so a
mistake in ERPNext can be undone without losing anything.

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
from datetime import datetime, timedelta, timezone

TRACCAR = "http://traccar:8082/api"
EVERY = 120
KEEP_SWITCHED_OFF = timedelta(days=7)
CODE = "attendance_device_id"


def call(method, url, login, body=None):
    request = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": login, "Accept": "application/json", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"null")


def staff(company):
    query = urllib.parse.urlencode(
        {
            "filters": json.dumps([["status", "=", "Active"], ["user_id", "is", "set"]]),
            "fields": json.dumps(["name", CODE]),
            "limit_page_length": 0,
        }
    )
    url = company["erpnext"].rstrip("/") + "/api/resource/Employee"
    people = call("GET", f"{url}?{query}", company["login"])["data"]
    for person in people:
        if not person[CODE]:
            code = secrets.token_hex(12)
            call("PUT", f"{url}/{urllib.parse.quote(person['name'])}", company["login"], {CODE: code})
            person[CODE] = code
            print("gave a code", flush=True)
    return {person[CODE]: person["name"] for person in people}


def expired(phone, now):
    heard = phone["lastUpdate"]
    return not heard or now - datetime.fromisoformat(heard) > KEEP_SWITCHED_OFF


def sync(company, now):
    wanted, login = staff(company), company["traccar"]
    phones = {phone["uniqueId"]: phone for phone in call("GET", f"{TRACCAR}/devices", login)}
    for code, person in wanted.items():
        phone = phones.get(code)
        if phone is None:
            call("POST", f"{TRACCAR}/devices", login, {"name": person, "uniqueId": code})
            print("added a phone", flush=True)
        elif phone["disabled"] or phone["name"] != person:
            call("PUT", f"{TRACCAR}/devices/{phone['id']}", login, {**phone, "disabled": False, "name": person})
            print("corrected a phone", flush=True)
    for code, phone in phones.items():
        if code in wanted:
            continue
        if not phone["disabled"]:
            call("PUT", f"{TRACCAR}/devices/{phone['id']}", login, {**phone, "disabled": True})
            print("switched off a phone", flush=True)
        elif expired(phone, now):
            call("DELETE", f"{TRACCAR}/devices/{phone['id']}", login)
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
