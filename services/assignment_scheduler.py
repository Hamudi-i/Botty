
import logging
import uuid

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram.ext import ContextTypes


logger = logging.getLogger(__name__)


# ==========================================
# CONFIGURATION
# ==========================================

BATCH_SIZE = 20

JOB_LOCK_MINUTES = 5

MAX_ATTEMPTS = 3

RETRY_DELAYS = {
    1: 1,
    2: 5,
}


# ==========================================
# REMINDER DISTRIBUTION
# ==========================================

def calculate_reminder_days(duration: int) -> list[int]:
    """
    Calculate assignment reminder milestones.

    Up to seven days:
        Day 2, 4, 5 and deadline.

    Longer assignments:
        Every seven days and the deadline.

    Duplicate milestones are removed.
    """

    if duration < 1:
        return []

    if duration <= 7:

        days = [2, 4, 5, duration]

    else:

        days = list(range(7, duration, 7))

        days.append(duration)

    return sorted(set(
        day for day in days
        if 1 <= day <= duration
    ))


# ==========================================
# GENERATE REMINDER JOBS
# ==========================================

async def generate_assignment_reminders(db):
    """
    Generate persistent reminders for all active assignments.

    Reminder dates are calculated using the student's
    timezone and the assignment's creation date.
    """

    now = datetime.now(timezone.utc)

    rows = await db.fetch(
        """
        SELECT
            a.id,
            a.telegram_id,
            a.title,
            a.created_at,
            a.due_at,
            s.timezone

        FROM assignments a

        JOIN students s
            ON s.telegram_id = a.telegram_id

        WHERE
            a.is_completed = FALSE
            AND a.due_at > NOW()
        """
    )

    generated = 0

    for row in rows:

        try:

            student_timezone = ZoneInfo(
                row["timezone"]
            )

        except (ZoneInfoNotFoundError, ValueError):

            logger.error(
                "Invalid timezone for student %s: %s",
                row["telegram_id"],
                row["timezone"],
            )

            continue

        created_local = row["created_at"].astimezone(
            student_timezone
        )

        due_local = row["due_at"].astimezone(
            student_timezone
        )

        duration = (
            due_local.date() - created_local.date()
        ).days

        reminder_days = calculate_reminder_days(
            duration
        )

        for day in reminder_days:

            reminder_date = (
                created_local.date()
                + timedelta(days=day)
            )

            # Preserve the local deadline clock time.
            reminder_local = datetime.combine(
                reminder_date,
                due_local.time().replace(tzinfo=None),
                tzinfo=student_timezone,
            )

            reminder_due_at = reminder_local.astimezone(
                timezone.utc
            )

            # Do not send outdated reminders.
            if reminder_due_at <= now:
                continue

            stage = f"day_{day}"

            reminder_id = await db.fetchval(
                """
                INSERT INTO assignment_reminder_jobs (

                    assignment_id,
                    telegram_id,
                    reminder_stage,
                    reminder_due_at,
                    status

                )

                VALUES ($1, $2, $3, $4, 'pending')

                ON CONFLICT (
                    assignment_id,
                    reminder_stage
                )

                DO NOTHING

                RETURNING id
                """,
                row["id"],
                row["telegram_id"],
                stage,
                reminder_due_at,
            )

            if reminder_id is not None:
                generated += 1

    logger.info(
        "Assignment reminder generation completed. "
        "New reminders: %s",
        generated,
    )


# ==========================================
# CANCEL REMINDERS FOR COMPLETED ASSIGNMENTS
# ==========================================

async def cancel_completed_assignment_reminders(db):

    await db.execute(
        """
        UPDATE assignment_reminder_jobs j

        SET
            status = 'cancelled',
            locked_until = NULL,
            next_attempt_at = NULL,
            claim_token = NULL,
            updated_at = NOW()

        FROM assignments a

        WHERE
            j.assignment_id = a.id

            AND a.is_completed = TRUE

            AND j.status IN (
                'pending',
                'failed',
                'processing'
            )
        """
    )


# ==========================================
# CANCEL EXPIRED REMINDERS
# ==========================================

async def cancel_expired_assignment_reminders(db):

    await db.execute(
        """
        UPDATE assignment_reminder_jobs j

        SET
            status = 'cancelled',
            locked_until = NULL,
            next_attempt_at = NULL,
            claim_token = NULL,
            updated_at = NOW()

        FROM assignments a

        WHERE
            j.assignment_id = a.id

            AND (
                a.due_at < NOW()

                OR a.is_completed = TRUE
            )

            AND j.status IN (
                'pending',
                'failed',
                'processing'
            )
        """
    )


# ==========================================
# RECOVER EXHAUSTED JOBS
# ==========================================

async def recover_exhausted_jobs(db):

    await db.execute(
        """
        UPDATE assignment_reminder_jobs

        SET
            status = 'failed',
            locked_until = NULL,
            next_attempt_at = NULL,
            claim_token = NULL,

            last_error = COALESCE(
                last_error,
                'Worker lock expired after maximum attempts.'
            ),

            updated_at = NOW()

        WHERE
            status = 'processing'

            AND locked_until <= NOW()

            AND attempts >= $1
        """,
        MAX_ATTEMPTS,
    )


# ==========================================
# CLAIM DUE REMINDERS
# ==========================================

async def claim_due_assignment_reminders(db):

    return await db.fetch(
        """
        WITH candidates AS (

            SELECT
                j.id

            FROM assignment_reminder_jobs j

            JOIN assignments a
                ON a.id = j.assignment_id

            WHERE

                a.is_completed = FALSE

                AND a.due_at >= NOW()

                AND j.attempts < $1

                AND (

                    (
                        j.status = 'pending'
                        AND j.reminder_due_at <= NOW()
                    )

                    OR

                    (
                        j.status = 'failed'
                        AND j.next_attempt_at <= NOW()
                    )

                    OR

                    (
                        j.status = 'processing'
                        AND j.locked_until <= NOW()
                    )
                )

            ORDER BY j.reminder_due_at

            LIMIT $2

            FOR UPDATE OF j SKIP LOCKED
        )

        UPDATE assignment_reminder_jobs j

        SET
            status = 'processing',

            attempts = j.attempts + 1,

            locked_until = (
                NOW() + ($3 * INTERVAL '1 minute')
            ),

            next_attempt_at = NULL,

            claim_token = gen_random_uuid(),

            updated_at = NOW()

        FROM candidates

        WHERE j.id = candidates.id

        RETURNING
            j.id,
            j.assignment_id,
            j.telegram_id,
            j.reminder_stage,
            j.reminder_due_at,
            j.attempts,
            j.claim_token,

            (
                SELECT a.title
                FROM assignments a
                WHERE a.id = j.assignment_id
            ) AS title,

            (
                SELECT a.due_at
                FROM assignments a
                WHERE a.id = j.assignment_id
            ) AS due_at,

            (
                SELECT s.timezone
                FROM students s
                WHERE s.telegram_id = j.telegram_id
            ) AS timezone
        """,
        MAX_ATTEMPTS,
        BATCH_SIZE,
        JOB_LOCK_MINUTES,
    )


# ==========================================
# VERIFY CLAIM
# ==========================================

async def verify_assignment_claim(
    db,
    reminder_id: int,
    claim_token: uuid.UUID,
):

    return await db.fetchval(
        """
        SELECT EXISTS (

            SELECT 1

            FROM assignment_reminder_jobs j

            JOIN assignments a
                ON a.id = j.assignment_id

            WHERE
                j.id = $1

                AND j.claim_token = $2

                AND j.status = 'processing'

                AND j.locked_until > NOW()

                AND a.is_completed = FALSE

                AND a.due_at >= NOW()
        )
        """,
        reminder_id,
        claim_token,
    )


# ==========================================
# MARK SENT
# ==========================================

async def mark_assignment_reminder_sent(
    db,
    reminder_id: int,
    claim_token,
):

    return await db.execute(
        """
        UPDATE assignment_reminder_jobs

        SET
            status = 'sent',
            sent_at = NOW(),
            locked_until = NULL,
            next_attempt_at = NULL,
            claim_token = NULL,
            last_error = NULL,
            updated_at = NOW()

        WHERE
            id = $1
            AND claim_token = $2
            AND status = 'processing'
        """,
        reminder_id,
        claim_token,
    )


# ==========================================
# MARK FAILED
# ==========================================

async def mark_assignment_reminder_failed(
    db,
    reminder_id: int,
    attempts: int,
    claim_token,
    error: str,
):

    if attempts >= MAX_ATTEMPTS:

        await db.execute(
            """
            UPDATE assignment_reminder_jobs

            SET
                status = 'failed',
                locked_until = NULL,
                next_attempt_at = NULL,
                claim_token = NULL,
                last_error = $3,
                updated_at = NOW()

            WHERE
                id = $1
                AND claim_token = $2
                AND status = 'processing'
            """,
            reminder_id,
            claim_token,
            error[:2000],
        )

        return

    retry_delay = RETRY_DELAYS[attempts]

    await db.execute(
        """
        UPDATE assignment_reminder_jobs

        SET
            status = 'failed',

            locked_until = NULL,

            next_attempt_at = NOW() + (
                $3 * INTERVAL '1 minute'
            ),

            claim_token = NULL,

            last_error = $4,

            updated_at = NOW()

        WHERE
            id = $1
            AND claim_token = $2
            AND status = 'processing'
        """,
        reminder_id,
        claim_token,
        retry_delay,
        error[:2000],
    )


# ==========================================
# DELIVER REMINDERS
# ==========================================

async def deliver_assignment_reminders(application):

    db = application.bot_data["db"]

    reminders = await claim_due_assignment_reminders(db)

    for reminder in reminders:

        reminder_id = reminder["id"]

        claim_token = reminder["claim_token"]

        try:

            valid = await verify_assignment_claim(
                db,
                reminder_id,
                claim_token,
            )

            if not valid:
                continue

            student_timezone = ZoneInfo(
                reminder["timezone"]
            )

            due_local = reminder[
                "due_at"
            ].astimezone(student_timezone)

            stage_day = reminder["reminder_stage"].replace(
                "day_", ""
            )

            if reminder["reminder_stage"] == "day_" + str(
                (due_local.date() - datetime.now(
                    student_timezone
                ).date()).days
            ):
                # The text below is intentionally based
                # on the stored milestone, not current date.
                pass

            message = (
                "📝 ASSIGNMENT REMINDER\n\n"

                f"Assignment: {reminder['title']}\n"

                f"Deadline: {due_local:%A, %d %B %Y}\n"

                f"Due time: {due_local:%H:%M}\n\n"

                f"This is your Day {stage_day} reminder.\n\n"

                "Keep making progress. "
                "Remember to submit your work on time!"
            )

            await application.bot.send_message(
                chat_id=reminder["telegram_id"],
                text=message,
                connect_timeout=15,
                read_timeout=20,
                write_timeout=20,
                pool_timeout=15,
            )

            await mark_assignment_reminder_sent(
                db,
                reminder_id,
                claim_token,
            )

            logger.info(
                "Assignment reminder %s delivered to %s",
                reminder_id,
                reminder["telegram_id"],
            )

        except Exception as exc:

            logger.exception(
                "Assignment reminder %s failed",
                reminder_id,
            )

            try:

                await mark_assignment_reminder_failed(
                    db,
                    reminder_id,
                    reminder["attempts"],
                    claim_token,
                    str(exc),
                )

            except Exception:

                logger.exception(
                    "Failed to update assignment reminder %s",
                    reminder_id,
                )


# ==========================================
# SCHEDULER ENTRY POINT
# ==========================================

async def assignment_scheduler_job(
    context: ContextTypes.DEFAULT_TYPE,
):
    """
    Periodic assignment reminder scheduler.
    """

    application = context.application

    db = application.bot_data["db"]

    try:

        await generate_assignment_reminders(db)

        await cancel_completed_assignment_reminders(db)

        await cancel_expired_assignment_reminders(db)

        await recover_exhausted_jobs(db)

        await deliver_assignment_reminders(application)

    except Exception:

        logger.exception(
            "Assignment reminder scheduler encountered an error."
        )
