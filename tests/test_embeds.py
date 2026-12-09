import datetime as dt
from unittest.mock import MagicMock

import discord
import pytest

from ext import embeds
from ext.embeds import (
    BANK_COLOR,
    EMBED_COLOR,
    ERROR_COLOR,
    admin_dashboard,
    bank_embed,
    bot_error,
    cmd_error,
    counting_err,
    format_command,
    help_command,
    info_msg,
    loop_status,
    rss_embed,
    star_message,
    topic_msg,
)

UTC = dt.timezone.utc


class TestGenericEmbeds:
    @pytest.mark.parametrize(
        "builder, title, color",
        [
            (bot_error, "Bot Error", ERROR_COLOR),
            (cmd_error, "Command Error", ERROR_COLOR),
            (info_msg, "Info", EMBED_COLOR),
        ],
    )
    def test_simple(self, builder, title, color):
        e = builder("desc")
        assert (e.title, e.description, e.color.value) == (title, "desc", color)

    def test_topic_msg_lists_topics(self):
        e = topic_msg(["cats", "dogs"])
        assert e.title == "Topics in queue:"
        assert "cats" in e.description and "dogs" in e.description

    @pytest.mark.xfail(
        strict=True,
        reason="BUG: topic_msg numbers topics from 0, but `rm` removes by 1-based "
        "index, so `rm 1` removes the topic displayed as 1 (the second one).",
    )
    def test_topic_msg_numbering_matches_rm_indices(self):
        assert topic_msg(["cats", "dogs"]).description == "1. cats\n2. dogs"

    def test_counting_err(self):
        e = counting_err("Invalid count!", 5, 10)
        assert e.title == "Invalid count!"
        assert e.color.value == ERROR_COLOR
        assert [(f.name, f.value) for f in e.fields] == [
            ("Correct Count", "5"),
            ("High Score", "10"),
        ]


class TestLoopStatus:
    def test_running_with_next_run(self):
        when = dt.datetime(2024, 1, 1, tzinfo=UTC)
        e = loop_status("RSS", True, when)
        ts = int(when.timestamp())
        assert e.title == "RSS"
        assert "**Running**: True" in e.description
        assert f"<t:{ts}:F> (<t:{ts}:R>)" in e.description

    def test_without_next_run(self):
        e = loop_status("Status", False, None)
        assert "**Running**: False" in e.description
        assert "**Next Run**: None" in e.description


class TestRssEmbed:
    def test_fields(self):
        when = dt.datetime(2024, 5, 1, 12, tzinfo=UTC)
        post = {
            "title": "Hello",
            "description": "<p><b>Big</b> news</p>",
            "link": "https://example.com/hello",
        }
        e = rss_embed(post, when, "post-id")
        assert e.title == "Hello"
        assert e.description == "**Big** news"
        assert e.url == "https://example.com/hello"
        assert e.timestamp == when
        assert e.footer.text == "post-id"
        assert e.color.value == EMBED_COLOR
        assert e.image.url is None

    def test_defaults_and_none_timestamp(self):
        e = rss_embed({}, None, "id")
        assert e.title == "N/A"
        assert e.description == ""
        assert e.url is None
        assert e.timestamp is None
        assert "timestamp" not in e.to_dict()

    def test_first_image_enclosure_used(self):
        post = {
            "enclosures": [
                {"type": "audio/mpeg", "href": "https://x/a.mp3"},
                {"type": "image/png", "href": "https://x/first.png"},
                {"type": "image/jpeg", "href": "https://x/second.jpg"},
            ]
        }
        assert rss_embed(post, None, "id").image.url == "https://x/first.png"

    @pytest.mark.parametrize("key", ["url", "href", "src"])
    def test_image_url_keys(self, key):
        post = {"enclosures": [{"type": "image/gif", key: "https://x/i.gif"}]}
        assert rss_embed(post, None, "id").image.url == "https://x/i.gif"

    def test_non_image_enclosures_ignored(self):
        post = {"enclosures": [{"type": "video/mp4", "href": "https://x/v.mp4"}, {}]}
        assert rss_embed(post, None, "id").image.url is None


class TestBankEmbed:
    def test_reload_now_when_past(self):
        last = dt.datetime.now(UTC) - dt.timedelta(days=2)
        e = bank_embed(1234, last)
        assert e.title == "Bank Account 💰"
        assert e.color.value == BANK_COLOR
        assert "**Balance**: $1,234" in e.description
        assert "**Next Reload**: Now!" in e.description

    def test_relative_timestamp_when_pending(self):
        last = dt.datetime.now(UTC) - dt.timedelta(hours=1)
        next_ts = int((last + dt.timedelta(days=1)).timestamp())
        e = bank_embed(50, last)
        assert f"<t:{next_ts}:R>" in e.description

    @pytest.mark.parametrize("moners", [-5, 0, 10, 500, 50_000, 2_000_000])
    def test_any_balance_renders(self, moners):
        e = bank_embed(moners, dt.datetime.now(UTC))
        assert f"${moners:,d}" in e.description


class TestStarMessage:
    def _message(self, attachments=()):
        msg = MagicMock(spec=discord.Message)
        msg.author.display_name = "aniketh"
        msg.author.display_avatar.url = "https://cdn/avatar.png"
        msg.content = "a banger message"
        msg.jump_url = "https://discord.com/channels/1/2/3"
        msg.attachments = list(attachments)
        return msg

    def _attachment(self, content_type, filename="f", url="https://cdn/f"):
        a = MagicMock()
        a.content_type = content_type
        a.filename = filename
        a.url = url
        return a

    def test_basic(self):
        e = star_message(self._message(), 4)
        assert e.title == "aniketh"
        assert e.description == ":star: 4"
        assert e.thumbnail.url == "https://cdn/avatar.png"
        (field,) = e.fields
        assert field.name == "Message:"
        assert field.value.startswith("a banger message")
        assert "[Jump to message!](https://discord.com/channels/1/2/3)" in field.value

    def test_image_attachment_becomes_image(self):
        img = self._attachment("image/png", url="https://cdn/pic.png")
        e = star_message(self._message([img]), 3)
        assert e.image.url == "https://cdn/pic.png"
        assert len(e.fields) == 1

    def test_other_attachments_listed(self):
        doc = self._attachment("application/pdf", "doc.pdf", "https://cdn/doc.pdf")
        e = star_message(self._message([doc]), 3)
        assert e.image.url is None
        assert e.fields[1].value == "[doc.pdf](https://cdn/doc.pdf)"


async def test_admin_dashboard():
    client = MagicMock()
    info = MagicMock()
    info.name = "AnikethAI"
    info.owner = "owner"

    async def app_info():
        return info

    client.application_info = app_info
    client.command_prefix = "!"
    client.latency = 0.1234
    start = dt.datetime(2024, 1, 1, tzinfo=UTC)

    e = await admin_dashboard(client, start)

    assert e.title == "Admin Dashboard"
    assert "**Name**: AnikethAI" in e.description
    assert "**Latency**: 0.12 Seconds" in e.description
    assert f"<t:{int(start.timestamp())}:F>" in e.description


class TestHelp:
    def test_format_param(self):
        assert (
            embeds._format_opt({"name": "amount", "optional": True, "default": "50"})
            == "`amount? = 50`"
        )
        assert embeds._format_opt({"name": "topic", "optional": False}) == "`topic`"
        assert embeds._format_params(None) == ""

    def test_format_command_uses_helptext_file(self):
        cmd = embeds.commands["gamble"]
        e = format_command("gamble", cmd)
        assert e.title.startswith("gamble `amount? = 50`")
        assert e.description == (embeds.helptext_dir / "gamble.md").read_text()
        usage = e.fields[-1]
        assert usage.name == "Usage:"
        assert "`!gamble 123 king`" in usage.value

    def test_format_command_without_helptext(self):
        cmd = embeds.commands["bank"]
        e = format_command("bank", cmd)
        assert e.title == "bank "
        assert e.description == cmd["cmd_desc"]
        assert [f.name for f in e.fields] == ["Usage:"]

    def test_format_command_param_fields(self):
        cmd = {
            "hidden": False,
            "cmd_desc": "desc",
            "params": [
                {
                    "name": "n",
                    "optional": True,
                    "default": "1",
                    "data_type": "int",
                    "description": "a number",
                    "notes": "careful",
                }
            ],
            "usage": ["thing 1"],
        }
        e = format_command("no-helptext-for-this", cmd)
        field = e.fields[0]
        assert field.name == "n"
        for text in ("**Data**: int", "**Default**: 1", "**Notes**: careful"):
            assert text in field.value

    def test_specific_command(self):
        e, admin = help_command("bank", "about")
        assert e.title.startswith("bank")
        assert admin is None

    def test_unknown_command(self):
        e, admin = help_command("definitely-not-a-command", "about")
        assert e.title == "Bot Error"
        assert admin is None

    @pytest.mark.xfail(
        strict=True,
        raises=AttributeError,
        reason='BUG: commands.json contains a top-level "$schema" string, and '
        "help_command iterates every key calling command.get(...), so the general "
        "help command crashes.",
    )
    def test_general_help(self):
        e, admin = help_command("general", "about me", is_owner=True)
        assert e.description == "about me"
        names = [f.name for f in e.fields]
        assert "gamble" in names and "admin" not in names
        assert "admin" in [f.name for f in admin.fields]

    def test_general_help_logic_without_schema_key(self, monkeypatch):
        cmds = {k: v for k, v in embeds.commands.items() if not k.startswith("$")}
        monkeypatch.setattr(embeds, "commands", cmds)

        e, admin = help_command("general", "about me", is_owner=False)
        assert admin is None
        assert e.description == "about me"
        assert e.footer.text == "Bot Command Prefix = '!'"
        names = [f.name for f in e.fields]
        assert "gamble" in names
        assert not any(n.startswith("admin") for n in names)

        _, admin = help_command("general", "about me", is_owner=True)
        admin_names = [f.name for f in admin.fields]
        assert "admin-addfeed" in admin_names
        assert "gamble" not in admin_names

    def test_commands_json_entries_are_well_formed(self):
        for name, cmd in embeds.commands.items():
            if name.startswith("$"):
                continue
            assert isinstance(cmd["hidden"], bool), name
            assert cmd["cmd_desc"], name
            assert cmd["usage"], name
            for param in cmd["params"] or []:
                assert {"name", "optional", "data_type", "description"} <= set(param)
