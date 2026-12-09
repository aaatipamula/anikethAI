import datetime
import json
import random
from pathlib import Path
from typing import List, Tuple

import discord

from util import get_env
from ext.html_parser import HtmlToMarkdown
from ext.models import CommandHelp, CommandParam


data_dir = Path() / "src/data"
helptext_dir = data_dir / "helptext"
commands_json = data_dir / "commands.json"
commands: dict[str, CommandHelp] = json.load(open(commands_json))

EMBED_COLOR = 0x5B7DA6
ERROR_COLOR = 0x991A2D
BANK_COLOR = 0x414288

COMMAND_PREFIX = get_env("COMMAND_PREFIX")


####################
#  Generic Embeds  #
####################


def bot_error(desc: str):
    a = discord.Embed(color=ERROR_COLOR, title="Bot Error", description=desc)
    return a


def cmd_error(desc: str):
    a = discord.Embed(color=ERROR_COLOR, title="Command Error", description=desc)
    return a


def info_msg(desc: str):
    a = discord.Embed(color=EMBED_COLOR, title="Info", description=desc)
    return a


def topic_msg(topics: List[str]) -> discord.Embed:
    desc = "\n".join([f"{num}. {topic}" for num, topic in enumerate(topics, 1)])
    a = discord.Embed(color=EMBED_COLOR, title="Topics in queue:", description=desc)
    return a


###########
#  Tasks  #
###########


def loop_status(
    name: str, running: bool, next_run: datetime.datetime | None
) -> discord.Embed:
    if next_run:
        ts = int(next_run.timestamp())
        next_str = f"<t:{ts}:F> (<t:{ts}:R>)"
    else:
        next_str = None
    desc = f"**Running**: {running}\n\
    **Next Run**: {next_str}"
    a = discord.Embed(color=EMBED_COLOR, title=name, description=desc)
    return a


def rss_embed(
    post: dict[str, str], timestamp: datetime.datetime | None, post_id: str
) -> discord.Embed:
    desc = HtmlToMarkdown.parse_html(post.get("description", ""))

    # Create the discord embed
    a = discord.Embed(
        color=EMBED_COLOR,
        title=post.get("title", "N/A"),
        description=desc,
        timestamp=timestamp,
        url=post.get("link"),
    )

    a.set_footer(text=post_id)

    # Get Object items
    for item in post.get("enclosures", []):
        assert isinstance(item, dict)
        if item.get("type", "").startswith("image/"):
            a.set_image(url=item.get("url") or item.get("href") or item.get("src"))
            break

    return a


###########
#  Admin  #
###########


async def admin_dashboard(client, starttime: datetime.datetime):
    app_info = await client.application_info()
    ts = int(starttime.timestamp())
    desc = f"**Name**: {app_info.name}\n\
    **Owner**: {app_info.owner}\n\
    **Command Prefix**: {client.command_prefix}\n\n\
    **Latency**: {client.latency:0.2f} Seconds\n\
    **Started**: <t:{ts}:F> (<t:{ts}:R>)"
    a = discord.Embed(color=EMBED_COLOR, title="Admin Dashboard", description=desc)
    return a


##############
#  Counting  #
##############


def counting_err(reason: str, correct_count: int, high_score: int) -> discord.Embed:
    a = discord.Embed(color=ERROR_COLOR, title=reason)
    a.add_field(name="Correct Count", value=correct_count, inline=False)
    a.add_field(name="High Score", value=high_score, inline=False)
    return a


#############
#  Banking  #
#############


def bank_embed(moners: int, last_reloaded: datetime.datetime):
    next_reload_time = last_reloaded + datetime.timedelta(days=1)
    time_to_reload = next_reload_time - datetime.datetime.now(datetime.UTC)

    if time_to_reload <= datetime.timedelta(0):
        reload_str = "Now!"
    else:
        reload_str = f"<t:{int(next_reload_time.timestamp())}:R>"

    desc = f"**Balance**: ${moners:,d}\n**Next Reload**: {reload_str}"

    a = discord.Embed(
        title="Bank Account 💰",
        description=desc,
        color=BANK_COLOR,
    )

    if moners > 1_000_000:
        a.set_thumbnail(url="")

    elif 500_000 < moners <= 999_999:
        a.set_thumbnail(url="")

    elif 100_000 < moners <= 499_999:
        a.set_thumbnail(url="")

    elif 50_000 < moners <= 99_999:
        a.set_thumbnail(url="")

    elif 10_000 < moners <= 49_999:
        a.set_thumbnail(url="")

    elif 500 < moners <= 9999:
        a.set_thumbnail(url="")

    elif 100 < moners <= 499:
        a.set_thumbnail(url="")

    elif 50 < moners <= 99:
        a.set_thumbnail(url="")

    elif 10 < moners <= 49:
        a.set_thumbnail(url="")

    else:
        a.set_thumbnail(url="")

    return a


################
#  Star Board  #
################


def star_message(message: discord.Message, count: int):
    a = discord.Embed(
        title=message.author.display_name,
        color=EMBED_COLOR,
        timestamp=datetime.datetime.now(),
        description=f":star: {count}",
    )
    a.set_thumbnail(url=message.author.display_avatar.url)
    a.add_field(
        name="Message:",
        value=message.content + f"\n\n[Jump to message!]({message.jump_url})",
        inline=False,
    )
    attachments = []
    for attachment in message.attachments:
        if attachment.content_type in ("image/png", "image/jpeg"):
            a.set_image(url=attachment.url)
        else:
            attachments.append(f"[{attachment.filename}]({attachment.url})")
    if attachments:
        a.add_field(name="Attachments: ", value="\n".join(attachments))
    return a


###################
#  Help Commands  #
###################


# Text loading helper
def _load_helptext(cmd_name: str) -> str | None:
    helptext_file_name = helptext_dir / f"{cmd_name}.md"
    try:
        with open(helptext_file_name, "r") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _format_opt(param: CommandParam) -> str:
    param_str = "`" + param["name"]

    if param["optional"]:
        param_str += "?"
    if default := param.get("default"):
        param_str += f" = {default}"

    return param_str + "`"


def _format_params(params: list[CommandParam] | None) -> str:
    if params:
        return ", ".join(_format_opt(param) for param in params)
    return ""


# format the help embed for specific command
def format_command(name: str, command: CommandHelp) -> discord.Embed:
    params_str = _format_params(command["params"])
    helptext = _load_helptext(name)

    cmdEmbed = discord.Embed(
        title=f"{name} {params_str}",
        color=EMBED_COLOR,
        description=helptext or command["cmd_desc"],
    )

    if command["params"]:
        for param in command["params"]:
            value_format = f"**Data**: {param['data_type']}\n\
                **Optional**: {param['optional']}\n\
                **Description**: {param['description']}"
            if default := param.get("default"):
                value_format += f"\n**Default**: {default}"
            if notes := param.get("notes"):
                value_format += f"\n**Notes**: {notes}"
            cmdEmbed.add_field(name=param["name"], value=value_format)

    usage_str = ""
    for usage in command["usage"]:
        usage_str += f"`{COMMAND_PREFIX}{usage}`\n"

    cmdEmbed.add_field(name="Usage:", value=usage_str, inline=False)

    return cmdEmbed


# help command, scalable through the commands.json file
def cmd_entries():
    """Command entries from commands.json, skipping metadata keys like "$schema"."""
    return ((k, v) for k, v in commands.items() if isinstance(v, dict))


def help_command(
    opt: str, about_me: str, is_owner: bool = False
) -> Tuple[discord.Embed, discord.Embed | None]:

    messages = ["Help Has Arrived!", "At Your Service!"]

    if opt == "general":
        cmdEmbed = discord.Embed(
            title=random.choice(messages), color=EMBED_COLOR, description=about_me
        )
        for name, command in cmd_entries():
            if not command.get("hidden"):
                cmdEmbed.add_field(
                    name=name, value=command.get("cmd_desc"), inline=False
                )
        cmdEmbed.set_footer(text=f"Bot Command Prefix = '{COMMAND_PREFIX}'")
        if is_owner:
            adminEmbed = discord.Embed(
                title="Admin Commands",
                color=EMBED_COLOR,
                description="Commands for the owner to use.",
            )
            for name, command in cmd_entries():
                if command.get("hidden") and is_owner:
                    adminEmbed.add_field(
                        name=name, value=command.get("cmd_desc"), inline=False
                    )
        else:
            adminEmbed = None

        return cmdEmbed, adminEmbed

    elif opt in commands:
        cmd = commands.get(opt)
        assert cmd is not None
        return format_command(opt, cmd), None

    return bot_error("Not a valid command."), None
