"""#33 real Workbench window. Synthetic user data and stubbed native file choosers only."""

import gc
import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desktop
import handoff33


def select(ui, mid, first=False):
    ui.row(ui.app.modes, mid)
    ui.click("mode_info")
    assert ui.modal("mode_details")
    if first:
        ui.snap("entry")
    ui.click("ppm_export")
    assert ui.modal("ppm")
    panel = ui.scope()
    ui.wait(lambda: panel.done)
    assert panel.preview.selected == (mid,) and panel.accept.instate(["disabled"])
    return panel


def choose(ui, panel, listing):
    with patch("tkinter.filedialog.askopenfilename", return_value=str(listing)):
        ui.click("pick_catalog")
    ui.wait(lambda: panel.done)
    assert panel.catalog and not ui.app.error


def rename(ui, panel):
    ui.click("rename_public")
    ui.fill("public_name", "同名")
    ui.confirm("ppm_name")
    ui.wait(lambda: panel.done)


def publish(ui, target, expected):
    with patch("tkinter.filedialog.asksaveasfilename", return_value=str(target)):
        ui.confirm("ppm_preview")
    assert ui.modal("ppm_saved")
    assert expected == target.read_bytes()
    receipt = ui.scope().contents.get("1.0", "end")
    assert handoff33.sha(expected) in receipt
    ui.click("ok")


def run(folder, fixtures):
    from test_exchange33 import A, B, Fixture, key, snapshot
    from test_plan33 import PROJECT

    def plan(stem):
        return (fixtures / "plans" / (stem + ".json")).read_bytes()

    folder.mkdir()
    x = Fixture()
    ui = None
    try:
        listing = fixtures / "catalog" / "lines.json"
        assert listing.read_bytes() == x.listing.read_bytes()
        ui = desktop.Driver(x.folder, folder)
        with patch("exchange_store.new_id", return_value=PROJECT):
            panel = select(ui, A, first=True)
        initial = snapshot(x.root)
        rename(ui, panel)
        ui.row(panel.modes, B)
        ui.wait(lambda: panel.done)
        assert panel.preview.selected == (A, B)
        rename(ui, panel)
        choose(ui, panel, listing)
        assert set(panel.preview.missing) == {x.lc, x.home}
        assert all(panel.remote[k]["kind"] == "VLESS" for k in panel.options["VLESS"])
        ui.row(panel.lines, x.lc)
        ui.choose("map_choice", panel.options["VLESS"].index(key(1)) + 1)
        ui.wait(lambda: panel.done)
        assert panel.preview.missing == (x.home,) and panel.accept.instate(["disabled"])
        assert panel.lines.selection() == (x.home,)
        ui.snap("mapping")
        ui.choose("map_choice", panel.options["VLESS"].index(key(4)) + 1)
        ui.wait(lambda: panel.done)
        assert panel.preview.blob == plan("01-original"), panel.preview.issues
        ui.snap("ready")
        ui.click("ok")
        assert ui.modal("ppm_preview")
        ui.snap("preview")
        ui.click("ppm_source")
        assert ui.modal("ppm_source")
        assert panel.preview.checksum in ui.scope().contents.get("1.0", "end")
        ui.click("ok")
        ui.click("ppm_rules")
        assert ui.modal("ppm_rules")
        text = ui.scope().contents.get("1.0", "end")
        assert text.count("full:example.org") == 2
        ui.snap("rules")
        ui.click("ok")
        with patch("tkinter.filedialog.asksaveasfilename", return_value=""):
            ui.confirm("ppm_preview")
        assert ui.modal("ppm_preview") and snapshot(x.root) == initial
        publish(ui, x.root / "original.json", plan("01-original"))
        assert all(snapshot(x.root)[k] == v for k, v in initial.items())
        ui.app.close()
        ui = panel = None
        gc.collect()

        x.update()
        ui = desktop.Driver(x.folder, folder)
        panel = select(ui, A)
        choose(ui, panel, listing)
        assert panel.preview.blob == plan("02-update-A")
        assert all(row.status == "已确认" for row in panel.preview.lines.values())
        ui.snap("only-A")
        ui.click("ok")
        publish(ui, x.root / "A.json", plan("02-update-A"))
        ui.app.close()
        ui = panel = None
        gc.collect()

        x.daily()
        ui = desktop.Driver(x.folder, folder)
        panel = select(ui, A)
        choose(ui, panel, listing)
        assert panel.accept.instate(["disabled"]) and len(panel.preview.issues) == 6
        assert not panel.preview.blob
        ui.click("ppm_issues")
        assert ui.modal("ppm_reasons")
        ui.snap("refused")
        ui.click("ok")
        ui.click("cancel")
        assert (x.root / "original.json").read_bytes() == plan("01-original")
        assert (x.root / "A.json").read_bytes() == plan("02-update-A")
    finally:
        if ui:
            ui.app.close()
        assert x.case.doCleanups()
        gc.collect()

    proof = dict(
        original=handoff33.sha(plan("01-original")),
        updateA=handoff33.sha(plan("02-update-A")),
        catalog=handoff33.sha(listing.read_bytes()),
        originalReceipt=True,
        updateReceipt=True,
        cancelUnchanged=True,
        reopenedConfirmedLines=2,
        unsupportedRows=6,
    )
    (folder / "ui.json").write_bytes(handoff33.emit(proof))
    print(
        "export33 real buttons, A/B then A only, same bytes after reopen, cancellation and daily refusal"
    )
    print("export33", json.dumps(proof, sort_keys=True))


if __name__ == "__main__":
    handoff33.configure()
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
