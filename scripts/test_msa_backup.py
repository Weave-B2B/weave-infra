"""Offline tests for local backup/rehearsal helpers.

Run: python3 -m unittest discover -s scripts -p 'test_msa_backup.py'
No Docker, no network and no real .env.msa is used.
"""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("backup", Path(__file__).with_name("msa-backup.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class EnvEmbeddingTests(unittest.TestCase):
    def test_extracts_only_embedding_keys_and_ignores_comments(self):
        raw = (
            "LLM_API_KEY=secret\n"
            "EMBED_PROVIDER='openai'   # quoted\n"
            "EMBED_MODEL=text-embedding-3-small\n"
            "EMBED_DIM=1024\n"
            "EMBED_BASE_URL=https://api.openai.com/v1  # trailing comment\n"
        )
        with tempfile.TemporaryDirectory() as td:
            env = Path(td) / ".env.msa"
            env.write_text(raw)
            with patch.object(m, "ENV", env):
                values = m.env_embedding()
        self.assertEqual(values, {
            "EMBED_PROVIDER": "openai",
            "EMBED_MODEL": "text-embedding-3-small",
            "EMBED_DIM": "1024",
            "EMBED_BASE_URL": "https://api.openai.com/v1",
        })

    def test_rejects_non_integer_dim(self):
        with tempfile.TemporaryDirectory() as td:
            env = Path(td) / ".env.msa"
            env.write_text("EMBED_DIM=1024x\n")
            with patch.object(m, "ENV", env):
                with self.assertRaises(m.Stop):
                    m.env_embedding()

    def test_missing_keys_are_empty_not_errors(self):
        with tempfile.TemporaryDirectory() as td:
            env = Path(td) / ".env.msa"
            env.write_text("POSTGRES_DB=weave\n")
            with patch.object(m, "ENV", env):
                self.assertEqual(m.env_embedding(), {})


class ManifestTests(unittest.TestCase):
    def _backup(self, folder):
        (folder / "database.dump").write_bytes(b"db")
        (folder / "vectors.dump").write_bytes(b"vec")
        (folder / "env.msa.before").write_bytes(b"SECRET=1\n")
        manifest = {
            "created_at": "2026-12-14T00:00:00Z",
            "db": {"name": "database.dump", "bytes": 2, "sha256": m.digest(folder / "database.dump")},
            "vectors": {"name": "vectors.dump", "bytes": 3, "sha256": m.digest(folder / "vectors.dump")},
            "env": {"name": "env.msa.before", "bytes": 9,
                    "sha256": m.secret_digest((folder / "env.msa.before").read_bytes())},
        }
        (folder / "manifest.json").write_text(json.dumps(manifest))
        return manifest

    def test_verify_accepts_intact_backup(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            manifest = self._backup(folder)
            self.assertTrue(m.verify_manifest(folder, manifest))

    def test_verify_detects_changed_dump(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            manifest = self._backup(folder)
            (folder / "database.dump").write_bytes(b"tampered")
            with self.assertRaises(m.Stop):
                m.verify_manifest(folder, manifest)

    def test_verify_detects_changed_env_copy(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            manifest = self._backup(folder)
            (folder / "env.msa.before").write_bytes(b"SECRET=2\n")
            with self.assertRaises(m.Stop):
                m.verify_manifest(folder, manifest)

    def test_env_digest_is_keyed_not_plain_sha(self):
        data = b"SECRET=1\n"
        import hashlib
        self.assertNotEqual(m.secret_digest(data), hashlib.sha256(data).hexdigest())


class ListingTests(unittest.TestCase):
    def test_newest_backup_requires_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "20260101-000000-abc").mkdir()
            with patch.object(m, "BACKUPS", root):
                with self.assertRaises(m.Stop):
                    m.newest_backup()
            good = root / "20260102-000000-def"
            good.mkdir()
            (good / "manifest.json").write_text("{}")
            with patch.object(m, "BACKUPS", root):
                self.assertEqual(m.newest_backup(), good)

    def test_explicit_folder_must_have_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(m.Stop):
                m.newest_backup(td)


class ArchiveParseTests(unittest.TestCase):
    def test_parse_archive_keeps_table_entries_only(self):
        listing = (
            ";\n"
            "2; 2615 16389 SCHEMA - public weave\n"
            "3; 1259 16392 TABLE public document weave\n"
            "4; 1259 16394 TABLE DATA public document weave\n"
            "5; 1259 16395 TABLE project document_chunk weave\n"
            "6; 0 16398 TABLE DATA project document_chunk weave\n"
        )
        self.assertEqual(m._parse_archive(listing), ["project document_chunk", "public document"])

    def test_archive_tables_streams_archive_into_pg_restore(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "d.dump"
            path.write_bytes(b"x")
            with patch.object(m, "run", return_value=b"3; 1259 16392 TABLE public document weave\n") as runner:
                self.assertEqual(m.archive_tables(path, 18), ["public document"])
            # The listing image must match the dump's server major (PG18 writes 1.16).
            self.assertIn(m.VECTOR_IMAGES[18], runner.call_args[0][0])

    def test_archive_tables_default_image_for_pg16(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "d.dump"
            path.write_bytes(b"x")
            with patch.object(m, "run", return_value=b"3; 1259 16392 TABLE public a weave\n") as runner:
                m.archive_tables(path, 16)
            self.assertIn(m.PG_IMAGE, runner.call_args[0][0])


class ScriptContractTests(unittest.TestCase):
    """Regressions for failures found during the first real rehearsal (2026-12-14)."""

    def test_psql_calls_use_non_aligned_output(self):
        # `-qAt` prints multi-statement -c output as an aligned table, which broke
        # int() parsing; `-qtA` keeps it machine-readable.
        src = Path(__file__).with_name("msa-backup.py").read_text()
        self.assertNotIn('"-qAt"', src)
        self.assertNotIn('"qAt"', src)

    def test_every_psql_query_is_terminated(self):
        # A single -c without ';' drops to aligned output even with -q.
        import inspect
        for fn in (m.psql, m.run_psql):
            source = inspect.getsource(fn)
            self.assertIn('sql.rstrip() + ";"', source)

    def test_write_block_uses_pgoptions_not_inline_set(self):
        # `SET ...; CREATE ...` in one -c does not apply the SET to the CREATE.
        import inspect
        source = inspect.getsource(m.write_refused)
        self.assertIn("PGOPTIONS", source)
        self.assertNotIn("SET default_transaction_read_only=on; CREATE", source)

    def test_sidecar_images_follow_server_major(self):
        # pg18 dumps (archive 1.16) cannot be listed/restored by a pg16 image.
        self.assertEqual(m.VECTOR_IMAGES[18], "pgvector/pgvector:0.8.7-pg18")
        self.assertEqual(m.PG_DATA[18], "/var/lib/postgresql")
        self.assertEqual(m.PG_DATA[16], "/var/lib/postgresql/data")
        # The service DB dump carries CREATE EXTENSION vector, so its scratch copy
        # must also use a pgvector image.
        self.assertTrue(m.SERVICE_IMAGES[16].startswith("pgvector/"))

    def test_schema_snapshot_respects_excluded_public(self):
        schemas = ["identity", "project"]
        columns = b"identity.company.c1:text:NO\npublic.mail.c2:text:YES\n"
        indexes = b"project.document_chunk_text_fts\npublic.idx\n"
        kept = m.schema_fingerprint_values(columns, indexes, schemas)
        self.assertEqual(kept["columns"], ["identity.company.c1:text:NO"])
        self.assertEqual(kept["indexes"], ["project.document_chunk_text_fts"])


class WritePermissionsTests(unittest.TestCase):
    def test_private_write_is_owner_only(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sub" / "secret.txt"
            m.private_write(path, b"data")
            self.assertEqual(path.read_bytes(), b"data")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
