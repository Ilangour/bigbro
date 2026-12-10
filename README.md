# BigBro

Record your working days with an iPhone, transcribe them **locally**, then query them from Claude Code.
No cloud service between the phone and the machine: audio, transcripts and index stay at home.

```
iPhone (recording app, WebDAV upload)
   │  over Tailscale (encrypted private network)
   ▼
webdav       rclone serve webdav → data/inbox/
transcriber  faster-whisper large-v3-turbo + pyannote (who speaks), CPU → data/transcripts/*.json|txt
db           PostgreSQL 17 + pgvector
rag          BGE-M3 embeddings + hybrid search (full text + vectors, RRF)
             served to Claude Code as an MCP server on 127.0.0.1:8091 (Bearer token)
```

## What each part does

- **transcriber/**: takes each audio file once it is stable (size unchanged for 5 min, empty files ignored),
  transcribes it, assigns speakers and recognises known voices (samples in `data/voices/<name>/`).
  Handles recordings split into chunks (`YYYY-MM-DD_HH-MM-SS N.m4a`) to date each chunk.
- **rag/**: indexes the transcripts into Postgres and exposes three MCP tools:
  `search` (free-form query, date and speaker filters), `transcript` (raw text of a period),
  `days` (available days).
- **infra/compose/**: the `compose.yml` for the four services and the install scripts.

Recordings are assumed to be in French, in the Europe/Paris time zone: Whisper language (`language="fr"`
in `transcriber/transcriber.py`), Postgres text search configuration (`'french'` in
`rag/migrations/001_init.sql` and `rag/rag.py`) and session time zone (`rag/rag.py`). Change them there
for another language or zone.

## Install

Requirements: Docker with Compose, and [Tailscale](https://tailscale.com) on the machine and the phone.

```bash
cd infra/compose
./gen-password.sh        # creates secrets/: WebDAV login, Postgres password, MCP token
touch secrets/hf-token   # paste a Hugging Face token for pyannote into it (empty = no speakers)
docker compose up -d --build
./mcp-register.sh        # registers the "bigbro" MCP server in Claude Code
```

The WebDAV port only listens on 127.0.0.1. Expose it to your tailnet (and nothing else) with:

```bash
tailscale serve --bg --tcp 8090 tcp://localhost:8090   # sudo on Linux; undo with: tailscale serve reset
```

In the recording app, set the WebDAV upload to `http://<tailscale-name-of-the-machine>:8090/`
with the login from `secrets/webdav-password.txt`.

## Tests

```bash
docker run --rm -v "$PWD/transcriber":/t -w /t --entrypoint python compose-transcriber test_assign.py
docker run --rm -v "$PWD/rag":/t -w /t --entrypoint python compose-rag test_rag.py
```

## Data and privacy

`data/` (audio, transcripts, voice samples) and `infra/compose/secrets/` are **never** committed.
Recording other people is regulated by law: inform the people you record
and check what applies where you live before any use.
