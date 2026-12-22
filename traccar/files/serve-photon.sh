#!/bin/sh
# Looks up the address of a location here, so no location leaves this server.
# The first start builds the database from OpenStreetMap data (a few minutes).
# To refresh the map data, remove the project's `photon` directory on the host
# and restart this container.
set -eu
cd /photon

if [ ! -f photon.jar ]; then
  wget -q -O photon.tmp "https://github.com/komoot/photon/releases/download/$PHOTON_VERSION/photon-$PHOTON_VERSION.jar"
  echo "$PHOTON_SHA256  photon.tmp" | sha256sum -c -
  mv photon.tmp photon.jar
fi

if [ ! -f complete ]; then
  apk add -q zstd
  wget -q -O map.tmp "https://download1.graphhopper.com/public/$MAP-1.0-latest.jsonl.zst"
  zstd -q -t map.tmp
  rm -rf data
  mkdir data
  zstd -q -d --stdout map.tmp | java -Xmx384m -jar photon.jar import -import-file - -reverse-only -languages en -data-dir data
  rm map.tmp
  touch complete
fi

exec java -Xmx192m -jar photon.jar serve -data-dir data -listen-ip 0.0.0.0
