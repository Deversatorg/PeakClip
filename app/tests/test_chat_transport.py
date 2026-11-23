"""Wall-clock chat HTTP limits include slow reads and stuck child startup/DNS."""
import http.server
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import analyzer
import chat_transport
import progress
import requests


class ChatTransportTests(unittest.TestCase):
    def setUp(self):
        progress.reset()
        progress.bind()
        self.started = threading.Event()
        self.release = threading.Event()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/fast":
                    body = b'{"data":{"video":{"comments":{"edges":[]}}}}'
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Length", "1000")
                self.end_headers()
                self.wfile.write(b"{")
                self.wfile.flush()
                owner.started.set()
                # Shorter than the requests inactivity limit: a dribbling peer
                # can keep that limit alive indefinitely.
                while not owner.release.wait(0.05):
                    try:
                        self.wfile.write(b" ")
                        self.wfile.flush()
                    except OSError:
                        break

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.url = "http://127.0.0.1:%s/" % self.server.server_port

    def test_successive_requests_reuse_one_child_and_session(self):
        client = chat_transport.ChatSession(lambda: False)
        try:
            pid = client._proc.pid
            for _ in range(3):
                response = client.post(self.url + "fast", headers={}, json={}, timeout=(5, 5))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["data"]["video"]["comments"]["edges"], [])
                self.assertEqual(client._proc.pid, pid)
                self.assertIsNone(client._proc.poll())
        finally:
            client.close()

    def tearDown(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join()
        progress.reset()
        progress.bind()

    def test_slow_drip_has_total_deadline_and_reaps_process_and_reader(self):
        client = chat_transport.ChatSession(lambda: False)
        try:
            response = client.post(self.url + "fast", headers={}, json={}, timeout=(5, 5))
            self.assertEqual(response.status_code, 200)
            client.deadline_seconds = 1.5
            start = time.monotonic()
            with self.assertRaises(requests.Timeout):
                client.post(self.url, headers={}, json={}, timeout=(5, 5))
            self.assertTrue(self.started.is_set(), "exercise the active HTTP body read")
            self.assertLess(time.monotonic() - start, 3)
            self.assertIsNotNone(client._proc.poll())
            self.assertFalse(client._reader.is_alive())
        finally:
            client.close()

    def test_stuck_interpreter_or_dns_is_killed_without_reader_leak(self):
        original = subprocess.Popen
        def stuck(cmd, **kwargs):
            return original([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs)
        with mock.patch.object(chat_transport.subprocess, "Popen", side_effect=stuck):
            client = chat_transport.ChatSession(lambda: False, deadline_seconds=0.2)
        try:
            with self.assertRaises(requests.Timeout):
                client.post(self.url, headers={}, json={}, timeout=(5, 5))
            self.assertIsNotNone(client._proc.poll())
            self.assertFalse(client._reader.is_alive())
        finally:
            client.close()

    def test_parent_pipe_eof_stops_child_during_active_http_read(self):
        client = chat_transport.ChatSession(lambda: False)
        outcome = []

        def read():
            try:
                client.post(self.url, headers={}, json={}, timeout=(5, 5))
            except requests.RequestException:
                outcome.append("worker exited")

        thread = threading.Thread(target=read)
        thread.start()
        try:
            self.assertTrue(self.started.wait(5))
            # Closing the parent's pipe reproduces the EOF that the OS delivers
            # when the worker process dies without executing finally blocks.
            client._proc.stdin.close()
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(outcome, ["worker exited"])
            client._proc.wait(timeout=2)
            client._reader.join(timeout=2)
            self.assertFalse(client._reader.is_alive())
        finally:
            client.close()
            thread.join(2)

    def test_scan_cancel_joins_all_http_children_and_preserves_checkpoint(self):
        for adaptive in (False, True):
            with self.subTest(adaptive=adaptive):
                progress.reset()
                self.started.clear()
                clients, outcome, checkpoints = [], [], []
                original = chat_transport.ChatSession
                def make_client(*args, **kwargs):
                    client = original(*args, **kwargs)
                    clients.append(client)
                    return client
                attempted = {0}
                messages = {(0, "u", "saved"): {"t": 0, "uid": "u", "text": "saved"}}
                def scan():
                    try:
                        analyzer._scan_offsets("123", [10, 20], workers=1,
                            messages=messages, attempted=attempted,
                            save=lambda: checkpoints.append(set(attempted)))
                    except InterruptedError:
                        outcome.append("cancelled")
                with mock.patch.object(analyzer, "ChatSession", side_effect=make_client), \
                     mock.patch.object(analyzer, "_GQL_URL", self.url), \
                     mock.patch.object(analyzer, "ADAPTIVE_SCAN_CONCURRENCY", adaptive):
                    thread = threading.Thread(target=scan)
                    thread.start()
                    try:
                        self.assertTrue(self.started.wait(5))
                        start = time.monotonic()
                        progress.request_cancel()
                        thread.join(3)
                        self.assertFalse(thread.is_alive())
                        self.assertLess(time.monotonic() - start, 2)
                        self.assertEqual(outcome, ["cancelled"])
                        self.assertEqual(checkpoints, [{0}])
                        self.assertEqual(attempted, {0})
                        self.assertEqual(len(messages), 1)
                        self.assertTrue(clients)
                        for client in clients:
                            self.assertIsNotNone(client._proc.poll())
                            self.assertFalse(client._reader.is_alive())
                    finally:
                        progress.request_cancel()
                        thread.join(5)


if __name__ == "__main__":
    unittest.main()
