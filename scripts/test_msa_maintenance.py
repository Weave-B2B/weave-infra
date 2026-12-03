"""Offline tests: python3 -m unittest discover -s scripts -p 'test_msa_maintenance.py'."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("maintenance", Path(__file__).with_name("msa-maintenance.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.raw = """AI_LLM_PROVIDER=openai
AI_LLM_MODEL=example-openai
AI_EMBED_PROVIDER=openai
AI_EMBED_MODEL=text-embedding-3-small
AI_PDF_TRANSCRIBE_PROVIDER=openai
AI_PDF_TRANSCRIBE_MODEL=example-vision
AI_BEDROCK_LLM_MODEL=example-bedrock
LLM_API_KEY=offline-placeholder
AWS_ACCESS_KEY_ID=offline-placeholder
AWS_SECRET_ACCESS_KEY=offline-placeholder
MAIL_PASSWORD='password with spaces # dollar $'
GMAIL_TOKEN_KEY_BASE64=offline-placeholder
POSTGRES_PASSWORD=do-not-change
"""

    def test_preserve_unrelated_and_credentials_across_switch(self):
        bedrock = m.config_for(self.raw, "bedrock", prompt=False)
        self.assertEqual(m.env_values(bedrock)["AI_LLM_MODEL"], "example-bedrock")
        self.assertEqual(m.env_values(bedrock)["AI_EMBED_MODEL"], "amazon.titan-embed-text-v2:0")
        self.assertEqual(m.env_values(bedrock)["AI_OPENAI_LLM_MODEL"], "example-openai")
        self.assertIn("POSTGRES_PASSWORD=do-not-change", bedrock)
        self.assertEqual(m.env_values(bedrock)["MAIL_PASSWORD"], "password with spaces # dollar $")
        restored = m.env_values(m.config_for(bedrock, "openai", prompt=False))
        self.assertEqual(restored["AI_LLM_MODEL"], "example-openai")
        self.assertEqual(restored["AI_PDF_TRANSCRIBE_MODEL"], "example-vision")
        self.assertEqual(restored["AWS_SECRET_ACCESS_KEY"], "offline-placeholder")

    def test_embedding_only_preserves_llm(self):
        selected = m.env_values(m.config_for(self.raw, "bedrock", prompt=False, embedding_only=True))
        self.assertEqual(selected["AI_LLM_PROVIDER"], "openai")
        self.assertEqual(selected["AI_LLM_MODEL"], "example-openai")
        self.assertEqual(selected["AI_EMBED_PROVIDER"], "bedrock")

    def test_conflicting_duplicate_rejected(self):
        with self.assertRaises(m.Stop):
            m.env_values("LLM_API_KEY=first\nLLM_API_KEY=second\n")

    def test_unsafe_literal_rejected(self):
        with self.assertRaises(m.Stop):
            m.literal("MAIL_PASSWORD", "a'b")

    def test_missing_credentials_no_external_calls(self):
        with self.assertRaises(m.Stop):
            m.config_for("AI_LLM_PROVIDER=openai\n", "openai", prompt=False)

    def test_update_removes_duplicate_keys_only(self):
        result = m.updated("LLM_API_KEY=\nLLM_API_KEY=old\n# retain\nOTHER=1\n", {"LLM_API_KEY": "new"})
        self.assertEqual(result.count("LLM_API_KEY="), 1)
        self.assertIn("# retain\nOTHER=1", result)

    def test_merged_env_preserves_smtp_gmail_aws_and_prefers_msa(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            env_file = tmp / ".env.msa"
            old_env = tmp / ".env"
            (tmp / ".env.msa.example").write_text("# template\n")
            old_env.write_text("MAIL_HOST=smtp.old\nMAIL_USERNAME=old@x\nGMAIL_TOKEN_KEY_BASE64=oldkey==\n")
            env_file.write_text("MAIL_HOST=smtp.msa\nGMAIL_CLIENT_ID=gid\nAWS_ACCESS_KEY_ID=AKIA123\nAWS_SECRET_ACCESS_KEY=sec\n")
            with patch.object(m, "ROOT", tmp), patch.object(m, "ENV", env_file), patch.object(m, "OLD_ENV", old_env):
                vals = m.env_values(m.merged_env())
                self.assertEqual(vals["MAIL_HOST"], "smtp.msa")
                self.assertEqual(vals["MAIL_USERNAME"], "old@x")
                self.assertEqual(vals["GMAIL_CLIENT_ID"], "gid")
                self.assertEqual(vals["GMAIL_TOKEN_KEY_BASE64"], "oldkey==")
                self.assertEqual(vals["AWS_ACCESS_KEY_ID"], "AKIA123")

    def test_change_model_rollback_on_recreate_failure(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            env_file = tmp / ".env.msa"
            backups = tmp / ".local-backups" / "b1"
            backups.mkdir(parents=True)
            env_file.write_text(self.raw)
            calls = []

            def fake_recreate():
                calls.append(env_file.read_text())
                if len(calls) == 1:
                    raise m.Stop("simulated health failure")

            with patch.object(m, "ROOT", tmp), patch.object(m, "ENV", env_file), \
                 patch.object(m, "backup_dir", return_value=backups), \
                 patch.object(m, "container", return_value="weave-msa-ai-agent"), \
                 patch.object(m, "queue_idle"), patch.object(m, "dc"), \
                 patch.object(m, "backfill"), patch.object(m, "recreate_ai", side_effect=fake_recreate):
                with self.assertRaises(m.Stop):
                    m.change_model("bedrock", yes=True)
            self.assertEqual(len(calls), 2)
            self.assertEqual(m.env_values(calls[0])["AI_LLM_PROVIDER"], "bedrock")
            self.assertEqual(env_file.read_text(), self.raw)

    def test_restore_public_filters_session_and_preserves_copy_payload(self):
        with tempfile.TemporaryDirectory() as td:
            dump = Path(td) / "dump.sql"
            dump.write_bytes(
                b"SET transaction_timeout = 0;\nCREATE SCHEMA public;\n"
                b"CREATE TABLE public.t (x text);\nCOPY public.t (x) FROM stdin;\n"
                b"SET transaction_timeout = 0;\n\\.\n"
            )
            captured = []
            with patch.object(m, "run", side_effect=lambda args, **kw: captured.append(kw["data"])):
                m.restore_public(dump, "weave", "weave")
            out = captured[0].decode()
            self.assertTrue(out.startswith("CREATE TABLE public.t"))
            self.assertIn("COPY public.t (x) FROM stdin;\nSET transaction_timeout = 0;\n", out)

    def test_backfill_missing_module_gives_actionable_error(self):
        with patch.object(m, "run", side_effect=m.Stop("docker operation failed")):
            with self.assertRaises(m.Stop) as ctx:
                m.ensure_ai_backfill_module()
            self.assertIn("build ai-agent", str(ctx.exception))

    def test_aws_profile_export_failure_gives_login_guidance(self):
        with patch.object(m, "run", side_effect=m.Stop("aws operation failed")):
            with self.assertRaises(m.Stop) as ctx:
                m.config_for("AI_BEDROCK_LLM_MODEL=apac.amazon.nova-micro-v1:0\n",
                             "bedrock", prompt=False, aws_profile="myprof")
            self.assertIn("aws login --profile myprof", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
