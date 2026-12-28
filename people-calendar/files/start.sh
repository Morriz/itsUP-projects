#!/bin/sh
set -eu
umask 077
cd /tmp
echo '7498ba0a1049363dbcfc04d74ff47b2a1a83d48b91c135d3c7adf513d4d59307  /release/publisher.tar.gz' | sha256sum -c -
mkdir bundle
tar -xzf /release/publisher.tar.gz -C bundle
python -m pip install --no-index --disable-pip-version-check --no-cache-dir --require-hashes --only-binary=:all: --find-links=bundle/wheels --target=/tmp/runtime -r bundle/requirements.txt -q
export PYTHONPATH=/tmp/runtime
exec python -B /release/supervise.py
