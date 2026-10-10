"""The cleaner retries AOF compaction when Redis misses the daily attempt."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import cli  # noqa: E402
from jobs import bus  # noqa: E402


class RedisAofCompactionTests(unittest.TestCase):
    def test_unavailable_redis_exits_nonzero_for_retry(self):
        with patch.object(cli.settings, "database_url", "postgresql://test"), \
             patch.object(bus, "raw_client", return_value=None):
            self.assertEqual(cli.main(["compact-redis-aof"]), 1)

    def test_successful_start_exits_zero(self):
        connection = Mock()
        connection.info.return_value = {"aof_enabled": 1,
                                        "aof_rewrite_in_progress": 0}
        with patch.object(cli.settings, "database_url", "postgresql://test"), \
             patch.object(bus, "raw_client", return_value=connection):
            self.assertEqual(cli.main(["compact-redis-aof"]), 0)
        connection.bgrewriteaof.assert_called_once_with()

    def test_existing_rewrite_counts_as_success(self):
        connection = Mock()
        connection.info.return_value = {"aof_enabled": 1,
                                        "aof_rewrite_in_progress": 1}
        with patch.object(cli.settings, "database_url", "postgresql://test"), \
             patch.object(bus, "raw_client", return_value=connection):
            self.assertEqual(cli.main(["compact-redis-aof"]), 0)
        connection.bgrewriteaof.assert_not_called()

    def test_rejected_rewrite_is_retried(self):
        connection = Mock()
        connection.info.return_value = {"aof_enabled": 1,
                                        "aof_rewrite_in_progress": 0}
        connection.bgrewriteaof.return_value = False
        with patch.object(cli.settings, "database_url", "postgresql://test"), \
             patch.object(bus, "raw_client", return_value=connection):
            self.assertEqual(cli.main(["compact-redis-aof"]), 1)


if __name__ == "__main__":
    unittest.main()
