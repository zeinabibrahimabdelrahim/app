import argparse
import base64
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request

import paths

_T0 = time.time()

# Local health checks must never go through a system proxy, otherwise a slow proxy
# could make a healthy background service look dead.
_LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _mark(tag):
    path = os.environ.get("FPWF_TIMING_FILE")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%.3f %s pid=%d\n" % (time.time() - _T0, tag, os.getpid()))
    except Exception:
        pass


class JsApi:
    """Bridge exposed to the UI as window.pywebview.api (native desktop features)."""

    def __init__(self):
        # underscore keeps pywebview's JS bridge from recursively introspecting the window object
        self._window = None

    def save_file(self, filename, b64_data):
        import webview

        win = self._window or (webview.windows[0] if webview.windows else None)
        if win is None:
            return {"saved": False, "error": "Window is not ready"}
        dialog = getattr(webview, "FileDialog", None)
        dtype = dialog.SAVE if dialog is not None else webview.SAVE_DIALOG
        try:
            result = win.create_file_dialog(dtype, save_filename=filename)
        except Exception as ex:
            return {"saved": False, "error": str(ex)}
        if not result:
            return {"saved": False}
        path = result if isinstance(result, str) else result[0]
        try:
            raw = b64_data.split(",", 1)[-1]
            with open(path, "wb") as fh:
                fh.write(base64.b64decode(raw))
            return {"saved": True, "path": path}
        except Exception as ex:
            return {"saved": False, "error": str(ex)}

    def close_app(self):
        import webview

        win = self._window or (webview.windows[0] if webview.windows else None)
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        return {"closed": True}


LOADING_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Starting...</title>
<style>
html,body{height:100%;margin:0;font-family:"Segoe UI",Arial,sans-serif;background:#eef2f6;color:#1e293b}
.box{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:16px}
.spin{width:38px;height:38px;border:4px solid #cbd5e1;border-top-color:#2563eb;border-radius:50%;animation:sp 0.9s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
.t{font-size:16px;font-weight:700}
.s{font-size:12.5px;color:#64748b}
</style></head>
<body><div class="box"><div class="spin"></div><div class="t">Starting the application...</div><div class="s">Please wait a moment while the background service starts.</div></div></body></html>"""


def _error_page_html(message):
    import html as html_mod

    return (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>Startup error</title>"
        "<style>html,body{height:100%;margin:0;font-family:'Segoe UI',Arial,sans-serif;background:#fef2f2;color:#7f1d1d}"
        ".box{max-width:900px;margin:0 auto;padding:48px 24px}h1{font-size:20px}p{font-size:14px}"
        "pre{background:#fff;border:1px solid #fecaca;border-radius:8px;padding:12px;overflow:auto;max-height:45vh;font-size:12px;white-space:pre-wrap}"
        "button{margin-top:14px;padding:8px 18px;font-size:14px;font-weight:700;border:0;border-radius:8px;background:#b91c1c;color:#fff;cursor:pointer}</style>"
        "</head><body><div class=\"box\"><h1>The application could not start</h1>"
        "<p>The background service did not start correctly. Details:</p><pre>"
        + html_mod.escape(message or "")
        + "</pre><button onclick=\"try{window.pywebview.api.close_app()}catch(e){window.close()}\">Close</button></div></body></html>"
    )


def _append_error(data_dir, tag, text):
    try:
        with open(os.path.join(data_dir, "fpwf_error.log"), "a", encoding="utf-8") as fh:
            fh.write("\n---- " + time.strftime("%Y-%m-%d %H:%M:%S") + " (" + tag + ") ----\n" + str(text) + "\n")
    except Exception:
        pass


def _append_event(data_dir, tag, text=""):
    """Small lifecycle record (window opened/loaded/closed) kept for diagnosing reports."""
    try:
        with open(os.path.join(data_dir, "fpwf_events.log"), "a", encoding="utf-8") as fh:
            fh.write("%s | %s | pid=%d | %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), tag, os.getpid(), text))
    except Exception:
        pass


def _lock_ui_profile(data_dir):
    """Give this window its own WebView2 user-data folder so two windows never share one."""
    try:
        import msvcrt

        def lock_profile(fh):
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    except ImportError:
        try:
            import fcntl
        except ImportError as ex:
            raise RuntimeError("The application cannot lock a unique browser profile on this platform.") from ex

        def lock_profile(fh):
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    last_error = None
    for slot in range(1, 65):
        if slot == 1:
            pdir = os.path.join(data_dir, "ui_profile")
            lock_path = os.path.join(data_dir, "ui_profile.lock")
        else:
            pdir = os.path.join(data_dir, "ui_profile_%d" % slot)
            lock_path = pdir + ".lock"
        try:
            os.makedirs(pdir, exist_ok=True)
            fh = open(lock_path, "a+b")
        except OSError as ex:
            last_error = ex
            continue
        try:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"0")
                fh.flush()
            fh.seek(0)
            lock_profile(fh)
        except OSError as ex:
            last_error = ex
            try:
                fh.close()
            except Exception:
                pass
            continue
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(str(os.getpid()).encode("ascii"))
            fh.flush()
        except Exception:
            pass
        return pdir, fh
    if last_error is None:
        raise RuntimeError("All 64 browser profiles are in use; close an application window and try again.")
    raise RuntimeError(
        "Could not allocate a unique browser profile; all 64 slots may be occupied or inaccessible."
    ) from last_error


def _stop_server(state):
    proc = state.get("proc")
    if proc is None:
        return
    if proc.poll() is None:
        if os.name == "nt":
            # A PyInstaller one-file executable runs its Python service in a child
            # process; terminating only Popen's bootloader can orphan that service.
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                pass
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass


def _respawn_server(state, spawn_server, data_dir):
    _stop_server(state)
    try:
        try:
            os.remove(state["port_file"])
        except Exception:
            pass
        new_proc = spawn_server(state["port_file"])
    except Exception as ex:
        _append_error(data_dir, "respawn", ex)
        return False
    state["proc"] = new_proc
    state["port"] = 0
    return True


def _server_responds(port, timeout=4):
    # /api/health does not touch the database, so a momentarily unavailable data file
    # never makes a live service look dead. Any HTTP answer (even an error status) means
    # the service process is alive and serving.
    try:
        with _LOCAL_HTTP.open(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as resp:
            return resp.status == 200
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


STUCK_LOAD_SECONDS = 45
STUCK_STARTUP_SECONDS = 180


def _load_window(window, state, loader, content):
    """Load a page and record how long the call takes (a stuck window never returns)."""
    state["load_attempt_at"] = time.time()
    try:
        loader(content)
    finally:
        state["load_attempt_at"] = 0.0


def _startup_watchdog(state, data_dir, stop_event):
    """Close a window whose browser never finishes loading the page.

    WebView2 can, very rarely, stop responding while a window is being created: the window
    then stays on the loading screen for ever, and force-closing it leaves the background
    service holding the program's temporary folder (Windows then shows a "failed to remove
    temporary directory" warning). The watchdog notices that a page load never returned (or
    that the app never finished starting), stops the background service and exits cleanly,
    so the temporary folder is removed.
    """
    while not stop_event.wait(2.0):
        now = time.time()
        started = state.get("load_attempt_at") or 0.0
        stuck_load = bool(started) and now - started > STUCK_LOAD_SECONDS
        stuck_start = not state.get("ready") and now - state.get("created_at", now) > STUCK_STARTUP_SECONDS
        if stuck_load or stuck_start:
            _append_event(data_dir, "window-stuck")
            _append_error(data_dir, "window-stuck", "The window stopped responding while it was loading and was closed automatically.")
            _stop_server(state)
            try:
                os.remove(state["port_file"])
            except Exception:
                pass
            os._exit(0)


def _supervise_server(window, data_dir, spawn_server, state, stop_event):
    """Wait for the background service, load the app, and restart the service if it ever dies."""
    _mark("supervise:start")
    try:
        window.events.shown.wait(30)
    except Exception:
        pass
    _mark("supervise:window-shown")
    recover_delay = 2.0
    while not stop_event.is_set():
        proc = state["proc"]
        try:
            port = _wait_for_port(state["port_file"], proc, data_dir)
            state["port"] = port
            _wait_until_ready(port, proc, data_dir)
        except Exception as ex:
            if stop_event.is_set():
                return
            _append_error(data_dir, "startup", ex)
            try:
                _load_window(window, state, window.load_html, _error_page_html(str(ex)))
            except Exception:
                pass
            if stop_event.wait(recover_delay):
                return
            recover_delay = min(recover_delay * 2, 15.0)
            _respawn_server(state, spawn_server, data_dir)
            continue
        recover_delay = 2.0
        _mark("supervise:server-ready")
        try:
            _load_window(window, state, window.load_url, f"http://127.0.0.1:{state['port']}/")
            state["ready"] = True
            _mark("supervise:load-url-called")
            _append_event(data_dir, "load-url", f"http://127.0.0.1:{state['port']}/")
        except Exception as ex:
            _append_error(data_dir, "navigate", ex)
        exit_note = ""
        silent_checks = 0
        last_check = time.time()
        while not stop_event.wait(1.0):
            if state["proc"].poll() is not None:
                exit_note = "Background service exited unexpectedly with code %s; restarting." % state["proc"].returncode
                break
            # A service that is still running but has stopped answering is restarted too.
            if time.time() - last_check >= 5.0:
                last_check = time.time()
                if _server_responds(state["port"]):
                    silent_checks = 0
                else:
                    silent_checks += 1
                    if silent_checks >= 6:
                        exit_note = ("Background service (pid %s, port %s) stopped answering for more than 30 seconds; restarting."
                                     % (state["proc"].pid, state["port"]))
                        break
        if stop_event.is_set():
            return
        try:
            _append_error(data_dir, "server-exit" if state["proc"].poll() is not None else "server-hung", exit_note)
        except Exception:
            pass
        try:
            _load_window(window, state, window.load_html, LOADING_HTML)
        except Exception:
            pass
        if not _respawn_server(state, spawn_server, data_dir):
            if stop_event.wait(2.0):
                return


def _log_error(data_dir):
    try:
        target = os.path.join(data_dir or paths.app_root_dir(), "fpwf_error.log")
        with open(target, "a", encoding="utf-8") as fh:
            fh.write("\n---- " + time.strftime("%Y-%m-%d %H:%M:%S") + f" (pid {os.getpid()}) ----\n")
            fh.write(traceback.format_exc())
    except Exception:
        pass


def _read_error_log(data_dir):
    try:
        with open(os.path.join(data_dir, "fpwf_error.log"), "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()[-1500:]
    except Exception:
        return ""


def _watch_parent(parent_pid):
    """Server child exits as soon as the window process that started it is gone."""
    try:
        import ctypes

        SYNCHRONIZE = 0x00100000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(parent_pid))
        if handle:
            kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
    except Exception:
        pass
    os._exit(0)


def _wait_for_port(port_file, proc, data_dir, timeout=45):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(
                "The background service stopped before it became ready.\n\n" + _read_error_log(data_dir)
            )
        try:
            with open(port_file, "r", encoding="utf-8") as fh:
                info = json.loads(fh.read() or "{}")
            # A PyInstaller one-file launch has a bootloader parent and a Python
            # child, so the service PID in the port file can differ from Popen.pid.
            # This per-window file is removed before each launch; readiness is
            # confirmed separately by _wait_until_ready on the published port.
            if int(info.get("pid") or 0) > 0 and int(info.get("port") or 0) > 0:
                return int(info["port"])
        except Exception:
            pass
        time.sleep(0.03)
    raise RuntimeError("The background service did not start in time.\n\n" + _read_error_log(data_dir))


def _wait_until_ready(port, proc, data_dir, timeout=90):
    url = f"http://127.0.0.1:{port}/api/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(
                "The background service stopped before it became ready.\n\n" + _read_error_log(data_dir)
            )
        try:
            _LOCAL_HTTP.open(url, timeout=1)
            return
        except Exception:
            time.sleep(0.05)
    raise RuntimeError("The background service did not start in time.\n\n" + _read_error_log(data_dir))


def _run_server(args, data_dir, moved_from):
    import admin as admin_mod
    import backup as backup_mod
    import core
    import db

    _mark("server:start")
    if args.parent_pid:
        # Started before anything else: if the window process disappears while the service is
        # still starting up, the service must exit at once and release the program's temporary
        # folder, otherwise Windows cannot delete it when the window closes.
        threading.Thread(target=_watch_parent, args=(args.parent_pid,), daemon=True).start()
    try:
        sys.setswitchinterval(0.001)
    except Exception:
        pass
    db_path = os.path.join(data_dir, "fpwf.db")
    db.init_db(db_path, data_dir)
    try:
        db.start_wal_keeper(db_path)
    except Exception as ex:
        _append_error(data_dir, "wal-keeper", ex)
    _mark("server:db-ready")
    app = core.create_app(data_dir, db_path)
    _mark("server:app-ready")
    admin_mod.DATA_STATE["data_dir"] = data_dir
    admin_mod.DATA_STATE["moved_from"] = moved_from

    stop_event = threading.Event()
    threading.Thread(
        target=backup_mod.backup_loop, args=(db_path, data_dir, stop_event), daemon=True
    ).start()

    import waitress

    server = waitress.create_server(app, host="127.0.0.1", port=args.port or 0, threads=24)
    port = getattr(server, "effective_port", None) or args.port
    if args.port_file:
        tmp_file = args.port_file + ".tmp"
        try:
            with open(tmp_file, "w", encoding="utf-8") as fh:
                json.dump({"pid": os.getpid(), "port": int(port)}, fh)
            os.replace(tmp_file, args.port_file)
        except Exception:
            try:
                os.remove(tmp_file)
            except OSError:
                pass
            raise
    threading.Thread(target=server.run, daemon=True).start()
    _mark("server:listening")
    url = f"http://127.0.0.1:{port}/"
    try:
        print(url, flush=True)
    except Exception:
        pass
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        try:
            server.close()
        except Exception:
            pass


def _run_window(args):
    _mark("gui:run-window")
    data_dir, moved_from = paths.resolve_data_dir()

    port_file = os.path.join(data_dir, "runtime_%d.port" % os.getpid())

    def spawn_server(pfile):
        cmd = [sys.executable]
        if not paths.is_frozen():
            cmd.append(os.path.abspath(__file__))
        cmd += ["--server-only", "--port", "0", "--data-dir", data_dir, "--parent-pid", str(os.getpid()),
                "--port-file", pfile]
        if moved_from:
            cmd += ["--moved-from", moved_from]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )

    try:
        os.makedirs(data_dir, exist_ok=True)
        os.remove(port_file)
    except Exception:
        pass
    _append_event(data_dir, "window-start")
    state = {
        "port": 0,
        "port_file": port_file,
        "proc": spawn_server(port_file),
        "created_at": time.time(),
        "load_attempt_at": 0.0,
        "ready": False,
    }
    _mark("gui:server-spawned")
    stop_event = threading.Event()
    try:
        import db

        db_path = os.path.join(data_dir, "fpwf.db")
        title = "Finished Product Samples Work Flow"
        geom = ""
        try:
            conn = db.new_conn(db_path)
            try:
                title = db.get_setting(conn, "app_name", title) or title
                geom = db.get_setting(conn, "window_geom", "") or ""
            finally:
                conn.close()
        except Exception:
            pass

        _mark("gui:db-read")
        import webview

        _mark("gui:webview-imported")
        api = JsApi()
        webview.settings["ALLOW_DOWNLOADS"] = True
        kwargs = dict(
            js_api=api,
            width=1440,
            height=900,
            min_size=(1080, 660),
            background_color="#eef2f6",
            text_select=True,
        )
        try:
            g = json.loads(geom) if geom else {}
            if isinstance(g.get("width"), int) and g["width"] >= 1080:
                kwargs["width"] = g["width"]
                kwargs["height"] = max(660, g.get("height", 900))
                if isinstance(g.get("x"), int) and isinstance(g.get("y"), int) and g["x"] > -5000 and g["y"] > -5000:
                    kwargs["x"] = g["x"]
                    kwargs["y"] = g["y"]
        except Exception:
            pass
        window = webview.create_window(title, html=LOADING_HTML, **kwargs)
        _mark("gui:window-created")
        api._window = window
        threading.Thread(
            target=_supervise_server,
            args=(window, data_dir, spawn_server, state, stop_event),
            daemon=True,
        ).start()
        threading.Thread(
            target=_startup_watchdog,
            args=(state, data_dir, stop_event),
            daemon=True,
        ).start()
        storage, profile_lock = _lock_ui_profile(data_dir)
        try:
            webview.start(gui="edgechromium", private_mode=False, storage_path=storage, debug=False)
        finally:
            _mark("gui:webview-start-returned")
            _append_event(data_dir, "window-close")
            if profile_lock is not None:
                try:
                    profile_lock.close()
                except Exception:
                    pass
            stop_event.set()
            try:
                geom_new = json.dumps({
                    "width": window.width, "height": window.height, "x": window.x, "y": window.y
                })
                c = db.new_conn(db_path)
                try:
                    # Closing a window must never wait on another window's write lock.
                    c.execute("PRAGMA busy_timeout=400")
                    with db.tx(c):
                        db.set_setting(c, "window_geom", geom_new)
                finally:
                    c.close()
            except Exception:
                pass
    finally:
        stop_event.set()
        _stop_server(state)
        try:
            os.remove(port_file)
        except Exception:
            pass


def _integrity_failure_message(detail):
    return (
        "Finished Product Samples Work Flow cannot start because its program files were modified, damaged "
        "or are incomplete.\n\n" + str(detail) + "\n\n"
        "The application code and the copyright notice (\u00a9 Abdo) are locked and must not be edited. "
        "Restore the original program file."
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server-only", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--port-file", default="")
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--moved-from", default="")
    parser.add_argument("--parent-pid", type=int, default=0)
    args, _unknown = parser.parse_known_args()

    _mark("server:main" if args.server_only else "gui:main")
    try:
        import protect

        protect.verify_integrity()
    except Exception as ex:
        msg = _integrity_failure_message(ex)
        try:
            sys.stderr.write(msg + "\n")
            sys.stderr.flush()
        except Exception:
            pass
        if not args.server_only:
            try:
                import ctypes

                ctypes.windll.user32.MessageBoxW(None, msg, "Finished Product Samples Work Flow", 0x10)
            except Exception:
                pass
        sys.exit(3)
    data_dir = args.data_dir or None
    try:
        if args.server_only:
            if args.data_dir:
                data_dir = args.data_dir
                os.makedirs(data_dir, exist_ok=True)
                moved_from = args.moved_from or None
            else:
                data_dir, moved_from = paths.resolve_data_dir()
            _run_server(args, data_dir, moved_from)
        else:
            _run_window(args)
    except Exception:
        _log_error(data_dir)
        if not args.server_only:
            try:
                import ctypes

                ctypes.windll.user32.MessageBoxW(
                    None,
                    "The application could not start.\n\n" + traceback.format_exc()[-1500:],
                    "Finished Product Samples Work Flow",
                    0x10,
                )
            except Exception:
                pass
        raise


if __name__ == "__main__":
    main()
