"""Run one bounded publisher operation at a time. Never log preview content."""
import base64
import fcntl
import hashlib
import json
import signal
import threading
import os
from pathlib import Path
import subprocess
import sys
import time

from calendar_publisher.crypto import atomic_write_private_file
from calendar_publisher.packaging import verify_release_bundle

stopping = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: stopping.set())

verify_release_bundle(Path("/release/publisher.tar.gz"),
                      expected_sha256="7498ba0a1049363dbcfc04d74ff47b2a1a83d48b91c135d3c7adf513d4d59307")
data = Path("/data")
private = Path("/tmp/private")
private.mkdir(mode=0o700, exist_ok=True)
lock = (data / "supervisor.lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


def take(name):
    value = base64.b64decode(os.environ.pop(name), validate=True)
    if not value:
        raise ValueError("empty input")
    return value


mode = os.environ["PUBLISH_MODE"]
config = json.loads(take("CONFIG_B64"))
mappings = config["mappings"]
if (mode not in {"preview", "run"} or len(mappings) != 2 or
        {item["kind"] for item in mappings} != {"approved_absence", "company_closure"} or
        any(item["enabled"] is not (mode == "run") for item in mappings)):
    raise SystemExit("mapping selection and activation must agree")
atomic_write_private_file(private / "config", json.dumps(config).encode())
atomic_write_private_file(private / "key", take("ENVELOPE_B64"))
slots = private / "slots"
slots.mkdir(exist_ok=True)
for slot, variable in [("erp_api_token", "READER_B64"), ("ownership_key", "OWNERSHIP_B64")]:
    atomic_write_private_file(slots / slot, take(variable))

# Keep the latest encrypted grant for this exact provisioned generation.
seed = take("GRANT_B64")
generation = hashlib.sha256(seed).hexdigest()
saved = data / "grant"
grant_path = slots / "google_oauth_grant"
previous = saved.read_bytes() if saved.exists() else b""
prefix = generation.encode() + b"\n"
if previous.startswith(prefix):
    seed = previous[len(prefix):]
atomic_write_private_file(grant_path, seed)

result = private / "result"
success = Path("/tmp/success")


def invoke(operation):
    result.unlink(missing_ok=True)
    command = [sys.executable, "-B", "-m", "calendar_publisher", operation,
               "--config", private / "config", "--credentials-dir", slots,
               "--envelope-key-file", private / "key", "--state-dir", data / "state",
               "--result-file", result]
    try:
        try:
            process = subprocess.run(command, timeout=300, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        finally:
            payload = prefix + grant_path.read_bytes()
            if not saved.exists() or saved.read_bytes() != payload:
                atomic_write_private_file(saved, payload)
        record = json.loads(result.read_bytes())
        ok = process.returncode == 0 and record["status"] == "ok"
        metrics = {k: int(record["metrics"][k]) for k in
                   ("created", "updated", "deleted", "unchanged", "errors")}
        print(json.dumps(dict(operation=operation, at=int(time.time()), ok=ok,
                              code=process.returncode, failure=record["failure_class"],
                              retryable=record["retryable"], **metrics)), flush=True)
        return ok
    except subprocess.TimeoutExpired:
        print(operation, "timed out", flush=True)
        return False
    except (OSError, ValueError, KeyError, TypeError):
        print(operation, "failed without a complete result", flush=True)
        return False


while not stopping.is_set():
    start = time.monotonic()
    if invoke("check") and not stopping.is_set() and invoke(mode):
        success.touch()
    else:
        success.unlink(missing_ok=True)
    stopping.wait(max(1, 900 - (time.monotonic() - start)))
