#!/bin/sh
# Once a day: forget locations older than KEEP_DAYS, and everything left behind
# by phones that were removed. Traccar does neither itself. A failure ends the
# container, so it shows up as restarting and is tried again.
set -eu

# Traccar also notes on the phone itself where it last stopped, for its own alerts,
# which nobody here uses. That place would outlive the locations and end up in the
# backups, so it is never stored.
psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
CREATE OR REPLACE FUNCTION forget_last_stop() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.motionlatitude := 0;
  NEW.motionlongitude := 0;
  RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER forget_last_stop BEFORE INSERT OR UPDATE ON tc_devices
  FOR EACH ROW EXECUTE FUNCTION forget_last_stop();
UPDATE tc_devices SET motionlatitude = 0 WHERE motionlatitude <> 0 OR motionlongitude <> 0;
COMMIT;
SQL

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
