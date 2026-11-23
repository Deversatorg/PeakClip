"""Exercise the live worker's queue order with the pinned RQ release on Redis DB 15."""
import os
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "src")]
REDIS_URL = os.environ.get("PEAKCLIP_REDIS_URL", "")


@unittest.skipUnless(REDIS_URL.rstrip("/").endswith("/15"), "requires Redis DB 15")
class WorkerOrderTests(unittest.TestCase):
    def setUp(self):
        import redis
        from rq import Queue
        from jobs import queue
        from worker import StreamSimpleWorker

        self.redis = redis.Redis.from_url(REDIS_URL)
        prefix = "stream-order-" + uuid.uuid4().hex
        self.names = (prefix + "-stream", prefix + "-render", prefix + "-gpu")
        patcher = patch.multiple(queue, STREAM_QUEUE=self.names[0],
                                 RENDER_QUEUE=self.names[1], QUEUE_NAME=self.names[2])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.queues = [Queue(name, connection=self.redis) for name in self.names]
        self.worker = StreamSimpleWorker(self.queues, connection=self.redis)

        def cleanup():
            for target in self.queues:
                target.delete(delete_jobs=True)
                self.redis.delete(target.intermediate_queue.key)

        self.addCleanup(cleanup)

    def push(self, target, *, age=0):
        job = target.enqueue_call("time.time")
        self.addCleanup(job.delete)
        if age:
            job.enqueued_at = datetime.now(timezone.utc) - timedelta(seconds=age)
            job.save()
        return job

    def pick(self):
        from rq import Queue

        self.worker._prioritize()
        job, target = Queue.dequeue_any(self.worker._ordered_queues, None, connection=self.redis)
        self.worker.reorder_queues(target)
        return job.id

    def test_render_and_stream_alternate_then_gpu(self):
        stream, render, gpu = self.queues
        gpu_job = self.push(gpu)
        one, two = self.push(render), self.push(stream)
        three, four = self.push(render), self.push(stream)
        self.assertEqual([self.pick() for _ in range(5)],
                         [one.id, two.id, three.id, four.id, gpu_job.id])

    def test_oldest_gpu_goes_first_after_wait_limit(self):
        from settings import settings

        stream, render, gpu = self.queues
        first = self.push(gpu, age=settings.gpu_starvation_seconds + 2)
        second = self.push(render)
        third = self.push(stream)
        self.assertEqual([self.pick() for _ in range(3)], [first.id, second.id, third.id])


if __name__ == "__main__":
    unittest.main(verbosity=2)
