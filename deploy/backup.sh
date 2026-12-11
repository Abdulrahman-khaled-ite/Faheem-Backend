#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${PGDATABASE:?set the approved database}"
: "${FAHEEM_AGE_RECIPIENT:?set the offsite encryption recipient}"
: "${FAHEEM_BACKUP_DIR:?set the protected staging directory}"
: "${FAHEEM_ARTIFACT_DIR:?set the source artifact directory}"

rotate_snapshots() {
    find "$1" -mindepth 1 -maxdepth 1 -type d \( -name 'snapshot-????????T??????Z-??????' \
        -o -name '.snapshot-????????T??????Z-??????' -o -name '.snapshot-????????T??????Z-??????-??????' \) \
        -mmin +43199 -print0 |
        while IFS= read -r -d '' expired; do
            for file in core.dump.age core.dump.age.partial artifacts.tar.gz.age artifacts.tar.gz.age.partial SHA256SUMS; do
                rm -f -- "$expired/$file"
            done
            rmdir -- "$expired"
        done
}

offsite=${FAHEEM_OFFSITE_MOUNT:-}
if [[ -n "$offsite" ]]; then
    mountpoint -q -- "$offsite"
    [[ "$(realpath -- "$offsite")" != "$(realpath -- "$FAHEEM_BACKUP_DIR")" ]]
    rotate_snapshots "$offsite"
fi
rotate_snapshots "$FAHEEM_BACKUP_DIR"

timestamp=$(date -u +%Y%m%dT%H%M%SZ)
target=$(mktemp -d -- "${FAHEEM_BACKUP_DIR%/}/.snapshot-${timestamp}-XXXXXX")
pg_dump --format=custom --no-owner --no-acl |
    age --encrypt --recipient "$FAHEEM_AGE_RECIPIENT" --output "$target/core.dump.age.partial"
tar -czf - -C "$FAHEEM_ARTIFACT_DIR" . |
    age --encrypt --recipient "$FAHEEM_AGE_RECIPIENT" --output "$target/artifacts.tar.gz.age.partial"
mv -- "$target/core.dump.age.partial" "$target/core.dump.age"
mv -- "$target/artifacts.tar.gz.age.partial" "$target/artifacts.tar.gz.age"
(cd "$target" && sha256sum core.dump.age artifacts.tar.gz.age > SHA256SUMS)
name=${target##*/}
name=${name#.}
mv -T -- "$target" "${FAHEEM_BACKUP_DIR%/}/$name"
target="${FAHEEM_BACKUP_DIR%/}/$name"
if [[ -n "$offsite" ]]; then
    upload=$(mktemp -d -- "${offsite%/}/.$name-XXXXXX")
    cp -- "$target"/{core.dump.age,artifacts.tar.gz.age,SHA256SUMS} "$upload/"
    (cd "$upload" && sha256sum --check --status SHA256SUMS)
    mountpoint -q -- "$offsite"
    mv -T -- "$upload" "${offsite%/}/$name"
    printf '%s\n' "${offsite%/}/$name"
else
    printf '%s\n' "$target"
fi
