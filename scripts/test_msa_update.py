"""Offline regression tests. Git uses disposable local repositories, never the user's repos."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("msa_update", Path(__file__).with_name("msa-update.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def command(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, stderr=subprocess.DEVNULL).decode().strip()


def commit(repo, text="fixture"):
    command("git", "-C", str(repo), "add", ".")
    command("git", "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-qm", text)


def repository(path):
    path.mkdir()
    command("git", "init", "-q", "--initial-branch=dev", str(path))
    (path / "Dockerfile").write_text("FROM fixture\n")
    for name in ("app/main.py", "schema/example.py", "identity-service/src/Main.java", "change-service/src/Main.java",
                 "project-service/src/Main.java", "billing-service/src/Main.java", "shared-lib/src/Common.java"):
        p = path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("fixture\n")
    commit(path)


class RepositoriesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / "weave-infra"
        self.root.mkdir()
        for name in m.REPOS:
            seed = self.base / (name + "-seed")
            repository(seed)
            remote = self.base / (name + ".git")
            command("git", "clone", "-q", "--bare", str(seed), str(remote))
            command("git", "clone", "-q", str(remote), str(self.base / name))
            command("git", "-C", str(seed), "remote", "add", "origin", str(remote))

    def advance(self, name):
        seed = self.base / (name + "-seed")
        (seed / "new-file").write_text("new dev revision\n")
        commit(seed, "next")
        command("git", "-C", str(seed), "push", "-q", "origin", "dev")

    def test_fast_forward_all_three_repos_and_preserve_infra(self):
        for name in m.REPOS:
            self.advance(name)
        (self.root / "local-draft").write_text("preserve infra work")
        before, after = m.sync_repos(self.root, pull=True, dry_run=False)
        self.assertTrue(all(before[n] != after[n] for n in m.REPOS))
        self.assertEqual((self.root / "local-draft").read_text(), "preserve infra work")

    def test_dirty_repo_aborts_before_any_fetch_or_merge(self):
        self.advance(m.REPOS[0])
        repo = self.base / m.REPOS[1]
        (repo / "draft.txt").write_text("uncommitted")
        first = self.base / m.REPOS[0]
        previous = m.git(first, "rev-parse", "origin/dev")
        with self.assertRaises(m.Stop):
            m.sync_repos(self.root, pull=True, dry_run=False)
        self.assertEqual(m.git(first, "rev-parse", "origin/dev"), previous)

    def test_divergent_repo_does_not_fast_forward_other_repos(self):
        self.advance(m.REPOS[0])
        repo = self.base / m.REPOS[1]
        (repo / "local-only").write_text("local")
        commit(repo)
        before = m.git(self.base / m.REPOS[0], "rev-parse", "HEAD")
        with self.assertRaises(m.Stop):
            m.sync_repos(self.root, pull=True, dry_run=False)
        self.assertEqual(m.git(self.base / m.REPOS[0], "rev-parse", "HEAD"), before)

    def test_feature_branch_is_not_switched(self):
        repo = self.base / m.REPOS[0]
        command("git", "-C", str(repo), "switch", "-qc", "my-work")
        with self.assertRaises(m.Stop):
            m.sync_repos(self.root, pull=True, dry_run=False)
        self.assertEqual(m.git(repo, "branch", "--show-current"), "my-work")
        m.sync_repos(self.root, pull=False, dry_run=True)

    def test_dry_run_does_not_fetch_or_merge(self):
        first = self.base / m.REPOS[0]
        before = m.git(first, "rev-parse", "origin/dev")
        self.advance(m.REPOS[0])
        old, new = m.sync_repos(self.root, pull=True, dry_run=True)
        self.assertEqual(old, new)
        self.assertEqual(m.git(first, "rev-parse", "origin/dev"), before)

    def test_frontend_checkout_can_be_deferred_until_backends_are_healthy(self):
        for name in m.REPOS:
            self.advance(name)
        before, after = m.sync_repos(self.root, pull=True, dry_run=False, defer_frontend=True)
        self.assertEqual(before["weave-frontend"], after["weave-frontend"])
        self.assertNotEqual(before["weave-ai-agent"], after["weave-ai-agent"])
        self.assertNotEqual(before["weave-msa"], after["weave-msa"])
        repo = self.base / "weave-frontend"
        self.assertNotEqual(m.git(repo, "rev-parse", "HEAD"), m.git(repo, "rev-parse", "origin/dev"))

    def test_build_fingerprints_follow_actual_service_boundaries(self):
        repo = self.base / "weave-msa"
        initial = {s: m.source_hash(repo, s) for s in ("identity-service", "change-service")}
        (repo / "change-service/src/Main.java").write_text("changed\n")
        self.assertEqual(m.source_hash(repo, "identity-service"), initial["identity-service"])
        self.assertNotEqual(m.source_hash(repo, "change-service"), initial["change-service"])
        (repo / "shared-lib/src/Common.java").write_text("common change\n")
        self.assertNotEqual(m.source_hash(repo, "identity-service"), initial["identity-service"])


class FakeUpdater(m.Updater):
    """Model a Docker daemon, keeping infra and an unrelated verification container immutable."""
    def __init__(self, root):
        super().__init__(root, {}, timeout=2, health_timeout=2)
        self.events, self.images = [], {}
        self.fail_build = self.fail_health = self.edit_during_build = False
        self.base_config = {"services": {}}
        self.containers = {}
        ports = {"identity-service": 8084, "project-service": 8083, "billing-service": 8082,
                 "change-service": 8085, "ai-agent": 8000, "backend-gateway": 8080}
        for service in (*m.APPS, *m.INFRA):
            s = {"container_name": "fixture-" + service, "image": "fixture-" + service + ":local",
                 "environment": {"SECRET": "never-print-this-value"}}
            if service in ports:
                s["ports"] = [{"target": ports[service], "published": str(ports[service] + 10000)}]
            if service == "ai-worker":
                s["image"] = "fixture-ai-agent:local"
            self.base_config["services"][service] = s
            if service == "backend-gateway":
                image = {"Id": "sha256:" + m.digest(s["image"]), "Config": {"Labels": {}}}
                self.images[s["image"]] = image
                self.images[image["Id"]] = image
            labels = {"com.docker.compose.project": m.PROJECT, "com.docker.compose.service": service,
                      "com.docker.compose.project.working_dir": str(root)}
            self.containers[s["container_name"]] = {"Id": "original-" + service, "Image": "image-" + service,
                                                    "Config": {"Labels": labels}, "State": {"Running": True}}

    def config(self):
        return self.base_config

    def dc(self, *args):
        self.events.append(("compose", *args))
        override = json.loads(self.override.read_text()) if self.override else None
        if args[0] == "build":
            if self.fail_build:
                raise m.Stop("simulated build failure")
            for service in args[1:]:
                s = override["services"][service]
                image = {"Id": "sha256:" + m.digest(s["image"]), "Config": {"Labels": s["build"]["labels"]}}
                self.images[s["image"]] = image
                self.images[image["Id"]] = image
            if self.edit_during_build:
                (self.root.parent / "weave-ai-agent/app/main.py").write_text("concurrent edit\n")
        elif args[0] == "up":
            self.assert_safe_up(args)
            selected = list(args[args.index("--force-recreate") + 1:])
            for service in selected:
                info = self.containers[self.base_config["services"][service]["container_name"]]
                info["Id"] = "new-" + service
                info["Image"] = override["services"][service]["image"]
                info["State"]["Running"] = True
                info["Config"]["Labels"].update(override["services"][service]["labels"])
        return b""

    @staticmethod
    def assert_safe_up(args):
        assert "--no-deps" in args and "--no-build" in args and "--pull" in args
        assert not set(m.INFRA) & set(args)

    def wait_ready(self, service, config):
        self.events.append(("ready", service))
        if self.fail_health:
            raise m.Stop("simulated migration/startup failure")

    def stop(self, cid, timeout):
        self.events.append(("stop", cid))
        for info in self.containers.values():
            if info["Id"] == cid:
                info["State"]["Running"] = False

    def image_run(self, args, **kwargs):
        if args[:3] == ["docker", "image", "inspect"]:
            image = self.images.get(args[3])
            if image is None:
                raise m.Stop("no candidate image")
            return json.dumps([image]).encode()
        return original_run(args, **kwargs)


original_run = m.run


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / "weave-infra"
        (self.root / "init/backend-gateway").mkdir(parents=True)
        (self.root / "init/backend-gateway/default.conf").write_text("fixture")
        for repo in m.REPOS:
            repository(self.base / repo)
        self.u = FakeUpdater(self.root)
        self.config = self.u.config()
        self.addCleanup(patch.stopall)
        patch.object(m, "inspect_container", side_effect=lambda name: self.u.containers[name]).start()
        patch.object(m, "graceful_stop", side_effect=self.u.stop).start()
        patch.object(m, "run", side_effect=self.u.image_run).start()
        # Real inspect returns independent snapshots, so deep-copy the fixture snapshot.
        self.snapshot = json.loads(json.dumps(self.u.snapshot(self.config)))

    def apply(self, group="all"):
        expected, changed = self.u.plan(self.config, self.snapshot, group)
        result = self.u.apply(self.config, self.snapshot, expected, changed, self.root)
        return expected, changed, result

    def test_bootstrap_builds_first_drains_worker_and_keeps_infra_ids(self):
        expected, changed, result = self.apply()
        self.assertEqual(self.u.events[0][0:2], ("compose", "build"))
        stops = [e for e in self.u.events if e[0] == "stop"]
        self.assertEqual(stops[0][1], "original-ai-worker")
        self.assertEqual(stops[1][1], "original-ai-agent")
        worker_up = next(i for i, e in enumerate(self.u.events) if e[0:2] == ("compose", "up") and "ai-worker" in e)
        for service in ("identity-service", "project-service", "billing-service", "change-service"):
            self.assertLess(self.u.events.index(("ready", service)), worker_up)
        self.assertLess(self.u.events.index(("ready", "ai-agent")), worker_up)
        self.assertEqual(result["ai-agent"]["image_id"], result["ai-worker"]["image_id"])
        for service in m.INFRA:
            self.assertEqual(self.u.containers["fixture-" + service]["Id"], "original-" + service)
        self.assertNotIn("never-print-this-value", json.dumps(result))

    def test_build_failure_never_stops_a_service(self):
        self.u.fail_build = True
        with self.assertRaises(m.Stop):
            self.apply()
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

    def test_code_changed_during_build_never_stops_a_service(self):
        self.u.edit_during_build = True
        with self.assertRaises(m.Stop):
            self.apply()
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

    def test_env_changed_during_build_never_stops_a_service(self):
        previous = self.u.dc

        def edit(*args):
            result = previous(*args)
            if args[0] == "build":
                (self.root / ".env.msa").write_text("SOME_SETTING=changed\n")
            return result

        self.u.dc = edit
        with self.assertRaises(m.Stop):
            self.apply()
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

    def test_container_replaced_during_build_is_not_stopped(self):
        previous = self.u.dc

        def replace(*args):
            result = previous(*args)
            if args[0] == "build":
                self.u.containers["fixture-change-service"]["Id"] = "other-session-new-container"
            return result

        self.u.dc = replace
        with self.assertRaises(m.Stop):
            self.apply()
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

    def test_unverified_candidate_image_does_not_stop_containers(self):
        previous = self.u.dc

        def corrupt(*args):
            result = previous(*args)
            if args[0] == "build":
                for image in self.u.images.values():
                    image["Config"]["Labels"][m.SOURCE] = "wrong-build"
            return result

        self.u.dc = corrupt
        with self.assertRaises(m.Stop):
            self.apply()
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

    def test_gateway_checks_routes_for_all_four_services(self):
        probes = m.probe_urls("backend-gateway", self.config["services"]["backend-gateway"])
        self.assertEqual(len(probes), 4)
        self.assertTrue(all(expected == 401 for _, expected in probes))

    def test_timeout_does_not_start_new_worker(self):
        with patch.object(m, "graceful_stop", side_effect=m.Stop("drain timeout")):
            with self.assertRaises(m.Stop):
                self.apply()
        self.assertFalse(any(e[:2] == ("compose", "up") for e in self.u.events))

    def test_backend_health_failure_does_not_resume_ai_consumers(self):
        self.u.fail_health = True
        with self.assertRaises(m.Stop):
            self.apply()
        self.assertFalse(any(e[:2] == ("compose", "up") and "ai-worker" in e for e in self.u.events))

    def test_second_update_has_no_rebuild_or_restart(self):
        self.apply()
        snapshot = self.u.snapshot(self.config)
        _, changed = self.u.plan(self.config, snapshot, "all")
        self.assertEqual(changed, [])

    def test_change_only_update_builds_change_and_ai_once_when_bootstrapping(self):
        _, changed, _ = self.apply("change")
        self.assertIn("backend-gateway", changed)
        builds = self.u.events[0]
        self.assertEqual(set(builds[2:]), {"change-service", "ai-agent"})
        self.assertNotIn("identity-service", builds)

    def test_wrong_container_project_rejected(self):
        info = self.u.containers["fixture-ai-worker"]
        info["Config"]["Labels"]["com.docker.compose.project"] = "other-session"
        with self.assertRaises(m.Stop):
            self.u.snapshot(self.config)

    def test_missing_rsa_keys_does_not_generate_or_rotate_keys(self):
        (self.root / ".env.msa").write_text("# no credentials\n")
        with self.assertRaises(m.Stop):
            m.compose_env(self.root)
        self.assertFalse((self.root / ".local-keys").exists())

    def test_local_rsa_keys_are_only_added_to_child_environment(self):
        (self.root / ".env.msa").write_text("# local settings\n")
        keys = self.root / ".local-keys"
        keys.mkdir()
        (keys / "jwt-private.pem").write_text("fixture\nkey\n")
        (keys / "jwt-key-id").write_text("fixture-kid\n")
        env = m.compose_env(self.root)
        self.assertEqual(env["APP_JWT_RSA_PRIVATE_KEY"], "fixture\\nkey")
        self.assertEqual((self.root / ".env.msa").read_text(), "# local settings\n")

    def test_parallel_update_lock_refuses_second_writer(self):
        with m.update_lock(self.root):
            with self.assertRaises(m.Stop):
                with m.update_lock(self.root):
                    self.fail("second updater acquired lock")


class StopTests(unittest.TestCase):
    def test_drain_timeout_terminates_only_waiting_cli_never_kills_container(self):
        class Process:
            def __init__(self):
                self.calls, self.terminated = 0, False

            def communicate(self, timeout):
                self.calls += 1
                if self.calls == 1:
                    raise subprocess.TimeoutExpired("docker", timeout)
                return b"", b""

            def terminate(self):
                self.terminated = True

        process = Process()
        with patch.object(m.subprocess, "Popen", return_value=process) as popen:
            with self.assertRaises(m.Stop):
                m.graceful_stop("owned-id", 1)
        self.assertEqual(popen.call_args.args[0], ["docker", "stop", "--timeout", "-1", "owned-id"])
        self.assertTrue(process.terminated)


if __name__ == "__main__":
    unittest.main()
