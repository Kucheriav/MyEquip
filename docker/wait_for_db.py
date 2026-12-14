"""Wait until MySQL accepts connections before migrations run."""
import os
import sys
import time

import pymysql

from app.config import config

attempts = int(os.getenv("DB_WAIT_ATTEMPTS", "60"))
delay = float(os.getenv("DB_WAIT_DELAY", "2"))

last_error = None
for attempt in range(1, attempts + 1):
    try:
        connection = pymysql.connect(
            host=config.DB_HOST,
            port=config.DB_PORT,
            user=config.DB_USER,
            password=config.DB_PASSWORD,
            database=config.DB_NAME,
            connect_timeout=5,
        )
        connection.close()
        print(
            f"[wait_for_db] database is ready after {attempt} attempt(s)",
            flush=True,
        )
        sys.exit(0)
    except Exception as exc:  # pymysql raises several connection errors
        last_error = exc
        print(
            f"[wait_for_db] attempt {attempt}/{attempts}: {exc}",
            flush=True,
        )
        if attempt < attempts:
            time.sleep(delay)

print(
    f"[wait_for_db] database is not reachable: {last_error}",
    file=sys.stderr,
)
sys.exit(1)
