
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def validate_timezone(timezone: str) -> str:
    """Validate an IANA timezone identifier."""

    if not isinstance(timezone, str) or not timezone.strip():
        raise ValueError("Timezone cannot be empty.")

    timezone = timezone.strip()

    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"Invalid timezone: {timezone}"
        ) from exc

    return timezone


async def register_student(
    db,
    telegram_id: int,
    timezone: str = "Africa/Addis_Ababa",
):
    """
    Register a new student.

    Existing students retain their current timezone.
    """

    timezone = validate_timezone(timezone)

    if not isinstance(telegram_id, int) or telegram_id <= 0:
        raise ValueError("Invalid Telegram ID.")

    await db.execute(
        """
        INSERT INTO students (telegram_id, timezone)
        VALUES ($1, $2)
        ON CONFLICT (telegram_id) DO NOTHING
        """,
        telegram_id,
        timezone,
    )

    return await get_student(db, telegram_id)


async def get_student(db, telegram_id: int):
    """Retrieve a student using their Telegram ID."""

    return await db.fetchrow(
        """
        SELECT telegram_id, timezone, created_at
        FROM students
        WHERE telegram_id = $1
        """,
        telegram_id,
    )


async def update_timezone(
    db,
    telegram_id: int,
    timezone: str,
):
    """Update a student's timezone."""

    timezone = validate_timezone(timezone)

    return await db.fetchrow(
        """
        UPDATE students
        SET timezone = $1
        WHERE telegram_id = $2
        RETURNING telegram_id, timezone, created_at
        """,
        timezone,
        telegram_id,
    )


async def student_exists(db, telegram_id: int) -> bool:
    """Check whether a student is registered."""

    result = await db.fetchval(
        """
        SELECT EXISTS (
            SELECT 1
            FROM students
            WHERE telegram_id = $1
        )
        """,
        telegram_id,
    )

    return result
