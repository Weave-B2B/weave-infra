#!/usr/bin/env python3
"""Local uncommitted-code dev mode for existing weave-local-msa stack."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fnmatch
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

_spec = importlib.util.spec_from_file_location("msa_update_shared", Path(__file__).with_name("msa-update.py"))
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

Stop = m.Stop

HARD_EXCLUDED_DIRS = frozenset({
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    ".venv",
    "venv",
    ".gradle",
    "build",
    "node_modules",
    ".local-keys",
    ".msa-backups",
    ".msa-update",
    ".aws",
    ".ssh",
    ".gnupg",
    ".secrets",
})

HARD_EXCLUDED_PREFIXES = ("data/index",)

HARD_EXCLUDED_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".pyd",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".sqlite",
    ".sqlite3",
    ".sqlite-wal",
    ".sqlite-shm",
    ".sqlite-journal",
    ".sqlite3-wal",
    ".sqlite3-shm",
    ".sqlite3-journal",
    ".db",
    ".db-wal",
    ".db-shm",
    ".db-journal",
)

SUPPORTED_COPY_FLAGS = ("--from=", "--chown=", "--chmod=", "--link")


def git_ro(repo: Path, *args: str) -> str:
    """Run a read-only git command without writing index locks."""
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return m.run(["git", "-C", repo, *args], env=env).decode().strip()


def validate_runtime_root(root: Path) -> Path:
    resolved = root.expanduser().resolve()
    if not resolved.is_dir():
        raise Stop(f"런타임 루트 경로가 없습니다: {resolved}")
    if not (resolved / ".env.msa").is_file():
        raise Stop("기존 .env.msa가 필요합니다. 최초 실행은 msa-local.sh start를 사용하세요.")
    if not (resolved / "compose.local-msa.yaml").is_file():
        raise Stop(f"compose.local-msa.yaml이 없습니다: {resolved}")
    return resolved


def resolve_repo(path: Path | None, default_parent: Path, default_name: str) -> Path:
    """Resolve a repository path to an absolute directory and verify it is a Git top-level."""
    candidate = (path if path is not None else (default_parent / default_name)).expanduser().resolve()
    if not candidate.is_dir():
        raise Stop(f"소스 경로가 없습니다: {candidate}")
    if git_ro(candidate, "rev-parse", "--is-inside-work-tree") != "true":
        raise Stop(f"Git 저장소가 아닙니다: {candidate}")
    toplevel = Path(git_ro(candidate, "rev-parse", "--show-toplevel")).resolve()
    if toplevel != candidate:
        raise Stop(f"Git 저장소 최상위(top-level) 경로여야 합니다: {candidate} (top-level: {toplevel})")
    return candidate


def repo_state(repo: Path) -> dict[str, object]:
    head = git_ro(repo, "rev-parse", "HEAD")
    branch = git_ro(repo, "branch", "--show-current") or "DETACHED"
    dirty = bool(git_ro(repo, "status", "--porcelain=v1", "--untracked-files=normal"))
    return {"path": str(repo), "head": head, "branch": branch, "dirty": dirty}


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a Docker .dockerignore pattern into an anchored regex."""
    i, n = 0, len(pattern)
    parts: list[str] = ["^"]
    while i < n:
        ch = pattern[i]
        if ch == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                if i + 2 < n and pattern[i + 2] == "/":
                    parts.append("(?:.+/)?")
                    i += 3
                    continue
                if i > 0 and pattern[i - 1] == "/":
                    parts.append(".*")
                    i += 2
                    continue
                parts.append(".*")
                i += 2
                continue
            parts.append("[^/]*")
            i += 1
        elif ch == "?":
            parts.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and pattern[j] in ("!", "^"):
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                parts.append(re.escape(ch))
                i += 1
            else:
                inner = pattern[i + 1:j]
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                parts.append("[" + inner + "]")
                i = j + 1
        else:
            parts.append(re.escape(ch))
            i += 1
    parts.append("(?:/.*)?$")
    return re.compile("".join(parts))


class DockerIgnore:
    """Docker .dockerignore matcher supporting nested globs and negation."""

    def __init__(self, repo: Path):
        self.rules: list[tuple[bool, re.Pattern[str]]] = []
        ignore_file = repo / ".dockerignore"
        if ignore_file.is_symlink():
            raise Stop(f"{repo.name}: .dockerignore 심볼릭 링크는 허용되지 않습니다.")
        if not ignore_file.is_file():
            return
        if not ignore_file.resolve().is_relative_to(repo.resolve()):
            raise Stop(f"{repo.name}: .dockerignore가 저장소 경계를 벗어났습니다.")
        for raw_line in ignore_file.read_text(encoding="utf-8-sig", errors="strict").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            negated = line.startswith("!")
            if negated:
                line = line[1:].strip()
            if not line:
                raise Stop(".dockerignore: 빈 부정 패턴은 지원하지 않습니다.")
            # Docker uses filepath.Clean; reject escapes/classes rather than silently
            # approximating Go filepath.Match semantics with Python regex syntax.
            if any(c in line for c in ("\\", "[", "]")):
                raise Stop(".dockerignore: escape/문자 클래스 패턴은 dev 모드에서 지원하지 않습니다.")
            line = posixpath.normpath(line.strip("/"))
            if line == ".":
                continue
            if line == ".." or line.startswith("../"):
                raise Stop(".dockerignore: 컨텍스트 밖의 패턴은 지원하지 않습니다.")
            if not line:
                continue
            self.rules.append((negated, _glob_to_regex(line)))

    def is_ignored(self, rel_path: str) -> bool:
        ignored = False
        for negated, regex in self.rules:
            if regex.match(rel_path):
                ignored = not negated
        return ignored


def is_hard_excluded(rel_path: str) -> bool:
    parts = PurePosixPath(rel_path).parts
    if any(p in HARD_EXCLUDED_DIRS or p == ".env" or p.startswith((".env.", ".prototype-")) for p in parts):
        return True
    for prefix in HARD_EXCLUDED_PREFIXES:
        if rel_path == prefix or rel_path.startswith(prefix + "/"):
            return True
    name = parts[-1]
    if name == ".env" or name.startswith(".env."):
        return True
    if (fnmatch.fnmatchcase(name, "application-secret*.yml")
            or fnmatch.fnmatchcase(name, "application-secret*.yaml")
            or fnmatch.fnmatchcase(name, "application-secret*.properties")):
        return True
    if name in (".DS_Store", "Thumbs.db", "credentials", "credentials.json", "id_rsa", "id_ed25519", ".netrc") or fnmatch.fnmatchcase(name, "secrets.*"):
        return True
    if name.endswith(HARD_EXCLUDED_SUFFIXES):
        return True
    return False


def _logical_dockerfile_lines(text: str) -> list[str]:
    lines: list[str] = []
    buf = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if not buf and (not stripped or stripped.startswith("#")):
            continue
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
        else:
            buf += stripped
            lines.append(buf.strip())
            buf = ""
    if buf.strip():
        lines.append(buf.strip())
    return lines


def parse_dockerfile_copy_sources(repo: Path, service: str, build_cfg: dict) -> tuple[str, list[str]]:
    """Validate Dockerfile/build context semantics and extract host COPY sources."""
    for key in ("additional_contexts", "secrets", "ssh", "dockerfile_inline"):
        if build_cfg.get(key):
            raise Stop(f"{service}: 지원하지 않는 build 설정입니다({key}).")
    ctx = build_cfg.get("context")
    if isinstance(ctx, str) and "://" in ctx:
        raise Stop(f"{service}: 원격 build context는 dev 모드에서 지원하지 않습니다.")
    dockerfile_rel = str(build_cfg.get("dockerfile") or "Dockerfile")
    df_posix = PurePosixPath(dockerfile_rel)
    if dockerfile_rel.startswith("/") or ".." in df_posix.parts:
        raise Stop(f"{service}: 안전하지 않은 Dockerfile 경로입니다: {dockerfile_rel}")
    df_path = repo / dockerfile_rel
    if df_path.is_symlink() or not df_path.is_file():
        raise Stop(f"{service}: Dockerfile이 없거나 일반 파일이 아닙니다: {dockerfile_rel}")
    if not df_path.resolve().is_relative_to(repo.resolve()):
        raise Stop(f"{service}: Dockerfile이 저장소 경계를 벗어났습니다: {dockerfile_rel}")
    if (repo / (dockerfile_rel + ".dockerignore")).exists():
        raise Stop(f"{service}: Dockerfile별 .dockerignore는 아직 지원하지 않습니다.")

    copy_sources: list[str] = []
    text = df_path.read_text(encoding="utf-8", errors="strict")
    if re.search(r"(?im)^\s*#\s*escape\s*=", text):
        raise Stop(f"{service}: 사용자 지정 Dockerfile escape는 지원하지 않습니다.")
    for line in _logical_dockerfile_lines(text):
        parts = line.split(None, 1)
        if not parts:
            continue
        instr = parts[0].upper()
        rest = parts[1] if len(parts) > 1 else ""
        if instr == "ADD":
            # Existing MSA Dockerfiles download the public OTEL agent. Remote HTTPS
            # ADD consumes no local context; local/archive ADD remains unsupported.
            tokens = shlex.split(rest)
            while tokens and tokens[0].startswith("--chmod="):
                tokens.pop(0)
            if len(tokens) < 2 or not all(p.startswith("https://") for p in tokens[:-1]):
                raise Stop(f"{service}: 로컬/비지원 ADD 지시어는 dev 모드에서 지원하지 않습니다.")
            continue
        if instr == "RUN" and ("--mount" in rest or "<<" in rest):
            raise Stop(f"{service}: RUN mount/heredoc 구문은 dev 모드에서 지원하지 않습니다.")
        if instr != "COPY":
            continue
        if "<<" in rest:
            raise Stop(f"{service}: COPY heredoc은 지원하지 않습니다.")
        rest_stripped = rest.lstrip()
        if rest_stripped.startswith("["):
            try:
                positional = json.loads(rest_stripped)
            except json.JSONDecodeError as exc:
                raise Stop(f"{service}: Dockerfile COPY JSON 구문을 해석할 수 없습니다.") from exc
            from_stage = False
        else:
            try:
                tokens = shlex.split(rest)
            except ValueError as exc:
                raise Stop(f"{service}: Dockerfile COPY 구문을 해석할 수 없습니다.") from exc
            from_stage = False
            positional = []
            idx = 0
            while idx < len(tokens):
                tok = tokens[idx]
                if tok.startswith("--") and not positional:
                    if not any(tok == flag or tok.startswith(flag) for flag in SUPPORTED_COPY_FLAGS):
                        raise Stop(f"{service}: 지원하지 않는 COPY 플래그입니다: {tok}")
                    if tok.startswith("--from="):
                        from_stage = True
                    idx += 1
                    continue
                positional = tokens[idx:]
                break
        if from_stage:
            continue
        if not isinstance(positional, list) or len(positional) < 2:
            raise Stop(f"{service}: Dockerfile COPY 인자가 올바르지 않습니다.")
        for src in positional[:-1]:
            if not isinstance(src, str) or any(c in src for c in ("\\", "[", "]")) or "**" in src:
                raise Stop(f"{service}: COPY 경로의 비지원 패턴입니다.")
            if "$" in src:
                raise Stop(f"{service}: COPY 경로의 변수 확장은 dev 모드에서 지원하지 않습니다: {src}")
            src_posix = PurePosixPath(src)
            if src.startswith("/") or ".." in src_posix.parts:
                raise Stop(f"{service}: 안전하지 않은 COPY 경로입니다: {src}")
            norm = src[2:] if src.startswith("./") else src
            norm = norm.strip("/")
            if norm in ("", ".", "*"):
                raise Stop(f"{service}: 전체 컨텍스트 COPY({src})는 dev 모드에서 허용되지 않습니다.")
            copy_sources.append(norm)
    return dockerfile_rel, copy_sources


def _default_scope(service: str, dockerfile_rel: str) -> tuple[set[str], set[str]]:
    if service in ("ai-agent", "ai-worker"):
        return ({"app", "schema", "prototype", "data", "eval", "db", "examples"},
                {"Dockerfile", "requirements.txt", ".dockerignore", ".python-version", dockerfile_rel})
    return ({service, "shared-lib", "gradle"},
            {"build.gradle", "settings.gradle", "gradle.properties", "gradlew", ".dockerignore", dockerfile_rel})


def collect_service_inputs(repo: Path, service: str, build_cfg: dict) -> tuple[str, list[tuple[str, bool]]]:
    """Collect effective filtered inputs and compute content+mode hash for a service."""
    dockerfile_rel, copy_sources = parse_dockerfile_copy_sources(repo, service, build_cfg)
    dockerignore = DockerIgnore(repo)
    meta_files = {dockerfile_rel, ".dockerignore"}
    if service in ("ai-agent", "ai-worker"):
        meta_files.add(".python-version")
    default_dirs, default_names = _default_scope(service, dockerfile_rel)

    def in_scope(rel_path: str) -> bool:
        if rel_path in meta_files:
            return True
        if copy_sources:
            for src in copy_sources:
                if rel_path == src or rel_path.startswith(src + "/"):
                    return True
                if any(c in src for c in "*?["):
                    if _glob_to_regex(src).match(rel_path):
                        return True
            return False
        top = rel_path.split("/", 1)[0]
        return top in default_dirs or rel_path in default_names

    def dir_might_be_in_scope(rel_dir: str) -> bool:
        if copy_sources:
            for src in copy_sources:
                if (rel_dir == src or rel_dir.startswith(src + "/")
                        or src.startswith(rel_dir + "/") or any(c in src for c in "*?[")):
                    return True
            return False
        top = rel_dir.split("/", 1)[0]
        return top in default_dirs or any(n.startswith(rel_dir + "/") for n in default_names)

    repo_root = repo.resolve()
    collected: list[tuple[str, bool, bytes]] = []
    for dirpath, dirnames, filenames in os.walk(repo_root, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        if not current_dir.resolve().is_relative_to(repo_root):
            raise Stop(f"{repo.name}: 저장소 경계를 벗어난 디렉터리입니다.")
        rel_base = current_dir.relative_to(repo_root)
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            rel_dir = (rel_base / d).as_posix()
            if is_hard_excluded(rel_dir):
                continue
            d_path = current_dir / d
            if d_path.is_symlink():
                if dir_might_be_in_scope(rel_dir):
                    raise Stop(f"{repo.name}: 심볼릭 링크 디렉터리는 빌드 입력으로 허용되지 않습니다: {rel_dir}")
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            rel_path = (rel_base / fname).as_posix()
            if is_hard_excluded(rel_path) or not in_scope(rel_path) or (rel_path not in meta_files and dockerignore.is_ignored(rel_path)):
                continue
            full = current_dir / fname
            if full.is_symlink() or not full.is_file():
                raise Stop(f"{repo.name}: 빌드 입력이 일반 파일이 아니거나 심볼릭 링크입니다: {rel_path}")
            if not full.resolve().is_relative_to(repo_root):
                raise Stop(f"{repo.name}: 저장소 경계를 벗어난 파일입니다: {rel_path}")
            data = full.read_bytes()
            is_exec = bool(full.stat().st_mode & 0o111)
            collected.append((rel_path, is_exec, hashlib.sha256(data).digest()))

    collected.sort(key=lambda item: item[0])
    h = hashlib.sha256()
    for rel_path, is_exec, digest_bytes in collected:
        h.update(rel_path.encode() + b"\0" + (b"1" if is_exec else b"0") + b"\0" + digest_bytes)
    return h.hexdigest(), [(rel_path, is_exec) for rel_path, is_exec, _ in collected]


def stage_files(repo: Path, files: list[tuple[str, bool]], dest_dir: Path) -> None:
    """Private root protects the host snapshot; COPY inputs stay readable by image users."""
    dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(dest_dir, 0o700)
    repo_root = repo.resolve()
    dest_root = dest_dir.resolve()
    for rel_path, is_exec in files:
        src = repo_root / rel_path
        if src.is_symlink() or not src.is_file() or not src.resolve().is_relative_to(repo_root):
            raise Stop(f"{repo.name}: 스테이징 중 안전하지 않은 입력이 감지되었습니다: {rel_path}")
        target = dest_root / rel_path
        target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        for parent in target.relative_to(dest_root).parents:
            if str(parent) != ".":
                os.chmod(dest_root / parent, 0o755)
        shutil.copyfile(src, target)
        os.chmod(target, 0o755 if is_exec else 0o644)


class DevUpdater(m.Updater):
    """Updater subclass that builds uncommitted working trees from private staged snapshots."""

    def __init__(self, root: Path, env: dict[str, str], *, repos: dict[str, Path], timeout=600, health_timeout=600):
        super().__init__(root, env, timeout=timeout, health_timeout=health_timeout)
        self.repos = repos
        self._staged_inputs: dict[str, list[tuple[str, bool]]] = {}

    def fingerprints(self, config):
        result = {}
        staged: dict[str, list[tuple[str, bool]]] = {}
        for service in m.APPS:
            spec = config["services"][service]
            if service == "backend-gateway":
                files = {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in (self.root / "init/backend-gateway").rglob("*") if p.is_file()}
                source = m.digest(files)
                image = spec["image"]
            else:
                repo = self.repos["weave-ai-agent" if service.startswith("ai-") else "weave-msa"]
                build_cfg = (config["services"]["ai-agent"] if service == "ai-worker" else spec).get("build") or {}
                source, file_list = collect_service_inputs(repo, service, build_cfg)
                staged[service] = file_list
                image = spec["image"].rsplit(":", 1)[0] + ":dev-" + source[:20]
            result[service] = {"source": source, "config": m.digest(spec), "image": image}
        self._staged_inputs = staged
        return result

    def source_revisions(self):
        revs = {}
        for name, repo in self.repos.items():
            resolved = resolve_repo(repo, repo.parent, name)
            if resolved != repo:
                raise Stop(f"{name}: 소스 경로가 변경되었습니다.")
            revs[name] = git_ro(repo, "rev-parse", "HEAD")
        return revs

    def verify_revisions(self, revisions):
        for name, repo in self.repos.items():
            resolved = resolve_repo(repo, repo.parent, name)
            if resolved != repo or git_ro(repo, "rev-parse", "HEAD") != revisions[name]:
                raise Stop(f"{name}: 빌드 중 checkout/HEAD가 바뀌었습니다. 기존 서버를 유지합니다.")

    def prepare_build_override(self, config, expected, builds, directory, override):
        for service in builds:
            if service == "ai-agent":
                repo = self.repos["weave-ai-agent"]
                stage_dir = Path(directory) / "stage-ai"
            else:
                repo = self.repos["weave-msa"]
                stage_dir = Path(directory) / f"stage-{service}"
            stage_files(repo, self._staged_inputs[service], stage_dir)
            base_build = config["services"][service].get("build") or {}
            staged_hash, _ = collect_service_inputs(stage_dir, service, base_build)
            if staged_hash != expected[service]["source"]:
                raise Stop(f"{service}: 스냅샷 내용이 계획과 다릅니다. 빌드·교체하지 않습니다.")
            build_override = override["services"][service].setdefault("build", {})
            build_override["context"] = str(stage_dir)
            if base_build.get("dockerfile"):
                build_override["dockerfile"] = base_build["dockerfile"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", nargs="?", choices=m.GROUPS, default="all")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent,
                        help="실행 중인 weave-infra 경로(기존 weave-local-msa 스택)")
    parser.add_argument("--ai-repo", type=Path, default=None,
                        help="weave-ai-agent 작업 경로(기본: <root>/../weave-ai-agent)")
    parser.add_argument("--msa-repo", type=Path, default=None,
                        help="weave-msa 작업 경로(기본: <root>/../weave-msa)")
    parser.add_argument("--frontend-repo", type=Path, default=None,
                        help="weave-frontend 작업 경로(기본: <root>/../weave-frontend)")
    parser.add_argument("--dry-run", action="store_true",
                        help="원격 갱신·빌드·서비스 변경 없이 현재 작업 트리 기준 계획만 출력")
    parser.add_argument("--drain-timeout", type=int, default=600)
    parser.add_argument("--health-timeout", type=int, default=600)
    args = parser.parse_args(argv)

    if args.drain_timeout < 1 or args.health_timeout < 1:
        raise Stop("제한시간은 양수여야 합니다.")
    root = validate_runtime_root(args.root)
    repos = {
        "weave-ai-agent": resolve_repo(args.ai_repo, root.parent, "weave-ai-agent"),
        "weave-msa": resolve_repo(args.msa_repo, root.parent, "weave-msa"),
        "weave-frontend": resolve_repo(args.frontend_repo, root.parent, "weave-frontend"),
    }

    endpoint = m.run(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"]).decode().strip()
    if not all(v.startswith(("unix://", "npipe://")) for v in (endpoint, os.environ.get("DOCKER_HOST", endpoint))):
        raise Stop("원격 Docker에는 실행하지 않습니다.")

    with m.update_lock(root) as folder:
        updater = DevUpdater(root, m.compose_env(root), repos=repos,
                             timeout=args.drain_timeout, health_timeout=args.health_timeout)
        config = updater.config()
        snapshot = updater.snapshot(config)
        states = {name: repo_state(repo) for name, repo in repos.items()}
        expected, changed = updater.plan(config, snapshot, args.group)

        print(f"런타임 루트: {root}", flush=True)
        for name, st in states.items():
            dirty_label = "dirty" if st["dirty"] else "clean"
            print(f"소스 {name}: {st['path']} (HEAD {st['head'][:12]}, {st['branch']}, {dirty_label})", flush=True)
        print("검사 대상: " + args.group, flush=True)
        print("빌드·교체 대상: " + (", ".join(changed) or "없음"), flush=True)
        for service in changed:
            print(f"  - {service}: source={expected[service]['source'][:12]}", flush=True)

        if args.dry_run:
            print("계획만 확인했습니다. 원격 갱신·빌드·컨테이너 변경은 하지 않았습니다.", flush=True)
            return 0

        applied = updater.apply(config, snapshot, expected, changed, folder) if changed else {}
        if changed:
            record = {
                "mode": "dev",
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "runtime_root": str(root),
                "sources": states,
                "services": applied,
            }
            path = folder / "last-success.json"
            fd, temp = tempfile.mkstemp(dir=folder)
            with os.fdopen(fd, "w") as stream:
                json.dump(record, stream, indent=2)
                stream.write("\n")
            os.replace(temp, path)
            print("완료(dev): 비공개 스냅샷으로 변경된 앱만 교체했습니다. DB·벡터 DB·LocalStack은 유지했습니다.", flush=True)
        else:
            print("이미 반영된 작업 트리/설정입니다. 재빌드·재시작하지 않았습니다.", flush=True)
        print("참고: weave-frontend는 기존 로컬 Vite 서버를 유지하며 의존성 설치/중지를 하지 않습니다.", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (Stop, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"로컬 개발 교체 중단: {exc if isinstance(exc, Stop) else type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)
