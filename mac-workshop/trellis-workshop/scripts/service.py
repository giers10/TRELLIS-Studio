"""Use the installed Mac Workshop service or start a command-owned instance."""

import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import psutil

STUDIO = (Path.home() / ".local/share/trellis-workshop/studio").resolve()
PORT, TEST_PORT = 17865, 17875
HOST = "127.0.0.1"
PATHS = {
    "OUTPUT_DIR": "output",
    "TRASH_DIR": "trash",
    "EXPORT_DIR": "exports",
    "STATE_DIR": "state",
    "PROFILES_FILE": "profiles.json",
}


def _request(port, route, timeout, method):
    if port not in (PORT, TEST_PORT) or not route.startswith("/api/"):
        raise RuntimeError("Expected a local Workshop API route.")
    connection = HTTPConnection(HOST, port, timeout=timeout)
    try:
        connection.request(method, route)
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Workshop returned HTTP {response.status} for {route}.")
        return json.loads(response.read())
    except (OSError, HTTPException, ValueError) as exc:
        raise RuntimeError(f"Could not read Workshop {route}: {exc}") from exc
    finally:
        connection.close()


def get_json(port, route, timeout=10):
    return _request(port, route, timeout, "GET")


def _listener(port):
    # macOS restricts system-wide psutil.net_connections() to root.
    result = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-a", f"-iTCP@{HOST}:{port}", "-sTCP:LISTEN", "-Fpn"],
        capture_output=True,
        text=True,
        check=False,
        timeout=6,
    )
    if result.returncode == 1 and not result.stdout and not result.stderr:
        return None
    lines = result.stdout.splitlines()
    pids = [int(line[1:]) for line in lines if line.startswith("p")]
    if result.returncode or len(pids) != 1 or f"n{HOST}:{port}" not in lines:
        raise RuntimeError(f"Cannot verify the loopback listener on port {port}.")
    return pids[0]


def _verify(port, pid):
    try:
        process = psutil.Process(pid)
        if Path(process.cwd()).resolve() != STUDIO or not any(
            arg in ("app.py", "./app.py", str(STUDIO / "app.py")) for arg in process.cmdline()
        ):
            raise RuntimeError(f"Port {port} belongs to another application.")
        status = get_json(port, "/api/status")
        if not process.is_running() or _listener(port) != pid:
            raise RuntimeError("Workshop changed while connecting.")
    except psutil.Error as error:
        raise RuntimeError("Could not verify the Workshop process.") from error
    methods = status.get("generation_methods") if isinstance(status, dict) else None
    if not (
        isinstance(methods, dict)
        and isinstance(methods.get("metal"), dict)
        and status.get("local") is True
        and status.get("edition") == "desktop"
    ):
        raise RuntimeError("The service is not the installed Metal Workshop.")
    return status


def _spawn(port, isolated):
    python = STUDIO / ".venv/bin/python"
    if not python.is_file() or not (STUDIO / "app.py").is_file():
        raise RuntimeError(f"Workshop is missing from {STUDIO}.")
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONPATH", "PYTHONHOME") and not k.startswith("TRELLIS_")
    }
    env.update(
        TRELLIS_PORT=str(port),
        TRELLIS_DESKTOP="tauri",
        PYTHONNOUSERSITE="1",
        TRELLIS_BLENDER="/Applications/Blender.app/Contents/MacOS/Blender",
        PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
    )
    log = STUDIO.parent / "macos/workshop.log"
    if isolated is not None:
        root = Path(isolated)
        marker = root / ".isolated"
        if not root.is_absolute() or not marker.is_file() or marker.is_symlink():
            raise RuntimeError("Use an absolute test directory containing a .isolated marker.")
        root = root.resolve()
        if (
            root.is_relative_to(STUDIO.parent)
            or (STUDIO / ".trellis-setup-test").exists()
            or any((root / name).is_symlink() for name in (*PATHS.values(), "service.log"))
        ):
            raise RuntimeError("Cannot isolate this test directory from Workshop.")
        env.update({f"TRELLIS_{key}": str(root / name) for key, name in PATHS.items()})
        log = root / "service.log"
    # Keep terminal interrupts away from the service and its active workers.
    with log.open("ab") as stream:
        child = subprocess.Popen(
            [str(python), "-B", "-u", "app.py"],
            cwd=STUDIO,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return child, log


def _stop_idle(port, child):
    if child.poll() is not None:
        return
    try:
        if _listener(port) != child.pid:
            return
        status = _verify(port, child.pid)
        queue = get_json(port, "/api/queue")
        if (
            status["active"]
            or status["export_active"]
            or any(
                item["state"] == "running"
                or (
                    item["state"] == "queued"
                    and not item.get("cancelled")
                    and not queue.get("paused")
                )
                for item in queue["items"]
            )
        ):
            raise RuntimeError("A task is still active.")
        if child.poll() is not None or _listener(port) != child.pid:
            return
        reply = _request(port, "/api/shutdown?idle_only=true", 5, "POST")
        if reply.get("ok") is not True:
            raise RuntimeError("Workshop did not confirm shutdown.")
        child.wait(timeout=15)
    except (
        RuntimeError,
        subprocess.SubprocessError,
        OSError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        print(f"Workshop on port {port} may still be running. {exc}", file=sys.stderr)


@contextmanager
def service(*, start: bool = False, isolated: Path | None = None):
    """Yield the validated loopback port. Never stop an inherited service."""
    port = PORT if isolated is None else TEST_PORT
    pid = _listener(port)
    if isolated is not None and (not start or pid is not None):
        raise RuntimeError(f"Isolated testing requires start=True and a free port {TEST_PORT}.")
    if pid is not None:
        _verify(port, pid)
        yield port
        return
    if not start:
        raise RuntimeError("Workshop is closed. Omit --no-start or --no-wait to run headlessly.")
    child, log = _spawn(port, isolated)
    try:
        deadline = time.monotonic() + 90
        while child.poll() is None and time.monotonic() < deadline:
            pid = _listener(port)
            if pid is not None:
                if pid != child.pid:
                    raise RuntimeError(f"Another process claimed port {port}.")
                _verify(port, pid)
                yield port
                return
            time.sleep(0.25)
        raise RuntimeError(f"Workshop did not start. See {log}.")
    finally:
        _stop_idle(port, child)
