import csv
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GUARD = Path(__file__).with_name('stage_guard.py')


class GuardTest(unittest.TestCase):
    def test_late_warmup_does_not_end_active_plateau(self):
        with tempfile.TemporaryDirectory() as directory:
            result = Path(directory) / 'metrics.csv'
            producer = Path(directory) / 'producer.py'
            producer.write_text('''import csv,sys,time
f=open(sys.argv[1],"w",newline="",buffering=1)
w=csv.writer(f);w.writerow(["metric_name","timestamp","metric_value","extra_tags"])
for row in [("stage_marker",100,1,"stage=p1_5"),("http_req_duration",100,900,"stage=p1_5"),("server_errors",100,1,"stage=p1_5"),("http_req_duration",101,5,"stage=warmup"),("stage_marker",102,1,"stage=p1_5"),("http_req_duration",125,5,"stage=warmup")]:w.writerow(row)
time.sleep(3)
w.writerow(("stage_marker",130,2,"stage=ramp"));w.writerow(("stage_marker",151,2,"stage=ramp"));time.sleep(3)
''')
            proc = subprocess.run([sys.executable, str(GUARD), '--csv', str(result), '--', sys.executable, str(producer), str(result)], capture_output=True, text=True, timeout=15)
            self.assertIn('p1_5: p95 900ms', proc.stdout)
            self.assertIn('멈춤:', proc.stdout)
            self.assertNotEqual(proc.returncode, 0)

    def test_existing_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            result = Path(directory) / 'metrics.csv'
            result.write_text('keep')
            proc = subprocess.run([sys.executable, str(GUARD), '--csv', str(result), '--', sys.executable, '-c', 'pass'], capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(result.read_text(), 'keep')


if __name__ == '__main__':
    unittest.main()
