#!/bin/sh
# Once a day: forget locations older than KEEP_DAYS, and everything left behind
# by phones that were removed. Traccar does neither itself. A failure ends the
# container, so it shows up as restarting and is tried again.
set -eu

while :; do
  psql -X -q -v ON_ERROR_STOP=1 -v keep="$KEEP_DAYS days" <<'SQL'
BEGIN;
UPDATE tc_devices SET positionid = NULL
  WHERE positionid IN (SELECT id FROM tc_positions WHERE fixtime < now() - :'keep'::interval);
DELETE FROM tc_positions
  WHERE fixtime < now() - :'keep'::interval
     OR deviceid NOT IN (SELECT id FROM tc_devices);
DELETE FROM tc_events
  WHERE eventtime < now() - :'keep'::interval
     OR deviceid NOT IN (SELECT id FROM tc_devices);
COMMIT;
SQL
  sleep 86400
done
