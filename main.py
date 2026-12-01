
import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram import Update, BotCommand
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from config import BOT_TOKEN, validate_config

from database.connection import Database

from database.students import (
    register_student,
    get_student,
    student_exists,
)

from database.classes import (
    replace_schedule,
    get_schedule,
    clear_schedule,
)
from database.assignments import (
    create_assignment,
    get_assignments,
    complete_assignment,
    delete_assignment,
)

from services.class_scheduler import (
    class_scheduler_job,
)
from services.assignment_scheduler import (
    assignment_scheduler_job,
)


# ==========================================
# LOGGING
# ==========================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(__name__)


# ==========================================
# TELEGRAM COMMAND MENU
# ==========================================

BOT_COMMANDS = [
    BotCommand("start", "Register or access your profile"),
    BotCommand("help", "Show instructions"),

    BotCommand("add", "Add or replace your timetable"),
    BotCommand("schedule", "View your saved timetable"),
    BotCommand("clear_schedule", "Delete your timetable"),

    BotCommand("add_assignment", "Create an assignment"),
    BotCommand("assignments", "View your assignments"),
    BotCommand("complete", "Mark an assignment completed"),
    BotCommand("delete_assignment", "Delete an assignment"),

    BotCommand("cancel", "Cancel an operation"),
]


# ==========================================
# APPLICATION STARTUP
# ==========================================

async def startup(application: Application):
    """Initialize database and reminder scheduler."""

    logger.info("Initializing application...")

    validate_config()

    db = Database()

    await db.connect()

    application.bot_data["db"] = db

    logger.info("Database connection established.")

    # Update Telegram's command menu.
    await application.bot.set_my_commands(BOT_COMMANDS)

    logger.info("Telegram command menu updated.")

    # Start the class reminder scheduler.
    if application.job_queue is None:
        raise RuntimeError(
            "JobQueue unavailable. Install "
            "python-telegram-bot[job-queue]."
        )

    application.job_queue.run_repeating(
        callback=class_scheduler_job,
        interval=60,
        first=1,
        name="class_reminder_scheduler",
    )

    logger.info(
        "Class reminder scheduler started."
    )

    application.job_queue.run_repeating(
        callback=assignment_scheduler_job,
        interval=60,
        first=5,
        name="assignment_reminder_scheduler",
    )

    logger.info("Assignment reminder scheduler started.")


# ==========================================
# APPLICATION SHUTDOWN
# ==========================================

async def shutdown(application: Application):
    """Close database connections."""

    logger.info("Shutting down application...")

    db = application.bot_data.get("db")

    if db:
        await db.close()

    logger.info("Database connection closed.")


# ==========================================
# START COMMAND
# ==========================================

async def start_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    if not update.effective_user or not update.effective_message:
        return

    telegram_id = update.effective_user.id

    db = context.application.bot_data["db"]

    try:

        existing_student = await get_student(
            db,
            telegram_id,
        )

        student = await register_student(
            db,
            telegram_id,
        )

        if existing_student:

            message = (
                "Welcome back to Class Reminder Bot!\n\n"
                "Your student profile has been retrieved."
            )

        else:

            message = (
                "Hello! Welcome to Class Reminder Bot.\n\n"
                "Your student profile has been created successfully."
            )

        message += (
            "\n\nI will help you manage your classes "
            "and assignments.\n\n"
            "Class reminders are sent 10 minutes before "
            "your classes, with immediate notification "
            "if that reminder time has passed but class "
            "hasn't started.\n\n"
            f"Your current timezone is: {student['timezone']}\n\n"
            "Use /add to enter your weekly timetable."
        )

        await update.effective_message.reply_text(message)

    except Exception:

        logger.exception(
            "Failed to register student %s",
            telegram_id,
        )

        await update.effective_message.reply_text(
            "Sorry, I couldn't access your student profile. "
            "Please try again shortly."
        )


# ==========================================
# HELP COMMAND
# ==========================================

async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    await update.effective_message.reply_text(
        "CLASS REMINDER BOT\n\n"

        "STUDENT COMMANDS\n\n"

        "/start - Register or access your profile\n"
        "/help - Show instructions\n"
        "/add - Add or replace your weekly timetable\n"
        "/schedule - View your saved timetable\n"
        "/clear_schedule - Delete your timetable\n"
        "/cancel - Cancel an operation\n\n"

        "CLASS REMINDERS\n\n"

        "- Reminders are sent 10 minutes before class.\n"
        "- If the 10-minute mark has passed but class "
        "hasn't started, you receive an immediate reminder.\n"
        "- No reminders are sent after class starts.\n\n"

        "ASSIGNMENTS\n\n"
        "/add_assignment <title> | <YYYY-MM-DD HH:MM> | <description>\n"
        "Create an assignment (description is optional). Deadline time "
        "uses your timezone.\n"
        "/assignments - View assignments and their IDs\n"
        "/complete <id> - Mark an assignment completed\n"
        "/delete_assignment <id> - Delete an assignment\n"
        "Deadline reminders are sent at scheduled milestones."
    )


# ==========================================
# ASSIGNMENT COMMANDS
# ==========================================

async def add_assignment_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.effective_user or not update.effective_message:
        return

    telegram_id = update.effective_user.id
    db = context.application.bot_data["db"]

    if not await student_exists(db, telegram_id):
        await update.effective_message.reply_text(
            "Please register first using /start."
        )
        return

    raw = " ".join(context.args).strip()
    parts = [part.strip() for part in raw.split("|")]
    if len(parts) < 2 or not parts[0] or not parts[1]:
        await update.effective_message.reply_text(
            "Use this format:\n"
            "/add_assignment Essay | 2026-12-20 18:00 | Optional description\n\n"
            "The deadline time uses your saved timezone."
        )
        return

    try:
        student = await get_student(db, telegram_id)
        student_timezone = ZoneInfo(student["timezone"])
        due_local = datetime.strptime(parts[1], "%Y-%m-%d %H:%M").replace(
            tzinfo=student_timezone
        )
        assignment = await create_assignment(
            db,
            telegram_id,
            parts[0],
            due_local,
            " | ".join(parts[2:]) or None,
        )
    except ValueError as exc:
        await update.effective_message.reply_text(
            f"I couldn't create that assignment: {exc}\n"
            "Use a future deadline in YYYY-MM-DD HH:MM format."
        )
        return
    except ZoneInfoNotFoundError:
        logger.exception("Invalid timezone for student %s", telegram_id)
        await update.effective_message.reply_text(
            "Your saved timezone is invalid. Please contact the bot administrator."
        )
        return
    except Exception:
        logger.exception("Failed to create assignment for student %s", telegram_id)
        await update.effective_message.reply_text(
            "I couldn't save that assignment. Please try again."
        )
        return

    await update.effective_message.reply_text(
        f"Assignment #{assignment['id']} created: {assignment['title']}\n"
        f"Deadline: {due_local:%A, %d %B %Y at %H:%M} ({student_timezone.key})"
    )


async def assignments_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.effective_user or not update.effective_message:
        return

    telegram_id = update.effective_user.id
    db = context.application.bot_data["db"]
    if not await student_exists(db, telegram_id):
        await update.effective_message.reply_text("Please register first using /start.")
        return

    try:
        student = await get_student(db, telegram_id)
        student_timezone = ZoneInfo(student["timezone"])
        rows = await get_assignments(db, telegram_id)
        if not rows:
            await update.effective_message.reply_text(
                "You don't have any assignments."
            )
            return

        lines = ["Your assignments:"]
        for item in rows:
            due_local = item["due_at"].astimezone(student_timezone)
            status = "Completed" if item["is_completed"] else "Open"
            lines.append(
                f"\n#{item['id']} · {item['title']} [{status}]\n"
                f"Due {due_local:%d %b %Y, %H:%M} ({student_timezone.key})"
            )
            if item["description"]:
                lines.append(f"\n{item['description']}")
        await update.effective_message.reply_text("".join(lines))
    except Exception:
        logger.exception("Failed to list assignments for student %s", telegram_id)
        await update.effective_message.reply_text("I couldn't retrieve your assignments.")


async def complete_assignment_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.effective_user or not update.effective_message:
        return
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Use /complete <assignment_id>.")
        return

    telegram_id = update.effective_user.id
    db = context.application.bot_data["db"]
    try:
        row_id = await complete_assignment(db, telegram_id, int(context.args[0]))
        await update.effective_message.reply_text(
            "Assignment marked as completed." if row_id
            else "I couldn't find an open assignment with that ID."
        )
    except Exception:
        logger.exception("Failed to complete assignment for student %s", telegram_id)
        await update.effective_message.reply_text("I couldn't update that assignment.")


async def delete_assignment_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.effective_user or not update.effective_message:
        return
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Use /delete_assignment <assignment_id>.")
        return

    telegram_id = update.effective_user.id
    db = context.application.bot_data["db"]
    try:
        row_id = await delete_assignment(db, telegram_id, int(context.args[0]))
        await update.effective_message.reply_text(
            "Assignment deleted." if row_id
            else "I couldn't find an assignment with that ID."
        )
    except Exception:
        logger.exception("Failed to delete assignment for student %s", telegram_id)
        await update.effective_message.reply_text("I couldn't delete that assignment.")


# ==========================================
# ADD COMMAND
# ==========================================

async def add_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    telegram_id = update.effective_user.id

    db = context.application.bot_data["db"]

    if not await student_exists(db, telegram_id):

        await update.effective_message.reply_text(
            "Please register first using /start."
        )

        return

    context.user_data["awaiting_schedule_clear"] = False
    context.user_data["awaiting_schedule"] = True

    await update.effective_message.reply_text(
        "Please send your weekly timetable.\n\n"

        "Use this format:\n\n"

        "Monday\n"
        "Mathematics - 08:00\n"
        "Physics - 10:00\n\n"

        "Tuesday\n"
        "Chemistry - 09:00\n\n"

        "Use 24-hour time (HH:MM).\n\n"

        "Sending a new timetable replaces your previous one.\n\n"

        "Use /cancel to cancel."
    )


# ==========================================
# VIEW SCHEDULE COMMAND
# ==========================================

async def schedule_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    telegram_id = update.effective_user.id

    db = context.application.bot_data["db"]

    if not await student_exists(db, telegram_id):

        await update.effective_message.reply_text(
            "Please register first using /start."
        )

        return

    try:

        schedule = await get_schedule(
            db,
            telegram_id,
        )

        if not any(schedule.values()):

            await update.effective_message.reply_text(
                "You haven't added a timetable yet.\n"
                "Use /add to create one."
            )

            return

        response = "Your saved weekly timetable:\n\n"

        for day, classes in schedule.items():

            if not classes:
                continue

            response += f"{day}:\n"

            for class_info in classes:

                response += (
                    f"- {class_info['subject']} "
                    f"at {class_info['time']}\n"
                )

            response += "\n"

        await update.effective_message.reply_text(response)

    except Exception:

        logger.exception(
            "Failed to retrieve timetable for student %s",
            telegram_id,
        )

        await update.effective_message.reply_text(
            "Sorry, I couldn't retrieve your timetable."
        )


# ==========================================
# CLEAR SCHEDULE COMMAND
# ==========================================

async def clear_schedule_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    telegram_id = update.effective_user.id

    db = context.application.bot_data["db"]

    if not await student_exists(db, telegram_id):

        await update.effective_message.reply_text(
            "Please register first using /start."
        )

        return

    context.user_data["awaiting_schedule"] = False
    context.user_data["awaiting_schedule_clear"] = True

    await update.effective_message.reply_text(
        "Are you sure you want to delete your timetable?\n\n"
        "Send CLEAR to confirm or /cancel to abort."
    )


# ==========================================
# CANCEL COMMAND
# ==========================================

async def cancel_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    context.user_data["awaiting_schedule"] = False
    context.user_data["awaiting_schedule_clear"] = False

    await update.effective_message.reply_text(
        "Operation cancelled."
    )


# ==========================================
# DAYS OF THE WEEK
# ==========================================

DAYS = {
    "monday": "Monday",
    "tuesday": "Tuesday",
    "wednesday": "Wednesday",
    "thursday": "Thursday",
    "friday": "Friday",
    "saturday": "Saturday",
    "sunday": "Sunday",
}


# ==========================================
# SCHEDULE PARSER
# ==========================================

def parse_schedule(text: str):

    schedule = {}

    current_day = None

    errors = []

    for line in text.splitlines():

        line = line.strip()

        if not line:
            continue

        day_name = line.rstrip(":").lower()

        if day_name in DAYS:

            current_day = DAYS[day_name]

            schedule.setdefault(current_day, [])

            continue

        if current_day is None:

            errors.append(
                f"Could not identify the day: {line}"
            )

            continue

        match = re.match(
            r"^(.+?)\s*-\s*(\d{1,2}:\d{2})$",
            line,
        )

        if not match:

            errors.append(
                f"Invalid class entry: {line}"
            )

            continue

        subject = match.group(1).strip()

        time_text = match.group(2)

        if not subject:

            errors.append(
                "Class subject cannot be empty."
            )

            continue

        try:

            class_time = datetime.strptime(
                time_text,
                "%H:%M",
            ).time()

            schedule[current_day].append({
                "subject": subject,
                "time": class_time.strftime("%H:%M"),
            })

        except ValueError:

            errors.append(
                f"Invalid time: {time_text}"
            )

    return schedule, errors


# ==========================================
# MESSAGE HANDLER
# ==========================================

async def handle_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    if not update.effective_message:
        return

    text = update.effective_message.text

    if not text:
        return

    telegram_id = update.effective_user.id

    db = context.application.bot_data["db"]

    # --------------------------------------
    # HANDLE TIMETABLE DELETION
    # --------------------------------------

    if context.user_data.get("awaiting_schedule_clear"):

        if text.strip() != "CLEAR":

            context.user_data["awaiting_schedule_clear"] = False

            await update.effective_message.reply_text(
                "Deletion cancelled."
            )

            return

        try:

            await clear_schedule(
                db,
                telegram_id,
            )

            context.user_data["awaiting_schedule_clear"] = False

            await update.effective_message.reply_text(
                "Your timetable has been deleted successfully."
            )

        except Exception:

            logger.exception(
                "Failed to clear timetable for student %s",
                telegram_id,
            )

            context.user_data["awaiting_schedule_clear"] = False

            await update.effective_message.reply_text(
                "I couldn't delete your timetable. "
                "Please try again."
            )

        return

    # --------------------------------------
    # CHECK TIMETABLE SUBMISSION STATE
    # --------------------------------------

    if not context.user_data.get("awaiting_schedule"):

        await update.effective_message.reply_text(
            "I didn't understand that. "
            "Use /help to see my commands."
        )

        return

    # --------------------------------------
    # PARSE TIMETABLE
    # --------------------------------------

    schedule, errors = parse_schedule(text)

    if errors or not schedule or not any(schedule.values()):

        error_message = "\n".join(errors)

        if not error_message:
            error_message = "No valid classes were found."

        await update.effective_message.reply_text(
            "I couldn't process your timetable properly.\n\n"
            f"{error_message}\n\n"
            "Please try again."
        )

        return

    # --------------------------------------
    # SAVE TIMETABLE
    # --------------------------------------

    try:

        await replace_schedule(
            db,
            telegram_id,
            schedule,
        )

        context.user_data["awaiting_schedule"] = False

        response = "Your timetable has been saved!\n\n"

        for day, classes in schedule.items():

            if not classes:
                continue

            response += f"{day}:\n"

            for class_info in classes:

                response += (
                    f"- {class_info['subject']} "
                    f"at {class_info['time']}\n"
                )

            response += "\n"

        response += (
            "Your upcoming class reminders "
            "will be generated automatically."
        )

        await update.effective_message.reply_text(response)

    except Exception:

        logger.exception(
            "Failed to save timetable for student %s",
            telegram_id,
        )

        await update.effective_message.reply_text(
            "I couldn't save your timetable. "
            "Your previous timetable should remain intact."
        )


# ==========================================
# MAIN FUNCTION
# ==========================================

def main():

    if not BOT_TOKEN:

        raise RuntimeError(
            "BOT_TOKEN is missing from your .env file."
        )

    app = (
        Application.builder()

        .token(BOT_TOKEN)

        .post_init(startup)

        .post_shutdown(shutdown)

        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(30)
        .pool_timeout(30)

        .get_updates_connect_timeout(30)
        .get_updates_read_timeout(40)
        .get_updates_write_timeout(30)
        .get_updates_pool_timeout(30)

        .build()
    )

    # REGISTER COMMANDS

    app.add_handler(
        CommandHandler("start", start_command)
    )

    app.add_handler(
        CommandHandler("help", help_command)
    )

    app.add_handler(
        CommandHandler("add", add_command)
    )

    app.add_handler(
        CommandHandler("schedule", schedule_command)
    )

    app.add_handler(
        CommandHandler("clear_schedule", clear_schedule_command)
    )

    app.add_handler(
        CommandHandler("add_assignment", add_assignment_command)
    )

    app.add_handler(
        CommandHandler("assignments", assignments_command)
    )

    app.add_handler(
        CommandHandler("complete", complete_assignment_command)
    )

    app.add_handler(
        CommandHandler("delete_assignment", delete_assignment_command)
    )

    app.add_handler(
        CommandHandler("cancel", cancel_command)
    )

    # REGISTER MESSAGE HANDLER

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_message,
        )
    )

    logger.info("Starting Class Reminder Bot...")
    logger.info("Connecting to Telegram...")

    app.run_polling(
        poll_interval=3,
        timeout=30,
        bootstrap_retries=5,
    )


# ==========================================
# RUN APPLICATION
# ==========================================

if __name__ == "__main__":
    main()
