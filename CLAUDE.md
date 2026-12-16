# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Discord bot that uses Anthropic's Claude Haiku 5.5 (via the `anthropic` SDK) to simulate conversation in a sarcastic, Twitch-chatter style. It also posts RSS feed updates on a schedule and maintains a starboard.

## Environment setup

Copy `.env` to `src/data/.env` with these variables:
```
TOKEN=           # Discord bot token
ANTHROPIC_API_KEY=  # Anthropic key
COMMAND_PREFIX=  # e.g. "!"
DUMP_CHANNEL=    # Discord channel ID for error logging
ABOUT_ME=        # Bot description shown in help
TIMEZONE=        # pytz timezone string, e.g. "America/Chicago"
CHAT_HISTORY_LIMIT=  # optional, recent channel messages read as AI context (default 25, max 100)
HOME_CHANNEL=    # optional, channel ID the bot covers in away mode
BOT_NAMES=       # optional, comma-separated extra names that count as mentioning the bot
```

## Running

```bash
# Local (from repo root)
python3 src/main.py

# Docker
docker build -t anikethai .
docker run --env-file src/data/.env anikethai
```

Package management uses `uv` with `pyproject.toml`. The lockfile is `requirements.txt` (used by Docker).

## Code Conventions

This project uses `ruff` for formatting and type checking.

Run `ruff format` after making any code changes to format the code.

## Architecture

All source lives in `src/`. The entry point is `main.py`, which:
1. Loads env vars and creates the `discord.py` `commands.Bot`
2. Initializes a shared `TopicQueue` instance
3. Creates `AdminCog` and `UserCog` and registers them in `on_ready`
4. Starts two background `tasks.loop` tasks: `set_status` and `update_rss_channel`

**Key modules:**
- `anthropic_chat.py` — `AnthropicChat`, a thin Anthropic Messages API client (Claude Haiku 5.5). `predict(messages, tools=None)` returns the text reply, running any `ChatTool` calls Claude makes (at most `max_tool_rounds`; the last request disallows tools).
- `emojis.py` — `EmojiCatalog` indexes the custom emoji the bot can use (`bot.emojis`, current server preferred on name clashes). Its `search_emojis` tool lets Claude look emoji up by name instead of listing them all in the prompt; Claude writes `:name:` and `expand()` turns that into `<:name:id>` before sending.
- `chain.py` — the system prompt (tone, slang, emoji guidance). `create_aniketh_ai(away=False)` returns an `AnthropicChat` (`away` adds instructions for answering in Aniketh's place); catch `chain.RateLimitError` around `predict`.
- `reply_gate.py` — automatic replies. `DecisionModel.should_reply(context, reason)` asks Claude Haiku 5.5 (thinking off, JSON `{"reply": bool}`) whether to answer; errors count as no. `ConversationTracker` tracks the bot's conversation per channel: it ends after 5 minutes of bot silence, and the bot stops replying on its own after 10 messages in it.
- `chat_context.py` — `build_context(bot, message, limit)` turns the channel's last `limit` messages (bot's own as assistant turns, others as `name: text` user turns) plus messages the new message replies to or links (same server, channels the author can read) into Messages API turns.
- `database.py` — SQLite via SQLAlchemy. Tables: `Users` (bank balance; the `memory` column is unused legacy), `StarredMessages` (original message ID → starboard message ID), and `SentPosts` (RSS post ID → sent message/channel and a content hash). `migrate_db()` creates tables and adds new columns.
- `topicQueue.py` — in-memory queue of topics (max 30, max 50 chars each). `pick_topic()` removes and returns a random topic, falling back to a default string if empty.
- `ext.py` — all Discord embed builders plus the `help_command` function. Help content is driven by `src/data/commands.json`.
- `consts.py` — `NO_TOKENS` (rate-limit fallback messages) and `RANDOM_REPLYS` (probabilistic keyword triggers).

**Cog responsibilities:**
- `AdminCog` — owner-only commands under the `admin` group. Manages RSS feeds (stored in `src/data/rss.txt`) — checked hourly; unseen posts are sent, posts whose embed content changed are edited in place, and sent posts are never deleted — controls background loops, sets starboard, chat history limit (`admin chathistory <n>`), home channel (`admin homechannel #chan`) and away mode (`admin away [on|off]`) on `UserCog`, and handles bot lock/unlock.
- `UserCog` — user-facing commands (`request`, `rm`, `topics`, `help`) plus `on_message` (AI replies: pings and replies to the bot are always answered; messages that mention the bot by name, continue its conversation, or land in the home channel during away mode go through the decision model) and `on_reaction_add`/`on_reaction_remove` (starboard logic).

**Data files** (all under `src/data/`):
- `.env` — environment variables (not committed)
- `bot.db` — SQLite database (auto-created on first run)
- `rss.txt` — persisted RSS feed URLs, one per line
- `commands.json` — help system content
