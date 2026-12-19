"""Offline checks only. Do not print resolved environment values."""
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MailDlpConfigTest(unittest.TestCase):
    def test_dev_overlay(self):
        import yaml
        raw = subprocess.check_output(["kubectl", "kustomize", "k8s/overlays/dev/ai-agent"], cwd=ROOT)
        docs = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(raw)}
        api = docs["Deployment", "weave-ai-agent"]["spec"]["template"]["spec"]
        container = api["containers"][0]
        flags = {e["name"]: e["valueFrom"]["configMapKeyRef"] for e in container["env"]
                 if e["name"].startswith("DLP_")}
        config = docs["ConfigMap", flags["DLP_ENABLED"]["name"]]["data"]
        self.assertIn(config["DLP_ENABLED"], ("true", "false"))
        self.assertNotIn("DLP_PRIVATE_TERMS", config)
        mount = next(v for v in container["volumeMounts"] if v["name"] == "ner-client")
        self.assertEqual(config["DLP_NER_TLS_DIR"], mount["mountPath"])
        self.assertTrue(mount["readOnly"])
        secret = next(v for v in api["volumes"] if v["name"] == "ner-client")["secret"]
        self.assertEqual(secret["secretName"], "zipper-ner-client-api-tls")
        self.assertEqual(secret["defaultMode"], 0o440)
        self.assertEqual(api["securityContext"]["fsGroup"], 2000)
        self.assertEqual({item["key"]: item["path"] for item in secret["items"]},
                         {key: key for key in ("ca.crt", "tls.crt", "tls.key")})
        worker = str(docs["Deployment", "weave-ai-agent-worker"])
        self.assertNotIn("zipper-ner-client-api-tls", worker)
        self.assertNotIn(flags["DLP_ENABLED"]["name"], worker)
        rule = docs["NetworkPolicy", "allow-mail-ner-egress"]["spec"]["egress"][0]
        worker_spec = docs["Deployment", "weave-ai-agent-worker"]["spec"]["template"]["spec"]
        worker_secret = next(v for v in worker_spec["volumes"] if v["name"] == "ner-client")["secret"]
        self.assertEqual(worker_secret["secretName"], "zipper-ner-client-worker-tls")
        self.assertEqual(worker_secret["defaultMode"], 0o440)
        self.assertEqual(worker_spec["securityContext"]["fsGroup"], 2000)
        worker_mount = next(v for v in worker_spec["containers"][0]["volumeMounts"] if v["name"] == "ner-client")
        self.assertEqual(worker_mount, mount)
        policy = docs["NetworkPolicy", "allow-worker-ner-egress"]["spec"]
        self.assertEqual(policy["podSelector"], {"matchLabels": {"app.kubernetes.io/name": "weave-ai-agent-worker"}})
        self.assertEqual(policy["egress"], [rule])
        for pod in (api, worker_spec):
            sources = pod["containers"][0]["envFrom"]
            name = next(e["configMapRef"]["name"] for e in sources if "configMapRef" in e)
            data = docs["ConfigMap", name]["data"]
            self.assertRegex(data["DLP_PILOT_SHA256"], "^[0-9a-f]{64}$")
            self.assertNotIn("DLP_PRIVATE_TERMS", data)
            for purpose in ("AGENT1", "AGENT2", "AGENT3", "EMBEDDING", "PDF"):
                self.assertIn(data[f"DLP_{purpose}_ENABLED"], ("true", "false"))
                self.assertNotIn(f"DLP_{purpose}_PROJECTS", data)
            if data["DLP_AGENT2_ENABLED"] == "true" or data["DLP_PDF_ENABLED"] == "true":
                self.assertEqual(data["DLP_EMBEDDING_ENABLED"], "true")
        self.assertEqual(len(rule["to"]), 1)
        self.assertEqual(rule["to"][0]["podSelector"]["matchLabels"],
                         {"app.kubernetes.io/name": "zipper-ner"})
        self.assertEqual(rule["ports"], [{"protocol": "TCP", "port": 8080}])
        self.assertEqual(rule["to"][0]["namespaceSelector"]["matchLabels"],
                         {"kubernetes.io/metadata.name": "weave-dev-ner"})


if __name__ == "__main__":
    unittest.main()
