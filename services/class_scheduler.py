
import logging

from datetime import datetime, timedelta, timezone, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram.ext import ContextTypes


logger = logging.getLogger(__name__)


# ==========================================
# CONFIGURATION
# ==========================================

SCHEDULE_HORIZON_DAYS = 8

BATCH_SIZE = 20

# Increased from 2 to reduce accidental
# reclamation during slow Telegram requests.
JOB_LOCK_MINUTES = 5

MAX_ATTEMPTS = 3

# Retry delays after failed deliveries.
RETRY_DELAYS = {
    1: 1,
    2: 5,
}


# ==========================================
# GENERATE UPCOMING REMINDER JOBS
# ==========================================

async def generate_class_reminders(db):
    """
    Generate persistent reminder jobs for upcoming classes.

    Each student receives reminders according to their
    own timezone.

    Reminder rules:
        - Normally 10 minutes before class.
        - Immediately if the 10-minute threshold has passed.
        - Never intentionally deliver after class starts.

    Duplicate occurrences are prevented by the
    database unique constraint.
    """

    now = datetime.now(timezone.utc)

    rows = await db.fetch(
        """
        SELECT
            c.id AS class_id,
            c.telegram_id,
            c.day_of_week,
            c.subject,
            c.class_time,
            s.timezone

        FROM classes c

        JOIN students s
            ON s.telegram_id = c.telegram_id
        """
    )

    generated = 0

    for row in rows:

        try:
            student_timezone = ZoneInfo(row["timezone"])

        except (ZoneInfoNotFoundError, ValueError):

            logger.error(
                "Invalid timezone for student %s: %s",
                row["telegram_id"],
                row["timezone"],
            )

            continue

        class_time = row["class_time"]

        if not isinstance(class_time, time):

            logger.error(
                "Invalid class time for class %s",
                row["class_id"],
            )

            continue

        local_today = now.astimezone(
            student_timezone
        ).date()

        for offset in range(SCHEDULE_HORIZON_DAYS):

            class_date = local_today + timedelta(
                days=offset
            )

            if class_date.weekday() != row["day_of_week"]:
                continue

            class_starts_at = datetime.combine(
                class_date,
                class_time,
                tzinfo=student_timezone,
            ).astimezone(timezone.utc)

            if class_starts_at <= now:
                continue

            reminder_due_at = (
                class_starts_at - timedelta(minutes=10)
            )

            reminder_id = await db.fetchval(
                """
                INSERT INTO class_reminder_jobs (
                    telegram_id,
                    class_id,
                    class_date,
                    class_starts_at,
                    reminder_due_at,
                    status
                )

                VALUES (
                    $1, $2, $3, $4, $5, 'pending'
                )

                ON CONFLICT (class_id, class_date)
                DO NOTHING

                RETURNING id
                """,
                row["telegram_id"],
                row["class_id"],
                class_date,
                class_starts_at,
                reminder_due_at,
            )

            if reminder_id is not None:
                generated += 1

    logger.info(
        "Reminder generation completed. "
        "New reminders created: %s",
        generated,
    )


# ==========================================
# CLAIM DUE REMINDERS
# ==========================================

async def claim_due_reminders(db):
    """
    Atomically claim eligible reminder jobs.

    FOR UPDATE SKIP LOCKED allows multiple workers
    without claiming the same database row.

    Each claim receives a unique UUID token.
    """

    return await db.fetch(
        """
        WITH candidates AS (

            SELECT
                j.id

            FROM class_reminder_jobs j

            JOIN classes c
                ON c.id = j.class_id

            JOIN students s
                ON s.telegram_id = j.telegram_id

            WHERE

                j.class_starts_at > NOW()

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

        UPDATE class_reminder_jobs j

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
            j.telegram_id,
            j.class_id,
            j.class_date,
            j.class_starts_at,
            j.attempts,
            j.claim_token,

            (
                SELECT c.subject
                FROM classes c
                WHERE c.id = j.class_id
            ) AS subject,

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
# VERIFY JOB OWNERSHIP
# ==========================================

async def is_claim_valid(
    db,
    reminder_id: int,
    claim_token,
):
    """
    Verify that this worker still owns the reminder
    and that the class has not started.
    """

    return await db.fetchval(
        """
        SELECT EXISTS (

            SELECT 1

            FROM class_reminder_jobs j

            JOIN classes c
                ON c.id = j.class_id

            WHERE
                j.id = $1

                AND j.claim_token = $2

                AND j.status = 'processing'

                AND j.locked_until > NOW()

                AND j.class_starts_at > NOW()
        )
        """,
        reminder_id,
        claim_token,
    )


# ==========================================
# MARK REMINDER AS SENT
# ==========================================

async def mark_reminder_sent(
    db,
    reminder_id: int,
    claim_token,
):
    """
    Mark successful delivery.

    Only the worker holding the current claim token
    can update this reminder.
    """

    return await db.execute(
        """
        UPDATE class_reminder_jobs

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
# MARK REMINDER AS CANCELLED
# ==========================================

async def mark_reminder_cancelled(
    db,
    reminder_id: int,
    claim_token,
):
    """
    Cancel a reminder when its class has started
    or the worker no longer has a valid delivery window.
    """

    await db.execute(
        """
        UPDATE class_reminder_jobs

        SET
            status = 'cancelled',

            locked_until = NULL,

            next_attempt_at = NULL,

            claim_token = NULL,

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
# MARK REMINDER AS FAILED
# ==========================================

async def mark_reminder_failed(
    db,
    reminder_id: int,
    attempts: int,
    claim_token,
    error: str,
):
    """
    Record failed delivery.

    Retry delays:
        First failure: 1 minute.
        Second failure: 5 minutes.
        Third failure: no automatic retry.

    Failed jobs are never retried after class starts.
    """

    if attempts >= MAX_ATTEMPTS:

        await db.execute(
            """
            UPDATE class_reminder_jobs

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
        UPDATE class_reminder_jobs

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
# CANCEL EXPIRED REMINDERS
# ==========================================

async def cancel_expired_reminders(db):
    """
    Cancel reminders whose classes have started.

    Expired processing locks are included so that
    abandoned jobs do not remain stuck indefinitely.
    """

    result = await db.execute(
        """
        UPDATE class_reminder_jobs

        SET
            status = 'cancelled',

            locked_until = NULL,

            next_attempt_at = NULL,

            claim_token = NULL,

            updated_at = NOW()

        WHERE
            class_starts_at <= NOW()

            AND (

                status IN ('pending', 'failed')

                OR

                (
                    status = 'processing'
                    AND locked_until <= NOW()
                )
            )
        """
    )

    return result


# ==========================================
# RECOVER EXHAUSTED PROCESSING JOBS
# ==========================================

async def recover_exhausted_jobs(db):
    """
    Recover jobs whose worker crashed after using
    its final permitted delivery attempt.

    Such jobs are marked failed rather than remaining
    permanently in processing.
    """

    await db.execute(
        """
        UPDATE class_reminder_jobs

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
# DELIVER DUE REMINDERS
# ==========================================

async def deliver_due_reminders(application):
    """
    Claim and deliver eligible reminders.

    Delivery is verified against the current claim
    before sending and before updating its status.
    """

    db = application.bot_data["db"]

    reminders = await claim_due_reminders(db)

    for reminder in reminders:

        reminder_id = reminder["id"]

        claim_token = reminder["claim_token"]

        try:

            # Verify ownership and delivery eligibility.
            valid = await is_claim_valid(
                db,
                reminder_id,
                claim_token,
            )

            if not valid:

                logger.info(
                    "Reminder %s is no longer eligible.",
                    reminder_id,
                )

                continue

            student_timezone = ZoneInfo(
                reminder["timezone"]
            )

            local_start = reminder[
                "class_starts_at"
            ].astimezone(student_timezone)

            message = (
                "📚 Class Reminder!\n\n"

                f"Subject: {reminder['subject']}\n"

                f"Date: {local_start:%A, %d %B %Y}\n"

                f"Time: {local_start:%H:%M}\n\n"

                "Your class is coming up. "
                "Make sure you're ready!"
            )

            await application.bot.send_message(
                chat_id=reminder["telegram_id"],
                text=message,
                connect_timeout=15,
                read_timeout=20,
                write_timeout=20,
                pool_timeout=15,
            )

            result = await mark_reminder_sent(
                db,
                reminder_id,
                claim_token,
            )

            logger.info(
                "Reminder %s delivered to student %s. "
                "Database update: %s",
                reminder_id,
                reminder["telegram_id"],
                result,
            )

        except Exception as exc:

            logger.exception(
                "Failed to deliver reminder %s",
                reminder_id,
            )

            try:

                await mark_reminder_failed(
                    db,
                    reminder_id,
                    reminder["attempts"],
                    claim_token,
                    str(exc),
                )

            except Exception:

                logger.exception(
                    "Failed to update reminder status %s",
                    reminder_id,
                )


# ==========================================
# SCHEDULER ENTRY POINT
# ==========================================

async def class_scheduler_job(
    context: ContextTypes.DEFAULT_TYPE,
):
    """
    Periodic scheduler entry point.

    Execution order:
        1. Generate upcoming reminders.
        2. Cancel expired reminders.
        3. Recover exhausted processing jobs.
        4. Deliver eligible reminders.
    """

    application = context.application

    db = application.bot_data["db"]

    try:

        await generate_class_reminders(db)

        await cancel_expired_reminders(db)

        await recover_exhausted_jobs(db)

        await deliver_due_reminders(application)

    except Exception:

        logger.exception(
            "Class reminder scheduler encountered an error."
        )
