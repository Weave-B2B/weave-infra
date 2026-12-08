"""Offline regression tests for local dev mode (disposable Git & FakeUpdater fixtures only)."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

_dev_spec = importlib.util.spec_from_file_location("msa_dev", Path(__file__).with_name("msa-dev.py"))
d = importlib.util.module_from_spec(_dev_spec)
_dev_spec.loader.exec_module(d)

m = d.m

_test_upd_spec = importlib.util.spec_from_file_location("test_msa_update", Path(__file__).with_name("test_msa_update.py"))
tu = importlib.util.module_from_spec(_test_upd_spec)
_test_upd_spec.loader.exec_module(tu)


def write_text(path: Path, text: str, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if executable:
        os.chmod(path, 0o755)


def init_ai_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    tu.command("git", "init", "-q", "--initial-branch=dev", str(path))
    write_text(
        path / "Dockerfile",
        "FROM python:3.12-slim\n"
        "COPY requirements.txt .\n"
        "COPY app schema prototype data eval db examples ./\n",
    )
    write_text(
        path / ".dockerignore",
        ".env\n.env.*\n__pycache__/\n*.pyc\ndata/index\n*.sqlite*\n",
    )
    write_text(path / "requirements.txt", "fastapi==0.1.0\n")
    write_text(path / "app/main.py", "print('ai')\n")
    write_text(path / "schema/models.py", "class Item: pass\n")
    write_text(path / "data/sample.json", "{}\n")
    write_text(path / "db/vector.py", "pass\n")
    tu.commit(path, "init ai")


def init_msa_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    tu.command("git", "init", "-q", "--initial-branch=dev", str(path))
    write_text(
        path / ".dockerignore",
        "**/src/test\nbuild/\n.gradle/\napplication-secret.yml\n",
    )
    write_text(path / "gradlew", "#!/bin/sh\nexit 0\n", executable=True)
    write_text(path / "settings.gradle", "rootProject.name = 'weave-msa'\n")
    write_text(path / "build.gradle", "allprojects {}\n")
    write_text(path / "gradle/wrapper/gradle-wrapper.properties", "distributionUrl=local\n")
    write_text(path / "shared-lib/build.gradle", "plugins {}\n")
    write_text(path / "shared-lib/src/main/java/Common.java", "class Common {}\n")
    for svc in ("identity-service", "project-service", "billing-service", "change-service"):
        write_text(
            path / svc / "Dockerfile",
            "FROM eclipse-temurin:21-jdk\n"
            "COPY gradlew settings.gradle build.gradle ./\n"
            "COPY gradle ./gradle\n"
            "COPY shared-lib/build.gradle shared-lib/src ./shared-lib/\n"
            f"COPY {svc}/build.gradle {svc}/src ./{svc}/\n",
        )
        write_text(path / svc / "build.gradle", "plugins {}\n")
        write_text(path / svc / "src/main/java/Main.java", f"// {svc}\n")
    tu.commit(path, "init msa")


def init_fe_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    tu.command("git", "init", "-q", "--initial-branch=dev", str(path))
    write_text(path / "package.json", '{"name":"weave-frontend"}\n')
    tu.commit(path, "init fe")


class FakeDevUpdater(d.DevUpdater):
    """Mixes FakeUpdater's mocked Docker daemon behavior with DevUpdater."""

    def __init__(self, root: Path, repos: dict[str, Path], *, timeout=2, health_timeout=2):
        super().__init__(root, {}, repos=repos, timeout=timeout, health_timeout=health_timeout)
        self.events = []
        self.images = {}
        self.build_contexts: dict[str, dict] = {}
        self.fail_build = False
        self.fail_health = False
        self.during_build_hook = None
        self.base_config = {"services": {}}
        self.containers = {}
        ports = {
            "identity-service": 8084,
            "project-service": 8083,
            "billing-service": 8082,
            "change-service": 8085,
            "ai-agent": 8000,
            "backend-gateway": 8080,
        }
        for service in (*m.APPS, *m.INFRA):
            s = {
                "container_name": "fixture-" + service,
                "image": "fixture-" + service + ":local",
                "environment": {"SECRET": "never-print-this-value"},
            }
            if service in ports:
                s["ports"] = [{"target": ports[service], "published": str(ports[service] + 10000)}]
            if service == "ai-worker":
                s["image"] = "fixture-ai-agent:local"
            elif service == "ai-agent":
                s["build"] = {"context": "../weave-ai-agent", "dockerfile": "Dockerfile"}
            elif service.endswith("-service"):
                s["build"] = {"context": "../weave-msa", "dockerfile": f"{service}/Dockerfile"}
            self.base_config["services"][service] = s
            if service == "backend-gateway":
                image = {"Id": "sha256:" + m.digest(s["image"]), "Config": {"Labels": {}}}
                self.images[s["image"]] = image
                self.images[image["Id"]] = image
            labels = {
                "com.docker.compose.project": m.PROJECT,
                "com.docker.compose.service": service,
                "com.docker.compose.project.working_dir": str(root),
            }
            self.containers[s["container_name"]] = {
                "Id": "original-" + service,
                "Image": "image-" + service,
                "Config": {"Labels": labels},
                "State": {"Running": True},
            }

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
                ctx_dir = Path(s["build"]["context"])
                staged_files = sorted(
                    p.relative_to(ctx_dir).as_posix()
                    for p in ctx_dir.rglob("*")
                    if p.is_file()
                )
                staged_modes = {
                    p.relative_to(ctx_dir).as_posix(): stat.S_IMODE(p.stat().st_mode)
                    for p in ctx_dir.rglob("*")
                    if p.is_file()
                }
                self.build_contexts[service] = {
                    "context": str(ctx_dir),
                    "dockerfile": s["build"].get("dockerfile"),
                    "files": staged_files,
                    "modes": staged_modes,
                }
                image = {"Id": "sha256:" + m.digest(s["image"]), "Config": {"Labels": s["build"]["labels"]}}
                self.images[s["image"]] = image
                self.images[image["Id"]] = image
            if self.during_build_hook is not None:
                self.during_build_hook()
        elif args[0] == "up":
            tu.FakeUpdater.assert_safe_up(args)
            selected = list(args[args.index("--force-recreate") + 1:])
            for service in selected:
                info = self.containers[self.base_config["services"][service]["container_name"]]
                info["Id"] = "new-" + service
                info["Image"] = override["services"][service]["image"]
                info["State"]["Running"] = True
                info["Config"]["Labels"].update(override["services"][service]["labels"])
        return b""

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
        return original_m_run(args, **kwargs)


original_m_run = m.run


class DevModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / "weave-infra"
        self.root.mkdir()
        write_text(self.root / ".env.msa", "LLM_API_KEY=secret-do-not-print\n")
        write_text(self.root / "compose.local-msa.yaml", "name: weave-local-msa\n")
        write_text(self.root / "init/backend-gateway/default.conf", "server {}\n")
        keys = self.root / ".local-keys"
        keys.mkdir()
        write_text(keys / "jwt-private.pem", "fixture\nkey\n")
        write_text(keys / "jwt-key-id", "fixture-kid\n")

        self.ai_repo = self.base / "weave-ai-agent"
        self.msa_repo = self.base / "weave-msa"
        self.fe_repo = self.base / "weave-frontend"
        init_ai_repo(self.ai_repo)
        init_msa_repo(self.msa_repo)
        init_fe_repo(self.fe_repo)
        self.repos = {
            "weave-ai-agent": self.ai_repo,
            "weave-msa": self.msa_repo,
            "weave-frontend": self.fe_repo,
        }

        self.u = FakeDevUpdater(self.root, self.repos)
        self.config = self.u.config()
        self.addCleanup(patch.stopall)
        patch.object(m, "inspect_container", side_effect=lambda name: self.u.containers[name]).start()
        patch.object(m, "graceful_stop", side_effect=self.u.stop).start()
        patch.object(m, "run", side_effect=self.u.image_run).start()
        self.snapshot = json.loads(json.dumps(self.u.snapshot(self.config)))

    def apply(self, group="all"):
        expected, changed = self.u.plan(self.config, self.snapshot, group)
        with m.update_lock(self.root) as folder:
            result = self.u.apply(self.config, self.snapshot, expected, changed, folder)
        return expected, changed, result

    def test_dirty_feature_branch_untracked_and_deleted_inputs_staged_privately(self):
        tu.command("git", "-C", str(self.ai_repo), "switch", "-qc", "feature/dev-test")
        head_before = d.git_ro(self.ai_repo, "rev-parse", "HEAD")
        # Dirty tracked edit, new untracked file, deleted tracked file
        write_text(self.ai_repo / "app/main.py", "print('edited')\n")
        write_text(self.ai_repo / "app/new_untracked.py", "x = 1\n")
        (self.ai_repo / "schema/models.py").unlink()
        # Out-of-context runtime file must not enter snapshot
        write_text(self.ai_repo / "runtime-scratch/output.txt", "ignore me\n")

        expected, changed, result = self.apply("ai")
        self.assertEqual(set(changed), {"ai-agent", "ai-worker"})
        ctx = self.u.build_contexts["ai-agent"]
        self.assertNotEqual(Path(ctx["context"]).resolve(), self.ai_repo.resolve())
        self.assertIn("app/main.py", ctx["files"])
        self.assertIn("app/new_untracked.py", ctx["files"])
        self.assertNotIn("schema/models.py", ctx["files"])
        self.assertNotIn("runtime-scratch/output.txt", ctx["files"])
        # Private parent protects the host snapshot, while COPY files must be
        # readable by the non-root application user inside the built image.
        self.assertEqual(ctx["modes"]["app/main.py"], 0o644)
        # Snapshot directory is cleaned up after apply
        self.assertFalse(Path(ctx["context"]).exists())
        # Same immutable image ID for API & worker, infra IDs preserved
        self.assertEqual(result["ai-agent"]["image_id"], result["ai-worker"]["image_id"])
        for svc in m.INFRA:
            self.assertEqual(self.u.containers["fixture-" + svc]["Id"], "original-" + svc)
        # No Git mutation
        self.assertEqual(d.git_ro(self.ai_repo, "rev-parse", "HEAD"), head_before)
        self.assertEqual(d.git_ro(self.ai_repo, "branch", "--show-current"), "feature/dev-test")

    def test_secrets_caches_runtime_and_dockerignore_nested_negation(self):
        # Tracked secret & gitignored secret & nested .env.* & caches
        write_text(self.ai_repo / ".env", "SECRET=1\n")
        write_text(self.ai_repo / "app/.env.local", "SECRET=2\n")
        write_text(self.ai_repo / "app/__pycache__/main.cpython-312.pyc", "pyc\n")
        write_text(self.ai_repo / "data/index/faiss.bin", "idx\n")
        write_text(self.ai_repo / "db/runtime.sqlite3", "db\n")
        write_text(self.ai_repo / "app/nested/keep.py", "keep = True\n")
        write_text(self.ai_repo / ".dockerignore", ".env\n.env.*\napp/nested/\n!app/nested/keep.py\n")

        # MSA: **/src/test exclusion + negation + application-secret*.yml
        write_text(self.msa_repo / "change-service/src/test/java/FooTest.java", "test\n")
        write_text(self.msa_repo / "change-service/src/test/resources/keep.txt", "keep\n")
        write_text(self.msa_repo / "change-service/src/main/resources/application-secret-local.yml", "secret: x\n")
        write_text(self.msa_repo / "change-service/build/libs/app.jar", "jar\n")
        write_text(
            self.msa_repo / ".dockerignore",
            "**/src/test\n!change-service/src/test/resources/keep.txt\nbuild/\n",
        )
        # Force tracked secret too to verify hard exclusion overrides tracking
        tu.command("git", "-C", str(self.msa_repo), "add", "-f",
                   "change-service/src/main/resources/application-secret-local.yml")

        self.apply("all")
        ai_files = self.u.build_contexts["ai-agent"]["files"]
        self.assertNotIn(".env", ai_files)
        self.assertNotIn("app/.env.local", ai_files)
        self.assertNotIn("app/__pycache__/main.cpython-312.pyc", ai_files)
        self.assertNotIn("data/index/faiss.bin", ai_files)
        self.assertNotIn("db/runtime.sqlite3", ai_files)
        self.assertIn("app/nested/keep.py", ai_files)

        chg_files = self.u.build_contexts["change-service"]["files"]
        self.assertNotIn("change-service/src/test/java/FooTest.java", chg_files)
        self.assertIn("change-service/src/test/resources/keep.txt", chg_files)
        self.assertNotIn("change-service/src/main/resources/application-secret-local.yml", chg_files)
        self.assertNotIn("change-service/build/libs/app.jar", chg_files)
        self.assertEqual(self.u.build_contexts["change-service"]["modes"]["gradlew"], 0o755)

    def test_edit_new_deleted_file_or_head_during_build_aborts_before_stop(self):
        # 1) Edit during build
        self.u.during_build_hook = lambda: write_text(self.ai_repo / "app/main.py", "race edit\n")
        with self.assertRaises(m.Stop):
            self.apply("ai")
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

        # 2) New untracked file during build
        self.u.events.clear()
        self.u.during_build_hook = lambda: write_text(self.ai_repo / "app/race_new.py", "new\n")
        with self.assertRaises(m.Stop):
            self.apply("ai")
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

        # 3) Deleted file during build
        self.u.events.clear()
        self.u.during_build_hook = lambda: (self.ai_repo / "app/race_new.py").unlink()
        with self.assertRaises(m.Stop):
            self.apply("ai")
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

        # 4) HEAD changed during build
        self.u.events.clear()
        write_text(self.ai_repo / "app/main.py", "before head move\n")
        self.u.during_build_hook = lambda: (
            write_text(self.fe_repo / "README.md", "new\n"),
            tu.commit(self.fe_repo, "head moved"),
        )
        with self.assertRaises(m.Stop):
            self.apply("ai")
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

    def test_symlink_escape_rejected(self):
        outside = self.base / "outside-secret.txt"
        write_text(outside, "secret\n")
        (self.ai_repo / "app/escape.py").symlink_to(outside)
        with self.assertRaises(m.Stop):
            self.apply("ai")

    def test_unsupported_dockerfile_semantics_rejected(self):
        write_text(self.ai_repo / "Dockerfile", "FROM python:3.12\nADD app /app\n")
        with self.assertRaises(m.Stop):
            self.apply("ai")

        write_text(self.ai_repo / "Dockerfile", "FROM python:3.12\nCOPY . .\n")
        with self.assertRaises(m.Stop):
            self.apply("ai")

        write_text(self.ai_repo / "Dockerfile", "FROM python:3.12\nCOPY $SRC /app\n")
        with self.assertRaises(m.Stop):
            self.apply("ai")

    def test_build_failure_and_drain_timeout_preserve_services_and_no_new_worker(self):
        self.u.fail_build = True
        with self.assertRaises(m.Stop):
            self.apply("ai")
        self.assertFalse(any(e[0] == "stop" for e in self.u.events))

        self.u.fail_build = False
        self.u.events.clear()
        with patch.object(m, "graceful_stop", side_effect=m.Stop("drain timeout")):
            with self.assertRaises(m.Stop):
                self.apply("ai")
        self.assertFalse(any(e[:2] == ("compose", "up") for e in self.u.events))

    def test_repeat_run_with_no_changes_skips_build_and_restart(self):
        self.apply("all")
        snap2 = self.u.snapshot(self.config)
        _, changed = self.u.plan(self.config, snap2, "all")
        self.assertEqual(changed, [])

    def test_explicit_checkout_path_vs_default_sibling_and_toplevel_validation(self):
        alt_ai = self.base / "custom-worktree-ai"
        init_ai_repo(alt_ai)
        self.assertEqual(d.resolve_repo(None, self.base, "weave-ai-agent"), self.ai_repo)
        self.assertEqual(d.resolve_repo(alt_ai, self.base, "weave-ai-agent"), alt_ai)
        with self.assertRaises(m.Stop):
            d.resolve_repo(self.ai_repo / "app", self.base, "weave-ai-agent")

    def test_msa_service_boundary_hashes_independent(self):
        fp1 = self.u.fingerprints(self.config)
        write_text(self.msa_repo / "change-service/src/main/java/Main.java", "// modified\n")
        fp2 = self.u.fingerprints(self.config)
        self.assertNotEqual(fp1["change-service"]["source"], fp2["change-service"]["source"])
        self.assertEqual(fp1["identity-service"]["source"], fp2["identity-service"]["source"])

        write_text(self.msa_repo / "shared-lib/src/main/java/Common.java", "class Common { int v = 2; }\n")
        fp3 = self.u.fingerprints(self.config)
        for svc in ("identity-service", "project-service", "billing-service", "change-service"):
            self.assertNotEqual(fp2[svc]["source"], fp3[svc]["source"])

    def test_cli_dry_run_and_success_record_with_explicit_root_and_no_git_mutation(self):
        write_text(self.ai_repo / "app/dirty.py", "dirty = True\n")
        status_before = d.git_ro(self.ai_repo, "status", "--porcelain=v1")
        head_before = d.git_ro(self.ai_repo, "rev-parse", "HEAD")

        fake = FakeDevUpdater(self.root, self.repos)

        def run_side_effect(args, **kwargs):
            if args[:3] == ["docker", "context", "inspect"]:
                return b"unix:///var/run/docker.sock\n"
            return fake.image_run(args, **kwargs)

        buf = io.StringIO()
        with patch.object(d, "DevUpdater", return_value=fake), \
             patch.object(m, "inspect_container", side_effect=lambda name: fake.containers[name]), \
             patch.object(m, "run", side_effect=run_side_effect), \
             redirect_stdout(buf):
            rc = d.main(["ai", "--root", str(self.root), "--ai-repo", str(self.ai_repo),
                         "--msa-repo", str(self.msa_repo), "--frontend-repo", str(self.fe_repo), "--dry-run"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertNotIn("secret-do-not-print", out)
        self.assertIn("ai-agent", out)
        self.assertEqual(fake.events, [])
        self.assertEqual(d.git_ro(self.ai_repo, "status", "--porcelain=v1"), status_before)
        self.assertEqual(d.git_ro(self.ai_repo, "rev-parse", "HEAD"), head_before)

        # Now apply without --dry-run and verify last-success.json
        buf2 = io.StringIO()
        with patch.object(d, "DevUpdater", return_value=fake), \
             patch.object(m, "inspect_container", side_effect=lambda name: fake.containers[name]), \
             patch.object(m, "graceful_stop", side_effect=fake.stop), \
             patch.object(m, "run", side_effect=run_side_effect), \
             redirect_stdout(buf2):
            rc2 = d.main(["ai", "--root", str(self.root), "--ai-repo", str(self.ai_repo),
                          "--msa-repo", str(self.msa_repo), "--frontend-repo", str(self.fe_repo)])
        self.assertEqual(rc2, 0)
        record = json.loads((self.root / ".msa-update/last-success.json").read_text())
        self.assertEqual(record["mode"], "dev")
        self.assertEqual(record["runtime_root"], str(self.root))
        self.assertEqual(record["sources"]["weave-ai-agent"]["path"], str(self.ai_repo))
        self.assertTrue(record["sources"]["weave-ai-agent"]["dirty"])
        self.assertNotIn("secret-do-not-print", json.dumps(record))

    def test_existing_update_stays_clean_only(self):
        write_text(self.ai_repo / "app/dirty.py", "dirty\n")
        with self.assertRaises(m.Stop):
            m.sync_repos(self.root, pull=False, dry_run=True)


if __name__ == "__main__":
    unittest.main()
