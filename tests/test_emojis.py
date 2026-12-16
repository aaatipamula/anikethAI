from unittest.mock import MagicMock

from emojis import MAX_RESULTS, EmojiCatalog

GUILD = 1


def emoji(name, emoji_id, guild_id=GUILD, animated=False, usable=True):
    e = MagicMock()
    e.name = name
    e.guild_id = guild_id
    e.is_usable.return_value = usable
    e.__str__.return_value = f"<{'a' if animated else ''}:{name}:{emoji_id}>"
    return e


def catalog():
    return EmojiCatalog(
        [
            emoji("KirboExcite", 1, animated=True),
            emoji("KirbyJam", 2, animated=True),
            emoji("cri", 3, animated=True),
            emoji("kannamad", 4),
            emoji("locked", 5, usable=False),
        ],
        GUILD,
    )


class TestSearch:
    def test_empty_query_lists_all_usable(self):
        assert catalog().search("") == ":cri: :kannamad: :KirboExcite: :KirbyJam:"

    def test_matches_any_word_case_insensitively(self):
        assert catalog().search("KIRB mad") == ":kannamad: :KirboExcite: :KirbyJam:"

    def test_strips_colons_from_query(self):
        assert catalog().search(":cri:") == ":cri:"

    def test_no_match(self):
        assert "No matching emoji" in catalog().search("zzz")

    def test_caps_results(self):
        many = EmojiCatalog([emoji(f"e{i:03}", i) for i in range(MAX_RESULTS + 5)])
        result = many.search("")
        assert result.count(":e") == MAX_RESULTS
        assert "5 more" in result


class TestExpand:
    def test_replaces_known_shortcodes(self):
        assert catalog().expand("rip :cri: fr") == "rip <a:cri:3> fr"

    def test_case_insensitive_fallback(self):
        assert catalog().expand(":KANNAMAD:") == "<:kannamad:4>"

    def test_leaves_unknown_and_full_emoji_alone(self):
        text = ":nope: <:kannamad:4> <a:cri:3> 12:30:45"
        assert catalog().expand(text) == text

    def test_unusable_emoji_not_expanded(self):
        assert catalog().expand(":locked:") == ":locked:"

    def test_prefers_current_guild_on_name_clash(self):
        other = emoji("Blobneutral", 10, guild_id=2)
        mine = emoji("Blobneutral", 20, guild_id=GUILD)
        assert EmojiCatalog([mine, other], GUILD).expand(":Blobneutral:") == (
            "<:Blobneutral:20>"
        )


def test_tool_definition_and_handler():
    tool = catalog().tool()
    definition = tool.definition()
    assert definition["name"] == "search_emojis"
    assert definition["strict"] is True
    assert definition["input_schema"]["required"] == ["query"]
    assert tool.handler({"query": "cri"}) == ":cri:"
