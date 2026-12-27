[English](README.md) | **Русский**

# Бот-напоминалка для Telegram

Запоминает напоминание по команде и присылает его в нужное время.

## Команды

| Команда | Что делает |
|---|---|
| `/remind 18:30 купить хлеб` | напомнит в указанное время по твоему часовому поясу |
| `/remind 10m проверить чайник` | напомнит через 10 минут |
| `/language ru` | сменит язык (`en` или `ru`, по умолчанию английский) |
| `/timezone Europe/Moscow` | выберет часовой пояс (по умолчанию Asia/Tashkent) |
| `/list` | покажет активные напоминания |
| `/cancel 26` | отменит напоминание с номером из списка |

Если отредактировать команду `/remind`, напоминание заменится. Напоминания хранятся в SQLite и не пропадают после перезапуска.

## Стек

Python, python-telegram-bot (JobQueue), SQLite, python-dotenv.

## Запуск (Windows)

1. Получите токен у [@BotFather](https://t.me/BotFather).
2. В папке `reminder-bot` создайте файл `.env` со строкой `BOT_TOKEN=ваш_токен`.
3. Выполните:

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe bot.py
```

Проверено на Python 3.14.
