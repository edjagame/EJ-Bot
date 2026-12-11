# ej-bot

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
with the Compose plugin. On the server:

```sh
git clone <repo-url> ej-bot && cd ej-bot
cp .env.example .env              # fill in DISCORD_TOKEN, HOME_GUILD_ID, OWNER_ID, BOT_TIMEZONE
mkdir -p data && sudo chown 1000:1000 data   # the container runs as uid 1000
docker compose up -d --build
docker compose logs -f            # watch for "Logged in as ..."
```

`data/` holds the database and logs and survives rebuilds. The bot restarts on crash
and on reboot (`restart: unless-stopped`), and `docker compose down` shuts it down
cleanly.

If YouTube blocks the server, put `cookies.txt` in `data/` and set
`YTDLP_COOKIES_FILE=/app/data/cookies.txt` in `.env` (the path inside the container).

To update the code or yt-dlp:

```sh
git pull                                          # new code, or:
uv lock --upgrade-package yt-dlp                  # newer yt-dlp (needs uv on the server, or commit the lock elsewhere)
docker compose up -d --build
```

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
