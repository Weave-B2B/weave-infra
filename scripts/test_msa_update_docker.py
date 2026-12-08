"""Opt-in graceful-stop integration; temporary containers only, no network/DB/real queue."""
import importlib.util
import os
from pathlib import Path
import subprocess
import time
import unittest
import uuid

spec = importlib.util.spec_from_file_location("update_docker", Path(__file__).with_name("msa-update.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

FIXTURE = r'''
import json, signal, time
from app.worker.runner import Worker, Job
class Queue:
    sent = False
    def receive_message(self, **kw):
        if not self.sent:
            self.sent = True
            return {"Messages":[{"Body":"{}","ReceiptHandle":"synthetic","Attributes":{"ApproximateReceiveCount":"1"}}]}
        time.sleep(.05)
        return {}
    def change_message_visibility(self, **kw):
        print("visibility_extended", flush=True)
    def delete_message(self, **kw):
        print("message_acknowledged", flush=True)
def job():
    print("job_started", flush=True)
    time.sleep(4)
    print("result_published", flush=True)
worker = Worker(Queue(), {"synthetic":lambda body:Job("synthetic",job,lambda:None)},
                concurrency=1,visibility_sec=2,max_receive_count=3)
def stop(*args):
    print("stop_requested", flush=True)
    worker.stop.set()
signal.signal(signal.SIGTERM, stop)
worker.run_forever()
print("worker_exited", flush=True)
'''


@unittest.skipUnless(os.environ.get("WEAVE_UPDATE_DOCKER_TESTS") == "1", "opt-in isolated Docker fixtures")
class GracefulDockerTests(unittest.TestCase):
    def fixture(self):
        name = "weave-update-drain-test-" + uuid.uuid4().hex[:10]
        image = os.environ.get("WEAVE_UPDATE_TEST_IMAGE", "weave-ai-agent:local")
        m.run(["docker", "run", "--pull", "never", "-d", "--name", name, "--network", "none",
               "--entrypoint", "python", image, "-u", "-c", FIXTURE])
        self.addCleanup(lambda: subprocess.run(["docker", "rm", "-f", name], capture_output=True))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if "job_started" in m.run(["docker", "logs", name]).decode():
                return name
            time.sleep(.1)
        self.fail("fixture failed to start its synthetic job")

    def finished(self, name):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            info = m.inspect_container(name)
            if not info["State"]["Running"]:
                self.assertEqual(info["State"]["ExitCode"], 0)
                logs = m.run(["docker", "logs", name]).decode()
                order = ["job_started", "stop_requested", "result_published", "message_acknowledged", "worker_exited"]
                self.assertEqual(sorted(order, key=logs.index), order)
                self.assertIn("visibility_extended", logs)
                return
            time.sleep(.1)
        self.fail("fixture did not drain")

    def test_stop_waits_for_result_publication_and_ack(self):
        name = self.fixture()
        m.graceful_stop(name, 15)
        self.finished(name)

    def test_wait_timeout_does_not_sigkill_processing_worker(self):
        name = self.fixture()
        with self.assertRaises(m.Stop):
            m.graceful_stop(name, .2)
        self.assertTrue(m.inspect_container(name)["State"]["Running"])
        self.finished(name)


if __name__ == "__main__":
    unittest.main()
