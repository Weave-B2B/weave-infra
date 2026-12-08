"""Codex review regressions for real Dockerfile semantics and snapshot integrity."""
import unittest
from unittest.mock import patch

import test_msa_dev as t

d, m = t.d, t.m


class ReviewTests(unittest.TestCase):
    setUp = t.DevModeTests.setUp
    apply = t.DevModeTests.apply

    def test_ai_build_control_files_survive_dockerignore(self):
        t.write_text(self.ai_repo / '.dockerignore', 'Dockerfile\n.dockerignore\napp/private.py\n')
        _, files = d.collect_service_inputs(self.ai_repo, 'ai-agent', {'dockerfile': 'Dockerfile'})
        names = {name for name, _ in files}
        self.assertIn('Dockerfile', names)
        self.assertIn('.dockerignore', names)

    def test_real_msa_remote_add_with_chmod_is_supported(self):
        path = self.msa_repo / 'change-service/Dockerfile'
        with path.open('a') as stream:
            stream.write('ARG OTEL_JAVA_AGENT_VERSION=2.33.1\n'
                         'ADD --chmod=644 https://github.com/open-telemetry/releases/download/v${OTEL_JAVA_AGENT_VERSION}/agent.jar /opt/otel/agent.jar\n'
                         'COPY --from=build /workspace/extracted/ ./\n')
        _, files = d.collect_service_inputs(self.msa_repo, 'change-service', {'dockerfile': 'change-service/Dockerfile'})
        self.assertIn('change-service/src/main/java/Main.java', dict(files))

    def test_corrupt_snapshot_aborts_before_build_or_stop(self):
        original = d.stage_files

        def corrupt(repo, files, dest):
            original(repo, files, dest)
            t.write_text(dest / 'app/main.py', 'transient working-tree contents\n')

        with patch.object(d, 'stage_files', side_effect=corrupt):
            with self.assertRaises(m.Stop):
                self.apply('ai')
        self.assertFalse(any(e[0] == 'stop' or e[:2] == ('compose', 'build') for e in self.u.events))

    def test_normalized_ignore_patterns_and_bom(self):
        t.write_text(self.ai_repo / '.dockerignore', '\ufeff./app/private.py\n./app/nested/../hidden.py\n')
        t.write_text(self.ai_repo / 'app/private.py', 'private\n')
        t.write_text(self.ai_repo / 'app/hidden.py', 'private\n')
        _, files = d.collect_service_inputs(self.ai_repo, 'ai-agent', {})
        self.assertNotIn('app/private.py', dict(files))
        self.assertNotIn('app/hidden.py', dict(files))

    def test_secret_and_runtime_directories_are_excluded(self):
        for name in ('app/.env/secret.txt', 'app/.ssh/id_rsa', 'app/.prototype-runs/state.json', 'app/state.sqlite3-wal', 'app/state.db-shm'):
            t.write_text(self.ai_repo / name, 'must not enter build\n')
        _, files = d.collect_service_inputs(self.ai_repo, 'ai-agent', {})
        self.assertFalse(any('.env/' in name or '.ssh/' in name or '.prototype-' in name or name.endswith(('.sqlite3-wal', '.db-shm')) for name, _ in files))

    def test_dockerfile_specific_ignore_is_rejected_until_supported(self):
        t.write_text(self.ai_repo / 'Dockerfile.dockerignore', 'app/private.py\n')
        with self.assertRaises(m.Stop):
            d.collect_service_inputs(self.ai_repo, 'ai-agent', {})

    def test_bind_mount_context_semantics_are_rejected(self):
        with (self.ai_repo / 'Dockerfile').open('a') as stream:
            stream.write('RUN --mount=type=bind,source=private,target=/private cat /private/value\n')
        with self.assertRaises(m.Stop):
            d.collect_service_inputs(self.ai_repo, 'ai-agent', {})

    def test_build_secrets_are_rejected(self):
        with self.assertRaises(m.Stop):
            d.collect_service_inputs(self.ai_repo, 'ai-agent', {'secrets': ['private-key']})


if __name__ == '__main__':
    unittest.main()
