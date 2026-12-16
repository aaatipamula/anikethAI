import logging
import os
import sys
from os.path import dirname, join

import discord
from discord.ext import commands
from dotenv import load_dotenv

from admin import AdminCog
from chat_context import DEFAULT_HISTORY_LIMIT, MAX_HISTORY_LIMIT
from database import migrate_db
from ext.embeds import (
    bot_error,
    cmd_error,
)
from topicQueue import QueueError, TopicQueue
from users import UserCog
from util import get_env

load_dotenv()


TOKEN = get_env("TOKEN")
ABOUT_ME = get_env("ABOUT_ME")
COMMAND_PREFIX = get_env("COMMAND_PREFIX")
TIMEZONE = get_env("TIMEZONE")
DUMP_CHANNEL = int(get_env("DUMP_CHANNEL"))
COUNTING_CHANNEL = int(get_env("COUNTING_CHANNEL"))
RSS_CHANNEL = int(get_env("RSS_CHANNEL"))
# How many recent channel messages the AI reads as context (0-100)
CHAT_HISTORY_LIMIT = max(
    0,
    min(int(os.getenv("CHAT_HISTORY_LIMIT", DEFAULT_HISTORY_LIMIT)), MAX_HISTORY_LIMIT),
)
# Channel the bot covers in away mode (optional; settable with admin homechannel)
HOME_CHANNEL = int(os.getenv("HOME_CHANNEL") or 0) or None
# Extra names that count as mentioning the bot, comma-separated (optional)
BOT_NAMES = [n.strip() for n in os.getenv("BOT_NAMES", "").split(",") if n.strip()]
RSS_FILE = join(dirname(__file__), "data", "rss.txt")

# Declaring gateway intents, discord.py >= 2.0 feature
intent = discord.Intents.default()
intent.message_content = True
intent.reactions = True
intent.members = True

# Set up logging
dt_fmt = "%Y-%m-%d %H:%M:%S"
formatter = logging.Formatter(
    "[{asctime}] [{levelname:<8}] {name}: {message}", dt_fmt, style="{"
)
handler = logging.StreamHandler(stream=sys.stdout)
handler.setFormatter(formatter)

bot_logger = logging.getLogger("discord.bot")
bot_logger.setLevel(logging.DEBUG)

if not bot_logger.hasHandlers():
    bot_logger.addHandler(handler)

# Create a global queue
GLOBAL_QUEUE = TopicQueue()

# Discord Bot instance
client = commands.Bot(
    command_prefix=COMMAND_PREFIX or ".",
    intents=intent,
    case_insensitive=True,  # case insensitive commands
    help_command=None,
)

# Create cogs
admin_cog = AdminCog(
    client, GLOBAL_QUEUE, DUMP_CHANNEL, RSS_FILE, rss_channel_id=RSS_CHANNEL
)
user_cog = UserCog(
    client,
    GLOBAL_QUEUE,
    ABOUT_ME,
    TIMEZONE,
    counting_channel_id=COUNTING_CHANNEL,
    chat_history_limit=CHAT_HISTORY_LIMIT,
    home_channel_id=HOME_CHANNEL,
    bot_names=BOT_NAMES,
)

# Create the user db
migrate_db()


@client.event
async def on_ready():
    if "AdminCog" not in client.cogs:
        await client.add_cog(admin_cog)
    if "UserCog" not in client.cogs:
        await client.add_cog(user_cog)

    if not admin_cog.update_rss_channel.is_running():
        admin_cog.update_rss_channel.start()
        bot_logger.info("Started RSS task.")

    if not admin_cog.set_status.is_running():
        admin_cog.set_status.start()
        bot_logger.info("Started status task.")

    bot_logger.info("AnikethAI is ready...")


# General error handling for all commands.
# NOTE: Change this soon
@client.event
async def on_command_error(ctx, err):
    if isinstance(err, commands.CommandNotFound):
        await ctx.send(embed=bot_error("Not a command!"))

    elif isinstance(err, commands.errors.MissingRequiredArgument):
        await ctx.send(embed=cmd_error(str(err)))

    elif isinstance(err, commands.errors.UserInputError):
        await ctx.send(embed=cmd_error(str(err)))

    elif isinstance(err, QueueError):
        await ctx.send(embed=cmd_error(str(err)))

    elif isinstance(err, commands.errors.CheckFailure):
        await ctx.send(embed=cmd_error("You are not allowed to use this command."))

    elif isinstance(err, commands.errors.NotOwner):
        await ctx.send(embed=cmd_error("You are not allowed to use this command."))

    elif isinstance(err, commands.errors.BadArgument):
        await ctx.send(
            embed=cmd_error(
                "You likely used an argument wrong, refer to the documentation for this command."
            )
        )

    else:
        print(err)
        err_channel = client.get_channel(DUMP_CHANNEL)
        if err_channel and isinstance(err_channel, discord.TextChannel):
            # Known type checking error
            await err_channel.send(
                f"```Error: {err}\n\
                Message: {ctx.message.content}\n\
                Author: {ctx.author}\n\
                Server: {ctx.message.guild}\n\
                Link: {ctx.message.jump_url}```"
            )


if __name__ == "__main__":
    client.run(TOKEN, log_handler=handler, log_formatter=formatter)
