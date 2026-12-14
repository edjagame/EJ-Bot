# ej-bot

[![CI/CD](https://github.com/edjagame/EJ-Bot/actions/workflows/ci.yml/badge.svg)](https://github.com/edjagame/EJ-Bot/actions/workflows/ci.yml)

General-purpose Discord bot for a personal server.

## Setup

1. Create an application and bot at https://discord.com/developers/applications.
   Under **Bot**, enable the **Message Content** intent and copy the token.
2. Invite it with the `bot` and `applications.commands` scopes.
3. Install Python 3.12+ and, for music, the system packages FFmpeg, libopus and
   [Deno](https://deno.com) 2.3+ (yt-dlp needs Deno to solve YouTube's checks):

   ```sh
   sudo apt install ffmpeg libopus0
   curl -fsSL https://deno.land/install.sh | sh
   ```

   Then install the bot:

   ```sh
   uv sync --extra dev            # or: python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
   cp .env.example .env           # then fill in DISCORD_TOKEN, HOME_GUILD_ID, OWNER_ID
   ```

4. Run:

   ```sh
   uv run python -m ejbot         # or: .venv/bin/python -m ejbot
   ```

5. In Discord, run `e!sync` once so slash commands appear, then try `e!ping` and `/ping`.

## Deploy

### Docker (recommended)

The image bundles Python, FFmpeg, libopus and Deno, so the server only needs Docker
with the Compose plugin. CI builds it and publishes it to `ghcr.io/edjagame/ej-bot`.

**How it deploys.** `.github/workflows/ci.yml` runs pytest on every push and pull
request. On a push to `main`, once the tests pass, it builds the image, pushes it
tagged `latest` and with the commit SHA, copies `compose.yaml` to `~/stacks/ej-bot` on the
server, then SSHes in and runs `docker compose up -d` pinned to that commit's image.
To ship a change, push to `main`.
To update yt-dlp, run `uv lock --upgrade-package yt-dlp`, then commit and push.

**One-time server setup.** The server only needs `compose.yaml` and `.env`, not a
clone of the repo. CI keeps `compose.yaml` up to date after the first deploy:

```sh
mkdir -p ~/stacks/ej-bot/data && cd ~/stacks/ej-bot
# copy compose.yaml and .env.example here (scp, or paste); then:
cp .env.example .env              # fill in DISCORD_TOKEN, HOME_GUILD_ID, OWNER_ID, BOT_TIMEZONE
sudo chown 1000:1000 data         # the container runs as uid 1000
docker login ghcr.io              # only if the package is private; use a PAT with read:packages
docker compose up -d
docker compose logs -f            # watch for "Logged in as ..."
```

**One-time GitHub setup.**

1. Make a deploy key on your machine (`ssh-keygen -t ed25519 -f ej-bot-deploy -N ""`)
   and add it to `~/.ssh/authorized_keys` on the server with the `restrict` option,
   which turns off port forwarding, agent forwarding and terminals for that key:

   ```sh
   echo "restrict $(cat ej-bot-deploy.pub)" | ssh you@server 'cat >> ~/.ssh/authorized_keys'
   ```

   The key can still run commands, and anyone in the `docker` group is effectively
   root, so use a dedicated server user for it if you can.
2. Get the server's host key fingerprint, so CI refuses to deploy to an impostor:

   ```sh
   ssh you@server ssh-keygen -l -f /etc/ssh/ssh_host_ed25519_key.pub | cut -d ' ' -f2
   ```
3. In the repo, go to **Settings → Environments**, create `production`, and add
   these secrets: `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY` (the private key's contents),
   `VPS_FINGERPRINT` (the `SHA256:...` value from step 2), and `VPS_PORT` if SSH
   isn't on port 22.
4. Optional: in **Settings → Branches**, protect `main` and require the `test` check.

**Rollback.** On the server, run `TAG=<commit-sha> docker compose up -d`. Plain
`docker compose up -d` runs `latest`, which is the newest build of `main`. The next
push to `main` deploys that commit as usual.

`data/` holds the database and logs and survives updates. The bot restarts on crash
and on reboot (`restart: unless-stopped`), and `docker compose down` shuts it down
cleanly.

If YouTube blocks the server, put `cookies.txt` in `data/` and set
`YTDLP_COOKIES_FILE=/app/data/cookies.txt` in `.env` (the path inside the container).

To build the image locally instead: `docker build -t ghcr.io/edjagame/ej-bot .`

### systemd (no Docker)

Install the bot as in **Setup** under `/opt/ej-bot`, owned by a `bot` user with Deno
installed in its home, then:

```sh
sudo cp deploy/ej-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ej-bot
journalctl -u ej-bot -f
```

Edit the unit first if your paths or user differ.

## Dice

`e!roll` / `/roll` rolls `1d20`, or the expression you give it:

| Example | Meaning |
| --- | --- |
| `e!roll 2d6+3` | Two six-sided dice, plus 3 |
| `e!roll 1d8+2d6-1` | Several terms |
| `e!roll 4d6kh3` | Keep the highest 3 (`kl` keeps the lowest) |
| `e!roll 6x 4d6kh3` | Roll six times |

Limits: 100 dice, 1000 sides, 20 repeats.

## Minecraft

`e!mc` / `/mc` pings the Minecraft server and shows whether it's online and,
if so, how many players are on and who. The address comes from `MC_SERVER_ADDRESS`
(default `mc.edjagame.me`; add `:port` if it isn't 25565). If the proxy is up but
the server behind it is stopped, the bot shows it as offline.

## Reminders

| Example | What |
| --- | --- |
| `e!remind 2h30m check the oven` | Pings you in the same channel |
| `e!remind tomorrow 9am call mom` | A day and time |
| `e!remind 2026-12-25 18:00 dinner` | A date and time |
| `e!remind dm 1h meds` | Delivers by DM |
| `e!reminders` | Lists your pending reminders |
| `e!reminders cancel 4` | Deletes one of yours |

As slash commands these are `/remind here`, `/remind dm`, `/reminders list` and
`/reminders cancel`.

Times are read in `BOT_TIMEZONE`. Write clock times as `9am` or `21:00`. A date or
weekday without a time means midnight, and a weekday name always means a later day,
never today.

Limits: 25 pending per user, 1 year ahead, 500 characters. Reminders are stored in
`data/bot.db`; any that fell due while the bot was off are sent at startup, marked
"(late)".

## Music

Join a voice channel, then:

| Command | What |
| --- | --- |
| `e!play <search or YouTube link>` | Joins you and queues a song, or up to 200 from a playlist |
| `e!pause` / `e!resume` | Pause or resume |
| `e!skip` | Next track |
| `e!queue` | Now playing and the next 10 |
| `e!remove 3` | Removes track 3 from the queue |
| `e!clear` | Empties the queue, keeps the current track |
| `e!np` | Current track and elapsed time |
| `e!loop off\|track\|queue` | Repeat mode |
| `e!leave` (or `e!stop`) | Clears the queue and leaves |

Each command also works as a slash command (`/play`, …). You must be in the bot's
channel to control it. It leaves after 5 minutes with nothing queued or nobody
listening. Spotify links aren't supported yet. There's no volume command: right-click
the bot in the voice channel and use its user volume slider.

YouTube changes often, so keep yt-dlp current:

```sh
uv lock --upgrade-package yt-dlp && uv sync
```

If YouTube answers "Sign in to confirm you're not a bot" (common on VPS addresses),
export a `cookies.txt` from a throwaway Google account and set `YTDLP_COOKIES_FILE`
in `.env` to its path.

`davey` is pinned below 0.2 because discord.py 2.7.1 can't use 0.2 yet (people who
join mid-song hear silence). Lift the pin once a discord.py release supports it.

## AI chat

Set `OPENROUTER_API_KEY` in `.env` (get one at <https://openrouter.ai/keys>), then:

| Command | What |
| --- | --- |
| `e!chat <question>` / `/chat` | Asks the AI. It can search the web and read pages |
| Reply to an answer with `e!chat <follow-up>` | Continues that conversation |
| Reply to anyone's message with `e!chat <question>` | Asks about that message |

It uses OpenRouter's free router (`openrouter/free`), which picks a free model for each
request; set `CHAT_MODEL` to pin one. Web search goes through DuckDuckGo, so it needs no key
and costs nothing. Page fetches can only reach public addresses.

OpenRouter allows 50 free requests a day until the account has bought $10 of credits
(1000 a day after that). A question that searches uses 2 or 3 requests. To share that
budget, each user gets 10 questions a day (`CHAT_USER_DAILY_LIMIT`; the owner is exempt,
0 means unlimited) and one every 15 seconds. Conversations live in memory, so after a
restart a reply only carries the message it replies to.

## Admin commands

| Command | Who | What |
| --- | --- | --- |
| `e!ping` / `/ping` | Anyone | Latency check |
| `e!reload [cog]` | Owner | Reload one cog, or all of them |
| `e!sync` | Owner | Register slash commands with the home server |

## Tests

```sh
uv run pytest
```
