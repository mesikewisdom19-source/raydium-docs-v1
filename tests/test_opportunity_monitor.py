import sqlite3
import tempfile
import unittest
import os
from pathlib import Path

from scripts.opportunity_monitor import float_setting, init_database, mark_seen, was_seen


class OpportunityMonitorTest(unittest.TestCase):
    def test_empty_numeric_setting_uses_default(self):
        os.environ["MARKET_CHANGE_THRESHOLD"] = ""
        try:
            self.assertEqual(float_setting("MARKET_CHANGE_THRESHOLD", "5"), 5.0)
        finally:
            os.environ.pop("MARKET_CHANGE_THRESHOLD", None)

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
