"""Answers Traccar's address questions from the photon service.

Traccar reads a street only from a numbered house, and leaves out the names of
streets and buildings. This passes on the nearest house or street, or else the
nearest known place, as one line in `label`, which Traccar shows as it is. The
line names the village (`district`) next to the municipality (`city`), because
an address in the countryside is known by its village.
"""

import json
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PHOTON = "http://photon:2322/reverse"
CLOSEST = [("layer", "house"), ("layer", "street")]


def nearest(place, layers):
    query = urllib.parse.urlencode([*place, ("lang", "en"), *layers])
    with urllib.request.urlopen(f"{PHOTON}?{query}", timeout=8) as response:
        return json.load(response)["features"]


def label(place):
    street = " ".join(place[key] for key in ("street", "housenumber") if key in place)
    town = place.get("city") or place.get("county")
    parts = [place.get("name"), street, place.get("locality"), place.get("district"), town]
    parts += [place.get("postcode"), place.get("country")]
    return ", ".join(dict.fromkeys(part for part in parts if part))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        asked = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        try:
            place = [(key, float(asked[key][0])) for key in ("lat", "lon")]
        except (KeyError, ValueError):
            self.send_error(400)
            return
        try:
            features = nearest(place, CLOSEST) or nearest(place, [])
        except OSError:
            self.send_error(502)
            return
        found = [{"properties": {"label": label(feature["properties"])}} for feature in features]
        body = json.dumps({"features": found}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        """Keeps locations out of the log."""


ThreadingHTTPServer(("", 8080), Handler).serve_forever()
