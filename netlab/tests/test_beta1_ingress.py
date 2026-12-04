import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app_service import Services
from history import condition
from run_context import resolve_ingress
from storage import Store


class IngressSnapshotTests(unittest.TestCase):
    def test_old_defaults_and_one_time_override_do_not_relabel_history(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            profile = store.save_profile(
                {"name": "Mixed 示例", "protocol": "hysteria2", "port": 10808, "proxy_mode": "mixed",
                 "device_id": "d", "line_id": "l", "node_id": "n"}, None
            )
            env = {"network_id": "net", "tun": "on"}
            service = Services(store, "test", None)
            first = service.prepare_quick({})[0]
            http = service.prepare_quick({"ingress": "http_connect"})[0]
            self.assertEqual(first["run_ingress"], "socks5")
            self.assertEqual(http["run_ingress"], "http_connect")
            self.assertNotIn("ingress", store.latest_profile()["settings"])
            with self.assertRaisesRegex(ValueError, "请选择"):
                service.prepare_quick({"ingress": "auto"})
            old_id = store.begin_run(profile["revision"], environment=env)[0]
            new_id = store.begin_run(profile["revision"], environment=env, ingress=http["run_ingress"])[0]
            old, new = store.details(old_id), store.details(new_id)
            self.assertEqual(old["details"]["entry_method"], "socks5")
            self.assertEqual(new["details"]["entry_method"], "http_connect")
            self.assertEqual(store.history({"ingress": "socks5"})[0]["id"], old_id)
            self.assertEqual(store.history({"ingress": "http_connect"})[0]["id"], new_id)
            sample = {"target": "https_download", "target_url": "https://local.test/example",
                      "direction": "download", "expected_bytes": 4096, "method": "fixture", "family": "IPv4"}
            self.assertIsNotNone(condition({**old, "sample": sample}))
            self.assertIsNotNone(condition({**new, "sample": sample}))
            self.assertNotEqual(condition({**old, "sample": sample}), condition({**new, "sample": sample}))
            self.assertEqual(resolve_ingress({"proxy_mode": "http"}), "socks5")
            self.assertEqual(resolve_ingress({"ingress": "http_connect"}, "socks5"), "socks5")
