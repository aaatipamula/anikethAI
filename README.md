# About

This was mostly a weekend project that I made for fun. I usually come back to discord.py projects to see where I can improve upon how I used to make discord bots. I like to call these projects markers of progress. This time around I took some inspiration from my current internship where I'm using LLM AI to create an chat bot that interacts with the company's data. I attempted to make a bot that would replicate how I sometimes think about random things throughout the day. 

# Enviornment Variables
```shell
# required
TOKEN="discord_token"
ANTHROPIC_API_KEY="anthropic_key"
COMMAND_PREFIX="!"
DUMP_CHANNEL="channel_id"
ABOUT_ME="Some about me..."
TIMEZONE="pytz_timezone"

# optional
CHAT_HISTORY_LIMIT="25"  # recent channel messages the AI reads as context (0-100)
HOME_CHANNEL=""  # optional: channel ID the bot covers in away mode
BOT_NAMES=""  # optional: comma-separated extra names that count as mentioning the bot
```
