# Installing BigBro: instructions for an AI assistant

You are installing BigBro on the computer of someone who may not be technical. BigBro records their day with a
phone app and transcribes it on this computer. Do as much as you can yourself. Speak their language, in short
plain sentences, one action at a time, and wait for them when you need them.

## Rules
- Ask before installing software, and before any restart.
- Never ask for a password, and never display the files in `infra/compose/secrets/`, QR code included.
  Administrator passwords and sign-ins are typed by the person, in their own window.
- Do not open any port to the Internet, do not turn on `tailscale funnel`, do not weaken the firewall.
- Only install from the official sources named here. If a step fails twice, say what blocks and stop.

## 1. Look at the computer
System, memory, free disk, and whether Git, Docker and Tailscale are there. Needed: 16 GB of memory and 25 GB
free. Below that, tell the person before going on. If it is a work computer, ask whether they may install software.

## 2. Install what is missing
- **Linux**: Docker Engine with the Compose plugin and Tailscale, from their official repositories.
- **Mac**: Docker Desktop (choose Apple Silicon or Intel: `uname -m`) and the Tailscale app, from their official
  sites. `git` offers to install Apple's command line tools the first time: accept, the dashboard needs them too.
  Clone in the home folder, not in Documents or Desktop, which macOS protects. *The whole has not been tested on
  a real Mac yet: report what differs.*
- **Windows**: WSL 2 (`wsl --install`, restart needed), Docker Desktop with WSL integration on, Tailscale for
  Windows. Run every command below inside WSL. *Not tested yet.*
- Docker needs 8 GB of memory: Docker Desktop > Settings > Resources, or `.wslconfig` on Windows.

Tailscale is a private, encrypted link between the phone and this computer. Have the person open it and sign in
(Google, Apple or Microsoft account). Note which account they used: **the phone needs the same one**.

## 3. Install BigBro
```bash
git clone https://github.com/Ilangour/bigbro ~/bigbro   # or: git -C ~/bigbro pull --ff-only
~/bigbro/infra/compose/setup.sh
```
The first run downloads about 5 GB: run it in the background and give news, it prints where it is every 10 seconds.
Lines starting with `TODO:` say what to do; do it, then run the script again. It is finished when it prints `READY`,
but the phone can be paired before that.

## 4. Connect the phone, while the models download
Do not wait for `READY`. When the script prints `QR code of ...`, it opens the code on the screen
(`infra/compose/secrets/pairing.png`). Ask the person to:
1. install Tailscale on the phone, sign in with the same account and turn it on;
2. in the BigBro app, scan the QR code. The app then checks the connection by itself.

They can record at once: recordings wait safely on this computer. The first text only comes once the models are there
(`READY`). Then have them record one minute and stop, and check that a file arrives in `data/transcripts/` a few
minutes later. Do not display its content. Delete `infra/compose/secrets/pairing.png` at the end
(`infra/compose/pair.sh` makes it again).

## 5. Live dashboard (optional)
Explain first: the **text** of the transcripts is sent to Anthropic, never the audio. Without it, everything
stays on this computer. If they agree and Claude Code is signed in here with their own account:
- Mac, Linux, or WSL with systemd: `infra/dashboard/install-dashboard.sh me` (the end of `setup.sh` shows it with
  the right name). If it prints a `sudo loginctl` command, have the person run it.
- elsewhere: run `python3 dashboard/dashboard.py me` every 2 minutes with the system's own scheduler.

## 6. Before you leave
- The computer must be on and awake to transcribe (a closed laptop sleeps). When it is off, recordings wait on the phone. Offer to turn off sleep
  while plugged in, and to start Docker and Tailscale at login.
- If `setup.sh` printed the day Tailscale signs this computer out, tell them: from that day the phone no longer finds
  it. "Disable key expiry" (the link is printed) avoids it. It is a security choice of their account: they decide and do it.
- Remind them that the people they record must agree to it (README, "Data and privacy").
- Sum up in five lines: what is installed, where the data is (`data/`), how to stop (`docker compose stop` in
  `infra/compose`), how to update (`git pull`, then `setup.sh` again),
  how to check its health (`check.sh` in `infra/compose`).
