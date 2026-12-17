"""Offline Compose/Kustomize rendering checks; no cluster access or resolved secrets printed."""
import json
import os
from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {'WORKER_CONCURRENCY': '4', 'WORKER_INDEX_CONCURRENCY': '1',
            'WORKER_ANALYSIS_CONCURRENCY': '3'}


def compose(file, overrides=None):
    # Ignore the developer's private environment and .env.msa for default/override checks.
    env = {key: value for key, value in os.environ.items()
           if key in ('PATH', 'HOME', 'DOCKER_CONFIG', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'TMPDIR')}
    env.update(overrides or {})
    result = subprocess.run(['docker', 'compose', '--profile', 'ai', '--env-file', '/dev/null', '-f', str(ROOT / file),
                             'config', '--format', 'json'], env=env, capture_output=True)
    if result.returncode:
        raise AssertionError('Compose rendering failed; resolved environment is not printed.')
    return json.loads(result.stdout)


class WorkerConcurrencyConfigTest(unittest.TestCase):
    def test_msa_api_and_worker_share_reserved_slots(self):
        services = compose('compose.local-msa.yaml')['services']
        for name in ('ai-agent', 'ai-worker'):
            env = services[name]['environment']
            self.assertEqual({key: env[key] for key in DEFAULTS}, DEFAULTS)
            self.assertEqual(env['WORKER_QUEUES'], 'index,analysis')
        self.assertEqual(services['ai-agent']['image'], services['ai-worker']['image'])

    def test_host_overrides_reach_both_processes(self):
        expected = {'WORKER_CONCURRENCY': '6', 'WORKER_INDEX_CONCURRENCY': '2',
                    'WORKER_ANALYSIS_CONCURRENCY': '4'}
        overrides = {'AI_' + key: value for key, value in expected.items()}
        for file, names in [('compose.local-msa.yaml', ('ai-agent', 'ai-worker')),
                            ('compose.local.yaml', ('ai-worker',))]:
            services = compose(file, overrides)['services']
            for name in names:
                self.assertEqual({key: services[name]['environment'][key] for key in expected}, expected)

    def test_monolith_worker_does_not_keep_incompatible_total_two(self):
        env = compose('compose.local.yaml')['services']['ai-worker']['environment']
        self.assertEqual({key: env[key] for key in DEFAULTS}, DEFAULTS)

    def test_dev_worker_consumes_four_one_three_from_generated_config(self):
        raw = subprocess.check_output(['kubectl', 'kustomize', 'k8s/overlays/dev/ai-agent'], cwd=ROOT)
        docs = {(doc['kind'], doc['metadata']['name']): doc for doc in yaml.safe_load_all(raw)}
        worker = docs['Deployment', 'weave-ai-agent-worker']
        api = docs['Deployment', 'weave-ai-agent']
        worker_container = worker['spec']['template']['spec']['containers'][0]
        api_container = api['spec']['template']['spec']['containers'][0]
        config_name = next(ref['configMapRef']['name'] for ref in worker_container['envFrom'] if 'configMapRef' in ref)
        config = docs['ConfigMap', config_name]['data']
        self.assertEqual({key: config[key] for key in DEFAULTS}, DEFAULTS)
        self.assertEqual(config['WORKER_QUEUES'], 'index,analysis')
        self.assertIn({'configMapRef': {'name': config_name}}, api_container['envFrom'])
        self.assertEqual(worker_container['image'], api_container['image'])
        self.assertEqual(worker['spec']['replicas'], 1)

    def test_example_host_values_match_runtime_defaults(self):
        values = dict(line.split('=', 1) for line in (ROOT / '.env.msa.example').read_text().splitlines()
                      if line and not line.startswith('#') and '=' in line)
        self.assertEqual({key: values['AI_' + key] for key in DEFAULTS}, DEFAULTS)


if __name__ == '__main__':
    unittest.main()
