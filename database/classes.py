
from datetime import time


DAYS = {
    "Monday": 0,
    "Tuesday": 1,
    "Wednesday": 2,
    "Thursday": 3,
    "Friday": 4,
    "Saturday": 5,
    "Sunday": 6,
}


async def replace_schedule(
    db,
    telegram_id: int,
    schedule: dict,
):
    """
    Replace a student's entire weekly timetable.

    All changes happen in one transaction.
    If an insertion fails, the old timetable is preserved.
    """

    queries = [
        (
            """
            DELETE FROM classes
            WHERE telegram_id = $1
            """,
            (telegram_id,),
        )
    ]

    for day, classes in schedule.items():

        if day not in DAYS:
            raise ValueError(f"Invalid weekday: {day}")

        for class_info in classes:

            subject = class_info["subject"].strip()
            class_time = time.fromisoformat(class_info["time"])

            if not subject:
                raise ValueError("Class subject cannot be empty.")

            queries.append((
                """
                INSERT INTO classes (
                    telegram_id,
                    day_of_week,
                    subject,
                    class_time
                )
                VALUES ($1, $2, $3, $4)
                """,
                (
                    telegram_id,
                    DAYS[day],
                    subject,
                    class_time,
                ),
            ))

    await db.execute_transaction(queries)


async def get_schedule(db, telegram_id: int):
    """Retrieve a student's complete weekly timetable."""

    rows = await db.fetch(
        """
        SELECT
            id,
            day_of_week,
            subject,
            TO_CHAR(class_time, 'HH24:MI') AS class_time
        FROM classes
        WHERE telegram_id = $1
        ORDER BY day_of_week, class_time, id
        """,
        telegram_id,
    )

    schedule = {
        day: []
        for day in DAYS
    }

    for row in rows:

        day_name = next(
            day
            for day, number in DAYS.items()
            if number == row["day_of_week"]
        )

        schedule[day_name].append({
            "id": row["id"],
            "subject": row["subject"],
            "time": row["class_time"],
        })

    return schedule


async def clear_schedule(db, telegram_id: int):
    """Delete all classes belonging to a student."""

    await db.execute(
        """
        DELETE FROM classes
        WHERE telegram_id = $1
        """,
        telegram_id,
    )
