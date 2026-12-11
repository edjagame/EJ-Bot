# ej-bot

General-purpose Discord bot for a personal server.

## Setup

1. Create an application and bot at https://discord.com/developers/applications.
   Under **Bot**, enable the **Message Content** intent and copy the token.
2. Invite it with the `bot` and `applications.commands` scopes.
3. Install (Python 3.12+; FFmpeg is needed later for music):

   ```sh
   uv sync --extra dev            # or: python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
   cp .env.example .env           # then fill in DISCORD_TOKEN, HOME_GUILD_ID, OWNER_ID
   ```

4. Run:

   ```sh
   uv run python -m ejbot         # or: .venv/bin/python -m ejbot
   ```

5. In Discord, run `e!sync` once so slash commands appear, then try `e!ping` and `/ping`.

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
