#!/usr/bin/env bash
set -euo pipefail

SITES_FILE=/opt/erpnext/sites.json

wait-for-it -t 120 erpnext-db:3306
wait-for-it -t 120 erpnext-redis-cache:6379
wait-for-it -t 120 erpnext-redis-queue:6379

start=$(date +%s)
until [[ -n $(grep -hs ^ sites/common_site_config.json | jq -r '.db_host // empty') ]] &&
  [[ -n $(grep -hs ^ sites/common_site_config.json | jq -r '.redis_cache // empty') ]] &&
  [[ -n $(grep -hs ^ sites/common_site_config.json | jq -r '.redis_queue // empty') ]]; do
  echo "Waiting for sites/common_site_config.json to be created"
  sleep 5
  if (($(date +%s) - start > 120)); then
    echo "could not find sites/common_site_config.json with required keys"
    exit 1
  fi
done
echo "sites/common_site_config.json found"

SITE_COUNT=$(jq -r 'length' "$SITES_FILE")
if ((SITE_COUNT < 1)); then
  echo "sites.json must declare at least one site"
  exit 1
fi
jq -e '([.[].name] | length) == ([.[].name] | unique | length)' "$SITES_FILE" >/dev/null

jq -c '.[]' "$SITES_FILE" | while IFS= read -r site; do
  SITE_NAME=$(echo "$site" | jq -r '.name // empty')
  ADMIN_PASSWORD_ENV=$(echo "$site" | jq -r '.admin_password_env // empty')
  if [[ -z $SITE_NAME || -z $ADMIN_PASSWORD_ENV ]]; then
    echo "each sites.json entry requires name and admin_password_env"
    exit 1
  fi
  if [[ ! $ADMIN_PASSWORD_ENV =~ ^[A-Z][A-Z0-9_]*$ ]]; then
    echo "invalid admin password variable name for site '$SITE_NAME'"
    exit 1
  fi
  ADMIN_PASSWORD=$(printenv "$ADMIN_PASSWORD_ENV" || true)
  if [[ -z $ADMIN_PASSWORD ]]; then
    echo "missing admin password variable '$ADMIN_PASSWORD_ENV' for site '$SITE_NAME'"
    exit 1
  fi
  if [ -d "sites/$SITE_NAME" ]; then
    echo "site '$SITE_NAME' already exists - skipping create (idempotent re-apply)"
  else
    bench new-site --mariadb-user-host-login-scope='%' --admin-password="$ADMIN_PASSWORD" \
      --db-root-username=root --db-root-password="$DB_ROOT_PASSWORD" --install-app erpnext "$SITE_NAME"
  fi
  bench --site "$SITE_NAME" set-config host_name "https://$SITE_NAME"
  echo "$site" | jq -r '(.apps // [])[]' | while IFS= read -r APP; do
    if [[ ! $APP =~ ^[a-z][a-z0-9_]*$ ]]; then
      echo "invalid app name '$APP' for site '$SITE_NAME'"
      exit 1
    fi
    if bench --site "$SITE_NAME" list-apps | awk '{print $1}' | grep -qx "$APP"; then
      echo "app '$APP' already installed on '$SITE_NAME' - skipping (idempotent re-apply)"
    else
      bench --site "$SITE_NAME" install-app "$APP"
    fi
  done
done

# Apply only explicitly managed accounts. A null entry withdraws that account's binding.
if [[ -n ${CALENDAR_PUBLISHER_BINDINGS_B64:-} ]]; then
  env/bin/python - "$SITES_FILE" <<'PY'
import base64
import json
import os
import sys
from pathlib import Path

import frappe
from frappe.installer import update_site_config

key = "calendar_publisher_bindings"
declared = {entry["name"] for entry in json.loads(Path(sys.argv[1]).read_text())}
changes = json.loads(base64.b64decode(os.environ.pop("CALENDAR_PUBLISHER_BINDINGS_B64"), validate=True))
if not isinstance(changes, dict) or not changes.keys() <= declared:
    raise SystemExit("Calendar bindings must address declared sites")

for site, accounts in changes.items():
    if not isinstance(accounts, dict) or not accounts:
        raise SystemExit("Expected a mapping of calendar accounts")
    for user, binding in accounts.items():
        if not user or user != user.strip().lower() or "@" not in user:
            raise SystemExit("Invalid calendar account")
        if binding is not None and (
            not isinstance(binding, dict)
            or binding.get("site_fqdn") != site
            or not binding.get("company")
            or not binding.get("display_name_field")
            or type(binding.get("absences")) is not bool
        ):
            raise SystemExit("Invalid or mismatched calendar binding")

for site, accounts in changes.items():
    frappe.init(site=site, sites_path="sites")
    try:
        path = Path(frappe.local.site_path) / "site_config.json"
        current = json.loads(path.read_text()).get(key, {})
        if not isinstance(current, dict):
            raise SystemExit("Unexpected calendar configuration")
        updated = current.copy()
        for user, binding in accounts.items():
            if binding is None:
                updated.pop(user, None)
            else:
                updated[user] = binding
        if updated != current:
            update_site_config(key, updated, validate=False)
            if json.loads(path.read_text()).get(key) != updated:
                raise SystemExit("Calendar configuration read-back failed")
    finally:
        frappe.destroy()
PY
fi
