from datetime import datetime
from pytz import timezone, utc, UnknownTimeZoneError
from asyncio import sleep as asyncSleep, to_thread
from random import choice as randChoice
from collections import Counter
from typing import List, Optional, Sequence, Tuple, Union

from discord import Message, Reaction, TextChannel, User, Member
from discord.ext import commands

from chain import RateLimitError, create_aniketh_ai
from chat_context import DEFAULT_HISTORY_LIMIT, build_context
from emojis import EmojiCatalog
from reply_gate import ConversationTracker, DecisionModel, mentions_name
from consts import NO_TOKENS, RANDOM_REPLYS
from gambling import (
    deal_cards,
    gambling_embed,
    gambling_error,
    get_multiplier,
    parse_raw_guess,
)
from topicQueue import TopicQueue
from util import convert_to_int, random_messages
from database import (
    get_board_message_id,
    add_starred_message,
    get_user_moner,
    remove_starred_message,
    update_user_moner,
    reload_user_account,
    get_user_bank_info,
)
from ext.embeds import (
    info_msg,
    cmd_error,
    star_message,
    topic_msg,
    help_command,
    counting_err,
    bank_embed,
)


# Convert Flag arguments for the remove command
class RemoveFlags(commands.FlagConverter):
    span: Optional[Tuple[int, int]] = None
    topic: Optional[str] = None


class UserCog(commands.Cog):
    def __init__(
        self,
        bot: commands.Bot,
        topic_queue: TopicQueue,
        about_me: str,
        timezone_str: str,
        *,
        starboard_channel_id: Optional[int] = None,
        counting_channel_id: Optional[int] = None,
        chat_history_limit: int = DEFAULT_HISTORY_LIMIT,
        home_channel_id: Optional[int] = None,
        bot_names: Sequence[str] = (),
    ) -> None:
        self.bot = bot
        self.topic_queue = topic_queue
        self.about_me = about_me
        self._timezone_str = timezone_str
        self.star_threshold = 3
        self._starboard_id = starboard_channel_id
        self._counting_channel_id = counting_channel_id
        self.chat_history_limit = chat_history_limit

        # Automatic replies
        self.home_channel_id = home_channel_id
        self.away = False
        self.bot_names = list(bot_names)
        self.conversations = ConversationTracker()
        self.decision_model: Optional[DecisionModel] = None
        self._replying: Counter[int] = Counter()  # Replies in flight per channel

        self.counting_current_number = 1
        self.counting_last_author: Optional[Union[User, Member]] = None
        self.counting_high_score = 1

    @property
    def starboard(self):
        c = self.bot.get_channel(self._starboard_id or 0)
        assert isinstance(c, TextChannel) or c is None
        return c

    @property
    def counting(self):
        c = self.bot.get_channel(self._counting_channel_id or 0)
        assert isinstance(c, TextChannel) or c is None
        return c

    @property
    def timezone(self):
        try:
            tz = timezone(self._timezone_str)
        except UnknownTimeZoneError:
            tz = utc

        return tz

    def localize_dt(self, dt: datetime) -> datetime:
        tz = self.timezone
        if dt.tzinfo is None:
            return tz.localize(dt)
        return dt.astimezone(tz)

    @commands.command()
    async def request(self, ctx, *, topic):
        global queue

        topic = topic.lower()
        self.topic_queue.add_topic(topic)

        await ctx.send(embed=info_msg(f"Added {topic} to queue."))

    @commands.command(name="rm")
    async def remove(self, ctx, topics: commands.Greedy[int], *, flags: RemoveFlags):
        global queue

        embeds = []

        _topics = self.topic_queue.remove_range(*flags.span) if flags.span else []
        _topics += (
            [self.topic_queue.remove_topic_name(flags.topic)] if flags.topic else []
        )
        _t, _errors = self.topic_queue.remove_topics(topics)
        _topics += _t

        if _errors:
            error_str = "\n".join(_errors)
            embeds.append(cmd_error((f"The Following Errors Occured:\n\n{error_str}")))

        if _topics:
            topic_str = "\n".join(_topics)
            embeds.append(info_msg(f"Removed the Following:\n\n{topic_str}"))
        else:
            raise commands.errors.UserInputError(
                "No arguments were parsed, please refer to the help manual."
            )

        await ctx.send(embeds=embeds)

    @commands.command(name="topics")
    async def list_topics(self, ctx):
        global queue
        await ctx.send(embed=topic_msg(self.topic_queue.topics))

    # Redefined help command.
    @commands.command()
    async def help(self, ctx, opt="general"):
        is_owner = await self.bot.is_owner(ctx.author)
        userHelp, adminHelp = help_command(opt, self.about_me, is_owner=is_owner)
        await ctx.send(embed=userHelp)
        if adminHelp is not None:
            await ctx.send(embed=adminHelp, ephemeral=True)

    @commands.command()
    async def gamble(
        self,
        ctx: commands.Context,
        amount: Optional[int] = None,
        *args,
    ):
        # Ignore if a subcommand was invoked
        if ctx.invoked_subcommand:
            return

        author_id = ctx.author.id
        rank, suit, all_in = parse_raw_guess(list(args))

        # Both rank and suit cannot be empty
        if rank is None and suit is None:
            err_msg = gambling_error("You must specify a rank, suit, or card")
            await ctx.channel.send(embed=err_msg)
            return

        total_moners = get_user_moner(author_id)
        gambled_amount = total_moners if all_in else amount or 50

        # Deduct moners if possible
        if gambled_amount > total_moners:
            err_msg = gambling_error("You can't gamble more than you have!")
            await ctx.channel.send(embed=err_msg)
            return

        # No negative gambled amounts
        if gambled_amount < 0:
            err_msg = gambling_error("You can't gamble negative amounts!")
            await ctx.channel.send(embed=err_msg)
            return

        total_moners = total_moners - gambled_amount

        # Gamble
        cards = deal_cards(4)
        multiplier = get_multiplier(cards, rank, suit)

        # Calculations
        is_winner = multiplier > 0
        profit = multiplier * gambled_amount
        total_moners += profit
        update_user_moner(author_id, total_moners)

        embed = gambling_embed(
            cards,
            rank,
            suit,
            is_winner,
            profit if is_winner else gambled_amount,
            total_moners,
        )

        await ctx.channel.send(embed=embed)

    @commands.group(pass_context=True)
    async def bank(self, ctx: commands.Context):
        if not ctx.invoked_subcommand:
            reload_time, total_moners = get_user_bank_info(ctx.author.id)
            embed = bank_embed(total_moners, self.localize_dt(reload_time))
            await ctx.send(embed=embed)

    @bank.command(name="reload")
    async def reload_bank(self, ctx: commands.Context):
        reload_amount = reload_user_account(ctx.author.id)

        if reload_amount > 0:
            announcement_str = f"# Added ${reload_amount:,d} to account!\n"
        else:
            announcement_str = "# You are still ineligible to reload your account!\n"

        reload_time, total_moners = get_user_bank_info(ctx.author.id)
        embed = bank_embed(total_moners, self.localize_dt(reload_time))
        await ctx.send(announcement_str, embed=embed)

    @bank.command(name="transfer")
    async def transfer_amount(self, ctx: commands.Context, amount: int, target: Member):
        from_user_moner = get_user_moner(ctx.author.id)

        if amount > from_user_moner:
            await ctx.send(embed=cmd_error("You cannot transfer more than you have!"))
            return

        # No negative transfered amounts amounts
        if amount < 0:
            err_msg = cmd_error("You can't gamble negative amounts!")
            await ctx.channel.send(embed=err_msg)
            return

        update_user_moner(ctx.author.id, from_user_moner - amount)
        to_user_moner = get_user_moner(target.id)
        update_user_moner(target.id, to_user_moner + amount)

        embed = info_msg(
            f"Transfered ${amount:,d} from `{ctx.author.display_name}` to `{target.display_name}`\n"
        )
        await ctx.send(embed=embed)

    def names(self, message: Message) -> List[str]:
        """Names the bot answers to in this message's server."""
        names = [self.bot.user.name, *self.bot_names]  # known type checking error
        if message.guild is not None:
            names.append(message.guild.me.display_name)
        return names

    def is_addressed(self, message: Message) -> bool:
        """Pinged, or replied to: these always get an answer."""
        if self.bot.user.mentioned_in(message):  # known type checking error
            return True
        ref = message.reference
        resolved = ref.resolved if ref is not None else None
        return isinstance(resolved, Message) and resolved.author.id == self.bot.user.id

    def reply_reason(self, message: Message) -> Optional[str]:
        """Why the bot might reply on its own, or None if it shouldn't."""
        channel_id = message.channel.id
        if message.author.bot or channel_id == self._counting_channel_id:
            return None
        prefix = self.bot.command_prefix
        if isinstance(prefix, str) and message.content.startswith(prefix):
            return None
        if self.conversations.is_capped(channel_id):
            return None

        reasons = []
        if mentions_name(message.content, self.names(message)):
            reasons.append("The bot's name was mentioned.")
        if self.away and channel_id == self.home_channel_id:
            reasons.append(
                "Aniketh is away and this is Aniketh's home channel; the bot "
                "answers in Aniketh's place when a message calls for it."
            )
        convo = self.conversations.get(channel_id)
        if convo is not None:
            reasons.append(
                f"The bot is in this conversation and has sent {convo.replies} "
                f"of at most {self.conversations.max_replies} messages."
            )
        return " ".join(reasons) or None

    async def chat(self, message: Message):
        """Answer pings and replies; maybe answer other messages on our own."""
        channel_id = message.channel.id
        addressed = self.is_addressed(message)
        reason = None if addressed else self.reply_reason(message)
        if not addressed and (reason is None or self._replying[channel_id]):
            return

        away = self.away and channel_id == self.home_channel_id
        self._replying[channel_id] += 1
        try:
            context = await build_context(self.bot, message, self.chat_history_limit)
            if not addressed:
                if self.decision_model is None:
                    self.decision_model = DecisionModel()
                if not await to_thread(
                    self.decision_model.should_reply, context, reason
                ):
                    return

            async with message.channel.typing():
                guild_id = message.guild.id if message.guild else None
                emojis = EmojiCatalog(self.bot.emojis, guild_id)
                try:
                    msg = await to_thread(
                        create_aniketh_ai(away=away).predict, context, [emojis.tool()]
                    )
                    msg = emojis.expand(msg)
                except RateLimitError:
                    # Only complain about tokens when someone asked directly
                    msg = randChoice(NO_TOKENS) if addressed else ""
            if msg:
                await message.channel.send(msg)
                self.conversations.record_reply(channel_id)
        finally:
            self._replying[channel_id] -= 1

    @commands.Cog.listener()
    async def on_message(self, message: Message):
        # ignore if self
        if message.author == self.bot.user:
            return

        # Counting channel
        if message.channel == self.counting:
            number = convert_to_int(message.content)

            if number is None:
                pass
            elif (
                number == self.counting_current_number
                and message.author != self.counting_last_author
            ):
                await message.add_reaction("✅")
                self.counting_current_number += 1
                self.counting_last_author = message.author
                if self.counting_current_number > self.counting_high_score:
                    self.counting_high_score = self.counting_current_number
            elif number == self.counting_current_number:
                # Right number but same author
                await message.add_reaction("❌")
                err_embed = counting_err(
                    "No double posting!",
                    self.counting_current_number,
                    self.counting_high_score - 1,
                )
                await message.channel.send(embed=err_embed)
                self.counting_current_number = 1
                self.counting_last_author = None
            else:
                # Wrong number
                await message.add_reaction("❌")
                err_embed = counting_err(
                    "Invalid count!",
                    self.counting_current_number,
                    self.counting_high_score - 1,
                )
                await message.channel.send(embed=err_embed)
                self.counting_current_number = 1
                self.counting_last_author = None

        await self.chat(message)

        for reply_message in random_messages(RANDOM_REPLYS, message.content):
            await message.reply(reply_message, mention_author=False)
            await asyncSleep(0.5)

    @commands.Cog.listener()
    async def on_reaction_add(self, reaction: Reaction, _: Union[Member, User]):
        if str(reaction.emoji) == "⭐":
            if self.starboard is None:
                return
            elif self.starboard == reaction.message.channel:
                return

            if reaction.count == self.star_threshold:
                star_embed = star_message(reaction.message, reaction.count)
                board_message = await self.starboard.send(embed=star_embed)
                add_starred_message(reaction.message.id, board_message.id)
            elif reaction.count > self.star_threshold:
                star_embed = star_message(reaction.message, reaction.count)
                board_id = get_board_message_id(reaction.message.id)
                if not board_id:
                    # e.g. threshold was lowered after the message got stars
                    board_message = await self.starboard.send(embed=star_embed)
                    add_starred_message(reaction.message.id, board_message.id)
                    return
                message = await self.starboard.fetch_message(board_id)
                await message.edit(embed=star_embed)

    @commands.Cog.listener()
    async def on_reaction_remove(self, reaction: Reaction, _: Union[Member, User]):
        if str(reaction.emoji) == "⭐":
            if self.starboard is None:
                return
            elif self.starboard == reaction.message.channel:
                return

            board_id = get_board_message_id(reaction.message.id)
            if not board_id:
                return  # Never made it to the starboard

            if reaction.count < self.star_threshold:
                remove_starred_message(reaction.message.id)
                message = await self.starboard.fetch_message(board_id)
                await message.delete()
            else:
                star_embed = star_message(reaction.message, reaction.count)
                message = await self.starboard.fetch_message(board_id)
                await message.edit(embed=star_embed)
