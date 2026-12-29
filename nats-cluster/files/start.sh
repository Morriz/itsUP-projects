#!/bin/sh
# Starts the server on its configuration, with the keys and ids of the
# computers it admits. They come from the encrypted secrets, since this
# repository is public. Without one of them the server does not start.
set -eu

template=/etc/nats/instrukt.conf
config=/tmp/instrukt.conf

umask 077
sed \
  -e "s/@HOME_KEY@/${HOME_KEY:?}/g" -e "s/@HOME_ID@/${HOME_ID:?}/g" \
  -e "s/@INGRESS_KEY@/${INGRESS_KEY:?}/g" -e "s/@INGRESS_ID@/${INGRESS_ID:?}/g" \
  -e "s/@BUILD_KEY@/${BUILD_KEY:?}/g" -e "s/@BUILD_ID@/${BUILD_ID:?}/g" \
  "$template" >"$config"

exec nats-server -c "$config"
