"""One-shot, no-adapter job. Run through the verifier in the validation bundle."""

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = Path(__file__).resolve().parent
TRIAL = HERE.parents[1] / "client" / "trials" / "Workbench-r8.4.zip"
TRIAL_PIN = "4f0a46930eae55e7961be8f87b0bb36f0c39f257ec5ff192038b320524438986"
WINDOWS = os.name == "nt"
PIN = (
    "accbc95197799903338d59796dff54f79e854cea6cfc87be9c9949211f9a96e6"
    if WINDOWS
    else "4cca4de3ab8c16b3803a70e9ebe0570d2a72480c716d89aa91603ec568bf0f44"
)
LOCAL = "127.0.0.1"
sys.path[:0] = [str(HERE), str(HERE.parent)]
from scope28 import Observer, own_job  # noqa: E402


def preflight(dest):
    if not __debug__ or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("Use python -I -B -X utf8, without optimization")
    assert sys.platform in ("win32", "linux") and sys.version_info >= (3, 10)
    assert hashlib.sha256(TRIAL.read_bytes()).hexdigest() == TRIAL_PIN
    if WINDOWS:
        assert os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("LAB28_CONTEXT") == "github-hosted"
        assert os.environ.get("RUNNER_OS") == "Windows"
        tmp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        assert all(path.is_relative_to(tmp) for path in [dest, Path(tempfile.gettempdir()).resolve(), HERE])
    core = Path(os.environ["P3_CORE"]).resolve(strict=True)
    if WINDOWS:
        assert (
            core.is_relative_to(tmp)
            and core.name == "xray.exe"
            and not (core.parents[2] / "guiConfigs").exists()
        )
    assert core.is_file() and hashlib.sha256(core.read_bytes()).hexdigest() == PIN
    if WINDOWS:
        app = core.parents[2] / "v2rayN.exe"
        assert (
            hashlib.sha256(app.read_bytes()).hexdigest()
            == "49bd4774269b7e0b23229b54baab21db85c13b08740ec9beedec37e1357b5749"
        )
        helper = core.parents[2] / "bin/sing_box/sing-box.exe"
        assert (
            hashlib.sha256(helper.read_bytes()).hexdigest()
            == "5c19bb3f8c12d4e85b3d47fe63123a7624b314b58dd7a8e32f51004f1c4d2faf"
        )
    os.environ["P3_CORE"] = str(core)
    for k in list(os.environ):
        if k.lower().startswith(("xray.", "xray_", "v2ray_", "v2ray.")):
            del os.environ[k]


def sleep_forever(marker):
    # Intentional simulated hang. The independent supervisor must remove this process tree.
    from test_modes import process
    from sniff23 import port_pair

    with ExitStack() as hold:
        port = port_pair(hold)
    cfg = dict(
        log=dict(loglevel="none"),
        inbounds=[dict(protocol="mixed", tag="canary", listen=LOCAL, port=port)],
        outbounds=[dict(protocol="blackhole", tag="stop")],
    )
    with process(cfg) as child:
        assert child.poll() is None
        marker.with_suffix(".tmp").write_text(str(port), encoding="ascii")
        marker.with_suffix(".tmp").replace(marker)
        time.sleep(60)
    raise AssertionError("watchdog did not trip")


def under_watch(mode, target, limit):
    """Always own the exact child. No name-based process or network cleanup."""
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "run28.py"), mode, str(target)]
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, start_new_session=not WINDOWS) as worker:
        try:
            if mode == "--canary":
                end = time.monotonic() + 20
                while not target.exists():
                    assert worker.poll() is None and time.monotonic() < end
                    time.sleep(0.08)
                port = int(target.read_text(encoding="ascii"))
                assert 1024 < port <= 65535
                with socket.create_connection((LOCAL, port), timeout=1):
                    pass
            code = worker.wait(timeout=limit)
            assert mode == "--lab" and code == 0, ("lab failed", code)
        except subprocess.TimeoutExpired:
            if mode != "--canary":
                raise AssertionError("time budget exceeded, stop the lab") from None
        finally:
            if WINDOWS:
                if worker.poll() is None:
                    worker.kill()
            elif worker.poll() is None or worker.returncode:
                # The child is a private session leader. Reap only members of that session.
                try:
                    os.killpg(worker.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            worker.wait(timeout=10)
        if mode == "--canary":
            end = time.monotonic() + 8
            while time.monotonic() < end:
                with socket.socket() as check:
                    check.settimeout(0.3)
                    if check.connect_ex((LOCAL, port)):
                        print("watch28 controlled timeout, sentinel listener closed", flush=True)
                        return
                time.sleep(0.1)
            raise AssertionError("sentinel still listening, stop here")


def write(dest, payload):
    dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf8", newline="\n")


def launch_worker(mode, dest):
    job = own_job()
    with tempfile.TemporaryDirectory() as root:
        with zipfile.ZipFile(TRIAL) as z:
            assert len(z.namelist()) == 101 and z.testzip() is None
            z.extractall(root)
        sys.path.insert(0, root)
        if mode == "--canary":
            sleep_forever(dest)
        else:
            # Extract one pinned binary wheel privately. No installation or OS trust-store changes.
            directory = Path(os.environ["LAB28_WHEELS"]).resolve(strict=True)
            if WINDOWS:
                assert directory.is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve(strict=True))
            (wheel,) = directory.glob("qh3-2.1.2-*.whl")
            expected = (
                "50124ebfbd0b2d40dd1b0c31290dcc5a66be0e7d8a2cb515f2c8d00f17f40160"
                if WINDOWS
                else "0ff5c5185e9ac871e84251afea3bd8e5474929286348d0ae5ecfc155443e31b2"
            )
            assert hashlib.sha256(wheel.read_bytes()).hexdigest() == expected
            # Windows holds the native extension open until process exit. The supervisor
            # owns this temporary directory and only removes it after the worker exits.
            library = dest.parent / "http3"
            library.mkdir(exist_ok=False)
            with zipfile.ZipFile(wheel) as z:
                z.extractall(library, [n for n in z.namelist() if n.startswith("qh3/")])
            sys.path.insert(1, str(library))
            import qh3

            assert Path(qh3.__file__).resolve().is_relative_to(library.resolve())
            from events28 import exercise

            results = exercise(dest)
            write(dest / "controls.json", results)
    assert not WINDOWS or job


def main(dest):
    if dest.exists():
        raise SystemExit("Use a new destination")
    preflight(dest)
    dest.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as scratch:
        tmp = Path(scratch)
        candidate = tmp / "result"
        candidate.mkdir()
        outer = Observer()
        outer.check("supervisor-before")
        under_watch("--canary", tmp / "sentinel.txt", 2)
        outer.check("supervisor-timeout-clean")
        try:
            under_watch("--lab", candidate, 730)
        finally:
            outer.check("supervisor-after")
        result = json.loads((candidate / "controls.json").read_bytes())
        result.update(
            supervisor=outer.rows,
            timeout_probe="own-child-listener-released",
            trial_sha256=TRIAL_PIN,
            core_sha256=PIN,
            windows=WINDOWS,
            adapter_test="not-run",
            ppm="deferred",
            python=sys.version.split()[0],
        )
        write(candidate / "controls.json", result)
        from audit28 import audit

        audit(candidate)
        if WINDOWS:
            from capture28 import render

            render(candidate)
        names = ["receipts.json", "controls.json"]
        if WINDOWS:
            names += [
                "ordinary.json",
                "win-ordinary.png",
                "win-four.png",
                "win-bound.png",
                "ordinary-returned.png",
                "windows-paths.png",
                "windows-recovery.png",
            ]
        for name in names:
            (dest / name).write_bytes((candidate / name).read_bytes())
    print("lab28 complete. No device test. No PPM test.", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        main(Path(sys.argv[1]).resolve())
    elif len(sys.argv) == 3 and sys.argv[1] in ("--lab", "--canary"):
        destination = Path(sys.argv[2]).resolve()
        preflight(destination)
        launch_worker(sys.argv[1], destination)
    else:
        raise SystemExit("run28.py NEW_EVIDENCE_DIRECTORY")
