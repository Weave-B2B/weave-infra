#!/usr/bin/env python3
"""Update existing local MSA apps; never create/reset DB, queues, keys or volumes."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

PROJECT = "weave-local-msa"
APPS = ("identity-service", "project-service", "billing-service", "change-service", "ai-agent", "ai-worker", "backend-gateway")
INFRA = ("postgres", "vector-db", "localstack")
REPOS = ("weave-ai-agent", "weave-msa", "weave-frontend")
SOURCE = "io.weave.local-update.source"
CONFIG = "io.weave.local-update.config"
GROUPS = {"all": APPS, "ai": ("ai-agent", "ai-worker"), "gateway": ("backend-gateway",),
          **{n: (n + "-service",) for n in ("identity", "project", "billing", "change")}}


class Stop(RuntimeError):
    pass


def run(args, *, cwd=None, env=None):
    # Compose config/inspect/build errors can contain credentials. Never echo them.
    result = subprocess.run([str(a) for a in args], cwd=cwd, env=env, capture_output=True)
    if result.returncode:
        raise Stop(f"{Path(str(args[0])).name} 실패(exit {result.returncode}). 비밀값을 제외하고 로컬 로그를 확인하세요.")
    return result.stdout


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def git(repo, *args):
    return run(["git", "-C", repo, *args]).decode().strip()


def check_repo(repo, pulling):
    if not repo.is_dir() or git(repo, "rev-parse", "--is-inside-work-tree") != "true":
        raise Stop(f"저장소 없음: {repo.name}")
    if git(repo, "status", "--porcelain=v1", "--untracked-files=normal"):
        raise Stop(f"{repo.name}: 미커밋/미추적 변경이 있습니다. 보존한 뒤 다시 실행하세요.")
    if pulling and git(repo, "branch", "--show-current") != "dev":
        raise Stop(f"{repo.name}: dev 브랜치에서만 자동 업데이트합니다. 브랜치를 임의 전환하지 않습니다.")


def sync_repos(root, *, pull, dry_run, defer_frontend=False):
    repos = [root.parent / n for n in REPOS]
    for repo in repos:
        check_repo(repo, pull)
    before = {p.name: git(p, "rev-parse", "HEAD") for p in repos}
    if pull and not dry_run:
        # Check every repo before fast-forwarding any checkout. No reset/stash/rebase.
        for repo in repos:
            run(["git", "-C", repo, "fetch", "origin", "refs/heads/dev:refs/remotes/origin/dev"])
        for repo in repos:
            if git(repo, "rev-list", "--count", "origin/dev..HEAD") != "0":
                raise Stop(f"{repo.name}: origin/dev보다 앞서거나 분기됐습니다. 자동 병합하지 않습니다.")
        for repo in repos:
            if defer_frontend and repo.name == "weave-frontend":
                continue
            check_repo(repo, True)
            if git(repo, "rev-parse", "HEAD") != before[repo.name]:
                raise Stop(f"{repo.name}: 실행 중 checkout이 바뀌었습니다.")
            git(repo, "merge", "--ff-only", "origin/dev")
    after = {p.name: git(p, "rev-parse", "HEAD") for p in repos}
    return before, after


def source_hash(repo, service):
    paths = run(["git", "-C", repo, "ls-files", "-z"]).decode().split("\0")
    if service in ("ai-agent", "ai-worker"):
        dirs = {"app", "schema", "prototype", "data", "eval", "db", "examples"}
        names = {"Dockerfile", "requirements.txt", ".dockerignore", ".python-version"}
    else:
        dirs = {service, "shared-lib", "gradle"}
        names = {"build.gradle", "settings.gradle", "gradle.properties", "gradlew", ".dockerignore"}
    h = hashlib.sha256()
    for name in sorted(p for p in paths if p and (p.split("/")[0] in dirs or p in names)):
        path = repo / name
        if path.is_symlink() or not path.is_file():
            raise Stop(f"{repo.name}: 빌드 입력이 일반 파일이 아닙니다: {name}")
        h.update(name.encode() + b"\0" + str(path.stat().st_mode & 0o777).encode() + b"\0")
        h.update(hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def probe_urls(service, spec):
    targets = {"identity-service": (8084, "/.well-known/jwks.json", 200),
               "project-service": (8083, "/api/v1/projects", 401),
               "billing-service": (8082, "/api/v1/billing/projects/00000000-0000-0000-0000-000000000000/settlement-plan", 401),
               "change-service": (8085, "/api/v1/change-requests", 401),
               "ai-agent": (8000, "/health", 200)}
    if service == "backend-gateway":
        port, paths = 8080, [(path, expected) for _, path, expected in list(targets.values())[:4]]
        paths[0] = ("/api/v1/users/me", 401)
    elif service in targets:
        port, path, expected = targets[service]
        paths = [(path, expected)]
    else:
        return []
    bindings = [p for p in spec.get("ports", []) if int(p["target"]) == port and p.get("published")]
    if not bindings:
        raise Stop(f"{service}: 로컬 기동 확인용 포트가 없습니다.")
    return [(f"http://127.0.0.1:{int(bindings[0]['published'])}{path}", expected) for path, expected in paths]


def inspect_container(name):
    return json.loads(run(["docker", "inspect", name]))[0]


def validate_owner(info, root, service):
    labels = info["Config"].get("Labels") or {}
    if (labels.get("com.docker.compose.project") != PROJECT
            or labels.get("com.docker.compose.service") != service
            or Path(labels.get("com.docker.compose.project.working_dir", "/")).resolve() != root):
        raise Stop(f"{service}: 이 로컬 스택 소유 컨테이너가 아닙니다. 중지하지 않습니다.")


def graceful_stop(container_id, timeout):
    # -1 disables Docker's SIGKILL deadline. Our deadline only stops the CLI wait.
    process = subprocess.Popen(["docker", "stop", "--timeout", "-1", container_id],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.terminate()
        process.communicate(timeout=10)
        raise Stop("정상 종료 대기시간 초과: 강제 종료나 새 worker 시작을 하지 않았습니다. 상태 확인 후 update를 다시 실행하세요.")
    if process.returncode:
        raise Stop("컨테이너 정상 종료 실패. 자동 교체를 중단합니다.")


def compose_env(root):
    spec = importlib.util.spec_from_file_location("msa_update_maintenance", Path(__file__).with_name("msa-maintenance.py"))
    maintenance = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(maintenance)
    env = maintenance.clean_env()
    raw = (root / ".env.msa").read_text()
    values = maintenance.env_values(raw, keys={"APP_JWT_RSA_PRIVATE_KEY", "APP_JWT_RSA_KEY_ID"})
    if any(values.values()):
        if not all(values.get(k) for k in ("APP_JWT_RSA_PRIVATE_KEY", "APP_JWT_RSA_KEY_ID")):
            raise Stop("RSA 키 설정이 불완전합니다. 기존 키를 바꾸지 않고 중단합니다.")
    else:
        folder = root / ".local-keys"
        if not (folder / "jwt-private.pem").is_file() or not (folder / "jwt-key-id").is_file():
            raise Stop("기존 .local-keys 키가 없습니다. update는 키를 생성·회전하지 않습니다.")
        env["APP_JWT_RSA_PRIVATE_KEY"] = (folder / "jwt-private.pem").read_text().strip().replace("\n", "\\n")
        env["APP_JWT_RSA_KEY_ID"] = (folder / "jwt-key-id").read_text().strip()
    return env


@contextmanager
def update_lock(root):
    folder = root / ".msa-update"
    folder.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(folder / "update.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("다른 update가 실행 중입니다.")
        yield folder
    finally:
        os.close(fd)


class Updater:
    def __init__(self, root, env, *, timeout=600, health_timeout=600):
        self.root, self.env = root, env
        self.timeout, self.health_timeout = timeout, health_timeout
        self.override = None
        self.protected = self.protected_files()

    def protected_files(self):
        return {name: hashlib.sha256((self.root / name).read_bytes()).hexdigest()
                if (self.root / name).is_file() else None
                for name in (".env.msa", ".local-keys/jwt-private.pem", ".local-keys/jwt-key-id")}

    def dc(self, *args):
        command = ["docker", "compose", "--project-name", PROJECT, "--project-directory", self.root,
                   "--env-file", self.root / ".env.msa", "-f", self.root / "compose.local-msa.yaml"]
        if self.override:
            command += ["-f", self.override]
        return run([*command, *args], env=self.env)

    def config(self):
        return json.loads(self.dc("config", "--format", "json"))

    def snapshot(self, config):
        result = {}
        for service in (*APPS, *INFRA):
            info = inspect_container(config["services"][service]["container_name"])
            validate_owner(info, self.root, service)
            if service in INFRA and (not info["State"]["Running"] or
                                    info["State"].get("Health", {}).get("Status", "healthy") != "healthy"):
                raise Stop(f"{service}: 기존 기반 서비스가 정상 실행 중이어야 합니다. start/doctor로 확인하세요.")
            result[service] = info
        return result

    def fingerprints(self, config):
        result = {}
        for service in APPS:
            spec = config["services"][service]
            if service == "backend-gateway":
                files = {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in (self.root / "init/backend-gateway").rglob("*") if p.is_file()}
                source = digest(files)
                image = spec["image"]
            else:
                repo = self.root.parent / ("weave-ai-agent" if service.startswith("ai-") else "weave-msa")
                source = source_hash(repo, service)
                image = spec["image"].rsplit(":", 1)[0] + ":dev-" + source[:20]
            result[service] = {"source": source, "config": digest(spec), "image": image}
        return result

    def plan(self, config, snapshot, group):
        expected = self.fingerprints(config)
        changed = []
        for service in GROUPS[group]:
            info = snapshot[service]
            labels = info["Config"].get("Labels") or {}
            fp = expected[service]
            if (not info["State"]["Running"] or labels.get(SOURCE) != fp["source"]
                    or labels.get(CONFIG) != fp["config"]):
                changed.append(service)
        # AI is one build and two consumers. MSA replacement also drains both AI processes.
        if any(s != "backend-gateway" for s in changed):
            changed = list(dict.fromkeys([*changed, "ai-agent", "ai-worker"]))
        if any(s.endswith("-service") for s in changed):
            # Nginx may cache upstream container IPs until its process is restarted.
            changed = list(dict.fromkeys([*changed, "backend-gateway"]))
        return expected, changed

    def build_needed(self, service, fp):
        if service in ("ai-worker", "backend-gateway"):
            return False
        try:
            image = json.loads(run(["docker", "image", "inspect", fp["image"]]))[0]
        except Stop:
            return True
        return (image["Config"].get("Labels") or {}).get(SOURCE) != fp["source"]

    def wait_ready(self, service, config):
        deadline = time.monotonic() + self.health_timeout
        last_id, stable_since = None, time.monotonic()
        while time.monotonic() < deadline:
            info = inspect_container(config["services"][service]["container_name"])
            validate_owner(info, self.root, service)
            state = info["State"]
            if not state["Running"] and not state.get("Restarting"):
                raise Stop(f"{service}: 기동 실패. 해당 서비스의 로컬 로그를 확인하세요.")
            if info["Id"] != last_id or state.get("Restarting"):
                last_id, stable_since = info["Id"], time.monotonic()
            healthy = state.get("Health", {}).get("Status", "healthy") == "healthy"
            probes = probe_urls(service, config["services"][service])
            if state["Running"] and healthy and not state.get("Restarting"):
                if probes:
                    ready = True
                    for url, expected in probes:
                        try:
                            response = urllib.request.urlopen(url, timeout=3)
                            code = response.status
                            if service == "identity-service" and not json.load(response).get("keys"):
                                raise ValueError("empty JWKS")
                        except urllib.error.HTTPError as exc:
                            code = exc.code
                        except (OSError, ValueError):
                            code = None
                        ready = ready and code == expected
                    if ready:
                        return
                elif time.monotonic() - stable_since >= 2:
                    return
            time.sleep(1)
        raise Stop(f"{service}: 기동 확인 제한시간 초과. 자동 롤백/DB 초기화는 하지 않습니다.")

    def source_revisions(self):
        return {n: git(self.root.parent / n, "rev-parse", "HEAD") for n in REPOS}

    def verify_revisions(self, revisions):
        for repo in REPOS:
            check_repo(self.root.parent / repo, False)
            if git(self.root.parent / repo, "rev-parse", "HEAD") != revisions[repo]:
                raise Stop(f"{repo}: 빌드 중 checkout이 바뀌었습니다. 기존 서버를 유지합니다.")

    def prepare_build_override(self, config, expected, builds, directory, override):
        return None

    def apply(self, config, snapshot, expected, changed, folder):
        revisions = self.source_revisions()
        # JSON is accepted as Compose YAML; override contains labels/tags only, never secrets.
        override = {"services": {s: {"image": expected[s]["image"], "labels": {
                    SOURCE: expected[s]["source"], CONFIG: expected[s]["config"]}} for s in APPS}}
        for service in APPS:
            if service not in ("ai-worker", "backend-gateway"):
                override["services"][service]["build"] = {"labels": {SOURCE: expected[service]["source"]}}
        with tempfile.TemporaryDirectory(prefix="candidate-", dir=folder) as directory:
            os.chmod(directory, 0o700)
            self.override = Path(directory) / "compose.json"
            self.override.write_text(json.dumps(override))
            os.chmod(self.override, 0o600)
            try:
                builds = [s for s in changed if self.build_needed(s, expected[s])]
                if builds:
                    self.prepare_build_override(config, expected, builds, directory, override)
                    self.override.write_text(json.dumps(override))
                    print("이미지 빌드: " + ", ".join(builds), flush=True)
                    self.dc("build", *builds)
                # Pin immutable image IDs. A later rebuild/tag change must not switch our candidate.
                pinned = {}
                for service in changed:
                    image = json.loads(run(["docker", "image", "inspect", expected[service]["image"]]))[0]
                    if service != "backend-gateway" and (image["Config"].get("Labels") or {}).get(SOURCE) != expected[service]["source"]:
                        raise Stop(f"{service}: 후보 이미지의 소스 검증 실패. 기존 서버를 유지합니다.")
                    override["services"][service]["image"] = image["Id"]
                    pinned[service] = image["Id"]
                self.override.write_text(json.dumps(override))
                # Detect edits during builds before stopping anything.
                self.override = None
                fresh = self.config()
                if self.fingerprints(fresh) != expected or self.protected_files() != self.protected:
                    raise Stop("빌드 중 코드/실행 설정이 바뀌었습니다. 기존 서버는 유지하고 다시 실행하세요.")
                self.verify_revisions(revisions)
                self.override = Path(directory) / "compose.json"
                paused = [s for s in ("ai-worker", "ai-agent") if s in changed]
                paused += [s for s in changed if s not in paused]
                for service in paused:
                    current = inspect_container(config["services"][service]["container_name"])
                    validate_owner(current, self.root, service)
                    if current["Id"] != snapshot[service]["Id"]:
                        raise Stop(f"{service}: 빌드 중 다른 작업이 컨테이너를 교체했습니다. 기존 서버를 유지합니다.")
                for service in paused:
                    current = inspect_container(config["services"][service]["container_name"])
                    validate_owner(current, self.root, service)
                    if current["Id"] != snapshot[service]["Id"]:
                        raise Stop(f"{service}: 다른 작업이 컨테이너를 교체했습니다. 중단합니다.")
                    if current["State"]["Running"]:
                        print(f"작업 종료 대기: {service}", flush=True)
                        graceful_stop(current["Id"], self.timeout)
                # Start backends (Flyway runs normally) before resuming AI consumers.
                for batch in ([s for s in changed if s not in ("ai-agent", "ai-worker", "backend-gateway")],
                              [s for s in ("ai-agent",) if s in changed],
                              [s for s in ("ai-worker",) if s in changed],
                              [s for s in ("backend-gateway",) if s in changed]):
                    if not batch:
                        continue
                    print("컨테이너 재생성: " + ", ".join(batch), flush=True)
                    self.dc("up", "-d", "--no-deps", "--no-build", "--pull", "never", "--force-recreate", *batch)
                    for service in batch:
                        self.wait_ready(service, config)
                after = self.snapshot(config)
                if any(after[s]["Id"] != snapshot[s]["Id"] for s in INFRA):
                    raise Stop("기반 컨테이너가 다른 작업에서 교체됐습니다. 실행 상태를 확인하세요.")
                if "ai-agent" in changed and after["ai-agent"]["Image"] != after["ai-worker"]["Image"]:
                    raise Stop("AI API와 worker 이미지 ID가 다릅니다.")
                for service in changed:
                    info = after[service]
                    labels = info["Config"].get("Labels") or {}
                    if (info["Image"] != pinned[service] or labels.get(SOURCE) != expected[service]["source"]
                            or labels.get(CONFIG) != expected[service]["config"]):
                        raise Stop(f"{service}: 실행 설정 검증 실패")
                return {s: {"container_id": after[s]["Id"], "image_id": after[s]["Image"],
                            "source": expected[s]["source"], "config": expected[s]["config"]} for s in changed}
            finally:
                self.override = None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", nargs="?", choices=GROUPS, default="all")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent,
                        help="실행 중인 weave-infra 경로(별도 worktree에서 도구를 검증할 때)")
    parser.add_argument("--dry-run", action="store_true", help="fetch/pull/빌드/중지 없이 현재 checkout 기준 계획만 출력")
    parser.add_argument("--no-pull", action="store_true", help="깨끗한 현재 checkout을 사용. 기본은 세 앱 레포 dev fast-forward")
    parser.add_argument("--drain-timeout", type=int, default=600)
    parser.add_argument("--health-timeout", type=int, default=600)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.drain_timeout < 1 or args.health_timeout < 1:
        raise Stop("제한시간은 양수여야 합니다.")
    if not (root / ".env.msa").is_file():
        raise Stop("기존 .env.msa가 필요합니다. 최초 실행은 msa-local.sh start를 사용하세요.")
    endpoint = run(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"] ).decode().strip()
    if not all(v.startswith(("unix://", "npipe://")) for v in (endpoint, os.environ.get("DOCKER_HOST", endpoint))):
        raise Stop("원격 Docker에는 실행하지 않습니다.")
    with update_lock(root) as folder:
        updater = Updater(root, compose_env(root), timeout=args.drain_timeout, health_timeout=args.health_timeout)
        config = updater.config()
        snapshot = updater.snapshot(config)
        before, after = sync_repos(root, pull=not args.no_pull, dry_run=args.dry_run, defer_frontend=True)
        frontend = root.parent / "weave-frontend"
        frontend_target = (git(frontend, "rev-parse", "origin/dev")
                           if not args.no_pull and not args.dry_run else after["weave-frontend"])
        # Infra checkout isn't pulled by this command: never replace the tool/config while running it.
        config = updater.config()
        expected, changed = updater.plan(config, snapshot, args.group)
        print("검사 대상: " + args.group, flush=True)
        print("빌드·교체 대상: " + (", ".join(changed) or "없음"), flush=True)
        if args.dry_run:
            print("계획만 확인했습니다. 원격 갱신·컨테이너 변경은 하지 않았습니다.")
            return 0
        applied = updater.apply(config, snapshot, expected, changed, folder) if changed else {}
        # Do not hot-reload a new FE against old backends when an image build fails.
        if not args.no_pull:
            check_repo(frontend, True)
            if git(frontend, "rev-parse", "HEAD") != after["weave-frontend"]:
                raise Stop("FE checkout이 갱신 중 바뀌었습니다. 기존 변경을 보존하고 중단합니다.")
            git(frontend, "merge", "--ff-only", frontend_target)
            after["weave-frontend"] = git(frontend, "rev-parse", "HEAD")
        if changed:
            record = {"completed_at": datetime.now(timezone.utc).isoformat(), "repos": after, "services": applied}
            path = folder / "last-success.json"
            fd, temp = tempfile.mkstemp(dir=folder)
            with os.fdopen(fd, "w") as stream:
                json.dump(record, stream, indent=2)
                stream.write("\n")
            os.replace(temp, path)
            print("완료: 변경된 앱만 교체했습니다. DB·벡터 DB·LocalStack은 유지했습니다.")
        else:
            print("이미 반영된 코드/설정입니다. 재빌드·재시작하지 않았습니다.")
        if before["weave-frontend"] != after["weave-frontend"]:
            print("FE 소스도 갱신됐습니다. 의존성이 바뀌었다면 npm ci 후 개발 서버를 재시작하세요(기존 프로세스는 보존).")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (Stop, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"로컬 갱신 중단: {exc if isinstance(exc, Stop) else type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)
