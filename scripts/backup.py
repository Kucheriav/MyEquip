"""Back up the MyEquip database and uploaded photos.

Run from the project root on the server (systemd timer or cron):

    .venv/bin/python scripts/backup.py --backup-dir /var/backups/myequip

Database credentials come from the same .env as the app, so nothing
secret ends up on a command line: mysqldump reads a temporary option
file with 0600 permissions instead.

Files created in the backup directory:

    myequip-db-YYYYmmdd-HHMMSS.sql.gz        mysqldump, utf8mb4
    myequip-uploads-YYYYmmdd-HHMMSS.tar.gz   DATA_DIR (photos), if present

Both are pruned after --keep-days (default 14). Logs are not backed up:
they rotate daily and are only useful in place.
"""
from __future__ import annotations

import argparse
import gzip
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.config import config  # noqa: E402

DEFAULT_BACKUP_DIR = os.environ.get("BACKUP_DIR", "/var/backups/myequip")
DEFAULT_KEEP_DAYS = int(os.environ.get("BACKUP_KEEP_DAYS", "14"))


def _make_backup_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        path.chmod(0o700)


def _write_client_options(path: Path) -> None:
    """Temporary [client] section so the password is not in argv."""
    lines = [
        "[client]",
        f"host={config.DB_HOST}",
        f"port={config.DB_PORT}",
        f"user={config.DB_USER}",
        f'password="{config.DB_PASSWORD}"',
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o600)


def dump_database(target: Path) -> None:
    mysqldump = shutil.which("mysqldump")
    if not mysqldump:
        raise SystemExit(
            "mysqldump not found. On Debian/Ubuntu: apt install mysql-client"
        )

    with tempfile.TemporaryDirectory(prefix="myequip-backup-") as tmp:
        options = Path(tmp) / "client.cnf"
        _write_client_options(options)
        command = [
            mysqldump,
            f"--defaults-extra-file={options}",
            "--single-transaction",
            "--quick",
            "--routines",
            "--triggers",
            "--default-character-set=utf8mb4",
            config.DB_NAME,
        ]
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            with gzip.open(target, "wb", compresslevel=6) as output:
                shutil.copyfileobj(process.stdout, output)
        finally:
            if process.stdout:
                process.stdout.close()
            stderr = process.stderr.read().decode("utf-8", "replace") if process.stderr else ""
            if process.stderr:
                process.stderr.close()
            code = process.wait()

        if code != 0:
            target.unlink(missing_ok=True)
            raise SystemExit(f"mysqldump failed with code {code}: {stderr.strip()}")


def archive_uploads(target: Path) -> bool:
    """Pack DATA_DIR. Returns False when there is nothing to pack yet."""
    source = Path(config.DATA_DIR)
    if not source.is_absolute():
        source = PROJECT_ROOT / source
    if not source.exists():
        return False
    with tarfile.open(target, "w:gz") as archive:
        archive.add(source, arcname="data")
    return True


def prune(directory: Path, keep_days: int, now: float) -> list[Path]:
    cutoff = now - keep_days * 86400
    removed = []
    for path in sorted(directory.glob("myequip-*")):
        if path.is_file() and path.stat().st_mtime < cutoff:
            path.unlink()
            removed.append(path)
    return removed


def _size_mb(path: Path) -> str:
    return f"{path.stat().st_size / (1024 * 1024):.1f} MB"


def main() -> int:
    parser = argparse.ArgumentParser(description="Back up MyEquip")
    parser.add_argument("--backup-dir", default=DEFAULT_BACKUP_DIR)
    parser.add_argument("--keep-days", type=int, default=DEFAULT_KEEP_DAYS)
    parser.add_argument("--skip-db", action="store_true")
    parser.add_argument("--skip-uploads", action="store_true")
    args = parser.parse_args()

    backup_dir = Path(args.backup_dir).expanduser()
    _make_backup_dir(backup_dir)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    if not args.skip_db:
        target = backup_dir / f"myequip-db-{stamp}.sql.gz"
        print(f"database: {config.DB_NAME} -> {target}")
        dump_database(target)
        print(f"  {_size_mb(target)}")

    if not args.skip_uploads:
        target = backup_dir / f"myequip-uploads-{stamp}.tar.gz"
        if archive_uploads(target):
            print(f"uploads -> {target} ({_size_mb(target)})")
        else:
            print("uploads: DATA_DIR does not exist yet, skipped")

    removed = prune(backup_dir, args.keep_days, time.time())
    for path in removed:
        print(f"removed old backup {path.name}")
    print(f"done, kept backups for {args.keep_days} days in {backup_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
