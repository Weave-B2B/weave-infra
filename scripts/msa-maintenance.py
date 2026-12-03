#!/usr/bin/env python3
"""Local-only MSA migration, model switching and embedding maintenance.

Never resets volumes, never writes to the monolith database, never prints secrets.
Requires Docker Compose v2 and Python 3.9+. Run via msa-local.sh.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent
MSA = ROOT.parent / "weave-msa"
ENV = ROOT / ".env.msa"
TEMPLATE = ROOT / ".env.msa.example"
OLD_ENV = ROOT / ".env"
BACKUPS = ROOT / ".msa-backups"
SCHEMAS = ("identity", "project", "change", "billing")
BUCKET = "weave-dev-files"
KEY_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
TRANSFER = (
    "LLM_API_KEY", "EMBED_API_KEY", "PDF_R2_OPENAI_API_KEY",
    "GOOGLE_CLIENT_ID", "MAIL_HOST", "MAIL_PORT", "MAIL_USERNAME",
    "MAIL_PASSWORD", "MAIL_FROM", "MAIL_FROM_NAME", "APP_WEB_BASE_URL",
    "GMAIL_ENABLED", "GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET",
    "GMAIL_REDIRECT_URI", "GMAIL_TOKEN_KEY_BASE64",
    "GMAIL_FRONTEND_REDIRECT_URL", "GMAIL_REFRESH_TOKEN_TTL_DAYS",
)
AWS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
AI = ("AI_AGENT_MODE", "AI_LLM_PROVIDER", "AI_LLM_MODEL", "AI_EMBED_PROVIDER",
      "AI_EMBED_MODEL", "AI_EMBED_BASE_URL", "AI_PDF_TRANSCRIBE_PROVIDER",
      "AI_PDF_TRANSCRIBE_MODEL", "AI_AWS_REGION", "AI_OPENAI_LLM_MODEL",
      "AI_BEDROCK_LLM_MODEL", "AI_OPENAI_PDF_MODEL", "AI_BEDROCK_PDF_MODEL")
SAFE = set(TRANSFER + AWS + AI + ("POSTGRES_DB", "POSTGRES_USER"))
AI_SERVICES = ("ai-agent", "ai-worker")
SERVICE_WRITERS = ("backend-gateway", "ai-worker", "ai-agent",
                   "identity-service", "project-service", "change-service", "billing-service")


class Stop(RuntimeError):
    pass


def run(args, *, data=None, quiet=False, env=None, cwd=ROOT):
    # Never include argument values, command output or provider exception text in an error.
    p = subprocess.run([str(a) for a in args], input=data, cwd=cwd,
                       env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        raise Stop(f"{Path(str(args[0])).name} operation failed (exit {p.returncode}); inspect local logs")
    return p.stdout


def env_values(raw, keys=SAFE):
    values = {}
    for line in raw.splitlines():
        m = KEY_RE.match(line)
        if not m or m[1] not in keys:
            continue
        key, value = m[1], m[2].strip()
        if value.startswith(("'", '"')):
            try:
                parts = shlex.split(value, comments=True, posix=True)
            except ValueError:
                raise Stop(f"{key}: unsupported multi-line/quoted value; edit locally")
            if len(parts) != 1:
                raise Stop(f"{key}: unsupported quoted value")
            value = parts[0]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
            if value.startswith("#"):
                value = ""
        if value and key in values and values[key] and values[key] != value:
            raise Stop(f"{key}: conflicting duplicate assignments; resolve in env file")
        if value or key not in values:
            values[key] = value
    return values


def literal(key, value):
    # Single-quoted literal works with both Compose dotenv and the existing Bash loader.
    if any(c in value for c in ("'", "\n", "\r", "\x00", "${")):
        raise Stop(f"{key}: unsupported literal characters; set this value manually")
    return f"{key}='{value}'"


def updated(raw, changes):
    lines = [line for line in raw.splitlines()
             if not ((m := KEY_RE.match(line)) and m[1] in changes)]
    return "\n".join(lines).rstrip() + "\n\n# MSA maintenance (local only)\n" + "\n".join(
        literal(k, v) for k, v in sorted(changes.items())) + "\n"


def read(path):
    return path.read_text(encoding="utf-8-sig") if path.exists() else ""


def private_write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".write-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(name, 0o600)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def backup_dir():
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    os.chmod(BACKUPS, 0o700)
    return Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=BACKUPS))


def confirm(message, yes=False):
    if not yes and (not sys.stdin.isatty() or input(message + " [YES]: ").strip() != "YES"):
        raise Stop("Cancelled; no further actions")


def local_docker():
    host = run(["docker", "context", "inspect", "--format",
                "{{.Endpoints.docker.Host}}"]).decode().strip()
    override = os.environ.get("DOCKER_HOST", host)
    if not all(h.startswith(("unix://", "npipe://")) for h in (host, override)):
        raise Stop("Remote Docker contexts are not supported")
    run(["docker", "info", "--format", "{{.ServerVersion}}"])


def clean_env(extra=None):
    # Shell exports must not silently override .env.msa.
    env = {k: v for k, v in os.environ.items() if k not in SAFE and
           not k.startswith(("COMPOSE_", "AI_", "GMAIL_", "MAIL_", "AWS_",
                             "POSTGRES_", "VECTOR_", "APP_JWT_", "INTERNAL_SERVICE_"))
           and k not in {"GATEWAY_PORT", "IDENTITY_PORT", "PROJECT_PORT",
                         "CHANGE_PORT", "BILLING_PORT", "LOCALSTACK_PORT"}}
    env.update(extra or {})
    return env


def dc(*args, envfile=ENV, data=None):
    return run(["docker", "compose", "--env-file", envfile, "-f",
                ROOT / "compose.local-msa.yaml", *args], data=data, env=clean_env())


def stack(*args):
    # Reuse existing RSA-key, account, port and health logic.
    return run(["bash", ROOT / "scripts/msa-local.sh", *args], env=clean_env())


def container(name, project, required=True):
    p = subprocess.run(["docker", "inspect", "--format",
                        '{{index .Config.Labels "com.docker.compose.project"}}|{{.State.Running}}',
                        name], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        if required:
            raise Stop(f"Required local container absent: {name}")
        return False
    label, active = p.stdout.decode().strip().split("|", 1)
    if label != project:
        raise Stop(f"Unexpected Compose project for {name}")
    return active == "true"


def psql(name, sql, db, user, *, data=None):
    project = "weave-local-msa" if name.startswith("weave-msa-") else "weave-local"
    if not container(name, project):
        raise Stop(f"{name} must be running")
    cmd = ["docker", "exec", "-i", name, "psql", "-X", "-qAt", "-v",
           "ON_ERROR_STOP=1", "-U", user, "-d", db]
    if sql is not None:
        cmd += ["-c", sql]
    return run(cmd, data=data)


def pg_config(name):
    # Read only non-secret connection identifiers from actual container config.
    rows = run(["docker", "inspect", "--format", "{{json .Config.Env}}", name])
    values = dict(x.split("=", 1) for x in json.loads(rows) if "=" in x)
    return values.get("POSTGRES_DB", "weave"), values.get("POSTGRES_USER", "weave")


def queue_idle(name):
    project = "weave-local-msa" if name.startswith("weave-msa-") else "weave-local"
    if not container(name, project):
        raise Stop("LocalStack must be running")
    queues = json.loads(run(["docker", "exec", name, "awslocal", "sqs", "list-queues",
                             "--output", "json"])).get("QueueUrls", [])
    for url in queues:
        attrs = json.loads(run(["docker", "exec", name, "awslocal", "sqs",
                                "get-queue-attributes", "--queue-url", url,
                                "--attribute-names", "ApproximateNumberOfMessages",
                                "ApproximateNumberOfMessagesNotVisible",
                                "ApproximateNumberOfMessagesDelayed",
                                "--output", "json"])).get("Attributes", {})
        if any(int(v) for v in attrs.values()):
            raise Stop("SQS has pending/in-flight/delayed messages (including DLQ); resolve before maintenance")


def merged_env():
    current = read(ENV)
    raw = current if ENV.exists() else read(TEMPLATE)
    if not raw:
        raise Stop("Missing .env.msa.example")
    values = env_values(raw)
    old = env_values(read(OLD_ENV))
    changes = {}
    # Normalize duplicate blank/identical assignments before Compose can choose a different last value.
    assignments = [m[1] for line in raw.splitlines() if (m := KEY_RE.match(line)) and m[1] in SAFE]
    for key in set(assignments):
        if assignments.count(key) > 1:
            changes[key] = values.get(key, "")
    # Explicit existing MSA values win. Do not copy DB passwords, internal token or RSA keys.
    for key in TRANSFER:
        if (not ENV.exists() or not values.get(key)) and old.get(key):
            changes[key] = old[key]
    # Only carry genuine existing AWS credentials, never the LocalStack dummy pair.
    if not values.get("AWS_ACCESS_KEY_ID") or values.get("AWS_ACCESS_KEY_ID") == "test":
        if old.get("AWS_ACCESS_KEY_ID") not in (None, "", "test") and old.get("AWS_SECRET_ACCESS_KEY"):
            for key in AWS:
                changes[key] = old.get(key, "")
    if changes:
        raw = updated(raw, changes)
    return raw


def config_for(raw, provider, *, prompt, aws_profile=None, embedding_only=False):
    v = env_values(raw)
    changes = {}
    previous = v.get("AI_LLM_PROVIDER")
    if previous in ("openai", "bedrock") and v.get("AI_LLM_MODEL"):
        changes[f"AI_{previous.upper()}_LLM_MODEL"] = v["AI_LLM_MODEL"]
    pdf_previous = v.get("AI_PDF_TRANSCRIBE_PROVIDER")
    if pdf_previous in ("openai", "bedrock") and v.get("AI_PDF_TRANSCRIBE_MODEL"):
        changes[f"AI_{pdf_previous.upper()}_PDF_MODEL"] = v["AI_PDF_TRANSCRIBE_MODEL"]
    v.update(changes)
    if provider == "openai":
        model = v.get("AI_OPENAI_LLM_MODEL") or "gpt-6-luna"
        if not v.get("LLM_API_KEY") and not (embedding_only and v.get("EMBED_API_KEY")):
            if not prompt:
                raise Stop("Missing LLM_API_KEY in .env.msa; set LLM_API_KEY or run interactively")
            changes["LLM_API_KEY"] = getpass.getpass("OpenAI API key (hidden): ").strip()
            if not changes["LLM_API_KEY"]:
                raise Stop("Missing OpenAI API key")
        embed = "text-embedding-3-small"
    else:
        model = v.get("AI_BEDROCK_LLM_MODEL")
        if not embedding_only and not model and prompt:
            model = input("Bedrock LLM model/inference-profile ID (team-approved): ").strip()
        if not embedding_only and not model:
            raise Stop("Set AI_BEDROCK_LLM_MODEL in .env.msa (e.g., apac.amazon.nova-micro-v1:0) or run interactively")
        if aws_profile or not v.get("AWS_ACCESS_KEY_ID") or v["AWS_ACCESS_KEY_ID"] == "test" or not v.get("AWS_SECRET_ACCESS_KEY"):
            if not prompt and not aws_profile:
                raise Stop("Missing real AWS credentials; run 'aws login --profile <name>' with --aws-profile or edit .env.msa")
            profile = aws_profile or input("AWS CLI profile (Enter to enter credentials manually): ").strip()
            if profile:
                try:
                    creds = json.loads(run(["aws", "configure", "export-credentials", "--profile",
                                            profile, "--format", "process"]))
                except Stop:
                    raise Stop(f"Failed to export AWS credentials for profile '{profile}'; run 'aws login --profile {profile}' if the session expired")
                changes.update(dict(zip(AWS, (creds["AccessKeyId"], creds["SecretAccessKey"],
                                               creds.get("SessionToken", "")))))
            else:
                changes.update(dict(zip(AWS, (getpass.getpass("AWS access key ID: ").strip(),
                                               getpass.getpass("AWS secret access key: ").strip(),
                                               getpass.getpass("AWS session token (if temporary): ").strip()))))
            if not changes["AWS_ACCESS_KEY_ID"] or not changes["AWS_SECRET_ACCESS_KEY"]:
                raise Stop("Missing AWS credentials")
        embed = "amazon.titan-embed-text-v2:0"
        changes["AI_AWS_REGION"] = v.get("AI_AWS_REGION") or "ap-northeast-2"
    changes.update({"AI_EMBED_PROVIDER": provider, "AI_EMBED_MODEL": embed,
                    "AI_EMBED_BASE_URL": "https://api.openai.com/v1"})
    if not embedding_only:
        changes.update({"AI_AGENT_MODE": "llm", "AI_LLM_PROVIDER": provider,
                        "AI_LLM_MODEL": model, f"AI_{provider.upper()}_LLM_MODEL": model,
                        "AI_PDF_TRANSCRIBE_PROVIDER": provider,
                        "AI_PDF_TRANSCRIBE_MODEL": v.get(f"AI_{provider.upper()}_PDF_MODEL", "")})
    return updated(raw, changes)


def candidate(raw):
    folder = ROOT / ".local-keys"
    folder.mkdir(mode=0o700, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="env-candidate-", dir=folder)
    with os.fdopen(fd, "wb") as f:
        f.write(raw.encode())
    return Path(name)


def chunks():
    db, user = pg_config("weave-msa-postgres")
    return psql("weave-msa-postgres", """
SELECT COALESCE(json_agg(row_to_json(x) ORDER BY x.chunk_id), '[]'::json)
FROM (
 SELECT c.document_chunk_id::text AS chunk_id, c.document_version_id::text AS document_version_id,
        d.project_id::text AS project_id, c.heading, c.chunk_text AS text, c.extraction_version
 FROM project.document_chunk c
 JOIN project.document_version v USING(document_version_id)
 JOIN project.document d USING(document_id)
 WHERE c.chunk_origin='AI_INDEX' AND v.extraction_status='READY' AND d.deleted_at IS NULL
   AND (v.extraction_version IS NULL OR c.extraction_version=v.extraction_version)
) x
""", db, user)


def ensure_ai_backfill_module():
    try:
        run(["docker", "run", "--rm", "--entrypoint", "python",
             "weave-ai-agent:local", "-c", "import app.kb.backfill_embeddings"])
    except Stop:
        raise Stop(
            "AI image 'weave-ai-agent:local' is missing or outdated (no app.kb.backfill_embeddings). "
            "Run: docker compose -f compose.local-msa.yaml --env-file .env.msa build ai-agent"
        )


def backfill(raw, *, status=False, probe=False, source=None, provider=None):
    # Status can be checked without credentials; an explicit profile override never
    # changes the active env or the running containers.
    ensure_ai_backfill_module()
    path = candidate(raw)
    try:
        args = ["run", "--rm", "-T", "--no-deps", "--entrypoint", "python"]
        if provider:
            model = "text-embedding-3-small" if provider == "openai" else "amazon.titan-embed-text-v2:0"
            args += ["-e", "EMBED_PROVIDER=" + provider, "-e", "EMBED_MODEL=" + model]
        args += ["ai-agent", "-m", "app.kb.backfill_embeddings"]
        if status:
            args.append("--status")
        if probe:
            args.append("--probe")
        try:
            out = dc(*args, envfile=path, data=chunks() if source is None else source)
        except Stop:
            if status:
                raise Stop("Embedding status check failed; ensure weave-msa-vector-db is running and inspect local logs")
            raise Stop(
                "Embedding backfill/probe failed; verify provider credentials "
                "(refresh expired AWS session via 'aws login --profile <name>' or check LLM_API_KEY) "
                "and run 'bash scripts/msa-local.sh doctor'"
            )
        # The AI command emits only numeric coverage and model profile JSON.
        for line in out.decode().splitlines():
            try:
                result = json.loads(line)
                if isinstance(result, dict) and "profile" in result:
                    print(json.dumps(result, ensure_ascii=False))
            except ValueError:
                pass
    finally:
        path.unlink(missing_ok=True)


def save_env(raw, folder):
    if ENV.exists():
        private_write(folder / "env.msa.before", ENV.read_bytes())
    private_write(ENV, raw.encode())


def health():
    run(["docker", "exec", "weave-msa-ai-agent", "python", "-c",
         "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=5)"])


def recreate_ai():
    dc("up", "-d", "--no-deps", "--force-recreate", *AI_SERVICES)
    for _ in range(30):
        try:
            health()
            if container("weave-msa-ai-worker", "weave-local-msa"):
                return
        except Stop:
            pass
        time.sleep(2)
    raise Stop("AI health check failed")


def change_model(provider, yes, aws_profile=None):
    raw = read(ENV)
    if not raw:
        raise Stop("Run migrate first")
    if not container("weave-msa-ai-agent", "weave-local-msa"):
        raise Stop("Start MSA first")
    queue_idle("weave-msa-localstack")
    new = config_for(raw, provider, prompt=sys.stdin.isatty(), aws_profile=aws_profile)
    confirm("Model probe and missing embeddings may incur API charges. Do not start new jobs.", yes)
    dc("build", "ai-agent")
    backfill(new, probe=True)
    queue_idle("weave-msa-localstack")
    folder = backup_dir()
    save_env(new, folder)
    try:
        recreate_ai()
    except Stop:
        private_write(ENV, raw.encode())
        try:
            recreate_ai()
        except Stop:
            print("Previous env restored; manually run msa-local.sh start")
        raise
    print(f"Active model: {provider}; previous env backed up privately")


def objects(name):
    result = json.loads(run(["docker", "exec", name, "awslocal", "s3api",
                             "list-objects-v2", "--bucket", BUCKET, "--output", "json"]))
    return {row["Key"]: row["Size"] for row in result.get("Contents", [])}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def download_object(name, key, path):
    remote = "/tmp/weave-migrate-" + uuid.uuid4().hex
    try:
        meta = json.loads(run(["docker", "exec", name, "awslocal", "s3api", "get-object",
                               "--bucket", BUCKET, "--key", key, remote, "--output", "json"]))
        run(["docker", "cp", f"{name}:{remote}", path])
        os.chmod(path, 0o600)
        return meta
    finally:
        run(["docker", "exec", name, "rm", "-f", remote])


def upload_object(name, key, path, meta):
    remote = "/tmp/weave-migrate-" + uuid.uuid4().hex
    try:
        run(["docker", "cp", path, f"{name}:{remote}"])
        args = ["docker", "exec", name, "awslocal", "s3api", "put-object",
                "--bucket", BUCKET, "--key", key, "--body", remote]
        if meta.get("ContentType"):
            args += ["--content-type", meta["ContentType"]]
        if meta.get("Metadata"):
            args += ["--metadata", json.dumps(meta["Metadata"])]
        run(args)
    finally:
        run(["docker", "exec", name, "rm", "-f", remote])


def snapshot_monolith(folder, new_env):
    # Require existing live containers; never recreate the old LocalStack (no named volume).
    for n in ("weave-postgres", "weave-localstack"):
        if not container(n, "weave-local"):
            run(["docker", "start", n])
    # An old LocalStack without persistence may have lost objects after stop/start;
    # the source DB/object inventory and checksums below must pass before copying.
    queue_idle("weave-localstack")
    for n in ("weave-ai-worker", "weave-ai", "weave-backend"):
        if container(n, "weave-local", required=False):
            run(["docker", "stop", n])
    queue_idle("weave-localstack")
    db, user = pg_config("weave-postgres")
    connections = int(psql("weave-postgres", "SELECT count(*) FROM public.mail_connection", db, user))
    if connections:
        old_key = env_values(read(OLD_ENV)).get("GMAIL_TOKEN_KEY_BASE64")
        new_key = env_values(new_env).get("GMAIL_TOKEN_KEY_BASE64")
        if not old_key or old_key != new_key:
            raise Stop("Existing Gmail tokens require the verified original encryption key; resolve before cutover")
    dump = folder / "monolith-public.sql"
    # Stream dump to disk rather than keeping it in memory.
    with dump.open("wb") as out:
        os.chmod(dump, 0o600)
        p = subprocess.run(["docker", "exec", "weave-postgres", "pg_dump", "-U", user,
                            "-d", db, "--schema=public", "--no-owner", "--no-privileges"],
                           stdout=out, stderr=subprocess.PIPE)
        if p.returncode:
            raise Stop("Monolith pg_dump failed; source remains unchanged")
    if not dump.stat().st_size:
        raise Stop("Empty database dump")
    refs = json.loads(psql("weave-postgres",
        "SELECT COALESCE(json_agg(json_build_object('key',object_key,'sha256',sha256)), '[]'::json)"
        " FROM public.file_object WHERE upload_status='UPLOADED'", db, user))
    keys = objects("weave-localstack")
    if any(row["key"] not in keys for row in refs):
        raise Stop("Source LocalStack lacks uploaded files referenced by the DB; ensure the original weave-localstack container was not recreated or removed")
    files = folder / "objects"
    files.mkdir(mode=0o700)
    manifest = []
    for i, (key, size) in enumerate(sorted(keys.items())):
        path = files / str(i)
        meta = download_object("weave-localstack", key, path)
        if path.stat().st_size != size:
            raise Stop("Source object size changed during backup")
        manifest.append({"key": key, "size": size, "file": str(i), "sha256": digest(path),
                         "meta": {k: meta[k] for k in ("ContentType", "Metadata") if k in meta}})
    hashes = {row["key"]: row["sha256"] for row in manifest}
    if any(row["sha256"] and row["sha256"].strip().lower() != hashes[row["key"]] for row in refs):
        raise Stop("Source file SHA-256 verification failed")
    private_write(folder / "objects.json", json.dumps(manifest).encode())
    # Stop, never down/remove; the source S3 backup now exists even if LocalStack loses memory.
    for n in ("weave-vector-db", "weave-postgres", "weave-localstack"):
        if container(n, "weave-local", required=False):
            run(["docker", "stop", n])
    print(f"Monolith backed up: {len(manifest)} objects, private directory {folder.name}")
    return dump, manifest


def target_empty(db, user):
    sql = """SELECT table_schema,table_name FROM information_schema.tables
WHERE table_schema IN ('identity','project','change','billing','public')
AND table_type='BASE TABLE' AND table_name<>'flyway_schema_history'"""
    rows = psql("weave-msa-postgres", sql, db, user).decode().splitlines()
    for row in rows:
        schema, table = row.split("|", 1)
        if not re.fullmatch(r"[a-z_][a-z_0-9]*", table):
            raise Stop("Unexpected target table name")
        if schema == "public":
            raise Stop("Target public already has tables; refusing to restore over it")
        if psql("weave-msa-postgres", f"SELECT EXISTS(SELECT 1 FROM {schema}.{table})", db, user).strip() != b"f":
            raise Stop("Target MSA already contains data; no merge/overwrite attempted")
    if objects("weave-msa-localstack"):
        raise Stop("Target LocalStack already contains files; refusing overwrite")


def restore_public(dump, db, user):
    # pg_dump 18 -> PostgreSQL 16: omit only known session-only directives and the
    # already-existing public schema declaration. All other incompatibilities fail.
    with dump.open("rb") as f:
        lines = f.readlines()
    filtered = []
    copying = False
    for line in lines:
        if copying:
            filtered.append(line)
            if line.rstrip() == b"\\.":
                copying = False
            continue
        if line.startswith(b"COPY ") and b" FROM stdin;" in line:
            copying = True
        if line.strip() in (b"SET transaction_timeout = 0;", b"CREATE SCHEMA public;",
                            b'CREATE SCHEMA "public";'):
            continue
        # New pg_dump security directives are accepted by patched psql; do not strip them.
        filtered.append(line)
    run(["docker", "exec", "-i", "weave-msa-postgres", "psql", "-X", "-q",
         "--single-transaction", "-v", "ON_ERROR_STOP=1", "-U", user, "-d", db, "-f", "-"],
        data=b"".join(filtered))


def restore_monolith(folder, dump, manifest):
    db, user = pg_config("weave-msa-postgres")
    target_empty(db, user)
    restore_public(dump, db, user)
    # Grant public read access to the existing cutover role after restoring the dump.
    psql("weave-msa-postgres", "GRANT USAGE ON SCHEMA public TO weave_cutover;"
         " GRANT SELECT ON ALL TABLES IN SCHEMA public TO weave_cutover;", db, user)
    # Preflight all shared columns before any service-table inserts.
    mismatch = psql("weave-msa-postgres", """
WITH pairs AS (
 SELECT table_schema,table_name,column_name FROM information_schema.columns
 WHERE table_schema IN ('identity','project','change','billing')
 AND table_name <> 'flyway_schema_history'
 AND EXISTS (SELECT 1 FROM information_schema.tables p WHERE p.table_schema='public'
 AND p.table_name=columns.table_name)
), diffs AS (
 SELECT s.table_schema,s.table_name,s.column_name FROM pairs s
 WHERE NOT EXISTS (SELECT 1 FROM information_schema.columns p WHERE p.table_schema='public'
 AND p.table_name=s.table_name AND p.column_name=s.column_name)
 AND NOT (s.table_schema='project' AND s.table_name='rate_card_version' AND s.column_name='is_project_override')
 UNION ALL
 SELECT s.table_schema,p.table_name,p.column_name FROM information_schema.columns p
 JOIN (SELECT DISTINCT table_schema,table_name FROM pairs) s USING(table_name)
 WHERE p.table_schema='public' AND NOT EXISTS (SELECT 1 FROM pairs t
 WHERE t.table_schema=s.table_schema AND t.table_name=p.table_name AND t.column_name=p.column_name)
)
SELECT count(*) FROM diffs
""", db, user).strip()
    if mismatch != b"0":
        raise Stop("Source/target column mismatch; pull latest weave-msa and verify scripts/cutover/run-all.sh before retrying")
    run(["bash", MSA / "scripts/cutover/run-all.sh", db, "--yes"],
        env=clean_env({"PG_CONTAINER": "weave-msa-postgres", "PGUSER": "weave_cutover",
                       "CUTOVER_LOCAL_RATE_EXTRAS": "1"}), cwd=MSA)
    for row in manifest:
        path = folder / "objects" / row["file"]
        upload_object("weave-msa-localstack", row["key"], path, row["meta"])
        check = folder / "verify.tmp"
        try:
            download_object("weave-msa-localstack", row["key"], check)
            if digest(check) != row["sha256"]:
                raise Stop("Target object checksum mismatch")
        finally:
            check.unlink(missing_ok=True)
    if objects("weave-msa-localstack") != {r["key"]: r["size"] for r in manifest}:
        raise Stop("Target object inventory mismatch")
    print("Database cutover and object checks passed")


def migrate(args):
    raw = merged_env()
    current = env_values(raw).get("AI_LLM_PROVIDER")
    provider = args.provider or (current if current in ("openai", "bedrock") else "openai")
    if not args.provider and sys.stdin.isatty():
        provider = input(f"AI provider [openai/bedrock, Enter={provider}]: ").strip() or provider
    if provider not in ("openai", "bedrock"):
        raise Stop("Select openai or bedrock")
    mode = args.source
    if mode is None:
        if not sys.stdin.isatty():
            raise Stop("Specify --fresh or --from-monolith")
        mode = input("Data source [fresh/monolith]: ").strip()
    if mode not in ("fresh", "monolith"):
        raise Stop("Select fresh or monolith")
    new = config_for(raw, provider, prompt=sys.stdin.isatty(), aws_profile=args.aws_profile)
    alternate = None
    if args.both:
        other = "bedrock" if provider == "openai" else "openai"
        alternate = config_for(new, other, prompt=sys.stdin.isatty(), aws_profile=args.aws_profile)
        new = config_for(alternate, provider, prompt=False)
    # Require confirmation before any local writes or external calls.
    confirm("Prepare local MSA. Existing volumes are never reset. Embedding/model probes may incur charges.", args.yes)
    # Validate dependencies before touching the existing stack. Only clone a missing MSA repo.
    if not MSA.exists():
        print("Cloning weave-msa dev (GitHub access required)...")
        run(["git", "clone", "--branch", "dev", "https://github.com/Weave-B2B/weave-msa.git", MSA])
    for required in (MSA / "scripts/cutover/run-all.sh",
                     ROOT.parent / "weave-ai-agent/app/kb/backfill_embeddings.py",
                     ROOT.parent / "weave-frontend/package.json"):
        if not required.is_file():
            raise Stop("Required compatible repo/script missing; update sibling repositories first")
    folder = backup_dir()
    if mode == "monolith":
        # A first migration must not touch existing MSA volumes, even if stopped.
        volumes = run(["docker", "volume", "ls", "--filter",
                       "label=com.docker.compose.project=weave-local-msa", "--format", "{{.Name}}"])
        if volumes.strip() or container("weave-msa-postgres", "weave-local-msa", required=False):
            raise Stop("Existing MSA volumes/DB detected; use maintenance or inspect the target manually. No reset.")
        dump, manifest = snapshot_monolith(folder, new)
    save_env(new, folder)
    try:
        print("Starting MSA with existing msa-local.sh...")
        stack("start")
        if mode == "monolith":
            queue_idle("weave-msa-localstack")
            dc("stop", *SERVICE_WRITERS)
            restore_monolith(folder, dump, manifest)
            # Start DB-backed services again only after all checks passed.
            stack("start")
        backfill(new, probe=True)
        if alternate is not None:
            backfill(alternate)
            # Both credential sets are already saved; active provider remains unchanged.
        print("MSA ready. Run bash scripts/msa-local.sh frontend in another terminal.")
    except Stop:
        print(f"Stopped at failed step. Private backup: {folder.name}. Do not run reset.")
        if mode == "monolith":
            try:
                dc("stop", *SERVICE_WRITERS)
            except Stop:
                pass
            print("Source DB/containers were not deleted; target may contain a partial cutover. Manual review required.")
        raise


def doctor():
    raw = read(ENV)
    if not raw:
        raise Stop("Missing .env.msa")
    v = env_values(raw)
    for key in ("AI_AGENT_MODE", "AI_LLM_PROVIDER", "AI_LLM_MODEL",
                "AI_EMBED_PROVIDER", "AI_EMBED_MODEL", "AI_PDF_TRANSCRIBE_PROVIDER", "AI_AWS_REGION"):
        print(f"{key}: {v.get(key) or '(compose default)'}")
    for key in ("LLM_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
                "AWS_SESSION_TOKEN", "MAIL_HOST", "MAIL_USERNAME", "MAIL_PASSWORD",
                "GOOGLE_CLIENT_ID", "GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_TOKEN_KEY_BASE64"):
        print(f"{key}: {'configured' if v.get(key) and v[key] != 'test' else 'missing/default'}")
    print("Credential presence is not proof of IAM, OAuth or SMTP validity.")
    print(dc("ps").decode())
    try:
        health()
        print("AI health: OK")
        for service in ("weave-msa-ai-agent", "weave-msa-ai-worker"):
            active = run(["docker", "exec", service, "python", "-c",
                "import os,json; print(json.dumps({k:os.getenv(k) for k in ('LLM_PROVIDER','LLM_MODEL','EMBED_PROVIDER','EMBED_MODEL','EMBED_DIM','PDF_R2_TRANSCRIBE_PROVIDER')}))"])
            print(f"{service}: {active.decode().strip()}")
    except Stop:
        print("AI health: unavailable")
    if v.get("GMAIL_ENABLED", "").lower() == "true" and not all(v.get(k) for k in (
            "GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_TOKEN_KEY_BASE64", "GMAIL_REDIRECT_URI")):
        print("Gmail is enabled but required settings are missing.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    m = sub.add_parser("migrate")
    group = m.add_mutually_exclusive_group()
    group.add_argument("--fresh", dest="source", action="store_const", const="fresh")
    group.add_argument("--from-monolith", dest="source", action="store_const", const="monolith")
    m.add_argument("--provider", choices=("openai", "bedrock"))
    m.add_argument("--both", action="store_true")
    m.add_argument("--yes", action="store_true")
    m.add_argument("--aws-profile", help="Refresh Bedrock credentials from an authenticated AWS CLI profile")
    s = sub.add_parser("model")
    s.add_argument("provider", choices=("openai", "bedrock"))
    s.add_argument("--yes", action="store_true")
    s.add_argument("--aws-profile", help="Refresh Bedrock credentials")
    e = sub.add_parser("embed")
    e.add_argument("provider", choices=("openai", "bedrock", "both", "status"))
    e.add_argument("--yes", action="store_true")
    e.add_argument("--aws-profile", help="Refresh Bedrock credentials")
    sub.add_parser("doctor")
    a = p.parse_args()
    os.umask(0o077)
    local_docker()
    if a.command == "migrate":
        migrate(a)
    elif a.command == "model":
        change_model(a.provider, a.yes, a.aws_profile)
    elif a.command == "doctor":
        doctor()
    else:
        raw = read(ENV)
        if not raw:
            raise Stop("Run migrate first")
        providers = ("openai", "bedrock") if a.provider in ("both", "status") else (a.provider,)
        if a.provider == "status":
            source = chunks()
            for provider in providers:
                backfill(raw, status=True, source=source, provider=provider)
        else:
            confirm("Generate missing vectors only; API charges may apply.", a.yes)
            queue_idle("weave-msa-localstack")
            dc("build", "ai-agent")
            original = raw
            for provider in providers:
                alternate = config_for(raw, provider, prompt=sys.stdin.isatty(),
                                       aws_profile=a.aws_profile, embedding_only=True)
                backfill(alternate)
                before, after = env_values(raw), env_values(alternate)
                credentials = {k: after[k] for k in (*AWS, "LLM_API_KEY", "EMBED_API_KEY", "AI_AWS_REGION")
                               if k in after and after[k] != before.get(k)}
                if credentials:
                    raw = updated(raw, credentials)
            if raw != original:
                queue_idle("weave-msa-localstack")
                save_env(raw, backup_dir())
                try:
                    recreate_ai()
                except Stop:
                    private_write(ENV, original.encode())
                    try:
                        recreate_ai()
                    except Stop:
                        print("Previous env restored; manually run msa-local.sh start")
                    raise
            print("Embedding coverage updated; active providers unchanged.")


if __name__ == "__main__":
    try:
        main()
    except (Stop, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"MSA maintenance stopped: {exc if isinstance(exc, Stop) else type(exc).__name__}", file=sys.stderr)
        sys.exit(1)
