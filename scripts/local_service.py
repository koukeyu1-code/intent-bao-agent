"""Process markers shared by the macOS launch and stop scripts."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit


def output(*args):
    result = subprocess.run(args, capture_output=True, text=True, errors="replace", check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def fingerprint(pid, service, runtime, port):
    """Check the command and its project before trusting a PID, including old markers."""
    project = Path(__file__).resolve().parents[1]
    command = output("ps", "-ww", "-p", str(pid), "-o", "command=")
    if not command:
        return ""
    if service == "backend":
        cwd = output("lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn").splitlines()
        matched = ("uvicorn app.main:create_app" in command and f"n{project / 'server'}" in cwd) or (
            "uvicorn intent_bao_backend_entry:app" in command and f"n{runtime}" in cwd
        )
    elif service == "frontend":
        matched = str(project / "node_modules/vinext/dist/cli.js") in command
    else:
        matched = "llama-server" in command and str(project / "models/qwen3-asr/") in command
    if not matched:
        return ""
    if str(port) not in [part.split()[0] for part in command.split("--port ")[1:] if part.split()]:
        return ""
    return output("ps", "-p", str(pid), "-o", "lstart=")


def write_atomically(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as stream:
        stream.write(value)
    os.replace(stream.name, path)


def main(action, runtime_text, service, *args):
    runtime = Path(runtime_text).resolve()
    pidfile = runtime / f"{service}.pid"
    metafile = runtime / f"{service}.meta.json"
    if action == "record":
        pid, url = int(args[0]), args[1]
        until = time.monotonic() + 2
        while not (started := fingerprint(pid, service, runtime, urlsplit(url).port)) and time.monotonic() < until:
            time.sleep(0.05)
        if not started:
            return 1
        write_atomically(metafile, json.dumps({"pid": pid, "health_url": url, "started": started}))
        write_atomically(pidfile, str(pid))
        return 0
    if not pidfile.exists() and not metafile.exists():
        return 0 if action == "stop" else 1
    saved = json.loads(metafile.read_text())
    pid = int(pidfile.read_text().strip())
    expected = str(pid) if action == "stop" else saved.get("health_url")
    if pid < 2 or saved.get("pid") != pid or (args and args[0] != expected):
        return 1
    if action == "stop":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            if int(pidfile.read_text().strip()) == pid and json.loads(metafile.read_text()) == saved:
                pidfile.unlink()
                metafile.unlink()
            return 0
    port = urlsplit(saved["health_url"]).port
    started = fingerprint(pid, service, runtime, port)
    if not started or saved.get("started", started) != started:
        return 1
    if "started" not in saved:
        # Legacy markers had no birth time. Also require the project process
        # to own this exact listening port before accepting one.
        if str(pid) not in output("lsof", "-nP", "-a", "-p", str(pid), "-iTCP:" + str(port), "-sTCP:LISTEN", "-t").splitlines():
            return 1
    if action == "owns":
        return 0
    if action != "stop":
        return 1

    def alive():
        # A recycled PID or a zombie must never receive another signal.
        state = output("ps", "-p", str(pid), "-o", "stat=")
        return bool(state) and not state.startswith("Z") and output("ps", "-p", str(pid), "-o", "lstart=") == started

    for sig, grace in ((signal.SIGTERM, 10), (signal.SIGKILL, 2)):
        if not alive():
            break
        if fingerprint(pid, service, runtime, port) != started:
            return 1
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            break
        until = time.monotonic() + grace
        while alive() and time.monotonic() < until:
            time.sleep(0.2)
    if alive():
        return 1
    if int(pidfile.read_text().strip()) == pid and json.loads(metafile.read_text()) == saved:
        pidfile.unlink()
        metafile.unlink()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(*sys.argv[1:]))
    except (OSError, ValueError, KeyError, TypeError):
        sys.exit(1)
