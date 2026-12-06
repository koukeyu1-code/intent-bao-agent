"""Opt-in process/socket test for the two macOS launchers."""
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "darwin" or os.environ.get("INTENT_BAO_TEST_LAUNCHER") != "1",
                    reason="需要 macOS 本机回环端口和 ps/lsof 进程权限")
def test_launch_reuse_new_frontend_port_and_graceful_stop(tmp_path):
    repository = Path(__file__).resolve().parents[2]
    project = tmp_path / "O'Brien 意向宝"
    runtime = tmp_path / "runtime"
    scripts = project / "scripts"
    scripts.mkdir(parents=True)
    for name in ("start-local.sh", "stop-local.sh", "local_service.py"):
        shutil.copy2(repository / "scripts" / name, scripts / name)
    server = project / "server"
    for name in ("app", "migrations"):
        shutil.copytree(repository / "server" / name, server / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(repository / "server/alembic.ini", server / "alembic.ini")
    (server / ".venv").symlink_to(sys.prefix)
    cli = project / "node_modules/vinext/dist/cli.js"
    cli.parent.mkdir(parents=True)
    cli.write_text("""
const fs = require('node:fs');
const http = require('node:http');
const server = http.createServer((req, res) => res.end('frontend'));
server.listen(Number(process.argv.at(-1)), '127.0.0.1');
process.on('SIGTERM', () => setTimeout(() => {
  fs.writeFileSync('graceful.txt', 'closed');
  server.close(() => process.exit(0));
}, 1100));
""")
    sockets = [socket.socket() for _ in range(4)]
    try:
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        backend, frontend, second, asr = [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()
    env = {**os.environ, "INTENT_BAO_RUNTIME_DIR": str(runtime), "INTENT_BAO_DATA_DIR": str(tmp_path / "local data")}
    env.pop("INTENT_BAO_DATABASE_URL", None)
    groups = []

    def run(args, ok=True):
        process = subprocess.Popen([str(a) for a in args], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, start_new_session=True)
        groups.append(process.pid)
        output = process.communicate(timeout=40)[0]
        assert (process.returncode == 0) == ok, output

    def start(port):
        run(["bash", scripts / "start-local.sh", "--no-browser", "--backend-port", backend,
             "--frontend-port", port, "--asr-port", asr])

    try:
        shared = tmp_path / "unrelated"
        shared.mkdir(mode=0o755)
        shared.chmod(0o755)
        alias = tmp_path / "data-link"
        alias.symlink_to(shared, target_is_directory=True)
        data_dir = env["INTENT_BAO_DATA_DIR"]
        env["INTENT_BAO_DATA_DIR"] = str(alias)
        run(["bash", scripts / "start-local.sh", "--no-browser", "--backend-port", backend,
             "--frontend-port", frontend, "--asr-port", asr], ok=False)
        assert (shared.stat().st_mode & 0o777) == 0o755 and not list(shared.iterdir())
        env["INTENT_BAO_DATA_DIR"] = data_dir
        start(frontend)
        backend_pid = (runtime / "backend.pid").read_bytes()
        backend_meta = (runtime / "backend.meta.json").read_bytes()
        run([sys.executable, scripts / "local_service.py", "stop", runtime, "frontend"])
        assert (project / "graceful.txt").read_text() == "closed"
        start(second)
        assert (runtime / "backend.pid").read_bytes() == backend_pid
        assert (runtime / "backend.meta.json").read_bytes() == backend_meta
        import urllib.request
        request = urllib.request.Request(f"http://127.0.0.1:{backend}/api/health", method="OPTIONS",
                                         headers={"Origin": f"http://localhost:{second}", "Access-Control-Request-Method": "GET"})
        with urllib.request.urlopen(request, timeout=3) as response:
            assert response.headers["access-control-allow-origin"] == f"http://localhost:{second}"
        marker = runtime / "frontend.meta.json"
        good = marker.read_text()
        different_process = json.loads(good)
        different_process["started"] = "stale birth time"
        marker.write_text(json.dumps(different_process))
        run([sys.executable, scripts / "local_service.py", "stop", runtime, "frontend"], ok=False)
        os.kill(int((runtime / "frontend.pid").read_text()), 0)
        marker.write_text(good)
        run(["bash", scripts / "stop-local.sh"])
        assert not list(runtime.glob("*.pid"))
    finally:
        # All children of these private launcher subprocesses belong to the fixture.
        for group in groups:
            try:
                os.killpg(group, signal.SIGTERM)
            except ProcessLookupError:
                pass
