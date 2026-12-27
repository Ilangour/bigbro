#!/usr/bin/env bash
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
. ./tailscale.sh  # setting()
DATA=$(realpath "$(setting DATA_DIR ../../data)")
target=""  # restore folder, mounted only for restore-test
export RESTIC_PASSWORD_FILE="$PWD/secrets/restic-password"
: "${RESTIC_REPOSITORY:?Set RESTIC_REPOSITORY: see the top of backup.sh}"
export RESTIC_REPOSITORY

# restic from its official image (pinned): nothing to install. Paths are mounted at the same place
# inside, so restic sees the real paths. ponytail: local folder and s3 destinations only; an sftp
# destination also needs ~/.ssh and a passwd entry inside the container.
restic() {
  # --mount and not -v, which makes an empty folder of root's where the disk should be.
  local repo=(); case "$RESTIC_REPOSITORY" in /*) repo=(--mount "type=bind,\"src=$RESTIC_REPOSITORY\",\"dst=$RESTIC_REPOSITORY\"") ;; esac
  mkdir -p "$HOME/.cache/restic"
  docker run --rm --user "$(id -u):$(id -g)" -e RESTIC_REPOSITORY -e RESTIC_PASSWORD_FILE \
    -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e RESTIC_CACHE_DIR=/cache -v "$HOME/.cache/restic:/cache" \
    -v "$DATA:$DATA:ro" -v "$PWD/secrets:$PWD/secrets:ro" ${repo[@]+"${repo[@]}"} ${target:+-v "$target:$target"} \
    restic/restic:0.18.1 "$@"
}

# Before anything else: the disk is there, and no lock is left by a power cut, which would refuse every later backup.
# Plain unlock keeps the lock of a backup still running (less than 30 min old, renewed every 5).
ready() {
  case "$RESTIC_REPOSITORY" in /*) [ -e "$RESTIC_REPOSITORY/config" ] ||
    { echo "The backup folder $RESTIC_REPOSITORY is not there, or is empty: is the disk plugged in?" >&2; exit 1; } ;; esac
  restic unlock
}

# on_board <owner> <list of erased recordings>: is one of them still in their dashboard? dashboard.py takes it out
# at its next run, and until then the board of today holds its words. A part that was waiting to be read again is in no
# batch: forgotten.json lists those already dealt with (no such file: a dashboard that never had to).
on_board() {
  local home="$DATA/dashboard/$1" names name
  names=$(sed -nE 's/^([0-9]{4}(-[0-9]{2}){2}_[0-9]{2}(-[0-9]{2}){2} [0-9]{1,4})\.m4a$/"\1.json"/p' "$2")
  [ -n "$names" ] || return 1
  [ ! -f "$home/batches.json" ] || ! grep -qF "$names" "$home/batches.json" || return 0
  [ -f "$home/forgotten.json" ] || return 1
  while IFS= read -r name; do
    grep -qF "$name" "$home/forgotten.json" || return 0
  done <<< "$names"
  return 1
}

# same <folder of data/> <restored data>: compares each file the backup has. Erased or written again since is no error.
same() {
  local file live
  identical=0
  [ -d "$2/$1" ] || return 0
  while IFS= read -r -d '' file; do
    live=$DATA/${file#"$2/"}
    if [ ! -e "$live" ]; then gone=$((gone + 1))
    elif cmp -s "$file" "$live"; then identical=$((identical + 1))
    elif [ "$live" -nt "$file" ]; then changed=$((changed + 1))
    else echo "Differs: $live"; return 1; fi
  done < <(find "$2/$1" -type f -print0)
}

case "${1:-backup}" in
  init)
    # Not -p: only the last folder is made, never the place of a disk that is absent.
    case "$RESTIC_REPOSITORY" in /*) [ -d "$RESTIC_REPOSITORY" ] || mkdir "$RESTIC_REPOSITORY" ||
      { echo "The backup folder $RESTIC_REPOSITORY cannot be made: is the disk plugged in?" >&2; exit 1; } ;; esac
    [ -s "$RESTIC_PASSWORD_FILE" ] || (umask 077; openssl rand -base64 32 > "$RESTIC_PASSWORD_FILE")
    restic init
    echo "Copy secrets/restic-password to your password manager now."
    ;;
  backup)
    ready
    # Audio its owner chose to delete, recordings they erased (written by the transcriber): not saved, and
    # taken out of the earlier backups too.
    left_out="$DATA/backup-exclude.txt" now=() before=()
    [ ! -s "$left_out" ] || { now+=(--exclude-file "$left_out"); before+=(--exclude-file "$left_out"); }
    # The words of an erased recording are also in the dashboard. After an erasure, the earlier dashboards of this
    # person leave the backup; the one of tonight stays. data/.backup-cleaned/<owner>: what was erased at the last
    # cleaning. Done again at the next backup if tonight's dashboard may still hold these words.
    main=$(setting DEFAULT_OWNER me) cleaned="$DATA/.backup-cleaned" prune=()
    mkdir -p "$cleaned"
    rm -f "$cleaned"/*.new
    for list in "$DATA"/erased/*.txt; do
      owner=$(basename "$list" .txt)
      [ -s "$list" ] && ! cmp -s "$list" "$cleaned/$owner" || continue
      before+=(--exclude "dashboard/$owner" --exclude "inbox/$owner/dashboard.json")
      [ "$owner" != "$main" ] || before+=(--exclude inbox/dashboard.json)
      prune=(--max-unused 0)  # else restic may keep up to 5% of what nothing uses any more
      cp "$list" "$cleaned/$owner.new"
      ! on_board "$owner" "$cleaned/$owner.new" || { rm "$cleaned/$owner.new"; echo "The dashboard of $owner may still hold what they erased: cleaned again at the next backup."; }
    done
    # Left there when this person got their own folder: dashboard.py no longer writes it, so nothing would clean it.
    [ ! -d "$DATA/inbox/$main" ] || now+=(--exclude "$DATA/inbox/dashboard.json")

    # Tonight's backup first, and only the earlier ones are written again: whatever fails, a complete one is there.
    earlier=$(restic snapshots --host bigbro --json)
    earlier=$(grep -o '"id":"[0-9a-f]\{64\}"' <<< "$earlier" | cut -d '"' -f 4) || true
    restic backup --host bigbro ${now[@]+"${now[@]}"} --exclude "$DATA/bench" --exclude "$DATA/webdav-locks" "$DATA" "$PWD/secrets"
    if [ -n "$earlier" ] && [ ${#before[@]} -gt 0 ]; then  # without ids, restic would take them all
      # shellcheck disable=SC2086
      restic rewrite --forget "${before[@]}" $earlier
    fi
    for list in "$cleaned"/*.new; do  # looked at again: the board may have been written during the backup
      owner=$(basename "$list" .new)
      [ ! -f "$list" ] || ! on_board "$owner" "$list" || rm "$list"
    done
    restic forget --host bigbro --keep-daily 7 --keep-weekly 5 --keep-monthly 12
    # Not "forget --prune", which does nothing on the days no backup expires: what was taken out would stay.
    restic prune ${prune[@]+"${prune[@]}"}
    for list in "$cleaned"/*.new; do  # last: if anything above failed, all of it is done again
      [ ! -f "$list" ] || mv "$list" "${list%.new}"
    done
    restic check
    touch "$DATA/.last-backup"  # read by check.sh
    ;;
  restore-test)
    # Restores the latest backup in a temporary folder and compares it with the live data.
    ready
    dir=$(cd "$(mktemp -d)" && pwd -P); target=$dir
    trap 'rm -rf "$dir"' EXIT
    restic restore latest --host bigbro --target "$dir" --include "$DATA/transcripts" --include "$DATA/voices"
    gone=0 changed=0
    same voices "$dir$DATA"; voices=$identical
    same transcripts "$dir$DATA"
    if [ "$identical" -eq 0 ] && [ -n "$(find "$DATA/transcripts" -type f -name '*.json' | head -n 1)" ]; then
      echo "No transcript could be compared: none of this backup is still here."; exit 1
    fi
    echo "Restore test OK: $identical files of transcripts and $voices of voices restored identical." \
      "Since the backup: $gone erased, $changed written again."
    ;;
  *) sed -n 2,10p "$0"; exit 2 ;;
esac
