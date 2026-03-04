import sqlite3
import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

class DatabaseManager:
    def __init__(self, db_name="jobs.db"):
        self.db_name = db_name
        self._create_tables()

    def _get_connection(self):
        # We use check_same_thread=False because discord tasks run asynchronously
        return sqlite3.connect(self.db_name, check_same_thread=False)

    def _create_tables(self):
        """Creates the seen_jobs table with separate columns for all data points."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS seen_jobs (
                        job_id VARCHAR(255),
                        keyword VARCHAR(500),
                        title TEXT,
                        posted TEXT,
                        budget_rate TEXT,
                        level TEXT,
                        time TEXT,
                        proposals TEXT,
                        description TEXT,
                        ciphertext TEXT,
                        first_seen TIMESTAMP,
                        PRIMARY KEY (job_id, keyword)
                    )
                ''')
                conn.commit()
                logger.info("Database initialized successfully with new separate-column schema.")
        except Exception as e:
            logger.error(f"Database initialization error: {e}")
       #--------------------------------Check deduplication------------
    def is_new_job(self, job_id, keyword):
        """Checks if a job has already been seen for a specific keyword."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()

                #----------------------Check the job id if exist already
                cursor.execute(
                    "SELECT 1 FROM seen_jobs WHERE job_id = ? AND keyword = ?", 
                    (job_id, keyword)
                )
                result = cursor.fetchone()
                return result is None
        except Exception as e:
            logger.error(f"Error checking job status: {e}")
            return True 

    def mark_job_as_seen(self, job_id, keyword, title, posted, budget, level, time, proposals, description, ciphertext):
        """Saves the job to the database in separate columns."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO seen_jobs (job_id, keyword, title, posted, budget_rate, level, time, proposals, description, ciphertext, first_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (job_id, keyword, title, posted, budget, level, time, proposals, description, ciphertext, datetime.now())
                )
                conn.commit()
        except sqlite3.IntegrityError:
            pass
        except Exception as e:
            logger.error(f"Error marking job as seen: {e}")

    def get_job(self, job_id, keyword):
        """Fetches the stored job fields from the database."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT title, posted, budget_rate, level, time, proposals, description, ciphertext FROM seen_jobs WHERE job_id = ? AND keyword = ?",
                    (job_id, keyword)
                )
                return cursor.fetchone()
        except Exception as e:
            logger.error(f"Error fetching job from DB: {e}")
            return None

    def cleanup_old_jobs(self, days_old=30):
        """Removes jobs older than 30 days to save disk space."""
        try:
            cutoff_date = datetime.now() - timedelta(days=days_old)
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM seen_jobs WHERE first_seen < ?", 
                    (cutoff_date,)
                )
                deleted_count = cursor.rowcount
                conn.commit()
                logger.info(f"Cleaned up {deleted_count} old jobs from the database.")
        except Exception as e:
            logger.error(f"Error cleaning up database: {e}")