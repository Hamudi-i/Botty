
from datetime import datetime, timezone


async def create_assignment(
    db,
    telegram_id: int,
    title: str,
    due_at: datetime,
    description: str | None = None,
):
    """Create a new student assignment."""

    title = title.strip()

    if not title:
        raise ValueError("Assignment title cannot be empty.")

    if due_at.tzinfo is None:
        raise ValueError("Deadline must be timezone-aware.")

    if due_at <= datetime.now(timezone.utc):
        raise ValueError("Deadline must be in the future.")

    return await db.fetchrow(
        """
        INSERT INTO assignments (
            telegram_id,
            title,
            description,
            due_at
        )
        VALUES ($1, $2, $3, $4)

        RETURNING
            id,
            telegram_id,
            title,
            description,
            due_at,
            is_completed,
            created_at
        """,
        telegram_id,
        title,
        description,
        due_at,
    )


async def get_assignments(db, telegram_id: int):
    """Retrieve all assignments belonging to a student."""

    return await db.fetch(
        """
        SELECT
            id,
            title,
            description,
            due_at,
            is_completed,
            completed_at,
            created_at

        FROM assignments

        WHERE telegram_id = $1

        ORDER BY
            is_completed ASC,
            due_at ASC
        """,
        telegram_id,
    )


async def get_assignment(
    db,
    telegram_id: int,
    assignment_id: int,
):
    """Retrieve one assignment belonging to a student."""

    return await db.fetchrow(
        """
        SELECT *
        FROM assignments

        WHERE
            id = $1
            AND telegram_id = $2
        """,
        assignment_id,
        telegram_id,
    )


async def complete_assignment(
    db,
    telegram_id: int,
    assignment_id: int,
):
    """
    Mark an assignment completed and cancel its
    outstanding reminder jobs atomically.
    """

    return await db.fetchval(
        """
        WITH updated AS (

            UPDATE assignments

            SET
                is_completed = TRUE,
                completed_at = NOW(),
                updated_at = NOW()

            WHERE
                id = $1
                AND telegram_id = $2
                AND is_completed = FALSE

            RETURNING id
        ),

        cancelled AS (

            UPDATE assignment_reminder_jobs

            SET
                status = 'cancelled',
                locked_until = NULL,
                next_attempt_at = NULL,
                claim_token = NULL,
                updated_at = NOW()

            WHERE
                assignment_id IN (
                    SELECT id FROM updated
                )

                AND status IN (
                    'pending',
                    'failed',
                    'processing'
                )

            RETURNING id
        )

        SELECT id FROM updated
        """,
        assignment_id,
        telegram_id,
    )


async def delete_assignment(
    db,
    telegram_id: int,
    assignment_id: int,
):
    """
    Delete an assignment.

    Its reminder jobs are automatically deleted
    through the database ON DELETE CASCADE constraint.
    """

    return await db.fetchval(
        """
        DELETE FROM assignments

        WHERE
            id = $1
            AND telegram_id = $2

        RETURNING id
        """,
        assignment_id,
        telegram_id,
    )
