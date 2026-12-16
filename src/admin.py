import asyncio
import datetime as dt
import hashlib
import json
import logging
from asyncio import TimeoutError
from typing import List, Optional

import feedparser
from discord import Embed, Game, HTTPException, TextChannel
from discord.ext import commands, tasks

from chat_context import MAX_HISTORY_LIMIT
from chain import RateLimitError, create_aniketh_ai
from database import add_sent_post, get_sent_post, update_sent_post_hash
from ext.embeds import (
    admin_dashboard,
    cmd_error,
    info_msg,
    loop_status,
    rss_embed,
)
from topicQueue import TopicQueue
from util import LowerStr

UPDATE_WAIT = 4  # How long to wait in-between status updates
RSS_UPDATE_WAIT = 1  # How often (hours) to check RSS feeds
RSS_BATCH_SIZE = 5  # Max embeds per RSS message


def _entry_datetime(entry) -> dt.datetime | None:
    # NOTE: feedparser library is horribly typed
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return dt.datetime(*parsed[:6], tzinfo=dt.timezone.utc)


def _embed_hash(embed: Embed) -> str:
    payload = json.dumps(embed.to_dict(), sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


class AdminCog(commands.Cog):
    def __init__(
        self,
        bot: commands.Bot,
        topic_queue: TopicQueue,
        log_channel_id: int,
        rss_file: str,
        *,
        # NOTE: Make the following environment variables
        confirmation_emote_id: int = 1136812895859134555,  #:L_: emoji
        rss_channel_id: Optional[int] = None,
        rss_feeds: Optional[List[str]] = None,
    ) -> None:
        self.bot = bot
        self.topic_queue = topic_queue
        self.log_channel_id = log_channel_id
        self.confim_emote_id = confirmation_emote_id
        self.logger = logging.getLogger("discord.bot")

        # TODO: Persist RSS feeds to database/file
        self.rss_file = rss_file
        self.rss_feeds: List[str] = rss_feeds or []
        self.rss_channel_id = rss_channel_id or log_channel_id
        self.rss_lock = asyncio.Lock()
        self.read_rss_file()

        # Set state
        self.start_datetime = dt.datetime.now(tz=dt.timezone.utc)
        self.locked = False

    @property
    def log_channel(self):
        c = self.bot.get_channel(self.log_channel_id)
        assert isinstance(c, TextChannel)  # Channel must be a text channel
        return c

    @property
    def rss_channel(self):
        c = self.bot.get_channel(self.rss_channel_id)
        assert isinstance(c, TextChannel)  # Channel must be a text channel
        return c

    @property
    def confim_emote(self):
        e = self.bot.get_emoji(self.confim_emote_id)
        assert e is not None
        return e

    def read_rss_file(self):
        with open(self.rss_file, "r") as f:
            for line in f:
                line = line.strip()
                if line:
                    self.rss_feeds.append(line)

    def write_rss_file(self):
        with open(self.rss_file, "w") as f:
            f.write("\n".join(self.rss_feeds))

    async def fetch_rss_entries(self) -> tuple[list[tuple[str, Embed]], list[str]]:
        """Fetch every entry from every feed, oldest first."""
        entries: list[tuple[str, Embed]] = []
        invalid_urls: list[str] = []

        for url in self.rss_feeds:
            source = await asyncio.to_thread(feedparser.parse, url)
            if source.bozo:
                self.logger.error(f"Failed to parse {url}: {source.bozo_exception}")
                invalid_urls.append(url)
                continue

            # Feeds list newest first; reverse so we post in chronological order
            for entry in reversed(source.entries):
                post_id = entry.get("id") or entry.get("link") or url
                embed = rss_embed(entry, _entry_datetime(entry), post_id)  # type: ignore
                entries.append((post_id, embed))

        return entries, invalid_urls

    async def edit_rss_post(
        self, channel_id: int, message_id: int, post_id: str, embed: Embed
    ) -> bool:
        """Replace the embed for post_id in an already-sent message."""
        channel = self.bot.get_channel(channel_id)
        if not isinstance(channel, TextChannel):
            self.logger.warning(
                f"RSS channel {channel_id} for post {post_id} not found"
            )
            return False
        try:
            msg = await channel.fetch_message(message_id)
        except HTTPException as err:
            self.logger.warning(
                f"Could not fetch RSS message {message_id} for post {post_id}: {err}"
            )
            return False

        # Messages may hold several posts; swap only the matching embed
        matched = False
        embeds: list[Embed] = []
        for e in msg.embeds:
            if e.footer and e.footer.text == post_id:
                embeds.append(embed)
                matched = True
            else:
                embeds.append(e)
        if not matched:
            if len(msg.embeds) > 1:
                self.logger.warning(
                    f"Could not find post {post_id} in message {message_id}"
                )
                return False
            embeds = [embed]

        try:
            await msg.edit(embeds=embeds)
        except HTTPException as err:
            self.logger.error(f"Failed to edit RSS post {post_id}: {err}")
            return False
        return True

    async def sync_rss(self) -> tuple[int, int, list[str]]:
        """Send new posts and edit changed ones. Posts are never deleted.

        Returns (sent, edited, invalid_urls).
        """
        async with self.rss_lock:
            entries, invalid_urls = await self.fetch_rss_entries()

            new_posts: list[tuple[str, Embed, str]] = []
            seen: set[str] = set()
            edited = 0

            for post_id, embed in entries:
                if post_id in seen:
                    continue
                seen.add(post_id)

                content_hash = _embed_hash(embed)
                record = get_sent_post(post_id)

                if record is None:
                    new_posts.append((post_id, embed, content_hash))
                elif record.content_hash is None:
                    # Sent before hashes were tracked; record the current baseline
                    update_sent_post_hash(post_id, content_hash)
                elif record.content_hash != content_hash:
                    channel_id = record.channel_id or self.rss_channel_id
                    if await self.edit_rss_post(
                        channel_id, record.message_id, post_id, embed
                    ):
                        update_sent_post_hash(post_id, content_hash)
                        edited += 1

            channel = self.rss_channel
            for start in range(0, len(new_posts), RSS_BATCH_SIZE):
                batch = new_posts[start : start + RSS_BATCH_SIZE]
                msg = await channel.send(embeds=[embed for _, embed, _ in batch])
                now = dt.datetime.now(tz=dt.timezone.utc)
                for post_id, _, content_hash in batch:
                    add_sent_post(post_id, msg.id, channel.id, content_hash, now)

            return len(new_posts), edited, invalid_urls

    async def run_rss_update(self) -> None:
        try:
            sent, edited, errs = await self.sync_rss()
        except AttributeError as err:
            await self.log_channel.send(
                embed=cmd_error(
                    f"There was an error grabbing some post information:\n\n{err}"
                )
            )
            return

        if errs:
            f_errs = ", ".join(errs)
            await self.log_channel.send(
                embed=cmd_error(f"The following are invalid URLS:\n\n{f_errs}")
            )

        self.logger.info(f"RSS: sent {sent}, edited {edited} in #{self.rss_channel}")

    @tasks.loop(hours=UPDATE_WAIT)
    async def set_status(self):
        topic = self.topic_queue.pick_topic()
        prompt = f"Write a short (5-6 word) sentence on {topic}. Plain text, no custom emoji."
        try:
            message = await asyncio.to_thread(
                create_aniketh_ai().predict, [{"role": "user", "content": prompt}]
            )
        except RateLimitError:
            message = "I require sustenance 😐"
        game = Game(message)
        await self.bot.change_presence(activity=game)

    @tasks.loop(hours=RSS_UPDATE_WAIT)
    async def update_rss_channel(self):
        await self.run_rss_update()

    @commands.group(pass_context=True)
    async def admin(self, ctx: commands.Context):
        if not ctx.invoked_subcommand:
            embed = await admin_dashboard(self.bot, self.start_datetime)
            await ctx.send(embed=embed)

    @admin.command(name="getrss")
    async def get_rss_now(self, ctx: commands.Context):
        await self.run_rss_update()
        await ctx.send(embed=info_msg("Checked RSS feeds."))

    @admin.command(name="setrss")
    async def set_rss_channel(self, ctx: commands.Context, chan: TextChannel):
        self.rss_channel_id = chan.id
        await ctx.send(embed=info_msg(f"Set RSS channel to #{chan}"))

    @admin.command(name="addfeed")
    async def add_rss_feed(self, ctx: commands.Context, url: str):
        self.rss_feeds.append(url)
        self.write_rss_file()
        await ctx.send(embed=info_msg(f"Added URL: `{url}`"))

    @admin.command(name="syncrss")
    async def persist_rss_feed(self, ctx: commands.Context):
        self.write_rss_file()
        await ctx.send(embed=info_msg("Synced RSS feeds to disk."))

    @admin.command(name="listfeeds")
    async def list_rss_feeds(self, ctx: commands.Context):
        await ctx.send(embed=info_msg("\n".join(self.rss_feeds)))

    @admin.command(name="stopl")
    async def stop_loop(self, ctx: commands.Context, task_name: LowerStr):
        if task_name not in ("rss", "status"):
            await ctx.send(embed=cmd_error(f"{task_name} is not a valid task."))
            return

        if task_name == "status" and self.set_status.is_running():
            self.set_status.cancel()
        elif task_name.lower() == "rss" and self.update_rss_channel.is_running():
            self.update_rss_channel.cancel()
        else:
            await ctx.send(embed=cmd_error(f"{task_name} task is already stopped."))
            return

        await ctx.send(embed=info_msg(f"Stopped updating {task_name}"))

    @admin.command(name="startl")
    async def start_loop(self, ctx: commands.Context, task_name: LowerStr):
        if task_name not in ("rss", "status"):
            await ctx.send(embed=cmd_error(f"{task_name} is not a valid task."))
            return

        if task_name == "status" and not self.set_status.is_running():
            self.set_status.start()
        elif task_name == "rss" and not self.update_rss_channel.is_running():
            self.update_rss_channel.start()
        else:
            await ctx.send(embed=cmd_error(f"{task_name} task is already running."))
            return

        await ctx.send(embed=info_msg(f"Started updating {task_name}."))

    @admin.command(name="statusl")
    async def status_loop(self, ctx: commands.Context):
        status_embed = loop_status(
            "Status Updates",
            self.set_status.is_running(),
            self.set_status.next_iteration,
        )
        rss_embed = loop_status(
            "RSS Update Feed",
            self.update_rss_channel.is_running(),
            self.update_rss_channel.next_iteration,
        )
        await ctx.send(embeds=[status_embed, rss_embed])

    @admin.command(name="kill")
    async def kill_bot(self, ctx: commands.Context):
        await ctx.send(
            f"NOOOOO PLEASE {self.bot.get_emoji(1145147159260450907)}"
        )  # :cri: emoji

        def check(reaction, user):
            return self.bot.is_owner(user) and reaction.emoji == self.confim_emote

        try:
            await self.bot.wait_for("reaction_add", timeout=10.0, check=check)
        except TimeoutError:
            await ctx.send(str(self.bot.get_emoji(994378239675990029)))
        else:
            await ctx.send(str(self.bot.get_emoji(1145090024333918320)))
            exit(0)

    @admin.command()
    async def lock(self, ctx: commands.Context):
        if self.locked:
            await ctx.send(embed=cmd_error("Commands already locked."))
        else:
            self.locked = True
            await ctx.send(embed=info_msg("Commands now locked."))

    @admin.command()
    async def unlock(self, ctx: commands.Context):
        if not self.locked:
            await ctx.send(embed=cmd_error("Commands already unlocked."))
        else:
            self.locked = False
            await ctx.send(embed=info_msg("Commands now unlocked."))

    @admin.command()
    async def starboard(self, ctx: commands.Context, channel: TextChannel):
        user_cog = self.bot.get_cog("UserCog")
        if user_cog is None:
            await ctx.send(embed=cmd_error("UserCog is not loaded."))
            return
        user_cog._starboard_id = channel.id  # type: ignore
        await ctx.send(embed=info_msg(f"Set starboard to {channel}"))

    @admin.command()
    async def chathistory(self, ctx: commands.Context, limit: int):
        user_cog = self.bot.get_cog("UserCog")
        if user_cog is None:
            await ctx.send(embed=cmd_error("UserCog is not loaded."))
            return
        if not 0 <= limit <= MAX_HISTORY_LIMIT:
            await ctx.send(
                embed=cmd_error(f"Limit must be between 0 and {MAX_HISTORY_LIMIT}.")
            )
            return
        user_cog.chat_history_limit = limit  # type: ignore
        await ctx.send(embed=info_msg(f"Chat now reads the last {limit} messages"))

    @admin.command()
    async def homechannel(self, ctx: commands.Context, channel: TextChannel):
        user_cog = self.bot.get_cog("UserCog")
        if user_cog is None:
            await ctx.send(embed=cmd_error("UserCog is not loaded."))
            return
        user_cog.home_channel_id = channel.id  # type: ignore
        await ctx.send(embed=info_msg(f"Set home channel to {channel}"))

    @admin.command()
    async def away(self, ctx: commands.Context, state: Optional[LowerStr] = None):
        user_cog = self.bot.get_cog("UserCog")
        if user_cog is None:
            await ctx.send(embed=cmd_error("UserCog is not loaded."))
            return
        if state not in (None, "on", "off"):
            await ctx.send(embed=cmd_error("Use `on`, `off`, or nothing to toggle."))
            return

        away = not user_cog.away if state is None else state == "on"  # type: ignore
        if away and user_cog.home_channel_id is None:  # type: ignore
            await ctx.send(
                embed=cmd_error("Set a home channel first with `admin homechannel`.")
            )
            return
        user_cog.away = away  # type: ignore
        if away:
            channel = self.bot.get_channel(user_cog.home_channel_id)  # type: ignore
            await ctx.send(embed=info_msg(f"Away mode on, covering {channel}."))
        else:
            await ctx.send(embed=info_msg("Away mode off."))

    @admin.command()
    async def minstars(self, ctx: commands.Context, minstars: int):
        user_cog = self.bot.get_cog("UserCog")
        if user_cog is None:
            await ctx.send(embed=cmd_error("UserCog is not loaded."))
            return
        user_cog.star_threshold = minstars  # type: ignore
        await ctx.send(embed=info_msg(f"Set minimum stars to {minstars}"))

    # check if commands are locked
    async def bot_check(self, ctx):  # type: ignore
        if await self.bot.is_owner(ctx.author):
            return True
        return not self.locked

    # checks if the author is the owner
    async def cog_check(self, ctx):  # type: ignore
        return await self.bot.is_owner(ctx.author)
