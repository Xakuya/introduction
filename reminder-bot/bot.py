import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, JobQueue

# Сообщения о работе бота и об ошибках будут видны в терминале
logging.basicConfig(format="%(asctime)s %(levelname)s: %(message)s", level=logging.INFO)
# httpx пишет в лог адреса запросов, а в них есть токен. Оставляем только предупреждения
logging.getLogger("httpx").setLevel(logging.WARNING)

# Часовой пояс Ташкента: UTC+5
TASHKENT = timezone(timedelta(hours=5))

# Самый длинный текст напоминания. Telegram не принимает сообщения длиннее 4096 символов
MAX_TEXT = 1000

# "Тетрадка" с напоминаниями: файл рядом с bot.py
DB_PATH = Path(__file__).with_name("reminders.db")

HELP = (
    "Как поставить напоминание:\n"
    "/remind 18:30 купить хлеб (в указанное время по Ташкенту)\n"
    "/remind 10m проверить чайник (через 10 минут)\n\n"
    "/list показать напоминания\n"
    "/cancel 26 отменить напоминание с номером 26"
)


# Превращает "18:30" или "10m" в точную дату и время. Если не получилось, возвращает None
def parse_time(value: str, now: datetime) -> datetime | None:
    if value.endswith("m"):
        minutes = value[:-1]
        if minutes.isdecimal() and len(minutes) <= 5 and int(minutes) > 0:
            return now + timedelta(minutes=int(minutes))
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
    soon = datetime.now(TASHKENT) + timedelta(seconds=3)
    for name, chat_id, due, text in rows:
        schedule(app.job_queue, name, chat_id, max(datetime.fromisoformat(due), soon), text)
    logging.info("Восстановлено напоминаний: %s", len(rows))


# Что делать, когда пришла команда /start
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text("Привет! Я бот-напоминалка.\n\n" + HELP)


# Что делать, когда пришла команда /remind
async def remind(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    # context.args это слова после команды: ["18:30", "купить", "хлеб"]
    if len(context.args) < 2:
        await message.reply_text(HELP)
        return

    now = datetime.now(TASHKENT)
    when = parse_time(context.args[0], now)
    if when is None:
        await message.reply_text("Не понял время.\n\n" + HELP)
        return

    text = " ".join(context.args[1:])
    if len(text) > MAX_TEXT:
        await message.reply_text(f"Слишком длинно. Уложись в {MAX_TEXT} символов.")
        return

    # Имя будильника: номер чата и номер сообщения с командой
    name = f"{message.chat_id}:{message.message_id}"
    # Сначала записываем в базу (старую запись с тем же именем заменяем), потом ставим будильник
    db(
        "INSERT OR REPLACE INTO reminders VALUES (?, ?, ?, ?)",
        (name, message.chat_id, when.isoformat(), text),
    )
    schedule(context.job_queue, name, message.chat_id, when, text)
    await message.reply_text(f"Запомнил. Напомню {when:%d.%m в %H:%M}: {text}")


# Что делать, когда пришла команда /list
async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    rows = db(
        "SELECT name, due, text FROM reminders WHERE chat_id = ? ORDER BY due",
        (message.chat_id,),
    )
    if not rows:
        await message.reply_text("Напоминаний нет.")
        return

    lines = ["Твои напоминания:"]
    for name, due, text in rows[:30]:  # не больше 30, чтобы влезть в одно сообщение
        number = name.split(":")[1]
        if len(text) > 60:
            text = text[:60] + "..."
        lines.append(f"№{number}: {datetime.fromisoformat(due):%d.%m в %H:%M}, {text}")
    if len(rows) > 30:
        lines.append(f"И ещё {len(rows) - 30}.")
    lines.append("\nОтменить: /cancel номер")
    await message.reply_text("\n".join(lines))


# Что делать, когда пришла команда /cancel
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if len(context.args) != 1:
        await message.reply_text("Напиши номер из /list, например: /cancel 26")
        return

    # Номер чата в имени не даёт отменить чужое напоминание
    name = f"{message.chat_id}:{context.args[0].lstrip('№')}"
    if not db("SELECT 1 FROM reminders WHERE name = ?", (name,)):
        await message.reply_text("Нет напоминания с таким номером. Посмотри /list")
        return

    db("DELETE FROM reminders WHERE name = ?", (name,))
    for job in context.job_queue.get_jobs_by_name(name):
        job.schedule_removal()
    await message.reply_text("Отменил.")


# Эту функцию запускает "будильник", когда пришло время
async def send_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        await context.bot.send_message(context.job.chat_id, f"Напоминаю: {context.job.data}")
    finally:
        # Вычёркиваем из базы, даже если отправить не вышло (например, бота заблокировали)
        db("DELETE FROM reminders WHERE name = ?", (context.job.name,))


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

    print("Бот запущен. Остановить: Ctrl+C")
    app.run_polling()


if __name__ == "__main__":
    main()
