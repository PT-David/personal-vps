"""Verify the second stage test fixture. The reviewed P3D.4.3 archive remains a read-only input."""

import hashlib
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "client"
TRIAL = "8.7"
FILES = """start.cmd README.md guide.html faq.html test_home.py test_layout.py test_publication.py API.md common.py nodes.py hy2_core.py test_core22.py
PPM.md ppm_plan.py exchange.py exchange_store.py exchange_ui.py
test_plan33.py test_exchange33.py test_exchange_ui33.py test_ledger33.py
TUN.md native_tun.py artifacts.py variants.py variant_ui.py test_variants27.py test_save30.py single_core.py test_single32.py
network_state.py sampling.py test_sampling36.py test_handover36.py test_network36.py
inbounds.py inbound_check.py inbound_ui.py test_inbound23.py compose.py policy.py
publish.py sources.py gui.py widgets.py toolbar.py node_jobs.py test_performance26.py images/tools.png setup_ui.py rules_ui.py editor.py
history.py archive_ui.py removal.py test_removal.py test_archive_scope.py verification_ui.py test_history.py test_validation.py
probes.py probe_ui.py source_ui.py test_sources19.py test_receivers19.py test_verification19.py
egress.py egress_ui.py test_combo18.py test_multi18.py test_preview18.py
books.py migration.py workbench_ui.py test_workbench.py
grants.py faq_ui.py test_archive_list.py test_grants.py test_activity.py test_positions.py test_widgets.py test_faq.py
result_ui.py test_result_ui.py matcher.py impact_ui.py comparison.py compare_ui.py test_matcher.py test_compare.py test_preview.py test_impact.py
test_modes.py test_editor.py verify_windows.py example-rules.json""".split()
SHOTS = """01-groups 02-import 03-presets 04-import-guide 05-bind 06-rules
07-filter 08-confirm 09-publish 10-reload 11-clipboard
12-history 13-ordinary 14-other 15-compared 16-result 17-expired
18-rule-diagnosis 19-rule-repair 20-cleanup-stop 21-cleanup-retry""".split()
MEMBERS = sorted(FILES + ["images/" + s + ".png" for s in SHOTS])


def source(name):
    path = SOURCE / name
    assert not path.is_symlink() and path.resolve().is_relative_to(SOURCE)
    data = path.read_bytes()
    if name.endswith(".png"):
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        return data
    data = data.replace(b"\r\n", b"\n")
    if name == "start.cmd":
        assert data.isascii()
        return data.replace(b"\n", b"\r\n")
    data.decode("utf8")
    return data


def build(path):
    with zipfile.ZipFile(path, "x") as z:
        for name in MEMBERS:
            info = zipfile.ZipInfo(name, (2026, 12, 27, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100600 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, source(name))


def check(path):
    with zipfile.ZipFile(path) as z:
        assert z.namelist() == MEMBERS and z.testzip() is None
        for name in MEMBERS:
            assert z.read(name) == source(name), name
        guide = z.read("guide.html").decode("utf8")
        for pic in SHOTS:
            assert "images/" + pic + ".png" in guide, pic
    print(
        "confirmed ZIP",
        len(MEMBERS),
        "members, CRC and source match",
        hashlib.sha256(path.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        fixture = Path(scratch) / "stage2-test.zip"
        build(fixture)
        check(fixture)
        trial = SOURCE / "trials" / f"Workbench-r{TRIAL}.zip"
        check(trial)
        if sys.argv[1:]:
            assert len(sys.argv) == 3 and sys.argv[1] == "--extract-test"
            target = Path(sys.argv[2])
            target.mkdir(exist_ok=False)
            with zipfile.ZipFile(trial) as z:
                z.extractall(target)
