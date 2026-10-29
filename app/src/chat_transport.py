"""Killable, session-reusing HTTP transport for Twitch chat scans.

DNS and requests' read timeout are not wall-clock bounded. Each scan worker
therefore owns a lightweight interpreter; stopping it also stops active DNS
and socket reads. Only the scan coordinator ever writes the chat cache.
"""
import json as jsonlib
import os
import queue
import subprocess
import sys
import threading
import time

import requests


class ChatSession:
    def __init__(self, should_stop, deadline_seconds=15):
        self.should_stop = should_stop
        self.deadline_seconds = deadline_seconds
        self._responses = queue.Queue()
        self._proc = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        try:
            for line in self._proc.stdout:
                self._responses.put(line)
        finally:
            self._responses.put(None)

    def close(self):
        if self._proc.poll() is None:
            try:
                self._proc.kill()
            except ProcessLookupError:
                pass  # child exited between poll() and kill()
        self._proc.wait()
        self._reader.join()
        self._proc.stdin.close()
        self._proc.stdout.close()

    def post(self, url, *, headers, json, timeout):
        deadline = time.monotonic() + self.deadline_seconds
        if self.should_stop():
            raise requests.RequestException("Chat scan stopped")
        try:
            self._proc.stdin.write(jsonlib.dumps(
                {"url": url, "headers": headers, "payload": json, "timeout": timeout}) + "\n")
            self._proc.stdin.flush()
            while True:
                if self.should_stop():
                    self.close()
                    raise requests.RequestException("Chat scan stopped")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.close()
                    raise requests.Timeout("Chat HTTP wall-clock deadline exceeded")
                try:
                    line = self._responses.get(timeout=min(0.05, remaining))
                except queue.Empty:
                    continue
                if line is None:
                    raise requests.RequestException("Chat HTTP worker exited")
                result = jsonlib.loads(line)
                if "error" in result:
                    raise requests.RequestException(result["error"])
                response = requests.Response()
                response.status_code = result["status"]
                response._content = result["body"].encode("utf-8")
                response.encoding = "utf-8"
                return response
        except requests.RequestException:
            raise
        except OSError as exc:
            raise requests.RequestException("Chat HTTP worker unavailable") from exc


def _serve():
    pending = queue.Queue()

    def receive():
        for line in sys.stdin:
            pending.put(line)
        # The job process can be killed by RQ/OS without running its finally
        # blocks. Pipe EOF then kills even an active DNS/read in this child.
        os._exit(0)

    threading.Thread(target=receive, daemon=True).start()
    with requests.Session() as session:
        while True:
            line = pending.get()
            try:
                request = jsonlib.loads(line)
                with session.post(request["url"], headers=request["headers"],
                                  json=request["payload"], timeout=tuple(request["timeout"])) as response:
                    result = {"status": response.status_code, "body": response.text}
            except (requests.RequestException, ValueError) as exc:
                result = {"error": str(exc)}
            print(jsonlib.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    _serve()
