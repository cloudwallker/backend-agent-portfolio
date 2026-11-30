"""Create a standalone SQLite snapshot or restore it to an unused database path."""
import argparse
import hashlib
import hmac
import os
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path


HEADER = b"SQLite format 3\x00"
SIDECARS = ("-wal", "-shm", "-journal")


def check_destination(path):
    for name in (str(path), *(str(path) + suffix for suffix in SIDECARS)):
        if os.path.lexists(name):
            raise FileExistsError(f"Destination or SQLite sidecar already exists: {name}")


@contextmanager
def new_database(destination):
    """Publish only a completed file. Concurrent publishers cannot overwrite one another."""
    destination = Path(destination).absolute()
    check_destination(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".sqlite-recovery-") as directory:
        scratch = Path(directory) / "database"
        scratch.touch(mode=0o600, exist_ok=False)
        yield scratch
        with scratch.open("rb+") as file:
            os.fsync(file.fileno())
        check_destination(destination)
        if os.name == "nt":
            os.rename(scratch, destination)  # On Windows this fails if the target already exists.
        else:
            os.link(scratch, destination)


def readonly(path):
    return sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True, timeout=10)


def validate(connection):
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("SQLite foreign key check failed")


def checksum(stream, destination=None):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
        if destination is not None:
            destination.write(block)
    return digest.hexdigest()


def create_backup(source, destination):
    """Snapshot committed source data, including WAL frames, and return its SHA-256."""
    source = Path(source)
    with source.open("rb") as file:
        if file.read(len(HEADER)) != HEADER:
            raise ValueError("Expected an initialized SQLite database")
    with new_database(destination) as scratch:
        with closing(readonly(source)) as live, closing(sqlite3.connect(scratch)) as copy:
            # Pin a single committed view; concurrent WAL commits do not move the cut-off.
            live.execute("BEGIN")
            live.execute("SELECT count(*) FROM sqlite_master").fetchone()
            last_progress = time.monotonic()

            def progress(status, remaining, total):
                nonlocal last_progress
                if status in (5, 6):  # SQLITE_BUSY, SQLITE_LOCKED (also on Python 3.9)
                    if time.monotonic() - last_progress > 10:
                        raise TimeoutError("SQLite backup could not acquire a lock")
                else:
                    last_progress = time.monotonic()

            live.backup(copy, pages=256, progress=progress, sleep=0.05)
            live.rollback()
            if copy.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise ValueError("Cannot finalize standalone SQLite snapshot")
            validate(copy)
        with scratch.open("rb") as file:
            return checksum(file)


def restore_backup(archive, destination, expected_sha256=None):
    """Verify a standalone archive and publish the validated bytes to a fresh path."""
    archive = Path(archive)
    if expected_sha256 is not None:
        expected_sha256 = expected_sha256.lower()
        if len(expected_sha256) != 64 or any(c not in "0123456789abcdef" for c in expected_sha256):
            raise ValueError("Expected SHA-256 must contain 64 hexadecimal characters")
    if any(os.path.lexists(str(archive) + suffix) for suffix in SIDECARS):
        raise ValueError("Expected a standalone archive without sidecar files")
    with new_database(destination) as scratch:
        with archive.open("rb") as source, scratch.open("wb") as output:
            header = source.read(20)
            if not header.startswith(HEADER):
                raise ValueError("Expected a SQLite snapshot")
            if header[18:20] != b"\x01\x01":
                raise ValueError("Archive must be finalized in rollback journal mode")
            source.seek(0)
            actual = checksum(source, output)
        if expected_sha256 is not None and not hmac.compare_digest(actual, expected_sha256):
            raise ValueError("Snapshot SHA-256 mismatch")
        with closing(readonly(scratch)) as restored:
            validate(restored)
        return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("backup", "restore"):
        command = actions.add_parser(action)
        command.add_argument("source", type=Path)
        command.add_argument("destination", type=Path, help="Unused path in an existing directory")
        if action == "restore":
            command.add_argument("--sha256", help="Expected digest recorded when taking the backup")
    args = parser.parse_args()
    try:
        if args.action == "backup":
            digest = create_backup(args.source, args.destination)
        else:
            digest = restore_backup(args.source, args.destination, args.sha256)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(digest)


if __name__ == "__main__":
    main()
