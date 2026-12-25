#!/bin/sh
# BigBro backup with restic: encrypted on this machine before leaving it, incremental, deduplicated.
# Saves data/ (recordings, transcripts, voices, journal) and secrets/. Not the search
# database: the RAG rebuilds it from data/transcripts.
#   RESTIC_REPOSITORY  where to: an external disk (/media/…/bigbro), another machine
#                      (sftp:user@host:/path), an object storage (s3:…). Off this machine to survive a
#                      disk failure; a folder on the same disk only guards against deletion and corruption.
#   secrets/restic-password  the encryption password. Keep a copy elsewhere (password manager):
#                      without it the backup cannot be read.
# Usage: ./backup.sh init (once), ./backup.sh (daily, cron), ./backup.sh restore-test.
set -eu
cd "$(dirname "$0")"
DATA=$(realpath "${DATA_DIR:-../../data}")
target=""  # restore folder, mounted only for restore-test
export RESTIC_PASSWORD_FILE="$PWD/secrets/restic-password"
: "${RESTIC_REPOSITORY:?Set RESTIC_REPOSITORY: see the top of backup.sh}"
export RESTIC_REPOSITORY

# restic from its official image (pinned): nothing to install. Paths are mounted at the same place
# inside, so restic sees the real paths. ponytail: local folder and s3 destinations only; an sftp
# destination also needs ~/.ssh and a passwd entry inside the container.
restic() {
  repo=""; case "$RESTIC_REPOSITORY" in /*) repo="-v $RESTIC_REPOSITORY:$RESTIC_REPOSITORY" ;; esac
  mkdir -p "$HOME/.cache/restic"
  # shellcheck disable=SC2086
  docker run --rm --user "$(id -u):$(id -g)" -e RESTIC_REPOSITORY -e RESTIC_PASSWORD_FILE \
    -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e RESTIC_CACHE_DIR=/cache -v "$HOME/.cache/restic:/cache" \
    -v "$DATA:$DATA:ro" -v "$PWD/secrets:$PWD/secrets:ro" $repo ${target:+-v "$target:$target"} \
    restic/restic:0.18.1 "$@"
}

case "${1:-backup}" in
  init)
    [ -s "$RESTIC_PASSWORD_FILE" ] || (umask 077; openssl rand -base64 32 > "$RESTIC_PASSWORD_FILE")
    restic init
    echo "Copy secrets/restic-password to your password manager now."
    ;;
  backup)
    # Audio its owner chose to delete, recordings they erased (written by the transcriber): not saved, and
    # taken out of the earlier backups too.
    left_out="$DATA/backup-exclude.txt"
    [ -s "$left_out" ] || left_out=""
    restic backup --host bigbro ${left_out:+--exclude-file "$left_out"} --exclude "$DATA/bench" --exclude "$DATA/webdav-locks" "$DATA" "$PWD/secrets"
    [ -z "$left_out" ] || restic rewrite --host bigbro --forget --exclude-file "$left_out"
    restic forget --host bigbro --keep-daily 7 --keep-weekly 5 --keep-monthly 12 --prune
    restic check
    touch "$DATA/.last-backup"  # read by check.sh
    ;;
  restore-test)
    # Restores the latest backup in a temporary folder and compares it with the live data.
    dir=$(mktemp -d); target=$dir
    trap 'rm -rf "$dir"' EXIT
    restic restore latest --host bigbro --target "$dir" --include "$DATA/transcripts" --include "$DATA/voices"
    diff -r "$DATA/voices" "$dir$DATA/voices"
    # transcripts written since the backup are not in it: compare only the files the backup has
    for f in "$dir$DATA/transcripts"/*; do cmp -s "$f" "$DATA/transcripts/$(basename "$f")" || { echo "Differs: $f"; exit 1; }; done
    echo "Restore test OK: $(ls "$dir$DATA/transcripts" | wc -l) transcripts and the voices restored identical."
    ;;
  *) sed -n 2,10p "$0"; exit 2 ;;
esac
