**English** | [Русский](README.ru.md)

# Telegram reminder bot

Saves a reminder from a command and sends it at the right time.

The bot speaks English and Russian.

## Buttons

No commands needed: send any text, then tap when to remind you (10 minutes, 30 minutes, 1 hour, 3 hours, tomorrow 9:00) or type a time.

The menu at the bottom opens your reminders, time zone and language. Reminders can be cancelled or snoozed for 10 minutes with a button.

## Repeating reminders and history

A reminder can be one-time, daily or on selected weekdays. Previously used texts are offered as buttons, and the history can be cleared. If there is no connection at the moment of sending, the bot retries every minute.

## Commands

| Command | What it does |
|---|---|
| `/remind 18:30 buy bread` | reminds you at the given time in your time zone |
| `/remind 10m check the kettle` | reminds you in 10 minutes |
| `/language ru` | switches the language (`en` or `ru`) |
| `/timezone Europe/London` | sets your time zone (Asia/Tashkent by default) |
| `/list` | shows active reminders |
| `/cancel 26` | cancels the reminder with that number from the list |

Editing a `/remind` command replaces the reminder. Reminders are stored in SQLite and survive a restart.

## Stack

Python, python-telegram-bot (JobQueue), SQLite, python-dotenv.

## Running it (Windows)

1. Get a token from [@BotFather](https://t.me/BotFather).
2. In the `reminder-bot` folder, create a `.env` file with the line `BOT_TOKEN=your_token`.
3. Run:

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe bot.py
```

Tested on Python 3.14.
