"""Opt-in snapshot build/run; unique image, no network, DB, real queue or app replacement."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid

spec = importlib.util.spec_from_file_location('dev_docker', Path(__file__).with_name('msa-dev.py'))
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


@unittest.skipUnless(os.environ.get('WEAVE_DEV_DOCKER_TESTS') == '1', 'opt-in isolated Docker snapshot')
class SnapshotDockerTests(unittest.TestCase):
    def test_snapshot_build_has_original_dirty_code_readable_by_non_root(self):
        base = os.environ.get('WEAVE_DEV_TEST_IMAGE', 'weave-ai-agent:local')
        # Fail before building if the base is not already local; never pull it.
        image = json.loads(d.m.run(['docker', 'image', 'inspect', base]))[0]['Id']
        tag = 'weave-dev-snapshot-test:' + uuid.uuid4().hex[:12]
        base_tag = 'weave-dev-snapshot-base:' + uuid.uuid4().hex[:12]
        d.m.run(['docker', 'tag', image, base_tag])
        self.addCleanup(lambda: subprocess.run(['docker', 'image', 'rm', base_tag], capture_output=True))
        self.addCleanup(lambda: subprocess.run(['docker', 'image', 'rm', tag], capture_output=True))
        with tempfile.TemporaryDirectory(prefix='weave-dev-image-test-') as directory:
            root = Path(directory)
            repo, context = root / 'source', root / 'context'
            (repo / 'app').mkdir(parents=True)
            (repo / 'Dockerfile').write_text(f'FROM {base_tag}\nCOPY app /dev-mode-fixture\n')
            (repo / '.dockerignore').write_text('Dockerfile\napp/.env\n')
            (repo / 'app/value.txt').write_text('uncommitted snapshot')
            (repo / 'app/.env').write_text('synthetic-secret')
            source, files = d.collect_service_inputs(repo, 'ai-agent', {})
            d.stage_files(repo, files, context)
            self.assertEqual(context.stat().st_mode & 0o777, 0o700)
            self.assertEqual(d.collect_service_inputs(context, 'ai-agent', {})[0], source)
            (repo / 'app/value.txt').write_text('later edit must not reach image')
            build = subprocess.run(['docker', 'build', '--network=none', '--pull=false', '--label',
                                    d.m.SOURCE + '=' + source, '-t', tag, str(context)], capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stderr[-4000:])
            result = d.m.run(['docker', 'run', '--rm', '--pull', 'never', '--network', 'none',
                              '--user', '65534:65534', '--entrypoint', 'python', tag, '-c',
                              'from pathlib import Path; p=Path("/dev-mode-fixture"); '
                              'assert not (p/".env").exists(); print((p/"value.txt").read_text())'])
            self.assertEqual(result.decode().strip(), 'uncommitted snapshot')
            built = json.loads(d.m.run(['docker', 'image', 'inspect', tag]))[0]
            self.assertEqual(built['Config']['Labels'][d.m.SOURCE], source)


if __name__ == '__main__':
    unittest.main()
