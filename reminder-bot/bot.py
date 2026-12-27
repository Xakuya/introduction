import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    JobQueue,
)

# Сообщения о работе бота и об ошибках будут видны в терминале
logging.basicConfig(format="%(asctime)s %(levelname)s: %(message)s", level=logging.INFO)
# httpx пишет в лог адреса запросов, а в них есть токен. Оставляем только предупреждения
logging.getLogger("httpx").setLevel(logging.WARNING)

# Часовой пояс, пока человек не выбрал свой
DEFAULT_TZ = "Asia/Tashkent"

# Самый длинный текст напоминания. Telegram не принимает сообщения длиннее 4096 символов
MAX_TEXT = 1000

# "Тетрадка" с напоминаниями: файл рядом с bot.py
DB_PATH = Path(__file__).with_name("reminders.db")

# Язык, пока человек не выбрал свой
DEFAULT_LANG = "en"

# На сколько минут откладывает кнопка под напоминанием
SNOOZE_MINUTES = 10

# Пояса для кнопок. Остальные можно ввести командой
ZONE_BUTTONS = [
    "Asia/Tashkent",
    "Asia/Almaty",
    "Europe/Moscow",
    "Europe/London",
    "Europe/Berlin",
    "America/New_York",
]

# Все ответы бота на двух языках. В фигурные скобки потом подставляются значения
TEXTS = {
    "en": {
        "help": (
            "How to set a reminder:\n"
            "/remind 18:30 buy bread (at this time)\n"
            "/remind 10m check the kettle (in 10 minutes)\n\n"
            "/list show your reminders\n"
            "/cancel 26 cancel reminder number 26\n"
            "/timezone Europe/London set your time zone\n"
            "/language ru сменить язык на русский"
        ),
        "start": "Hi! I'm a reminder bot.\n\n",
        "bad_time": "I didn't understand the time.\n\n",
        "too_long": "Too long. Keep it under {limit} characters.",
        "saved": "Got it. I'll remind you on {when:%d.%m at %H:%M}: {text}",
        "empty": "No reminders.",
        "list_title": "Your reminders:",
        "list_line": "№{number}: {when:%d.%m at %H:%M}, {text}",
        "list_more": "And {count} more.",
        "list_hint": "\nTap a button to cancel.",
        "cancel_usage": "Send a number from /list, for example: /cancel 26",
        "not_found": "There is no reminder with that number. Check /list",
        "cancelled": "Cancelled.",
        "reminder": "Reminder: {text}",
        "language_usage": "Choose a language:",
        "snooze_button": "⏰ In {minutes} min",
        "snooze_gone": "This reminder can't be snoozed anymore.",
        "language_set": "Done, I'll speak English.",
        "timezone_usage": (
            "Your time zone: {zone}, it is {now:%H:%M} now.\n\n"
            "Tap a button, or send another one like this:\n"
            "/timezone Asia/Tokyo"
        ),
        "timezone_set": "Time zone saved: {zone}. It is {now:%H:%M} there now.",
        "timezone_unknown": "I don't know that time zone. Example: /timezone Europe/London",
    },
    "ru": {
        "help": (
            "Как поставить напоминание:\n"
            "/remind 18:30 купить хлеб (в указанное время)\n"
            "/remind 10m проверить чайник (через 10 минут)\n\n"
            "/list показать напоминания\n"
            "/cancel 26 отменить напоминание с номером 26\n"
            "/timezone Europe/Moscow выбрать часовой пояс\n"
            "/language en switch to English"
        ),
        "start": "Привет! Я бот-напоминалка.\n\n",
        "bad_time": "Не понял время.\n\n",
        "too_long": "Слишком длинно. Уложись в {limit} символов.",
        "saved": "Запомнил. Напомню {when:%d.%m в %H:%M}: {text}",
        "empty": "Напоминаний нет.",
        "list_title": "Твои напоминания:",
        "list_line": "№{number}: {when:%d.%m в %H:%M}, {text}",
        "list_more": "И ещё {count}.",
        "list_hint": "\nНажми кнопку, чтобы отменить.",
        "cancel_usage": "Напиши номер из /list, например: /cancel 26",
        "not_found": "Нет напоминания с таким номером. Посмотри /list",
        "cancelled": "Отменил.",
        "reminder": "Напоминаю: {text}",
        "language_usage": "Выбери язык:",
        "snooze_button": "⏰ Через {minutes} мин",
        "snooze_gone": "Это напоминание уже нельзя отложить.",
        "language_set": "Готово, говорю по-русски.",
        "timezone_usage": (
            "Твой часовой пояс: {zone}, сейчас {now:%H:%M}.\n\n"
            "Нажми кнопку или напиши другой вот так:\n"
            "/timezone Asia/Tokyo"
        ),
        "timezone_set": "Часовой пояс сохранён: {zone}. Там сейчас {now:%H:%M}.",
        "timezone_unknown": "Не знаю такой часовой пояс. Пример: /timezone Europe/Moscow",
    },
}


# Превращает "18:30" или "10m" в точную дату и время. Если не получилось, возвращает None
def parse_time(value: str, now: datetime) -> datetime | None:
    if value.endswith("m"):
        minutes = value[:-1]
        if minutes.isdecimal() and len(minutes) <= 5 and int(minutes) > 0:
            # Считаем через UTC: в странах с переводом часов иначе можно промахнуться на час
            later = now.astimezone(timezone.utc) + timedelta(minutes=int(minutes))
            return later.astimezone(now.tzinfo)
        return None

    try:
        clock = datetime.strptime(value, "%H:%M")
    except ValueError:
        return None

    when = now.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
    if when <= now:  # это время сегодня уже прошло
        when += timedelta(days=1)
    return when


# Выполняет один запрос к базе и возвращает найденные строки
def db(query: str, values: tuple = ()) -> list:
    connection = sqlite3.connect(DB_PATH)
    try:
        with connection:  # сохраняет изменения
            return connection.execute(query, values).fetchall()
    finally:
        connection.close()


def init_db() -> None:
    db(
        "CREATE TABLE IF NOT EXISTS reminders "
        "(name TEXT PRIMARY KEY, chat_id INTEGER, due TEXT, text TEXT)"
    )
    # Выбранный язык каждого чата
    db("CREATE TABLE IF NOT EXISTS settings (chat_id INTEGER PRIMARY KEY, lang TEXT)")
    # Часовой пояс каждого чата
    db("CREATE TABLE IF NOT EXISTS timezones (chat_id INTEGER PRIMARY KEY, zone TEXT)")
    # Отправленные напоминания: нужны, чтобы кнопка "отложить" знала текст
    db("CREATE TABLE IF NOT EXISTS sent (name TEXT PRIMARY KEY, chat_id INTEGER, text TEXT)")


def get_zone(chat_id: int) -> ZoneInfo:
    rows = db("SELECT zone FROM timezones WHERE chat_id = ?", (chat_id,))
    return ZoneInfo(rows[0][0] if rows else DEFAULT_TZ)


# Ищет пояс по названию, не обращая внимания на большие и маленькие буквы
def find_zone(name: str) -> str | None:
    for zone in available_timezones():
        if zone.lower() == name.lower():
            return zone
    return None


def get_lang(chat_id: int) -> str:
    rows = db("SELECT lang FROM settings WHERE chat_id = ?", (chat_id,))
    return rows[0][0] if rows else DEFAULT_LANG


# Возвращает фразу на языке этого чата
def t(chat_id: int, key: str, **values) -> str:
    return TEXTS[get_lang(chat_id)][key].format(**values)


# Ставит будильник
def schedule(job_queue: JobQueue, name: str, chat_id: int, when: datetime, text: str) -> None:
    # Если сообщение отредактировали, убираем будильник, поставленный по старому тексту
    for job in job_queue.get_jobs_by_name(name):
        job.schedule_removal()

    job_queue.run_once(
        send_reminder,
        when,
        name=name,
        data=text,
        chat_id=chat_id,
        # Если компьютер спал в нужный момент, всё равно отправить, пусть и с опозданием
        job_kwargs={"misfire_grace_time": None},
    )


# При запуске читает базу и заново ставит все будильники
async def restore(app: Application) -> None:
    init_db()
    rows = db("SELECT name, chat_id, due, text FROM reminders")
    # Просроченные отправим через пару секунд после запуска
    soon = datetime.now(timezone.utc) + timedelta(seconds=3)
    for name, chat_id, due, text in rows:
        schedule(app.job_queue, name, chat_id, max(datetime.fromisoformat(due), soon), text)
    logging.info("Восстановлено напоминаний: %s", len(rows))


# Что делать, когда пришла команда /start
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    await message.reply_text(t(message.chat_id, "start") + t(message.chat_id, "help"))


# Сохраняет напоминание в базе и ставит будильник
def add_reminder(job_queue: JobQueue, name: str, chat_id: int, when: datetime, text: str) -> None:
    db("INSERT OR REPLACE INTO reminders VALUES (?, ?, ?, ?)", (name, chat_id, when.isoformat(), text))
    schedule(job_queue, name, chat_id, when, text)


# Убирает напоминание из базы и из будильников. False, если такого нет
def delete_reminder(job_queue: JobQueue, name: str) -> bool:
    if not db("SELECT 1 FROM reminders WHERE name = ?", (name,)):
        return False

    db("DELETE FROM reminders WHERE name = ?", (name,))
    for job in job_queue.get_jobs_by_name(name):
        job.schedule_removal()
    return True


def language_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("English", callback_data="lang:en"),
            InlineKeyboardButton("Русский", callback_data="lang:ru"),
        ]]
    )


def zone_keyboard() -> InlineKeyboardMarkup:
    buttons = [InlineKeyboardButton(zone, callback_data=f"zone:{zone}") for zone in ZONE_BUTTONS]
    # По две кнопки в ряд
    return InlineKeyboardMarkup([buttons[i:i + 2] for i in range(0, len(buttons), 2)])


# Текст списка и кнопки отмены под ним
def build_list(chat_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    rows = db(
        "SELECT name, due, text FROM reminders WHERE chat_id = ? ORDER BY julianday(due)",
        (chat_id,),
    )
    if not rows:
        return t(chat_id, "empty"), None

    zone = get_zone(chat_id)
    lines = [t(chat_id, "list_title")]
    buttons = []
    for name, due, text in rows[:30]:  # не больше 30, чтобы влезть в одно сообщение
        number = name.split(":")[1]
        if len(text) > 60:
            text = text[:60] + "..."
        when = datetime.fromisoformat(due).astimezone(zone)
        lines.append(t(chat_id, "list_line", number=number, when=when, text=text))
        buttons.append(InlineKeyboardButton(f"❌ №{number}", callback_data=f"cancel:{number}"))
    if len(rows) > 30:
        lines.append(t(chat_id, "list_more", count=len(rows) - 30))
    lines.append(t(chat_id, "list_hint"))
    keyboard = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    return "\n".join(lines), InlineKeyboardMarkup(keyboard)


# Что делать, когда пришла команда /language
async def language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    lang = context.args[0].lower() if len(context.args) == 1 else ""
    if lang not in TEXTS:
        await message.reply_text(t(message.chat_id, "language_usage"), reply_markup=language_keyboard())
        return

    db("INSERT OR REPLACE INTO settings VALUES (?, ?)", (message.chat_id, lang))
    await message.reply_text(t(message.chat_id, "language_set"))


# Что делать, когда пришла команда /timezone
async def set_timezone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat_id = message.chat_id
    if not context.args:
        zone = get_zone(chat_id)
        usage = t(chat_id, "timezone_usage", zone=zone.key, now=datetime.now(zone))
        await message.reply_text(usage, reply_markup=zone_keyboard())
        return

    name = find_zone(context.args[0])
    if name is None:
        await message.reply_text(t(chat_id, "timezone_unknown"))
        return

    db("INSERT OR REPLACE INTO timezones VALUES (?, ?)", (chat_id, name))
    now = datetime.now(ZoneInfo(name))
    await message.reply_text(t(chat_id, "timezone_set", zone=name, now=now))


# Что делать, когда пришла команда /remind
async def remind(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    # context.args это слова после команды: ["18:30", "купить", "хлеб"]
    if len(context.args) < 2:
        await message.reply_text(t(message.chat_id, "help"))
        return

    now = datetime.now(get_zone(message.chat_id))
    when = parse_time(context.args[0], now)
    if when is None:
        await message.reply_text(t(message.chat_id, "bad_time") + t(message.chat_id, "help"))
        return

    text = " ".join(context.args[1:])
    if len(text) > MAX_TEXT:
        await message.reply_text(t(message.chat_id, "too_long", limit=MAX_TEXT))
        return

    # Имя будильника: номер чата и номер сообщения с командой
    name = f"{message.chat_id}:{message.message_id}"
    add_reminder(context.job_queue, name, message.chat_id, when, text)
    await message.reply_text(t(message.chat_id, "saved", when=when, text=text))


# Что делать, когда пришла команда /list
async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    text, keyboard = build_list(message.chat_id)
    await message.reply_text(text, reply_markup=keyboard)


# Что делать, когда пришла команда /cancel
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if len(context.args) != 1:
        await message.reply_text(t(message.chat_id, "cancel_usage"))
        return

    # Номер чата в имени не даёт отменить чужое напоминание
    name = f"{message.chat_id}:{context.args[0].lstrip('№')}"
    if not delete_reminder(context.job_queue, name):
        await message.reply_text(t(message.chat_id, "not_found"))
        return

    await message.reply_text(t(message.chat_id, "cancelled"))


# Что делать, когда нажали любую кнопку. callback_data выглядит как "действие:значение"
async def button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    chat_id = query.message.chat.id
    action, value = query.data.split(":", 1)

    if action == "lang" and value in TEXTS:
        db("INSERT OR REPLACE INTO settings VALUES (?, ?)", (chat_id, value))
        await query.answer()
        await edit(query, t(chat_id, "language_set"))

    elif action == "zone" and value in ZONE_BUTTONS:
        db("INSERT OR REPLACE INTO timezones VALUES (?, ?)", (chat_id, value))
        await query.answer()
        now = datetime.now(ZoneInfo(value))
        await edit(query, t(chat_id, "timezone_set", zone=value, now=now))

    elif action == "cancel":
        # Номер чата в имени не даёт отменить чужое напоминание
        found = delete_reminder(context.job_queue, f"{chat_id}:{value}")
        await query.answer(t(chat_id, "cancelled" if found else "not_found"))
        await edit(query, *build_list(chat_id))

    elif action == "snooze":
        name = f"{chat_id}:{value}"
        rows = db("SELECT text FROM sent WHERE name = ?", (name,))
        if not rows:
            await query.answer(t(chat_id, "snooze_gone"), show_alert=True)
            return

        text = rows[0][0]
        when = datetime.now(get_zone(chat_id)) + timedelta(minutes=SNOOZE_MINUTES)
        db("DELETE FROM sent WHERE name = ?", (name,))
        add_reminder(context.job_queue, name, chat_id, when.astimezone(get_zone(chat_id)), text)
        await query.answer()
        await edit(query, t(chat_id, "saved", when=when, text=text))

    else:
        await query.answer()


# Меняет сообщение, под которым нажали кнопку
async def edit(query, text: str, keyboard: InlineKeyboardMarkup | None = None) -> None:
    try:
        await query.edit_message_text(text, reply_markup=keyboard)
    except BadRequest as error:
        # Кнопку нажали дважды, и менять уже нечего. Это не беда
        if "not modified" not in str(error):
            raise


# Эту функцию запускает "будильник", когда пришло время
async def send_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    name, chat_id, text = context.job.name, context.job.chat_id, context.job.data
    keyboard = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton(
                t(chat_id, "snooze_button", minutes=SNOOZE_MINUTES),
                callback_data=f"snooze:{name.split(':')[1]}",
            )
        ]]
    )
    try:
        await context.bot.send_message(chat_id, t(chat_id, "reminder", text=text), reply_markup=keyboard)
        db("INSERT OR REPLACE INTO sent VALUES (?, ?, ?)", (name, chat_id, text))
    finally:
        # Вычёркиваем из базы, даже если отправить не вышло (например, бота заблокировали)
        db("DELETE FROM reminders WHERE name = ?", (name,))


def main() -> None:
    # Читаем файл .env, который лежит рядом с bot.py
    load_dotenv(Path(__file__).with_name(".env"))
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("Не найден BOT_TOKEN. Проверь файл .env")

    app = Application.builder().token(token).post_init(restore).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("remind", remind))
    app.add_handler(CommandHandler("list", list_reminders))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("language", language))
    app.add_handler(CommandHandler("timezone", set_timezone))
    app.add_handler(CallbackQueryHandler(button))

    print("Бот запущен. Остановить: Ctrl+C")
    app.run_polling()


if __name__ == "__main__":
    main()
