import hashlib
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from sqlite_backup import create_backup, restore_backup


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "业务 #1.sqlite"
        self.archive = self.root / "night.sqlite"
        self.target = self.root / "restored.sqlite"
        self.writer = sqlite3.connect(self.source)
        self.addCleanup(self.writer.close)
        self.writer.execute("PRAGMA journal_mode=WAL")
        self.writer.execute("PRAGMA wal_autocheckpoint=0")
        self.writer.execute("CREATE TABLE cases (id INTEGER PRIMARY KEY)")
        self.writer.execute("INSERT INTO cases VALUES (1)")
        self.writer.commit()

    def test_wal_cut_off_and_archive_stays_read_only(self):
        self.writer.execute("INSERT INTO cases VALUES (2)")  # Open, uncommitted transaction.
        digest = create_backup(self.source, self.archive)
        self.writer.commit()
        self.assertEqual(restore_backup(self.archive, self.target, digest), digest)
        with closing(sqlite3.connect(self.target)) as restored:
            self.assertEqual(restored.execute("SELECT id FROM cases").fetchall(), [(1,)])
            restored.execute("INSERT INTO cases VALUES (3)")
            restored.commit()
        self.assertEqual(hashlib.sha256(self.archive.read_bytes()).hexdigest(), digest)
        self.assertEqual(self.writer.execute("SELECT id FROM cases ORDER BY id").fetchall(), [(1,), (2,)])

    def test_existing_destination_and_sidecar_preserved(self):
        create_backup(self.source, self.archive)
        self.target.write_bytes(b"existing data")
        for operation in (create_backup, restore_backup):
            with self.assertRaises(FileExistsError):
                operation(self.archive, self.target)
            self.assertEqual(self.target.read_bytes(), b"existing data")
        other = self.root / "other.sqlite"
        journal = self.root / "other.sqlite-wal"
        journal.write_bytes(b"outstanding journal")
        with self.assertRaises(FileExistsError):
            restore_backup(self.archive, other)
        self.assertFalse(other.exists())
        self.assertEqual(journal.read_bytes(), b"outstanding journal")

    def test_corrupt_or_unexpected_input_never_published(self):
        create_backup(self.source, self.archive)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            restore_backup(self.archive, self.target, "0" * 64)
        self.assertFalse(self.target.exists())
        data = self.archive.read_bytes()
        self.archive.write_bytes(data[:100])
        with self.assertRaises((sqlite3.DatabaseError, ValueError)):
            restore_backup(self.archive, self.target)
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.glob(".sqlite-recovery-*")))
        missing = self.root / "missing.sqlite"
        with self.assertRaises(FileNotFoundError):
            create_backup(missing, self.target)
        self.assertFalse(missing.exists())

    def test_concurrent_restores_publish_only_once(self):
        digest = create_backup(self.source, self.archive)
        def restore(_):
            try:
                return restore_backup(self.archive, self.target, digest)
            except FileExistsError:
                return None
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(restore, range(6)))
        self.assertEqual(results.count(digest), 1)
        self.assertEqual(results.count(None), 5)
        self.assertEqual(hashlib.sha256(self.target.read_bytes()).hexdigest(), digest)


if __name__ == "__main__":
    unittest.main()
