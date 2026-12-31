from __future__ import annotations

import logging
import os
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from waitress import create_server

from .api import create_app
from .backup import start_scheduler
from .database import data_directory
from .protection import verify_assets


class LocalService:
    def __init__(self, app):
        self.app = app
        self.stop = threading.Event()
        self.server = None
        self.thread = None
        self.server_stop = None
        self.port = None
        self._start()
        self.monitor = threading.Thread(target=self._watch, name="workflow-watchdog", daemon=True)
        self.monitor.start()

    def _start(self):
        server = create_server(
            self.app, host="127.0.0.1", port=self.port or 0,
            threads=24, channel_timeout=90,
        )
        shutdown_requested = threading.Event()

        def serve():
            try:
                server.run()
            except OSError:
                if not shutdown_requested.is_set():
                    logging.exception("Local application service stopped unexpectedly")
            except Exception:
                logging.exception("Local application service stopped unexpectedly")

        thread = threading.Thread(target=serve, name="workflow-http", daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.02)
        if not thread.is_alive():
            server.close()
            raise RuntimeError("The local application service could not start")
        self.server, self.thread, self.server_stop, self.port = server, thread, shutdown_requested, server.effective_port
        logging.info("Local service started on 127.0.0.1:%s", self.port)

    def _close_server(self, server, thread, shutdown_requested):
        shutdown_requested.set()
        try:
            server.task_dispatcher.shutdown(timeout=5)
        finally:
            server.close()
        thread.join(timeout=5)

    def _healthy(self):
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/api/health",
                headers={"Cache-Control": "no-cache"},
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=2) as response:
                response.read(64)
            return True
        except Exception:
            return False

    def _restart(self):
        old_server, old_thread, old_shutdown = self.server, self.thread, self.server_stop
        try:
            self._close_server(old_server, old_thread, old_shutdown)
            if old_thread.is_alive():
                logging.error("Old service thread did not stop; retrying same local port")
            self._start()
        except Exception:
            logging.exception("Local service restart failed")

    def _watch(self):
        failures = 0
        while not self.stop.wait(5):
            if self.thread is None or not self.thread.is_alive():
                logging.error("Local service thread exited; restarting")
                self._restart()
                failures = 0
                continue
            if self._healthy():
                failures = 0
            else:
                failures += 1
                if failures >= 3:
                    logging.error("Local service health check failed three times; restarting")
                    self._restart()
                    failures = 0

    def close(self):
        self.stop.set()
        if getattr(self, "monitor", None):
            self.monitor.join(timeout=3)
        if self.server and self.thread and self.server_stop:
            self._close_server(self.server, self.thread, self.server_stop)


def main():
    verify_assets(Path(__file__).resolve().parent / "static")
    root = data_directory()
    root.mkdir(parents=True, exist_ok=True)
    log_path = root / "workflow-studio.log"
    logging.basicConfig(
        filename=log_path, level=logging.INFO,
        format="%(asctime)s %(levelname)s %(threadName)s %(message)s",
    )
    app = create_app(root / "workflow.sqlite3", root)
    scheduler_stop, scheduler_thread = start_scheduler(app)
    service = LocalService(app)
    url = f"http://127.0.0.1:{service.port}/"

    try:
        import webview
        window = webview.create_window(
            "Finished Product Workflow Studio",
            url,
            width=1440,
            height=940,
            min_size=(760, 620),
            background_color="#f4f7fb",
            text_select=True,
            confirm_close=True,
        )

        def on_closed():
            try:
                scheduler_stop.set()
                scheduler_thread.join(timeout=3)
                service.close()
            except Exception:
                logging.exception("Failed to close local service")

        window.events.closed += on_closed
        webview.start(
            debug=os.environ.get("FPWS_DEBUG") == "1",
            http_server=False,
            private_mode=True,
        )
    except ImportError:
        logging.exception("PyWebView is not installed")
        webbrowser.open(url)
        try:
            while service.thread.is_alive():
                service.thread.join(timeout=1)
        except KeyboardInterrupt:
            scheduler_stop.set()
            service.close()


if __name__ == "__main__":
    main()
