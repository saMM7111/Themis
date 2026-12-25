# Run inside a disposable Themis PostgreSQL container after the browser test.
set -eu

if [ "${THEMIS_DISPOSABLE_STACK:-}" != "1" ]; then
  echo "This check requires a disposable PostgreSQL stack." >&2
  exit 1
fi

: "${POSTGRES_USER:?}" "${POSTGRES_DB:?}"
restore_db="themis_restore_check_$$"
umask 077
archive="$(mktemp)"
created=0

cleanup() {
  rm -f "$archive"
  if [ "$created" -eq 1 ]; then
    dropdb -U "$POSTGRES_USER" "$restore_db"
  fi
}
trap cleanup EXIT

snapshot_summary() {
  psql -X -U "$POSTGRES_USER" -d "$1" -v ON_ERROR_STOP=1 -At <<'SQL'
SELECT version_num,
       (SELECT count(*) FROM snapshots),
       (SELECT count(*) FROM files),
       (SELECT count(*) FROM documents WHERE status = 'completed')
FROM alembic_version;
SQL
}

expected="$(snapshot_summary "$POSTGRES_DB")"
case "$expected" in
  *"|0|"*|*"|0"|"" ) echo "Run the browser test before checking restore." >&2; exit 1 ;;
esac

pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f "$archive"
createdb -U "$POSTGRES_USER" "$restore_db"
created=1
pg_restore -U "$POSTGRES_USER" -d "$restore_db" --no-owner --exit-on-error "$archive"
actual="$(snapshot_summary "$restore_db")"

if [ "$actual" != "$expected" ]; then
  echo "Restored schema revision or row counts differ from the source." >&2
  exit 1
fi
echo "Restored the schema revision, snapshots, files, and completed guides."
