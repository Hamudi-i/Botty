
import asyncpg
import logging

from config import get_database_url

logger = logging.getLogger(__name__)


class Database:
    """Manages the PostgreSQL connection pool."""

    def __init__(self):
        self.pool = None

    async def connect(self):
        """Establish the database connection pool."""

        if self.pool is not None:
            return

        try:
            self.pool = await asyncpg.create_pool(
                dsn=get_database_url(),
                min_size=1,
                max_size=5,
                command_timeout=30,
            )

            logger.info(
                "Successfully connected to PostgreSQL."
            )

        except Exception:
            logger.exception(
                "Failed to connect to PostgreSQL."
            )
            raise

    async def close(self):
        """Close the database connection pool."""

        if self.pool is not None:
            await self.pool.close()
            self.pool = None

            logger.info(
                "Database connection closed."
            )

    async def fetch(self, query, *args):
        """Retrieve multiple records."""

        async with self.pool.acquire() as connection:
            return await connection.fetch(query, *args)

    async def fetchrow(self, query, *args):
        """Retrieve a single record."""

        async with self.pool.acquire() as connection:
            return await connection.fetchrow(query, *args)

    async def fetchval(self, query, *args):
        """Retrieve a single value."""

        async with self.pool.acquire() as connection:
            return await connection.fetchval(query, *args)

    async def execute(self, query, *args):
        """Execute an INSERT, UPDATE or DELETE statement."""

        async with self.pool.acquire() as connection:
            return await connection.execute(query, *args)

    async def execute_transaction(self, queries):
        """Execute multiple database statements atomically."""

        async with self.pool.acquire() as connection:
            async with connection.transaction():

                for query, args in queries:
                    await connection.execute(query, *args)
