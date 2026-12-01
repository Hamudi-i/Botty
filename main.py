
import os
import re
from datetime import datetime
from typing import Final

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# LOAD ENVIRONMENT VARIABLES
load_dotenv()

TOKEN: Final = os.getenv("BOT_TOKEN")
BOT_USERNAME: Final = "@classsReminderBot"


# DAYS OF THE WEEK
DAYS = {
    "monday": "Monday",
    "tuesday": "Tuesday",
    "wednesday": "Wednesday",
    "thursday": "Thursday",
    "friday": "Friday",
    "saturday": "Saturday",
    "sunday": "Sunday",
}


# COMMANDS

async def start_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    await update.message.reply_text(
        "Hello! Welcome to Class Reminder Bot.\n\n"
        "I can remind you 15 minutes before your classes.\n\n"
        "Use /add to enter your weekly schedule."
    )


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    await update.message.reply_text(
        "Here are my commands:\n\n"
        "/start - Start the bot\n"
        "/help - Show instructions\n"
        "/add - Add your weekly schedule\n"
    )


async def add_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    context.user_data["awaiting_schedule"] = True

    await update.message.reply_text(
        "Please send your weekly timetable.\n\n"
        "Use this format:\n\n"
        "Monday\n"
        "Mathematics - 08:00\n"
        "Physics - 10:00\n\n"
        "Tuesday\n"
        "Chemistry - 09:00\n\n"
        "Use 24-hour time (HH:MM)."
    )


# SCHEDULE PROCESSING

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
            line
        )

        if not match:
            errors.append(
                f"Invalid class entry: {line}"
            )
            continue

        subject = match.group(1).strip()
        time_text = match.group(2)

        try:
            class_time = datetime.strptime(
                time_text, "%H:%M"
            ).time()

            schedule[current_day].append({
                "subject": subject,
                "time": class_time.strftime("%H:%M")
            })

        except ValueError:
            errors.append(
                f"Invalid time: {time_text}"
            )

    return schedule, errors


# MESSAGE HANDLER

async def handle_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not update.message or not update.message.text:
        return

    if not context.user_data.get("awaiting_schedule"):
        await update.message.reply_text(
            "I didn't understand that. "
            "Use /help to see my commands."
        )
        return

    text = update.message.text

    schedule, errors = parse_schedule(text)

    if errors or not schedule or not any(schedule.values()):

        error_message = "\n".join(errors)

        if not error_message:
            error_message = "No valid classes were found."

        await update.message.reply_text(
            "I couldn't process your timetable properly.\n\n"
            f"{error_message}\n\n"
            "Please try again using the format I provided."
        )
        return

    context.user_data["schedule"] = schedule
    context.user_data["awaiting_schedule"] = False

    response = "Your schedule was received!\n\n"

    for day, classes in schedule.items():

        response += f"{day}:\n"

        for class_info in classes:
            response += (
                f"- {class_info['subject']} "
                f"at {class_info['time']}\n"
            )

        response += "\n"

    await update.message.reply_text(response)


# MAIN FUNCTION

def main():

    if not TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing from your .env file."
        )

    app = (
        Application.builder()
        .token(TOKEN)

        # Telegram API timeouts
        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(30)
        .pool_timeout(30)

        # Polling connection timeouts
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

    # REGISTER MESSAGE HANDLER
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_message
        )
    )

    print("Starting Class Reminder Bot...")
    print("Connecting to Telegram...")

    # START POLLING
    app.run_polling(
        poll_interval=3,
        timeout=30,
        bootstrap_retries=5,
    )


# RUN THE BOT

if __name__ == "__main__":
    main()
