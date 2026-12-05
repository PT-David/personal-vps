from contextlib import closing
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backup import create_backup, restore_backup
from monitor_archive import ensure_monitor_report
from storage import Store


class MonitorArchiveTests(unittest.TestCase):
    def test_retry_archives_same_data_and_backups_restore_report(self):
        with TemporaryDirectory(prefix="NetLab monitor archive ") as folder:
            store = Store(Path(folder) / "数据")
            identifier = "a" * 32
            start = "2026-10-02T08:05:00.000+00:00"
            end = "2026-10-02T08:10:00.000+00:00"
            summary = {"active_attempts": 10, "active_ok": 10, "valid_windows": 80}
            session = {"id": identifier, "status": "complete", "started_utc": start, "ended_utc": end,
                       "ingress": "http_connect", "settings": {"name": "合成 </script> 线路"},
                       "environment": {"tun": "off", "network_name": "合成网络"}}
            data = {"selected": session, "summary": summary,
                    "window": {"start_utc": start, "end_utc": end},
                    "points": [{"kind": "active", "utc": end, "status": "ok", "reason": "</script>"}],
                    "events": []}
            monitor = SimpleNamespace(store=store, session=lambda _: session,
                                      status=lambda *args, **kwargs: data)
            with closing(store.connect()) as connection, connection:
                connection.execute("INSERT INTO monitor_sessions(id,started_utc,ended_utc,status,context) "
                                   "VALUES(?,?,?,'complete','{}')", (identifier, start, end))
                connection.execute("INSERT INTO monitor_samples(session_id,utc,kind,status,data) "
                                   "VALUES(?,?,'active','ok','{}')", (identifier, end))

            obstructed = store.root / "reports"
            obstructed.write_text("fixture", encoding="utf-8")
            self.assertEqual(ensure_monitor_report(monitor, identifier), {"status": "failed"})
            with closing(store.connect()) as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM monitor_samples").fetchone()[0], 1)
            obstructed.unlink()

            report = ensure_monitor_report(monitor, identifier)
            self.assertEqual(report["status"], "ready")
            self.assertRegex(report["path"], r"reports/monitor/\d{4}-\d{2}-\d{2}/\d{8}_\d{6}_线路_协议未知_HTTP-CONNECT_TUN关_5m00s_monitor_a{12}\.html")
            document = (store.root / report["path"]).read_text(encoding="utf-8")
            self.assertIn("完整会话报告", document)
            self.assertIn("10 次中 10 次成功", document)
            self.assertIn("合成 &lt;/script&gt; 线路", document)
            self.assertNotIn('"reason":"</script>"', document)
            self.assertEqual(ensure_monitor_report(monitor, identifier), report)

            backup = create_backup(store.root, store.db)
            with ZipFile(backup) as archive:
                self.assertIn(report["path"], archive.namelist())
            restored = restore_backup(backup, store.root.with_name("恢复"))
            self.assertEqual((restored / report["path"]).read_text(encoding="utf-8"), document)
