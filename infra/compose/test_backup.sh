#!/usr/bin/env bash
# Tests backup.sh with the real restic, on invented data and a repository of its own, in a temporary folder.
# Never touches the real data, secrets or backup.
here=$(cd "$(dirname "$0")" && pwd)
T=$(cd "$(mktemp -d)" && pwd -P) || exit 2
trap 'rm -rf "$T"' EXIT
C=$T/infra/compose D=$T/files
mkdir -p "$C/secrets" "$T"/{bin,repo,home,tmp} "$D"/{transcripts,done,voices,inbox}/{zoe,leo} "$D"/dashboard/{zoe,leo,me}/history "$D/erased"
cp "$here/backup.sh" "$here/tailscale.sh" "$C/" || exit 2
echo "DATA_DIR=$D" > "$C/.env"  # read there, as docker compose does
unset DATA_DIR DEFAULT_OWNER
export DOCKER_CONFIG=${DOCKER_CONFIG:-$HOME/.docker} HOME=$T/home TMPDIR=$T/tmp RESTIC_REPOSITORY=$T/repo
docker=$(command -v docker) || exit 2
# The real docker, each backup being made one night later, on a computer that keeps its name. When a test asks for it,
# "rewrite" fails or a restored file is altered. With an s3 repository, nothing runs: the command is written down.
cat > "$T/bin/docker" <<F
#!/bin/sh
case \$RESTIC_REPOSITORY in s3:*) echo "\$*" >> "$T/s3"; exit ;; esac
case "\$1" in run) shift; set -- run --hostname this-pc "\$@" ;; esac
case " \$* " in
  *" rewrite "*) [ ! -f "$T/no-rewrite" ] || exit 1 ;;
  *" backup --host "*) echo >> "$T/nights"; set -- "\$@" --time "2026-12-\$((10 + \$(wc -l < "$T/nights"))) 03:17:00" ;;
esac
"$docker" "\$@" || exit
case " \$* " in *" restore "*) [ ! -f "$T/alter" ] || for f in "$T"/tmp/*"$D"/transcripts/zoe/*" 1.json"; do echo x >> "\$f"; done ;; esac
F
chmod +x "$T/bin/docker"
export PATH=$T/bin:$PATH

bad=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: $2, expected $3"; tail -n 5 "$T/log"; bad=1; fi; }
run() { "$C/backup.sh" "$@" > "$T/log" 2>&1; echo $?; }
# Every snapshot in full, in $T/out/1/ (the oldest), $T/out/2/...
snapshots() {
  rm -rf "$T/out"
  mkdir "$T/out"
  "$docker" run --rm --user "$(id -u):$(id -g)" -e RESTIC_REPOSITORY -e RESTIC_PASSWORD_FILE=/s/restic-password \
    -v "$C/secrets:/s:ro" -v "$T:$T" --entrypoint sh restic/restic:0.18.1 -c '
      n=0
      for id in $(restic --no-cache -q snapshots --json | grep -o "\"id\":\"[0-9a-f]*\"" | cut -d "\"" -f 4); do
        n=$((n + 1))
        restic --no-cache -q restore "$id" --target "$1/$n" || exit
      done' sh "$T/out" > /dev/null
}
with() { echo $(grep -rl "$1" "$T/out" | sed "s|^$T/out/||; s|/.*||" | sort -u); }  # the snapshots that hold this word

day=2026-12-20_10-00-00
say() {  # <owner> <part> <word>: a recording, its text, and the dashboard that speaks of it
  echo "sound of $3" > "$D/done/$1/$day $2.m4a"
  echo "{\"text\":\"$3\"}" > "$D/transcripts/$1/$day $2.json"
  for f in dashboard.json tail.json acts.jsonl history/1.json; do echo "{\"what\":\"$3\"}" >> "$D/dashboard/$1/$f"; done
  cp "$D/dashboard/$1/dashboard.json" "$D/inbox/$1/"
  echo "[{\"before\":null,\"files\":[\"$day $2.json\"]}]" > "$D/dashboard/$1/batches.json"
}
erase() {  # <owner> <part>: what the transcriber does
  rm "$D/done/$1/$day $2.m4a" "$D/transcripts/$1/$day $2.json"
  echo "$day $2.m4a" >> "$D/erased/$1.txt"
  printf '%s\n' "done/$1/$day $2.m4a" "transcripts/$1/$day $2.json" >> "$D/backup-exclude.txt"
}
clean() {  # <owner>: what dashboard.py does at its next run
  rm "$D/dashboard/$1"/{tail.json,acts.jsonl,history/*}
  echo '{}' | tee "$D/dashboard/$1/dashboard.json" > "$D/inbox/$1/dashboard.json"
  echo '[]' > "$D/dashboard/$1/batches.json"
}

say zoe 1 WORDONE; say zoe 2 WORDTWO; say leo 1 WORDLEO; echo voice > "$D/voices/zoe/v.m4a"
# The single login of earlier installs: its board is at the top of the inbox
echo '{"what":"WORDTOP"}' | tee "$D/dashboard/me/dashboard.json" > "$D/inbox/dashboard.json"
is "init" "$(run init)" 0
is "a first backup" "$(run)" 0
is "restore test" "$(run restore-test)" 0
is "what it says" "$(tail -n 1 "$T/log")" "Restore test OK: 3 files of transcripts and 1 of voices restored identical. Since the backup: 0 erased, 0 written again."

echo '{"text":"WORDTWO, with a name"}' > "$D/transcripts/zoe/$day 2.json"
echo '{}' > "$D/transcripts/zoe/$day 3.json"; echo voice > "$D/voices/zoe/new.m4a"  # newer than the backup
mv "$D/transcripts/leo/$day 1.json" "$T/"
is "a text erased, another written again: no error" "$(run restore-test)" 0
is "they are counted" "$(tail -n 1 "$T/log" | sed 's/.*backup: //')" "1 erased, 1 written again."
touch "$T/alter"
is "a restored text is altered" "$(run restore-test)" 1
is "which one" "$(grep -c "^Differs: .*/zoe/$day 1.json" "$T/log")" 1
rm "$T/alter"
mv "$D/transcripts/zoe/$day 1.json" "$D/transcripts/zoe/$day 9.json"
is "nothing to compare" "$(run restore-test)" 1
mv "$D/transcripts/zoe/$day 9.json" "$D/transcripts/zoe/$day 1.json"; mv "$T/$day 1.json" "$D/transcripts/leo/"

erase zoe 2
is "erased, still on the board of tonight" "$(run)" 0
snapshots
is "in tonight's board only" "$(with WORDTWO)" 2
is "the board of someone else is in both" "$(with '"what":"WORDLEO"')" "1 2"
clean zoe
say zoe 4 WORDFOUR
is "the board is cleaned: next backup" "$(run)" 0
snapshots
is "in no snapshot" "$(with WORDTWO)" ""
is "what was not erased is still there" "$(with '"text":"WORDONE"') / $(with WORDLEO)" "1 2 3 / 1 2 3"

erase zoe 4; clean zoe
echo "$day 1.m4a" > "$D/erased/me.txt"; echo '{}' | tee "$D/dashboard/me/dashboard.json" > "$D/inbox/dashboard.json"
rm "$D/.last-backup"; touch "$T/no-rewrite"
is "the cleaning fails" "$(run)" 1
is "and it is not called a success" "$([ -e "$D/.last-backup" ] || echo no)" no
snapshots
is "tonight's snapshot is complete" "$(diff -r "$D" "$T/out/4$D" 2>&1 | grep -v 'backup-cleaned')" ""
is "the earlier ones are all there" "$(with WORDFOUR) / $(with WORDTOP)" "3 / 1 2 3"
rm "$T/no-rewrite"
is "next backup" "$(run)" 0
snapshots
is "erased this time, at the top of the inbox too" "$(with WORDFOUR)$(with WORDTOP)" ""
is "no snapshot lost, and the board of someone else is in all of them" "$(with '"what":"WORDLEO"')" "1 2 3 4 5"

done=$D/.backup-cleaned/zoe
rm "$done"; echo '[]' > "$D/dashboard/zoe/forgotten.json"
is "erased while waiting to be read again: in no batch" "$(run)" 0
is "not taken for cleaned" "$([ -e "$done" ] || echo no) $(grep -c 'dashboard of zoe may still' "$T/log")" "no 1"
echo "[\"$day 2.json\", \"$day 4.json\"]" > "$D/dashboard/zoe/forgotten.json"
is "dashboard.py has dealt with it" "$(run)" 0
is "cleaned" "$([ ! -e "$done" ] || echo yes)" yes

# A power cut during "check", which locks out everyone else. restic takes a lock for dead when it is 30 min old, or at
# once when its process no longer exists on the computer of the same name. The hour is inside the encrypted lock, and a
# container has no clock of its own: so the tests use the second case. The 200 processes give restic a number
# that the one looking at the lock, number 1 in its container, does not have.
# restic writes a lock as <name>-tmp-<number>, which blocks nothing, then renames it: wait for the whole name.
power_cut() {  # <name of the computer>
  # shellcheck disable=SC2016
  "$docker" run --rm --hostname "$1" --user "$(id -u):$(id -g)" -e RESTIC_REPOSITORY -e RESTIC_PASSWORD_FILE=/s/restic-password \
    -v "$C/secrets:/s:ro" -v "$T/repo:$T/repo" --entrypoint sh restic/restic:0.18.1 -c '
      for i in $(seq 200); do /bin/true; done
      restic --no-cache --limit-download 1 check --read-data & pid=$!
      for i in $(seq 300); do ! ls "$RESTIC_REPOSITORY/locks" | grep -qv tmp || break; sleep 0.1; done
      kill -9 $pid' > /dev/null 2>&1
}
locks() { find "$T/repo/locks" -type f | wc -l | tr -d ' '; }
power_cut this-pc; rm "$D/.last-backup"
is "a power cut left a lock" "$(locks)" 1
is "the next backup" "$(run) $([ -e "$D/.last-backup" ] && echo saved) $(locks)" "0 saved 0"
power_cut this-pc
is "and a restore test" "$(run restore-test) $(locks)" "0 0"
power_cut another-pc; rm "$D/.last-backup"
is "the recent lock of another computer still blocks" "$([ "$(run)" != 0 ] && echo refused) $(locks) $(ls "$D/.last-backup" 2> /dev/null)" "refused 1 "
rm "$T"/repo/locks/*

# The disk is not plugged in
touch "$D/.last-backup"; touch -r "$C/.env" "$D/.last-backup"
mkdir "$T/media"; mv "$T/repo" "$T/unplugged"; before=$(find "$T/media" "$D" | sort)
export RESTIC_REPOSITORY=$T/media/disk/bigbro
for what in backup restore-test init; do
  is "disk absent, $what: exit code" "$(run $what)" 1
  is "disk absent, $what: said" "$(grep -c "^The backup folder $RESTIC_REPOSITORY .*is the disk plugged in?$" "$T/log")" 1
done
is "nothing made in its place" "$(find "$T/media" "$D" | sort)" "$before"
is "not called a success" "$([ "$D/.last-backup" -nt "$C/.env" ] || echo no)" no
# Plugged in: a folder that is not there yet, then one that is, then an empty one left by the earlier version
mkdir -p "$T/media/disk"; export RESTIC_REPOSITORY="$T/media/disk/My, backups"
is "init makes the last folder, whatever its name" "$(run init) $([ -s "$RESTIC_REPOSITORY/config" ] && echo made)" "0 made"
is "a backup there" "$(run)" 0
export RESTIC_REPOSITORY=$T/media/disk/bigbro; mkdir "$RESTIC_REPOSITORY"
is "an empty folder is no backup" "$(run) $(find "$RESTIC_REPOSITORY" -mindepth 1)" "1 "

export RESTIC_REPOSITORY=s3:https://s3.example.invalid/bigbro
is "object storage: init" "$(run init)" 0
is "object storage: a backup" "$(run)" 0
is "nothing mounted, no folder made" "$(grep -c -- '--mount' "$T/s3") $(find "$C" -name 's3:*')" "0 "
is "unlocked before the first reading" "$(sed 's/.*0.18.1 //' "$T/s3" | cut -d ' ' -f 1 | tr '\n' ' ')" "init unlock snapshots backup forget prune check "
exit $bad
