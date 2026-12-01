
import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

# Load environment variables from .env
load_dotenv()

# Telegram configuration
BOT_TOKEN = os.getenv("BOT_TOKEN")

# Database configuration
DATABASE_URL = os.getenv("DATABASE_URL")

# Application configuration
DEFAULT_TIMEZONE = os.getenv(
    "DEFAULT_TIMEZONE",
    "Africa/Addis_Ababa"
)

# Reminder configuration
CLASS_REMINDER_MINUTES = 10

ASSIGNMENT_REMINDER_FRACTIONS = (
    0.30,
    0.60,
    0.75,
)

# Reminder checking interval
REMINDER_CHECK_INTERVAL = 30


def validate_config():
    """Validate required application configuration."""

    if not BOT_TOKEN:
        raise ValueError(
            "BOT_TOKEN is missing from your .env file."
        )

    try:
        ZoneInfo(DEFAULT_TIMEZONE)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(
            f"Invalid timezone: {DEFAULT_TIMEZONE}"
        ) from exc


def get_database_url():
    """Return the database URL or raise an error."""

    if not DATABASE_URL:
        raise ValueError(
            "DATABASE_URL is missing from your environment."
        )

    return DATABASE_URL
