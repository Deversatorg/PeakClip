"""A cold, unavailable Ollama must not occupy every health request thread."""
import os
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

from api.routers import public


class OllamaHealthCacheTests(unittest.TestCase):
    def setUp(self):
        with public._ollama_lock:
            self.before = public._ollama_state.copy()
            public._ollama_state.update(value=None, at=0.0, refreshing=False)

    def tearDown(self):
        with public._ollama_lock:
            public._ollama_state.update(self.before)

    def test_cold_failure_is_single_flight_and_cached(self):
        entered = threading.Event()
        release = threading.Event()
        calls = []
        calls_lock = threading.Lock()

        def unavailable(_client, timeout=3):
            with calls_lock:
                calls.append(timeout)
            entered.set()
            release.wait(2)
            return None

        with patch.object(public.OllamaClient, "health", unavailable):
            with ThreadPoolExecutor(max_workers=5) as pool:
                first = pool.submit(public._ollama_status)
                self.assertTrue(entered.wait(2))
                others = [pool.submit(public._ollama_status) for _ in range(4)]
                try:
                    for future in others:
                        self.assertFalse(future.result(timeout=0.5)["reachable"])
                finally:
                    release.set()
                self.assertFalse(first.result(timeout=2)["reachable"])
            self.assertFalse(public._ollama_status()["reachable"])

        self.assertEqual(calls, [public.OLLAMA_FIRST_TIMEOUT])


if __name__ == "__main__":
    unittest.main()
