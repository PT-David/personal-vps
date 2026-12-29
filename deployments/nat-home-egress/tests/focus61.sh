#!/usr/bin/env bash
# Run only on Linux from the verified extracted trial, with P3_CORE set.
# Both cursor positions are confined to new Xvfb servers, never the host display.
set -eu
: "${P3_CORE:?Set P3_CORE to the verified Xray executable}"
test -f test_result_ui.py && test -x "$P3_CORE" || exit 1
for wm in none xfwm4; do
  config=$(mktemp -d)
  export HOME=$config XDG_CONFIG_HOME=$config XDG_RUNTIME_DIR=$config
  export XDG_CACHE_HOME=$config XDG_DATA_HOME=$config LOCALAPPDATA=$config
  export NO_AT_BRIDGE=1
  echo "1600x1000 window manager $wm"
  xvfb-run -a -s '-screen 0 1600x1000x24' dbus-run-session -- bash -c '
    set -eu
    if [[ $0 == xfwm4 ]]; then
      xfwm4 --compositor=off --sm-client-disable >"$HOME/wm.log" 2>&1 &
      pid=$!
      for i in {1..60}; do
        xprop -root _NET_SUPPORTING_WM_CHECK | grep -q "window id" && break
        sleep .05
      done
      xprop -root _NET_SUPPORTING_WM_CHECK | grep "window id"
      kill -0 "$pid"
    fi
    exec python3 -I -B -X utf8 -
  ' "$wm" <<'PY'
from pathlib import Path
import sys
import tkinter as tk
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
import test_result_ui

original = tk.Tk.__init__

def position(window, *args, **kwargs):
    original(window, *args, **kwargs)
    window.update()
    window.event_generate("<Motion>", warp=True,
                          x=x-window.winfo_rootx(), y=y-window.winfo_rooty())
    window.update()
    assert window.winfo_pointerxy() == (x, y)

ok = True
for x, y in ((500, 300), (1450, 900)):
    print(f"pointer=({x},{y})", flush=True)
    with patch.object(tk.Tk, "__init__", position):
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(test_result_ui.Results)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        ok &= result.wasSuccessful() and not result.skipped
if not ok:
    raise SystemExit(1)
PY
done
