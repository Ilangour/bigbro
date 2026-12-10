# Capte

Enregistrer ses journées de travail avec un iPhone, les transcrire **en local**, puis les interroger depuis Claude Code.
Aucun service cloud entre le téléphone et la machine : l'audio, les transcriptions et l'index restent chez soi.

```
iPhone (app d'enregistrement, envoi WebDAV)
   │  via Tailscale (réseau privé chiffré)
   ▼
webdav       rclone serve webdav → data/inbox/
transcriber  faster-whisper large-v3-turbo + pyannote (qui parle), CPU → data/transcripts/*.json|txt
db           PostgreSQL 17 + pgvector
rag          embeddings BGE-M3 + recherche hybride (plein texte français + vecteurs, RRF)
             servie à Claude Code comme serveur MCP sur 127.0.0.1:8091 (jeton Bearer)
```

## Ce que fait chaque brique

- **transcriber/** : prend chaque fichier audio une fois stable (taille inchangée 5 min, fichiers vides ignorés),
  transcrit, attribue les locuteurs et reconnaît les voix connues (empreintes dans `data/voices/<nom>/`).
  Gère les enregistrements scindés en morceaux (`AAAA-MM-JJ_HH-MM-SS N.m4a`) pour dater chaque morceau.
- **rag/** : indexe les transcriptions dans Postgres et expose trois outils MCP :
  `rechercher` (question libre, filtre de dates et de locuteur), `transcription` (texte brut d'une période),
  `journees` (jours disponibles).
- **infra/compose/** : le `compose.yml` des quatre services et les scripts d'installation.

## Installation

Prérequis : Docker avec Compose, et [Tailscale](https://tailscale.com) sur la machine et le téléphone.

```bash
cd infra/compose
./gen-password.sh        # crée secrets/ : identifiant WebDAV, mot de passe Postgres, jeton MCP
touch secrets/hf-token   # y coller un jeton Hugging Face pour pyannote (vide = pas de locuteurs)
docker compose up -d --build
./mcp-register.sh        # déclare le serveur MCP « capte » dans Claude Code
```

Dans l'app d'enregistrement, configurer l'envoi WebDAV vers `http://<nom-tailscale-de-la-machine>:8090/`
avec l'identifiant de `secrets/webdav-password.txt`.

## Tests

```bash
docker run --rm -v "$PWD/transcriber":/t -w /t --entrypoint python compose-transcriber test_assign.py
docker run --rm -v "$PWD/rag":/t -w /t --entrypoint python compose-rag test_rag.py
```

## Données et vie privée

`data/` (audio, transcriptions, empreintes de voix) et `infra/compose/secrets/` ne sont **jamais** versionnés.
Enregistrer d'autres personnes est encadré par la loi : informez les personnes enregistrées
et vérifiez ce qui s'applique chez vous avant tout usage.
