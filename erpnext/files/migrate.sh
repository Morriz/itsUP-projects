#!/usr/bin/env bash
# Migrate each site once per ERPNext image. Compose reruns this job on every
# apply, but patches, schema and fixtures only change with the image.
#
# The image a site was last migrated for is kept in that site's own database,
# so restoring an older dump brings its older marker back and the next apply
# migrates it. The marker is removed before a migration starts: a site whose
# migration did not finish counts as migrated for no image at all.
set -euo pipefail

: "${ERPNEXT_IMAGE:?must name the image being deployed}"

MARKER=__itsup_migrated_image

sql() {
  bench --site "$1" mariadb --batch --skip-column-names --execute "$2"
}

for config in sites/*/site_config.json; do
  [[ -f $config ]] || continue
  site=$(basename "$(dirname "$config")")
  # No marker table yet, or an unreadable one, means: migrate.
  migrated_for=$(sql "$site" "SELECT image FROM $MARKER" 2>/dev/null) || migrated_for=
  if [[ $migrated_for == "$ERPNEXT_IMAGE" ]]; then
    echo "site '$site' already migrated for $ERPNEXT_IMAGE - skipping"
    continue
  fi
  sql "$site" "DROP TABLE IF EXISTS $MARKER"
  bench --site "$site" migrate
  sql "$site" "CREATE TABLE $MARKER AS SELECT '$ERPNEXT_IMAGE' AS image"
done
