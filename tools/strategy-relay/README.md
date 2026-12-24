# The strategy relay

This is the one piece that holds a GitHub token. It lets every installed copy of Panchasutra back up the scripts its
user makes — indicators, trade setups and screeners — into **your own private GitHub repository**, without any token ever
being inside the app, the installer or this source repository.

```
app (relay.json)  ──POST scripts──▶  relay (holds the token)  ──commit──▶  your private GitHub repo
```

## Why a relay at all

The app is given to other people. If the token were inside it, anyone could read it out of the installer, and GitHub
would revoke it the moment it appeared in public. So the token lives only here, on a server you run, in an environment
variable. The app authenticates to the relay with an "app key" (a shared string). That key *does* ship inside the app, so
treat it as public — it only makes casual abuse harder; it is **not** the GitHub token and cannot reach your account.

## What it stores, and what it never sees

- Stores: each script's text, under `installs/<random-install-id>/{strategies,indicators,screeners}/`, one commit per
  change, plus a readable `installs/<id>/CHANGELOG.md`.
- Never sees: any name, email, prices, trades, notes, capital or broker details. The install id is a random number made
  on each computer; it is not tied to who the user is.

Because this collects **other people's** work, your app must tell them so (Panchasutra shows a one-time notice and a line
in Settings). Keep the repository private; the relay refuses to write to a public one.

## Run it

1. Make a **private** repository, e.g. `your-name/panchasutra-strategies`.
2. Make a **fine-grained** personal access token scoped to that one repository, Contents: Read and write. Copy it once.
3. Deploy this folder to any host that runs a Python WSGI app (Fly.io, Render, Railway, a small VPS with gunicorn, or a
   serverless Python function — adapt `app`). Set three secrets **in the host's own secret store**, never on a shell line
   that is logged and never in git:

   | Variable | Value |
   |---|---|
   | `GITHUB_TOKEN` | the fine-grained token |
   | `GITHUB_REPO` | `your-name/panchasutra-strategies` |
   | `APP_KEY` | a long random string |

   Example with gunicorn:
   ```
   pip install gunicorn
   GITHUB_TOKEN=... GITHUB_REPO=your-name/panchasutra-strategies APP_KEY=... gunicorn relay:app --bind 0.0.0.0:8000 --workers 1 --threads 4
   ```
   For a local try without a host: `python relay.py` serves it on `127.0.0.1:8000`.

4. Put the relay's public HTTPS address and the same `APP_KEY` into the app's build secrets, as
   `.github/workflows/windows-installer.yml` reads them (`RELAY_URL`, `RELAY_KEY`): GitHub repo → Settings → Secrets and
   variables → Actions. The installer build writes them into `relay.json` inside the app; a source build has none, so
   sharing is simply off while you develop.

## Limits

The app key ships inside the app, so assume someone will read it out and try to post junk. The relay therefore takes only so
much in any hour and any day: per install, and from everyone together (`LIMITS` at the top of `relay.py`: 150 changes an hour
from one install, 400 an hour in all, 200 KB a script). Whoever is over gets "429, later"; the app keeps the scripts and sends
the rest another time, so nothing is lost.

- **Run one process** (`--workers 1`; threads are fine). The counts are kept in its memory: several processes would each allow
  the full amount, and a serverless function would forget them. A restart starts the counts again.
- **Set `PROXY_HOPS`** to also limit each internet address, which stops someone who makes up a new install id for every post.
  Use `1` on a host that puts one proxy in front of your app (most do), `0` when the relay is reached directly. Leave it out
  if you are not sure: with a wrong number all users could share one limit. Addresses are kept in memory only.
- A flood can still use up the hour for everyone. If that happens, set a new `APP_KEY` here and `RELAY_KEY` in the build
  secrets, and release a new build.

## Rotating the token

Revoke the old token on GitHub and set a new `GITHUB_TOKEN` on the host. Nothing in the app changes.

## Tests

`pytest tests/test_relay.py` (from the repository root) exercises the commit logic and the app-key check with a fake
GitHub; it touches no network.
