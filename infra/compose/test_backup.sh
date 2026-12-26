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
# The real docker, each backup being made one night later. When a test asks for it, "rewrite" fails or a restored
# file is altered.
cat > "$T/bin/docker" <<F
#!/bin/sh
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
exit $bad
