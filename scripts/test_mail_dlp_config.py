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
        self.assertEqual(len(rule["to"]), 1)
        self.assertEqual(rule["to"][0]["podSelector"]["matchLabels"],
                         {"app.kubernetes.io/name": "zipper-ner"})
        self.assertEqual(rule["ports"], [{"protocol": "TCP", "port": 8080}])
        self.assertEqual(rule["to"][0]["namespaceSelector"]["matchLabels"],
                         {"kubernetes.io/metadata.name": "weave-dev-ner"})


if __name__ == "__main__":
    unittest.main()
