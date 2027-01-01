#!/bin/sh
set -eu
umask 077
cd /tmp
echo 'c522797f30b7de1ab28d081c3a0505a982198007b679f50e1f8b61de57d86a96  /release/publisher.tar.gz' | sha256sum -c -
mkdir bundle
tar -xzf /release/publisher.tar.gz -C bundle
python -m pip install --no-index --disable-pip-version-check --no-cache-dir --require-hashes --only-binary=:all: --find-links=bundle/wheels --target=/tmp/runtime -r bundle/requirements.txt -q
export PYTHONPATH=/tmp/runtime
exec python -B /release/supervise.py
