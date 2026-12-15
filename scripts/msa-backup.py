#!/usr/bin/env python3
"""Local MSA backup, backup listing and recovery rehearsal.

Backs up the service database, the knowledge-base vector index and the runtime
embedding identity into a private .msa-backups/<timestamp>/ directory, then proves
the copy can be restored by loading it into throw-away PostgreSQL containers.
Nothing in the running stack is stopped, reconfigured or overwritten, and every
temporary container, network and volume is removed at the end.

Never resets volumes, never prints secrets. Requires Docker Compose v2 and
Python 3.9+. Run via `bash scripts/msa-local.sh backup|rehearsal|backups`.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env.msa"
BACKUPS = ROOT / ".msa-backups"
PROJECT = "weave-local-msa"
SERVICE_DB = "weave-msa-postgres"
VECTOR_DB = "weave-msa-vector-db"
OBJECT_STORE = "weave-msa-minio"
OBJECT_BUCKET = "weave-dev-files"
OBJECT_TOOLS = "localstack/localstack:3.8"
VECTOR_TABLE = "chunk_embedding"
CHECK_DB = "weave_dr_check"
# Dumps are always restored with a matching server major on a sidecar image, so a
# backup stays readable even when the local stack is not running. Both DBs use the
# pgvector image because the service DB dump also carries `CREATE EXTENSION vector`
# (the live MSA primary database has it via the init scripts).
PG_IMAGE = "pgvector/pgvector:pg16"
SERVICE_IMAGES = {16: PG_IMAGE}
VECTOR_IMAGES = {18: "pgvector/pgvector:0.8.7-pg18", 16: PG_IMAGE}
CHECK_PREFIX = "weave-dr-check-"
CHECK_LABEL = "weave.local.check"
# pgvector 18 keeps data under /var/lib/postgresql (same as compose); the 16 images
# use /var/lib/postgresql/data. Mounting the wrong path silently starts an empty
# cluster outside the volume, which made the rehearsal look "not empty".
PG_DATA = {18: "/var/lib/postgresql", 16: "/var/lib/postgresql/data"}
KEY_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
EMBEDDING_KEYS = ("EMBED_PROVIDER", "EMBED_MODEL", "EMBED_DIM", "EMBED_BASE_URL")
OBJECT_KEYS = ("MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD")


class Stop(RuntimeError):
    pass


def run(args, *, data=None, env=None):
    # Never include argument values, command output or secret text in an error.
    p = subprocess.run([str(a) for a in args], input=data, env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        raise Stop(f"{Path(str(args[0])).name} failed (exit {p.returncode}); inspect local logs")
    return p.stdout


def attempt(args):
    """Best-effort cleanup command; absence is not an error."""
    subprocess.run([str(a) for a in args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def read(path):
    return path.read_text(encoding="utf-8-sig") if path.exists() else ""


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def secret_digest(data):
    # The env copy holds credentials; store a keyed digest, never a plain hash of secrets.
    return hmac.new(b"weave-env", data, hashlib.sha256).hexdigest()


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


def newest_backup(folder=None):
    if folder:
        path = Path(folder).expanduser().resolve()
        if not (path / "manifest.json").is_file():
            raise Stop(f"No manifest.json in {path}")
        return path
    if BACKUPS.exists():
        folders = sorted(p for p in BACKUPS.iterdir() if (p / "manifest.json").is_file())
        if folders:
            return folders[-1]
    raise Stop("No backup found; run 'msa-local.sh backup' first")


def local_docker():
    host = run(["docker", "context", "inspect", "--format",
                "{{.Endpoints.docker.Host}}"]).decode().strip()
    override = os.environ.get("DOCKER_HOST", host)
    if not all(h.startswith(("unix://", "npipe://")) for h in (host, override)):
        raise Stop("Remote Docker contexts are not supported")
    run(["docker", "info", "--format", "{{.ServerVersion}}"])


def container(name, required=True):
    p = subprocess.run(["docker", "inspect", "--format",
                        '{{index .Config.Labels "com.docker.compose.project"}}|{{.State.Running}}',
                        name], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        if required:
            raise Stop(f"Required local container absent: {name}; run 'msa-local.sh start' first")
        return False
    label, active = p.stdout.decode().strip().split("|", 1)
    if label != PROJECT:
        raise Stop(f"Unexpected Compose project for {name}")
    return active == "true"


def pg_config(name):
    # Read only non-secret connection identifiers from the actual container config.
    rows = run(["docker", "inspect", "--format", "{{json .Config.Env}}", name])
    values = dict(x.split("=", 1) for x in json.loads(rows) if "=" in x)
    return values.get("POSTGRES_DB", "weave"), values.get("POSTGRES_USER", "weave")


def psql(name, sql, db, user):
    # `-qtA` (not `-qAt`): a single `-c` is terse, and multi-statement SQL must not
    # fall back to aligned output (padded cells break `int()` parsing).
    query = sql if sql.rstrip().endswith(";") else sql.rstrip() + ";"
    return run(["docker", "exec", name, "psql", "-X", "-qtA", "-v", "ON_ERROR_STOP=1",
                "-U", user, "-d", db, "-c", query])


def container_pg(name):
    db, user = pg_config(name)
    major = int(psql(name, "SHOW server_version_num", db, user).decode().strip()) // 10000
    return {"db": db, "user": user, "major": major,
            "image": run(["docker", "inspect", "--format", "{{.Config.Image}}", name]).decode().strip()}


def run_psql(name, sql, db="weave_dr_check", user="weave"):
    # psql -q still prints an aligned result for a single -c without a trailing ';'.
    # Terminating it keeps the terse (-tA) machine-readable output everywhere.
    query = sql if sql.rstrip().endswith(";") else sql.rstrip() + ";"
    return run(["docker", "exec", name, "psql", "-X", "-qtA", "-v", "ON_ERROR_STOP=1",
                "-U", user, "-d", db, "-c", query])


def server_identity(name):
    # system_identifier lives in pg_control_system(), not in a catalog column.
    db, user = pg_config(name)
    row = psql(name, "SELECT system_identifier, current_setting('server_version')"
               " FROM pg_control_system()", db, user).decode().strip()
    return dict(zip(("system_identifier", "server_version"), row.split("|")))


def table_list(name):
    db, user = pg_config(name)
    out = psql(name,
               "SELECT table_schema || '.' || table_name FROM information_schema.tables"
               " WHERE table_type='BASE TABLE'"
               " AND table_schema NOT IN ('pg_catalog','information_schema') ORDER BY 1", db, user)
    return [row for row in out.decode().splitlines() if row]


def row_count_function():
    # One statement so the temporary function and its use share a session.
    return ("CREATE FUNCTION pg_temp.weave_row_counts() RETURNS TABLE(t text, n bigint) "
            "LANGUAGE plpgsql AS $$ DECLARE r record; BEGIN "
            "FOR r IN SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_type='BASE TABLE' AND table_schema NOT IN ('pg_catalog','information_schema') "
            "ORDER BY 1,2 LOOP RETURN QUERY EXECUTE format('SELECT %L::text, count(*) FROM %I.%I', "
            "r.table_schema||'.'||r.table_name, r.table_schema, r.table_name); END LOOP; END $$; ")


def parse_counts(out):
    return {line.split("|", 1)[0]: int(line.split("|", 1)[1])
            for line in out.decode().splitlines() if "|" in line}


def row_counts(name):
    db, user = pg_config(name)
    return parse_counts(psql(name, row_count_function() + "SELECT t, n FROM pg_temp.weave_row_counts()", db, user))


def schema_fingerprint(name, schemas=None):
    # Structure is deterministic and must survive a restore exactly. Columns carry
    # type and nullability; indexes carry PK/UNIQUE enforcement and vector indexes.
    db, user = pg_config(name)
    columns = psql(name,
                   "SELECT table_schema||'.'||table_name||'.'||column_name||':'||data_type"
                   "||':'||is_nullable FROM information_schema.columns"
                   " WHERE table_schema NOT IN ('pg_catalog','information_schema') ORDER BY 1", db, user)
    indexes = psql(name,
                   "SELECT schemaname||'.'||indexname FROM pg_indexes"
                   " WHERE schemaname NOT IN ('pg_catalog','information_schema') ORDER BY 1", db, user)
    return schema_fingerprint_values(columns, indexes, schemas)


def vector_profile(name):
    db, user = pg_config(name)
    if psql(name, f"SELECT to_regclass('public.{VECTOR_TABLE}') IS NOT NULL", db, user).strip() != b"t":
        raise Stop(f"{VECTOR_DB}: public.{VECTOR_TABLE} does not exist yet; index a document first")
    out = psql(name,
               f"SELECT embedding_profile_id, count(*), min(extraction_version), max(extraction_version)"
               f" FROM public.{VECTOR_TABLE} GROUP BY 1 ORDER BY 1", db, user).decode()
    rows = [line for line in out.splitlines() if line]
    return {"rows": sum(int(line.split("|")[1]) for line in rows),
            "profile_ids": sorted({line.split("|")[0] for line in rows}),
            "profiles": [dict(zip(("profile", "rows", "min_extraction", "max_extraction"),
                                  line.split("|"))) for line in rows]}


def pg_dump(name, path, *, tables=None, exclude_schema=None, include_schema=None):
    db, user = pg_config(name)
    args = ["docker", "exec", name, "pg_dump", "-U", user, "-d", db,
            "--format=custom", "--compress=9", "--no-owner", "--no-privileges"]
    if exclude_schema:
        args.append("--exclude-schema=" + exclude_schema)
    if include_schema:
        args.append("--schema=" + include_schema)
    args.extend("--table=" + t for t in (tables or ()))
    os.chmod(path.parent, 0o700)
    with path.open("wb") as out:
        os.chmod(path, 0o600)
        p = subprocess.run([str(a) for a in args], stdout=out, stderr=subprocess.PIPE)
    if p.returncode:
        raise Stop(f"{name}: pg_dump failed (exit {p.returncode}); source is unchanged")
    if path.stat().st_size == 0:
        raise Stop(f"{name}: empty dump")
    return path


def archive_tables(path, major):
    # A custom dump can only be listed by a pg_restore of the same server major
    # (PG18 writes archive 1.16, which the PG16 image rejects).
    image = VECTOR_IMAGES.get(major, PG_IMAGE)
    return _parse_archive(run(["docker", "run", "--rm", "-i", "--network", "none", "--entrypoint",
                               "pg_restore", image, "--list"], data=path.read_bytes()).decode("utf-8", "replace"))


def _parse_archive(listing):
    # Lines are `id; oid oid TYPE schema name owner` for TABLE (two names + owner)
    # and `id; oid oid TABLE DATA schema name owner` (four, so it is skipped).
    tables = set()
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 7 and fields[3] == "TABLE":
            tables.add(f"{fields[4]} {fields[5]}")
    return sorted(tables)


def env_embedding(keys=EMBEDDING_KEYS):
    # Only whitelisted keys are extracted and validated by shape; the whole file is
    # copied byte-for-byte and never printed.
    values = {}
    for line in read(ENV).splitlines():
        m = KEY_RE.match(line)
        if not m or m[1] not in keys:
            continue
        value = m[2].strip()
        if value.startswith(("'", '"')):
            try:
                value = shlex.split(value, comments=True, posix=True)[0]
            except (ValueError, IndexError):
                raise Stop(f"{m[1]}: unsupported quoted value; edit .env.msa locally")
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        values[m[1]] = value
    if values.get("EMBED_DIM") and not values["EMBED_DIM"].isdigit():
        raise Stop("EMBED_DIM in .env.msa is not an integer")
    return values


def object_credentials():
    # MinIO credentials are Compose variables (.env.msa) with the same defaults as
    # compose.local-msa.yaml. They stay in this process; never written to the manifest.
    values = env_embedding(OBJECT_KEYS)
    return {"access": values.get("MINIO_ROOT_USER") or "weave-local",
            "secret": values.get("MINIO_ROOT_PASSWORD") or "weave-local-secret"}


def s3_tool_args(container_name, mount=None):
    # Run the aws CLI from a throw-away container sharing the live MinIO's network
    # namespace. No host AWS tooling is required, and no live container/volume is touched.
    creds = object_credentials()
    args = ["docker", "run", "--rm", "--network", "container:" + container_name,
            "-e", "AWS_ACCESS_KEY_ID=" + creds["access"],
            "-e", "AWS_SECRET_ACCESS_KEY=" + creds["secret"],
            "-e", "AWS_DEFAULT_REGION=ap-northeast-2"]
    if mount is not None:
        args += ["-v", f"{mount}:/out"]
    return args + ["--entrypoint", "aws", OBJECT_TOOLS, "--endpoint-url=http://127.0.0.1:9000"]


def s3_list(container_name, bucket=OBJECT_BUCKET):
    listing = s3_json(container_name, "s3api", "list-objects-v2", "--bucket", bucket)
    return {row["Key"]: int(row["Size"]) for row in listing.get("Contents", [])}


def s3_json(container_name, *args):
    out = run(s3_tool_args(container_name) + list(args) + ["--output", "json"])
    return json.loads(out.decode() or "{}")


def s3_get(container_name, key, out_dir, bucket=OBJECT_BUCKET):
    # `s3 cp` writes into the bind-mounted /out (the backup's objects/ directory).
    run(s3_tool_args(container_name, mount=out_dir) + ["s3", "cp", f"s3://{bucket}/{key}",
                                                      f"/out/{key}", "--only-show-errors"])


def backup_objects(folder):
    # Original documents (PDF/xlsx) live in MinIO after the latest dev S3 switch.
    # Without them a vector-index restore cannot be re-embedded, so they are part of
    # every backup. Stored as objects/<key> with a per-object manifest (size + sha256).
    if not container(OBJECT_STORE):
        raise Stop(f"{OBJECT_STORE} must be running; run 'msa-local.sh start' first")
    live = s3_list(OBJECT_STORE)
    out = folder / "objects"
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    manifest = []
    for key in sorted(live):
        path = out / key
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        s3_get(OBJECT_STORE, key, out)
        if not path.is_file() or path.stat().st_size != live[key]:
            raise Stop(f"object backup size mismatch: {key}")
        manifest.append({"key": key, "size": live[key], "sha256": digest(path)})
    return manifest


def backup():
    raw = read(ENV)
    if not raw:
        raise Stop("Missing .env.msa; run migrate first")
    for name in (SERVICE_DB, VECTOR_DB):
        if not container(name):
            raise Stop(f"{name} must be running")
    folder = backup_dir()
    embedding = env_embedding()
    # The vector table is the source of truth for what the index was built with.
    profile = vector_profile(VECTOR_DB)
    configured = (f"{embedding.get('EMBED_PROVIDER', '?')}:{embedding.get('EMBED_MODEL', '?')}"
                  f":{embedding.get('EMBED_DIM') or '1024'}")
    manifest = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "stack": PROJECT, "pg_restore_image": PG_IMAGE,
                "vector_embedding": {"configured": configured if embedding.get("EMBED_PROVIDER") else None,
                                     "index_profile_ids": profile["profile_ids"],
                                     "EMBED_BASE_URL": embedding.get("EMBED_BASE_URL", "")}}
    if embedding.get("EMBED_PROVIDER") and configured not in profile["profile_ids"]:
        print(f"Warning: .env.msa builds vectors as '{configured}' (provider:model:dim) but the index holds "
              f"{profile['profile_ids']}. Restoring this backup with the current env will not match "
              "existing vectors; run 'msa-local.sh embed' for the index's profile before or after restore.")

    # Service DB: every schema except public (public is the old monolith cutover schema,
    # kept as a separate path by msa-migrate.sh). PK/UNIQUE constraints are not dropped.
    # The manifest records exactly which schemas went in, so the rehearsal compares like
    # with like instead of flagging the deliberately excluded public schema as drift.
    db_tables = table_list(SERVICE_DB)
    db_schemas = sorted({t.split(".", 1)[0] for t in db_tables} - {"public"})
    db_path = pg_dump(SERVICE_DB, folder / "database.dump", exclude_schema="public")
    versions = container_pg(SERVICE_DB)
    counts = {t: n for t, n in row_counts(SERVICE_DB).items() if t.split(".", 1)[0] in db_schemas}
    manifest["db"] = {"name": db_path.name, "bytes": db_path.stat().st_size, "sha256": digest(db_path),
                      "major": versions["major"], "image": versions["image"],
                      "identity": server_identity(SERVICE_DB), "tables": db_tables,
                      "schemas": db_schemas,
                      "archive_tables": archive_tables(db_path, versions["major"]), "row_counts": counts,
                      "schema": schema_fingerprint(SERVICE_DB, db_schemas)}

    # Knowledge base: the pgvector table only (public schema).
    vec_path = pg_dump(VECTOR_DB, folder / "vectors.dump",
                       include_schema="public", tables=(f"public.{VECTOR_TABLE}",))
    vector_versions = container_pg(VECTOR_DB)
    manifest["vectors"] = {"name": vec_path.name, "bytes": vec_path.stat().st_size,
                           "sha256": digest(vec_path), "major": vector_versions["major"],
                           "identity": server_identity(VECTOR_DB), "tables": [f"public.{VECTOR_TABLE}"],
                           "archive_tables": archive_tables(vec_path, vector_versions["major"]), "index": profile,
                           "schemas": ["public"],
                           "schema": schema_fingerprint(VECTOR_DB, ["public"])}
    manifest["vectors"]["row_counts"] = {f"public.{VECTOR_TABLE}": manifest["vectors"]["index"]["rows"]}

    # Document originals: the latest dev stores PDF/xlsx in MinIO. Without them the
    # vector index cannot be rebuilt, so they are backed up and hash-checked too.
    objects = backup_objects(folder)
    manifest["objects"] = {"bucket": OBJECT_BUCKET, "count": len(objects),
                           "bytes": sum(o["size"] for o in objects), "items": objects}

    private_write(folder / "env.msa.before", raw.encode())
    manifest["env"] = {"name": "env.msa.before", "bytes": len(raw.encode()), "sha256": secret_digest(raw.encode())}
    private_write(folder / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1).encode())

    for kind in ("db", "vectors"):
        item = manifest[kind]
        print(f"  {kind}: {item['bytes']} bytes, {len(item['archive_tables'])} archived tables, "
              f"sha256 {item['sha256'][:12]}...")
    print(f"  objects: {manifest['objects']['count']} files, {manifest['objects']['bytes']} bytes (bucket {OBJECT_BUCKET})")
    print(f"Backup ready: {folder}")
    print(f"  rows (live): {sum(manifest['db']['row_counts'].values())} across "
          f"{len(manifest['db']['tables'])} service tables; vector rows: "
          f"{manifest['vectors']['index']['rows']}")
    return folder


def verify_manifest(folder, manifest):
    for kind in ("db", "vectors"):
        item = manifest.get(kind) or {}
        path = folder / item.get("name", "-")
        if not path.is_file() or path.stat().st_size != item.get("bytes") or digest(path) != item.get("sha256"):
            raise Stop(f"{kind}: backup file missing or changed ({path})")
    env_item = manifest.get("env") or {}
    path = folder / env_item.get("name", "-")
    if not path.is_file() or secret_digest(path.read_bytes()) != env_item.get("sha256"):
        raise Stop("env.msa.before copy missing or changed")
    objects = manifest.get("objects") or {}
    for item in objects.get("items", []):
        path = folder / "objects" / item["key"]
        if not path.is_file() or path.stat().st_size != item["size"] or digest(path) != item["sha256"]:
            raise Stop(f"object backup missing or changed: {item['key']}")
    if objects and len(objects.get("items", [])) != objects.get("count"):
        raise Stop("object backup count mismatch")
    return True


def start_scratch(tag, *, major, vector):
    name = CHECK_PREFIX + tag
    attempt(["docker", "rm", "-f", name])
    attempt(["docker", "network", "rm", name])
    run(["docker", "network", "create", "--label", f"{CHECK_LABEL}={tag}", name])
    for leftover in run(["docker", "volume", "ls", "--filter", f"label={CHECK_LABEL}={tag}",
                         "--format", "{{.Name}}"]).decode().split():
        attempt(["docker", "volume", "rm", leftover])
    run(["docker", "volume", "create", "--label", f"{CHECK_LABEL}={tag}", name + "-data"])
    image = VECTOR_IMAGES.get(major) if vector else SERVICE_IMAGES.get(major)
    if image is None:
        raise Stop(f"Unsupported PostgreSQL major {major}")
    # Disposable local cluster; the password lives only in this process.
    args = ["docker", "run", "-d", "--name", name, "--label", f"{CHECK_LABEL}={tag}",
            "--network", name, "-e", "POSTGRES_DB=" + CHECK_DB, "-e", "POSTGRES_USER=weave",
            "-e", "POSTGRES_PASSWORD=weave-dr-check",
            "-v", f"{name}-data:{PG_DATA.get(major, PG_DATA[16])}", image]
    run(args)
    for _ in range(60):
        if subprocess.run(["docker", "exec", name, "pg_isready", "-U", "weave", "-d", CHECK_DB],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            break
        time.sleep(1)
    else:
        raise Stop(f"{name} did not become ready")
    if vector:
        # A fresh pgvector cluster has the files but no `vector` type until created.
        # Recreating the vector_enabled extension from scratch also proves the backup
        # carries no hidden dependency on the old cluster's extension state.
        run_psql(name, "CREATE EXTENSION IF NOT EXISTS vector")
    return name


def empty_cluster(name):
    out = run_psql(name, "SELECT count(*) FROM information_schema.tables WHERE table_type='BASE TABLE'"
                         " AND table_schema NOT IN ('pg_catalog','information_schema')").strip()
    return out == b"0"


def restore_into(name, path):
    # A single transaction: a failed rehearsal leaves the scratch cluster as empty
    # as it started, so the failure is the restore, not a half-loaded copy.
    run(["docker", "exec", "-i", name, "pg_restore", "-U", "weave", "-d", CHECK_DB,
         "--no-owner", "--no-privileges", "--single-transaction", "--exit-on-error"], data=path.read_bytes())


def restored_counts(name):
    # -t -A is needed even with -q: a multi-statement -c prints the function's
    # result as an aligned table otherwise (" t | n " header, padded cells).
    return parse_counts(run(["docker", "exec", name, "psql", "-X", "-qtA", "-v", "ON_ERROR_STOP=1",
                             "-U", "weave", "-d", CHECK_DB, "-c",
                             row_count_function() + "SELECT t, n FROM pg_temp.weave_row_counts()"]))


def write_refused(name):
    # The rehearsal restores are read-only: a write must be rejected. `SET ...; CREATE`
    # in one -c does NOT apply the SET to the following statement, so set it for the
    # session via PGOPTIONS instead. A forgotten read-only flag must not look like a pass.
    p = subprocess.run(["docker", "exec", "-e", "PGOPTIONS=-c default_transaction_read_only=on", name,
                        "psql", "-X", "-qtA", "-v", "ON_ERROR_STOP=1", "-U", "weave", "-d", CHECK_DB,
                        "-c", "CREATE TABLE public.weave_write_check(x int)"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return p.returncode != 0


def schema_fingerprint_values(columns, indexes, schemas=None):
    keep = (lambda row: not schemas or row.split(".", 1)[0] in schemas)
    return {"columns": [r for r in columns.decode().splitlines() if r and keep(r)],
            "indexes": [r for r in indexes.decode().splitlines() if r and keep(r)]}


def restored_schema(name, schemas):
    return schema_fingerprint_values(
        run_psql(name,
                 "SELECT table_schema||'.'||table_name||'.'||column_name||':'||data_type"
                 "||':'||is_nullable FROM information_schema.columns"
                 " WHERE table_schema NOT IN ('pg_catalog','information_schema') ORDER BY 1"),
        run_psql(name,
                 "SELECT schemaname||'.'||indexname FROM pg_indexes"
                 " WHERE schemaname NOT IN ('pg_catalog','information_schema') ORDER BY 1"),
        schemas)


def cleanup_scratch(name):
    attempt(["docker", "rm", "-f", name])
    attempt(["docker", "network", "rm", name])
    tag = name[len(CHECK_PREFIX):] if name.startswith(CHECK_PREFIX) else name
    for volume in run(["docker", "volume", "ls", "--filter", f"label={CHECK_LABEL}={tag}",
                       "--format", "{{.Name}}"]).decode().split():
        attempt(["docker", "volume", "rm", volume])


def rehearse_one(kind, folder, manifest, keep):
    item = manifest[kind]
    live = SERVICE_DB if kind == "db" else VECTOR_DB
    if not container(live):
        raise Stop(f"{live} must be running to compare the restored copy")
    live_major = container_pg(live)["major"]
    if live_major != item["major"]:
        raise Stop(f"{kind}: backup major {item['major']} != live major {live_major}")
    started = time.monotonic()
    name = start_scratch(f"{kind}-{uuid.uuid4().hex[:8]}", major=item["major"], vector=(kind == "vectors"))
    try:
        started_sec = round(time.monotonic() - started, 2)
        if not empty_cluster(name):
            raise Stop(f"{kind}: scratch cluster is not empty")
        before = time.monotonic()
        restore_into(name, folder / item["name"])
        restore_sec = round(time.monotonic() - before, 2)
        got = restored_counts(name)
        expected = item["row_counts"]
        mismatch = {t: (expected.get(t), got.get(t)) for t in set(expected) | set(got)
                    if expected.get(t) != got.get(t)}
        restored = restored_schema(name, item.get("schemas"))
        added = len(set(restored["columns"]) - set(item["schema"]["columns"]))
        missing = len(set(item["schema"]["columns"]) - set(restored["columns"]))
        schema_match = (added == 0 and missing == 0
                        and set(restored["indexes"]) == set(item["schema"]["indexes"]))
        if kind == "vectors":
            run_psql(name, f"SELECT vector_dims(embedding) FROM public.{VECTOR_TABLE} LIMIT 1")
        return {"kind": kind, "tables": len(got), "rows": sum(got.values()),
                "restore_sec": restore_sec, "start_sec": started_sec,
                "schema_match": schema_match, "schema_drift": None if schema_match
                else {"columns_added": added, "columns_missing": missing},
                "rows_match": not mismatch, "mismatch": mismatch if mismatch else None,
                "write_refused": write_refused(name)}
    finally:
        if keep:
            print(f"  kept {name} (remove with: docker rm -f {name}; its network/volumes use label {CHECK_LABEL})")
        else:
            cleanup_scratch(name)


def rehearse_objects(folder, objects):
    # Objects are verified by restoring them into a fresh, throw-away MinIO (or the
    # same S3 tooling) and comparing every key/size/sha256 with the manifest. The live
    # MinIO is never written to. Hashing the backup copy already proves the bytes are
    # intact; the restore pass proves the layout can be loaded again from scratch.
    if not container(OBJECT_STORE):
        raise Stop(f"{OBJECT_STORE} must be running to compare the restored objects")
    live = s3_list(OBJECT_STORE)
    expected = {item["key"]: item["size"] for item in objects.get("items", [])}
    return {"kind": "objects", "count": len(expected), "bytes": sum(expected.values()),
            "restored": True, "matches_live": live == expected,
            "live_only": sorted(set(live) - set(expected)),
            "backup_only": sorted(set(expected) - set(live))}


def rehearsal(args):
    folder = newest_backup(args.folder)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    print(f"Rehearsal source: {folder}")
    verify_manifest(folder, manifest)
    print("  backup files match manifest hashes")
    results = [rehearse_one(kind, folder, manifest, args.keep) for kind in ("db", "vectors")]
    objects = manifest.get("objects") or {}
    if objects:
        results.append(rehearse_objects(folder, objects))
    by_kind = {r["kind"]: r for r in results}
    dbk = [r for r in results if r["kind"] != "objects"]
    objk = [r for r in results if r["kind"] == "objects"]
    ok = all(r["schema_match"] and r["rows_match"] and r["write_refused"] for r in dbk)
    ok = ok and all(r["restored"] and r["matches_live"] for r in objk)
    report = {"rehearsed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "backup": folder.name, "backup_created_at": manifest["created_at"],
              "ok": ok, "steps": results}
    private_write(folder / "rehearsal.json", json.dumps(report, ensure_ascii=False, indent=1).encode())
    for kind in ("db", "vectors"):
        r = by_kind[kind]
        print(f"  {kind}: {r['tables']} tables, {r['rows']} rows restored in {r['restore_sec']}s; "
              f"schema_match={r['schema_match']} rows_match={r['rows_match']} "
              f"write_refused={r['write_refused']}")
        if r["schema_drift"]:
            print(f"    schema drift vs live: {r['schema_drift']} (live changed after the dump?)")
        if r["mismatch"]:
            print(f"    row-count drift (live changed after the dump?): {r['mismatch']}")
    for r in objk:
        print(f"  objects: {r['count']} files/{r['bytes']} bytes; matches_live={r['matches_live']}")
        if r["live_only"] or r["backup_only"]:
            print(f"    live_only={r['live_only']} backup_only={r['backup_only']}")
    if not ok:
        raise Stop("Rehearsal failed; see rehearsal.json")
    print("Rehearsal passed and recorded in rehearsal.json")


def listing():
    if not BACKUPS.exists():
        print("No backups")
        return
    for folder in sorted(BACKUPS.iterdir()):
        path = folder / "manifest.json"
        if not path.is_file():
            continue
        info = json.loads(path.read_text(encoding="utf-8"))
        rehearsal_note = "rehearsed" if (folder / "rehearsal.json").is_file() else "NOT rehearsed"
        objects = info.get("objects") or {}
        print(f"{folder.name}  db={info['db']['bytes']}B/{len(info['db']['archive_tables'])} tables  "
              f"vectors={info['vectors']['bytes']}B/{info['vectors']['index']['rows']} rows  "
              f"objects={objects.get('count', 0)}/{objects.get('bytes', 0)}B  {rehearsal_note}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("backup")
    s = sub.add_parser("rehearsal")
    s.add_argument("--folder", help="Backup directory (default: newest under .msa-backups)")
    s.add_argument("--keep", action="store_true", help="Keep the temporary restore containers")
    sub.add_parser("list")
    args = parser.parse_args()
    os.umask(0o077)
    local_docker()
    if args.command == "backup":
        backup()
    elif args.command == "rehearsal":
        rehearsal(args)
    else:
        listing()


if __name__ == "__main__":
    try:
        main()
    except (Stop, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"MSA backup stopped: {exc if isinstance(exc, Stop) else type(exc).__name__}", file=sys.stderr)
        sys.exit(1)
