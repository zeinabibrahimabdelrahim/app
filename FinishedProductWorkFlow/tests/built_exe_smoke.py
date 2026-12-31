import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "FinishedProductWorkFlow.exe"


def request_json(url, method="GET", token=None, payload=None):
    headers = {}
    data = None
    if token:
        headers["Authorization"] = "Bearer " + token
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_for_port(port_file, process, data_dir, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            info = json.loads(port_file.read_text(encoding="utf-8"))
            service_pid = int(info.get("pid") or 0)
            port = int(info.get("port") or 0)
            if service_pid > 0 and port > 0:
                print(
                    f"Launcher PID {process.pid} published service PID {service_pid} on port {port}",
                    flush=True,
                )
                return port
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        time.sleep(0.1)
    log = data_dir / "fpwf_error.log"
    details = log.read_text(encoding="utf-8", errors="replace")[-4000:] if log.exists() else ""
    port_details = port_file.read_text(encoding="utf-8", errors="replace") if port_file.exists() else "<missing>"
    raise RuntimeError(
        f"Background service failed to start (launcher PID={process.pid}, exit={process.poll()}, "
        f"port file={port_details}):\n{details}"
    )


def health(port):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as response:
        if response.status != 200:
            raise RuntimeError(f"Health check on port {port} returned {response.status}")


def login_and_poll(port):
    base = f"http://127.0.0.1:{port}"
    login = request_json(
        base + "/api/login",
        method="POST",
        payload={"username": "admin", "password": "admin123"},
    )
    poll = request_json(
        base + "/api/poll?after_chat_id=-1",
        token=login["token"],
    )
    if "tick" not in poll or "chat_max_id" not in poll:
        raise RuntimeError(f"Poll returned an incomplete response on port {port}")


def stop_processes(processes):
    for process in processes:
        if process.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
            if process.poll() is None:
                process.terminate()
    for process in processes:
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def main():
    if os.name != "nt":
        raise RuntimeError("The packaged executable smoke test must run on Windows")
    if not EXE.is_file():
        raise FileNotFoundError(EXE)

    processes = []
    with tempfile.TemporaryDirectory(prefix="fpwf-build-check-") as temp:
        data_dir = Path(temp)
        ports = []
        stop_monitor = threading.Event()
        monitor_errors = []
        monitor_thread = None
        try:
            for index in range(3):
                port_file = data_dir / f"runtime_{index}.port"
                process = subprocess.Popen(
                    [
                        str(EXE),
                        "--server-only",
                        "--port",
                        "0",
                        "--data-dir",
                        str(data_dir),
                        "--port-file",
                        str(port_file),
                    ],
                    cwd=ROOT,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                processes.append(process)

            for index, process in enumerate(processes):
                port_file = data_dir / f"runtime_{index}.port"
                ports.append(wait_for_port(port_file, process, data_dir))
            for port in ports:
                health(port)

            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(login_and_poll, ports))

            def monitor_services():
                while not stop_monitor.wait(0.5):
                    for port in ports:
                        try:
                            health(port)
                        except Exception as ex:
                            monitor_errors.append(f"port {port}: {ex}")
                            stop_monitor.set()
                            return

            monitor_thread = threading.Thread(target=monitor_services, daemon=True)
            monitor_thread.start()
            env = os.environ.copy()
            env["FPWF_URL"] = f"http://127.0.0.1:{ports[0]}"
            smoke = subprocess.run(
                [sys.executable, str(ROOT / "tests" / "smoke_test.py")],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=420,
            )
            print(smoke.stdout[-12000:])
            if smoke.returncode:
                print(smoke.stderr[-4000:], file=sys.stderr)
                raise RuntimeError(f"API smoke test failed with exit code {smoke.returncode}")
            if monitor_errors:
                raise RuntimeError("A shared service stopped responding during the smoke test: " + "; ".join(monitor_errors))
            if any(process.poll() is not None for process in processes):
                raise RuntimeError("A shared service process exited during the smoke test")
            print("Built executable passed API smoke tests with three shared-database services.")
        finally:
            stop_monitor.set()
            if monitor_thread is not None:
                monitor_thread.join(timeout=5)
            stop_processes(processes)


if __name__ == "__main__":
    main()
