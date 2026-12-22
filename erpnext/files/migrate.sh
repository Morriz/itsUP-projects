#!/usr/bin/env bash
# Migrate each site once per ERPNext image. Compose reruns this job on every
# apply, but patches, schema and fixtures only change with the image.
#
# To force a migration, for example after restoring an older database, delete
# sites/<site>/.migrated-image and apply again.
set -euo pipefail

: "${ERPNEXT_IMAGE:?must name the image being deployed}"

for config in sites/*/site_config.json; do
  [[ -f $config ]] || continue
  site_dir=$(dirname "$config")
  site=$(basename "$site_dir")
  marker="$site_dir/.migrated-image"
  if [[ -f $marker && $(<"$marker") == "$ERPNEXT_IMAGE" ]]; then
    echo "site '$site' already migrated for $ERPNEXT_IMAGE - skipping"
    continue
  fi
  bench --site "$site" migrate
  echo "$ERPNEXT_IMAGE" >"$marker"
done
