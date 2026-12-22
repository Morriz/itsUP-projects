"""Send an itsUP alert to the owner's Telegram chat.

Run by `alert.command` in itsup.yml: the alert body arrives on stdin and the
failed unit's name in ITSUP_ALERT_UNIT. Exits non-zero unless Telegram accepts
the message.

The bot token and chat id are read here from the itsUP secrets rather than
passed as `${VAR}` arguments, because process arguments are readable by every
user on the host.
"""

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.data import load_secrets  # noqa: E402

TOKEN_KEY = "TELEGRAM_BOT_TOKEN"
CHAT_KEY = "TELEGRAM_CHAT_ID"
MAX_UNITS = 4096  # sendMessage text limit, counted in UTF-16 units
MAX_HEADLINE_UNITS = 512
CUT_MARKER = "\n[... earlier lines left out ...]\n"
TIMEOUT_SECONDS = 10  # itsUP stops this command after 30 seconds


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def first_units(text: str, count: int) -> str:
    return text.encode("utf-16-le")[: count * 2].decode("utf-16-le", "ignore")


def last_units(text: str, count: int) -> str:
    return text.encode("utf-16-le")[-count * 2 :].decode("utf-16-le", "ignore")


def fit(text: str) -> str:
    """Keep the headline and the newest lines when the text is too long."""
    if units(text) <= MAX_UNITS:
        return text
    headline = first_units(text.split("\n", 1)[0], MAX_HEADLINE_UNITS)
    return headline + CUT_MARKER + last_units(text, MAX_UNITS - units(headline + CUT_MARKER))


def compose(raw: bytes) -> str:
    decoded = raw.decode("utf-8", "replace")
    text = "".join(c for c in decoded if c in "\n\t" or c.isprintable()).strip()
    return fit(text or f"itsUP alert: {os.environ.get('ITSUP_ALERT_UNIT', 'unknown unit')}")


def send(token: str, chat_id: str, text: str) -> str | None:
    """Send the message; return None on success, else a reason without secrets."""
    payload = {"chat_id": chat_id, "text": text, "link_preview_options": {"is_disabled": True}}
    try:
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return None if json.load(response).get("ok") is True else "Telegram refused the message"
    except urllib.error.HTTPError as exc:
        return f"Telegram refused the message (HTTP {exc.code})"
    except Exception as exc:  # the exception text may contain the URL, which holds the token
        return f"could not reach Telegram ({type(exc).__name__})"


def main() -> int:
    secrets = load_secrets(None)
    missing = [key for key in (TOKEN_KEY, CHAT_KEY) if not secrets.get(key)]
    if missing:
        print(f"telegram-alert: missing secret {', '.join(missing)}", file=sys.stderr)
        return 1

    error = send(secrets[TOKEN_KEY], secrets[CHAT_KEY], compose(sys.stdin.buffer.read()))
    if error:
        print(f"telegram-alert: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
