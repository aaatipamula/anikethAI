"""Custom Discord emoji lookup for the AI, exposed as a tool.

Instead of listing every emoji in the system prompt, Claude searches for
emoji by name with the ``search_emojis`` tool and writes them as ``:name:``.
``expand`` then turns those shortcodes into the full ``<:name:id>`` form
Discord needs.
"""

import re
from typing import Any, Dict, Iterable, Optional

from discord import Emoji

from anthropic_chat import ChatTool

MAX_RESULTS = 50

# :name: not already inside <:name:id> / <a:name:id>
_SHORTCODE_RE = re.compile(r"(?<![<\w]):([A-Za-z0-9_]{2,32}):(?!\d)")


class EmojiCatalog:
    def __init__(self, emojis: Iterable[Emoji], guild_id: Optional[int] = None):
        """Index usable emoji by name, preferring the current server's on a clash."""
        self._by_name: Dict[str, Emoji] = {}
        for emoji in sorted(emojis, key=lambda e: e.guild_id == guild_id):
            if emoji.is_usable():
                self._by_name[emoji.name] = emoji
        self._by_lower = {name.lower(): e for name, e in self._by_name.items()}

    def __len__(self) -> int:
        return len(self._by_name)

    def search(self, query: str) -> str:
        """Names matching any word of ``query``; every name if it's empty."""
        words = [w.strip(":").lower() for w in query.split() if w.strip(":")]
        names = sorted(self._by_name, key=str.lower)
        if words:
            names = [n for n in names if any(w in n.lower() for w in words)]
        if not names:
            return "No matching emoji. Try a broader query or an empty one."
        shown = names[:MAX_RESULTS]
        result = " ".join(f":{n}:" for n in shown)
        if len(names) > len(shown):
            result += f"\n({len(names) - len(shown)} more, narrow the query)"
        return result

    def expand(self, text: str) -> str:
        """Replace known ``:name:`` shortcodes with the full emoji string."""

        def replace(match: re.Match) -> str:
            name = match.group(1)
            emoji = self._by_name.get(name) or self._by_lower.get(name.lower())
            return str(emoji) if emoji else match.group(0)

        return _SHORTCODE_RE.sub(replace, text)

    def tool(self) -> ChatTool:
        def handler(tool_input: Dict[str, Any]) -> str:
            query = tool_input.get("query")
            if not isinstance(query, str):
                raise ValueError("query must be a string")
            return self.search(query)

        return ChatTool(
            name="search_emojis",
            description=(
                "Search the server's custom emoji by name. Returns matching "
                "emoji as :name: shortcodes; write them exactly like that in "
                "your reply. Pass one or more words (e.g. 'sad cry', 'kirby', "
                "'mad') to match parts of names, or an empty string to list "
                "them all. Standard unicode emoji don't need this tool."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Words to match in emoji names, or '' for all",
                    }
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            handler=handler,
        )
