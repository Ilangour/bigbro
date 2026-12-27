# BigBro

Record your working days with a cellphone, transcribe them **locally**, then query them from Claude Code.
No cloud service between the phone and the machine: audio, transcripts and index stay at home
(only what you ask Claude about is sent to it, as text).

![Projects list](docs/dashboard-list.png)

![Project page](docs/dashboard-project.png)

*Desktop prototype of the project dashboard (sample data). The phone app has its own version, see `app/`.*

```
Phone (app/ or any recording app with WebDAV upload)
   │  over Tailscale (encrypted private network)
   ▼
webdav       Apache mod_dav → data/inbox/ (a cut upload leaves nothing, locks survive restarts)
transcriber  faster-whisper large-v3-turbo + pyannote (who speaks), CPU → data/transcripts/*.json|txt
db           PostgreSQL 17 + pgvector
rag          BGE-M3 embeddings + hybrid search (vectors + full text, scores added)
             served to Claude Code as an MCP server on 127.0.0.1:8091 (Bearer token)
```

## What each part does

- **transcriber/**: takes each audio file once it is stable (size unchanged for 30 s, empty files ignored),
  transcribes it, assigns speakers and recognises known voices (samples in `data/voices/<user>/<name>/`).
  Handles recordings split into 15-minute parts (`YYYY-MM-DD_HH-MM-SS N.m4a`, recording start time and
  part number) to date each part (`SPLIT_S` in `transcriber/transcriber.py`).
  Notes where someone may have spoken too far away to be written: the app says it at that place in the text.
- **rag/**: indexes the transcripts into Postgres and exposes three MCP tools:
  `search` (free-form query, date and speaker filters), `transcript` (raw text of a period),
  `days` (available days, plus recording parts that were never received, arrived empty
  or failed, so you know what to re-send from the phone).
  In the app, an unknown voice keeps one number through a day when the PC is sure it is the same one.
- **app/**: the phone app (Expo, iPhone and Android): records, cuts a part every 15 minutes, sends each
  part as soon as it is finished and keeps retrying until the receiver confirms it (see below). It also
  shows the dashboard (projects, to-dos, activity, people) from `dashboard.json` in the upload folder.
  Its Days tab gives the full text of each day and a search, asked to the rag service through the same
  address and login (`/api/`, see `rag/app_api.py`): each user only reads their own transcripts.
  Each account paired on a phone has its own queue and copies there (`app/account.js`): nothing recorded with
  one can be sent to another. If the PC changes its name or address, scan its new QR code: with the same login,
  folder and password, what waits on the phone follows; if the app is closed in between, its next launch finishes it
  (on iPhone, close and reopen the app if parts stay "En attente"). A new code for the same address is tried on the PC
  before it replaces the login that works. In Profile, each person chooses to keep the audio or to have the next ones deleted 24 h
  after they are transcribed, except what they tick; those already there leave only if asked, with a second question.
  Whatever makes an audio leave, 24 h pass between the moment the PC first sees it (`data/leaving/<user>.json`) and the
  deletion (also while the PC is off), and changing one's mind calls it off. An audio without a text of its own (nothing written, transcript missing
  or made from another file) is never deleted. "Erase the last 15 minutes" removes audio and text, on the phone and
  on the PC. `transcriber.py` applies both (nothing is ever deleted without such a choice), and `backup.sh` takes
  the same recordings out of the backups at its next run.
  Erasing takes effect at once: as soon as the request reaches the PC, the words are no longer sent to the AI, and they
  leave the days, the search and, at its next update, the dashboard, even while another part is being transcribed.
  It also tells which hours were recorded, quiet, missing or not read yet. A search never waits for the indexing.
  On Android the recording goes on when the app is closed (Back, swiped away): stop it from the app or from its
  notification. On iPhone, lock the screen but do not close the app.
- **dashboard/**: keeps that file up to date as transcripts arrive, and answers questions with their sources,
  with Claude (optional, see below).
- **infra/compose/**: the `compose.yml` for the four services and the install scripts.

Recordings are assumed to be in French, in the Europe/Paris time zone: Whisper language (`language="fr"`
in `transcriber/transcriber.py`), Postgres text search configuration (`'french'` in
`rag/migrations/001_init.sql` and `rag/rag.py`) and session time zone (`rag/rag.py`). Change them there
for another language or zone.

## Install

**The easy way: let an AI do it.** Open [Claude Code](https://code.claude.com) (or another assistant that can
run commands) on the computer that will transcribe, and send it:

> Install BigBro on this computer by following https://github.com/Ilangour/bigbro/blob/main/INSTALL-AI.md

**By hand.** Requirements: Docker with Compose (8 GB of memory for Docker), and [Tailscale](https://tailscale.com) on
the machine and the phone, with the same account. No other account is needed.

```bash
git clone https://github.com/Ilangour/bigbro && cd bigbro
infra/compose/setup.sh           # checks, passwords, services, QR code for the phone, models; can be run again
infra/compose/mcp-register.sh    # optional: search from Claude Code
```

The first run downloads about 5 GB. The QR code comes before the speech models: scan it while they download. What
you record waits on the computer and becomes text once they are there. It is finished when it prints `READY`.

When something is missing, `setup.sh` prints `TODO:` with what to do; run it again after that. If another program
uses port 8090 or 8091, write `WEBDAV_PORT=8095` or `RAG_PORT=8096` in `infra/compose/.env`. The WebDAV port only
listens on 127.0.0.1 and is opened to your tailnet, and nothing else, with
`tailscale serve --bg --tcp 8090 tcp://localhost:8090` (undo with `tailscale serve reset`).

Scan the QR code with the BigBro app (`infra/compose/pair.sh` shows it again): it holds the address and the
login, so show it to your own phone only. With another recording app,
set the WebDAV upload to `http://<tailscale-name-of-the-machine>:8090/`, the login from
`secrets/webdav-password.txt`, and a split of 15 minutes.

The app is not on the stores: it is built with EAS (`npx eas-cli@latest build`, in `app/`) and installed
through TestFlight (Apple Developer account needed) or as an APK on Android. Its logic is tested with
`node --test` in `app/`.

A change of JavaScript only does not need a build: `npx eas-cli@latest update --channel production` publishes it.
The app asks Expo for updates when it starts, downloads them in the background and uses them at its next cold
start, never while it records. Only builds with the same native code (`runtimeVersion`: fingerprint) get them.
Expo receives this request, not the recordings or the transcripts.

`app/patches/` fixes expo-audio on Android (applied by `npm install`, and the module is built from source):
without it, Android 14+ silences the microphone when the app starts the next part from the background.

## Several users

Each user has their own login, upload folder, transcripts, known voices and search token: no one can
upload to, read or search another user's recordings (Apache only lets a login write to the folder of
the same name, and the search only returns the passages of the token's owner). The WebDAV methods MOVE and COPY are
refused, even in one's own folder: a recording app that renames its uploads that way will not work.

```bash
infra/compose/add-user.sh alice   # login in secrets/users/alice.txt, search token in secrets/mcp-tokens/alice
infra/compose/pair.sh alice       # QR code for alice's phone: her uploads go to .../alice/
```

The login made by `gen-password.sh` (`bigbro`, or the name given to it, then also set as `DEFAULT_OWNER`) uploads to the top of the inbox. Its recordings, and
everything transcribed before users existed, belong to `DEFAULT_OWNER` (default `me`): set it in
`infra/compose/.env` (`DEFAULT_OWNER=yourname`) before upgrading an existing install. On start, the
transcriber moves the earlier files into that user's folders and the search index renames them, without
transcribing or indexing anything again.

## Live dashboard

`dashboard/dashboard.py` looks for new transcripts every 2 minutes, asks Claude what they change in the
projects, to-dos, decisions and discussions, and applies the answer. Claude has no tools there and only
returns changes, which are checked before they are applied; the last 300 versions are kept in
`data/dashboard/<user>/history/`. When the machine is off or Claude cannot be reached, transcripts wait
and are taken at a later run: 2 minutes after the first failure, then 10, 30 and 60 (to try at once, delete
`data/dashboard/<user>/retry.json`). A backlog is read about two parts per request, so that no conversation is
lost. A decision that goes back on an earlier one takes its place, and keeps it (`before`): the app shows both,
with their days. A transcript that cannot be read is skipped and named in the journal.

What the person decides in the app (a task done, "not for me", put back, its words or due date corrected, a name
corrected) is kept in `data/dashboard/<user>/acts.jsonl` and applied on top of Claude's board, which it never changes.
Claude is told of it, so that a refused or finished task is not proposed again. Erasing a recording also takes its words out of that file.
The names corrected there are also used in Days, in its search and in the answers; the text itself is never rewritten.

`dashboard/try_extraction.py` measures a change of `prompt.md` or of the model on 22 invented talks (64 calls, about
$2.10, with your account): run the whole set twice and read each gap.

```bash
infra/dashboard/install-dashboard.sh yourname   # systemd user timer, or launchd on a Mac; no sudo
journalctl --user -u bigbro-dashboard@yourname -f
```

On Linux it also asks systemd to keep the dashboard running when your session is closed (`loginctl enable-linger`).
If that is refused, it prints the command to run.

The same script turns on the answers: **run it again after updating an earlier install**. When someone asks for an
answer in the app, and only then, their question and the passages the search has just shown them (30 at most) are
sent to Claude, with the account of their dashboard. `dashboard/answer.py` starts as soon as `question.json` is in
their upload folder, deletes it, and writes `answer.json` there about 3 seconds later; the app deletes that once read. For someone
else, run `add-user.sh` first: it creates that folder. Claude only gives line numbers and
the script copies the real lines: a quote cannot be invented. The model is set with `ANSWER_MODEL` (default `sonnet`), the
instructions are in `dashboard/answer.md`, and `dashboard/try_answers.py` measures a change to them (it uses your account).

It uses the [Claude Code](https://code.claude.com) installed and signed in on the machine: **the text of the
transcripts is sent to Anthropic** with that account (never the audio). Without it, everything else stays
local. Someone added with `add-user.sh` connects their own AI: an Anthropic
API key, sent from the app (My AI), or their Claude subscription, by signing in themselves on this machine with
`infra/dashboard/claude-login.sh <name>`. Their dashboard never uses your account. The model is set with `DASHBOARD_MODEL` (default `opus`); the instructions are in `dashboard/prompt.md`.

## Install with Ansible

`infra/ansible/site.yml` does all of the above on a fresh Ubuntu 24.04 or Debian 12 server: Docker and
Tailscale from their official apt repositories, the checkout in `/opt/bigbro`, the secrets, the stack.

```bash
cd infra/ansible
cp inventory.example.ini inventory.ini   # set your server and its sudo user
ansible-playbook -i inventory.ini site.yml -e tailscale_authkey=tskey-auth-...
```

Without `tailscale_authkey`, Tailscale is installed but not connected: run `tailscale up` and the
`tailscale serve` command above yourself. The other variables (repository, version, directory, user)
are at the top of the playbook. It can be run again at any time; existing secrets are kept.
The WebDAV login is in `/opt/bigbro/infra/compose/secrets/webdav-password.txt` on the server.

## macOS

Apple Silicon or Intel, 16 GB of memory. [Docker Desktop](https://www.docker.com/products/docker-desktop/) with
8 GB in Settings > Resources, and the [Tailscale](https://tailscale.com/download/mac) app; then the install above.
Every dependency has an ARM version. Docker on a Mac has no access to the GPU: everything runs on the CPU, as
on Linux. The Mac must stay awake to transcribe (System Settings > Energy, or Battery > Options).
The `install` workflow runs the full setup on an ARM machine; a complete install on a real Mac is still to be tested.

## Backups and health

`infra/compose/backup.sh` backs up `data/` and the secrets with [restic](https://restic.net) (official
image, nothing to install): encrypted on the machine, incremental, checked after each run. The search
database is not saved: the RAG rebuilds it from the transcripts. After someone erases a recording, their earlier
dashboards, which may hold its words, leave the backup too: only tonight's is kept. The destination must be off the machine
(external disk, another machine, object storage):

```bash
cd infra/compose
RESTIC_REPOSITORY=/media/disk/bigbro ./backup.sh init   # once: keep secrets/restic-password elsewhere
RESTIC_REPOSITORY=/media/disk/bigbro ./backup.sh        # every night
RESTIC_REPOSITORY=/media/disk/bigbro ./backup.sh restore-test
```

`restore-test` restores the transcripts and voices of the last backup in a temporary folder and compares each file with
the one here. What was erased or written again since is counted, not an error.

Tailscale signs a computer out after 180 days, and the phone then no longer finds it, unless you choose "Disable key
expiry" for this computer on its [Machines page](https://login.tailscale.com/admin/machines). `setup.sh` prints the day.

`infra/compose/check.sh` reports a stopped service, a stuck transcriber, refused uploads, failed recordings, a
dashboard more than 2 h late, a backup older than 26 h, less than 10 GB free, or Tailscale signed out or about to be
(14 days before), and sends each new kind of problem to your phone with [ntfy](https://ntfy.sh) if
`secrets/ntfy-url` holds a private topic (see the top of the script). The Ansible install runs
it every 15 minutes, and the backup every night when `bigbro_backup_repository` is set.

A recording that stops the transcriber three times (power cuts do not count), or cannot be decoded, goes to `data/failed/<user>/`
with the reason next to it, and the others go on. To try it again, move it back to the inbox.

To measure a change to the search, on an invented corpus: see the top of `rag/test_search.py`.
To measure a change to the transcriber (speed, word errors, speakers) on three real excerpts, see
`transcriber/bench.py`. Passages corrected by ear with `python3 transcriber/correct.py`
(http://localhost:8092) become its true reference.

## Tests

Run by GitHub Actions on every push (`.github/workflows/tests.yml`). Locally:

```bash
docker run --rm -v "$PWD/transcriber":/t -w /t --entrypoint python compose-transcriber test_assign.py
docker run --rm -v "$PWD/rag":/t -w /t --entrypoint python compose-rag test_rag.py
(cd dashboard && python3 test_dashboard.py && python3 test_answer.py)
webdav/test_accounts.sh          # one login never acts in the folder of another: the real Apache, invented accounts
infra/compose/test_backup.sh     # the real restic, on invented data, in about two minutes
infra/compose/test_check.sh
infra/compose/test_setup.sh
(cd app && node --test)
```

`rag/test_scale.py` is run by hand, on a throwaway database: the days must still open with thousands of parts.

The same tests run before every commit once the hook is enabled: `git config core.hooksPath .githooks`.

## Data and privacy

`data/` (audio, transcripts, voice samples) and `infra/compose/secrets/` are **never** committed.
Recording other people is regulated by law: get the consent of the people you record
(in France, recording private conversations without it is a criminal offence, and the GDPR
applies at work) and check what applies where you live before any use.

## License

MIT, see [LICENSE](LICENSE). Speakers are told apart with
[pyannote speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1)
(pyannoteAI, CC-BY-4.0), downloaded unmodified from its ungated copy at the first start.
