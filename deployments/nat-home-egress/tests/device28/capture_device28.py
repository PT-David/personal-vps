"""Capture the offline viewer only, never the desktop or another application."""

import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


def main(package, out):
    assert sys.flags.isolated and not sys.flags.optimize and not out.exists()
    # Capture the verifier from the extracted, verified ZIP, keeping the screenshot
    # helper in the checked out repository and outside the delivery to reviewers.
    sys.path.insert(0, str(package))
    import desk28 as viewer

    assert Path(viewer.__file__).resolve().parent == package
    out.mkdir()

    def save(root, name):
        p = out / (name + ".png")
        if os.name == "nt":
            import desktop

            for i in range(8):
                root.lift()
                root.update()
                time.sleep(0.15)
                root.update()
                if desktop.print_window(root, p, 3 if i % 2 == 0 else 1):
                    break
            else:
                raise AssertionError("Could not capture the verifier")
        else:
            subprocess.run(["import", "-window", str(root.winfo_id()), str(p)], check=True, timeout=9)
        print("device28 viewer", name, root.winfo_width(), root.winfo_height(), flush=True)

    summary = viewer.status()
    viewer.show(summary, save)
    (out / "offline.json").write_bytes(viewer.check.encode(summary))
    print("device28", len(summary["refused"]), "synthetic refusals, no live network proof")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
