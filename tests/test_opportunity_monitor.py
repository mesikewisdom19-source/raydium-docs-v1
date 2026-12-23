import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.opportunity_monitor import init_database, mark_seen, was_seen


class OpportunityMonitorTest(unittest.TestCase):
    def test_seen_items_are_deduplicated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "monitor.sqlite3"
            connection = init_database(path)
            self.assertFalse(was_seen(connection, "market", "bitcoin:1"))
            mark_seen(connection, "market", "bitcoin:1")
            self.assertTrue(was_seen(connection, "market", "bitcoin:1"))
            connection.close()


if __name__ == "__main__":
    unittest.main()
