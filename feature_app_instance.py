"""One logger process per OS user, plus the Windows taskbar relaunch identity.

Every profile of a user shares ui_preferences.json, profiles.json, the UDP and
CAT ports and (per profile) the ADIF logbook and metadata.db.  Two processes of
the same user would write the same files, so the logger allows exactly one
process per user (decision 15.12.2026: app-wide, not per profile).

Mechanism:

* ``instance.lock`` in ``app_data_dir()`` is held with an OS file lock
  (``msvcrt.locking`` on Windows, ``fcntl.flock`` elsewhere).  The operating
  system drops the lock when the process ends, also after a crash or a kill,
  so a stale file can never lock the user out.
* The lock owner listens on ``127.0.0.1`` (ephemeral port) and writes port,
  PID and a random token to ``instance.json``.  A second start that cannot get
  the lock sends ``activate`` with that token; the first instance answers at
  once and brings its window to the front on the Tk thread (``after`` poll).
* The second process exits before any profile, store or database is opened.
"""
from __future__ import annotations

import ctypes
import errno
import hmac
import json
import os
import secrets
import socket
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox

from app_common import write_startup_log
from feature_port_conflicts import PortConflictNoticeFeatureMixin
from notifications import (
    APP_DISPLAY_NAME,
    clear_window_relaunch_properties,
    set_window_relaunch_properties,
)
from ui_preferences import load_ui_preferences, translate_text
from update_check import current_windows_launcher

LOCK_FILE_NAME = "instance.lock"
INFO_FILE_NAME = "instance.json"
# The Go launcher skips its update hand-off and its "unexpected exit" message
# for this exit code: the pending update belongs to the running instance's
# launcher, not to the one that was just started a second time.
ALREADY_RUNNING_EXIT_CODE = 75
_PROTOCOL = "wol-instance-1"
_MAX_MESSAGE_BYTES = 1024
_ANSWER_OK = "ok"
_ANSWER_CLOSING = "closing"
_ANSWER_DENIED = "denied"

ALREADY_RUNNING_TEXT = (
    "Der Logger läuft bereits. Bitte das geöffnete Logger-Fenster verwenden."
)
CLOSING_TEXT = "Der Logger wird gerade beendet. Bitte starte ihn danach erneut."

_active_guard: "InstanceGuard | None" = None
# Set when this process started without the lock (it could not be taken):
# the startup port notice then also hints at a possible second logger.
_unguarded_detail = ""


class InstanceLock:
    """Exclusive, crash-safe lock on one file (per OS user via app_data_dir)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self) -> bool:
        """True when acquired, False when another process holds it.

        Unexpected errors (no permission, file system without locks) raise
        OSError so the caller can start without the guard instead of locking
        the user out.
        """
        if self._fd is not None:
            return True
        fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if sys.platform == "win32":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                # LK_NBLCK: one attempt, no 10 s retry loop like LK_LOCK.
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            if _lock_is_busy(exc):
                return False
            raise
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        return True

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            os.close(fd)


def _lock_is_busy(exc: OSError) -> bool:
    busy = {errno.EACCES, errno.EAGAIN, getattr(errno, "EWOULDBLOCK", errno.EAGAIN)}
    for name in ("EDEADLK", "EDEADLOCK"):
        if hasattr(errno, name):
            busy.add(getattr(errno, name))
    # Windows reports a lock violation of msvcrt.locking as EACCES/EDEADLOCK;
    # winerror 33 is ERROR_LOCK_VIOLATION.
    return exc.errno in busy or getattr(exc, "winerror", None) == 33


class InstanceGuard:
    """Lock + localhost activation server of the running (first) instance."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.lock = InstanceLock(self.data_dir / LOCK_FILE_NAME)
        self.info_path = self.data_dir / INFO_FILE_NAME
        self.token = secrets.token_hex(16)
        self.port = 0
        self._server: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._closing = threading.Event()
        self._state_lock = threading.Lock()
        self._activation_requests = 0

    # -- server side -----------------------------------------------------
    def start_server(self) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            server.bind(("127.0.0.1", 0))
            server.listen(8)
            # Only this thread uses the listening socket; the timeout lets
            # release() stop it without closing a socket under accept().
            server.settimeout(0.5)
        except OSError:
            server.close()
            raise
        self._server = server
        self.port = int(server.getsockname()[1])
        # Info file first: a second start that already sees it can connect as
        # soon as the server thread runs (the listening socket queues it).
        self._write_info()
        self._thread = threading.Thread(
            target=self._serve, name="single-instance-ipc", daemon=True,
        )
        self._thread.start()

    def _write_info(self) -> None:
        payload = {
            "protocol": _PROTOCOL,
            "pid": os.getpid(),
            "port": self.port,
            "token": self.token,
        }
        tmp = self.info_path.with_name(f"{self.info_path.name}.{os.getpid()}.tmp")
        try:
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            # Windows refuses to replace a file another process is reading
            # (a second start racing a double click): retry briefly.
            for attempt in range(6):
                try:
                    os.replace(tmp, self.info_path)
                    break
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(0.05)
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    def _serve(self) -> None:
        server = self._server
        while server is not None and not self._stop.is_set():
            try:
                conn, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                self._handle(conn)
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(2.0)
        data = _read_line(conn)
        answer = self.answer_for(data)
        conn.sendall(answer.encode("ascii") + b"\n")

    def answer_for(self, raw: bytes) -> str:
        """Check one request line; registers an activation when it is valid."""
        try:
            request = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return _ANSWER_DENIED
        if not isinstance(request, dict) or request.get("protocol") != _PROTOCOL:
            return _ANSWER_DENIED
        token = request.get("token")
        if not isinstance(token, str) or not hmac.compare_digest(
            token.encode("utf-8"), self.token.encode("utf-8"),
        ):
            return _ANSWER_DENIED
        if request.get("command") != "activate":
            return _ANSWER_DENIED
        if self._closing.is_set():
            return _ANSWER_CLOSING
        with self._state_lock:
            self._activation_requests += 1
        return _ANSWER_OK

    def take_activation_request(self) -> bool:
        with self._state_lock:
            pending = self._activation_requests > 0
            self._activation_requests = 0
        return pending

    def mark_closing(self) -> None:
        self._closing.set()

    @property
    def closing(self) -> bool:
        return self._closing.is_set()

    def release(self) -> None:
        """Stop the server, drop our info file and the lock (idempotent)."""
        self._closing.set()
        self._stop.set()
        server, self._server = self._server, None
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        if self.lock.held:
            try:
                info = read_instance_info(self.info_path)
                if info is not None and info.get("token") == self.token:
                    self.info_path.unlink()
            except OSError:
                pass
        self.lock.release()


def _read_line(conn: socket.socket, total_timeout: float = 2.0) -> bytes:
    """One request/answer line with an overall deadline.

    A per-recv timeout alone lets a client that trickles one byte at a time
    hold the (serial) server for minutes; the deadline caps the whole line.
    """
    deadline = time.monotonic() + total_timeout
    data = b""
    while b"\n" not in data and len(data) < _MAX_MESSAGE_BYTES:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("request line too slow")
        # min(): float rounding of deadline - now can exceed total_timeout by ~1e-15.
        conn.settimeout(min(remaining, total_timeout))
        chunk = conn.recv(_MAX_MESSAGE_BYTES - len(data))
        if not chunk:
            break
        data += chunk
    return data.split(b"\n", 1)[0]


def read_instance_info(path: Path) -> dict | None:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("protocol") != _PROTOCOL:
        return None
    port, pid, token = payload.get("port"), payload.get("pid"), payload.get("token")
    if not isinstance(port, int) or not 0 < port < 65536:
        return None
    if not isinstance(pid, int) or pid <= 0:
        return None
    if not isinstance(token, str) or not token:
        return None
    return payload


def request_activation(info: dict, timeout: float = 2.0) -> str:
    """Ask the running instance to show itself; '' when it cannot be reached."""
    message = json.dumps({
        "protocol": _PROTOCOL,
        "command": "activate",
        "token": info.get("token", ""),
    }).encode("utf-8") + b"\n"
    try:
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=timeout) as conn:
            conn.settimeout(timeout)
            conn.sendall(message)
            answer = _read_line(conn, timeout).decode("ascii", "replace").strip()
    except (OSError, ValueError, KeyError):
        return ""
    return answer if answer in (_ANSWER_OK, _ANSWER_CLOSING, _ANSWER_DENIED) else ""


def _allow_foreground(pid: object) -> None:
    """Let the first instance take the foreground (we were started by the user)."""
    if sys.platform != "win32" or not isinstance(pid, int):
        return
    try:
        user32 = ctypes.windll.user32
        user32.AllowSetForegroundWindow.argtypes = [ctypes.c_uint32]
        user32.AllowSetForegroundWindow.restype = ctypes.c_int
        user32.AllowSetForegroundWindow(pid)
    except Exception:
        pass


@dataclass
class InstanceClaim:
    """primary: start normally (guard held) · unguarded: start without lock ·
    activated: running instance shown, exit · closing / no_answer: exit with
    a short message."""

    status: str
    guard: InstanceGuard | None = None
    detail: str = ""

    @property
    def should_exit(self) -> bool:
        return self.status in ("activated", "closing", "no_answer")


def claim_single_instance(
    data_dir: Path,
    *,
    wait_for_owner: float = 5.0,
    poll_interval: float = 0.2,
    clock=time.monotonic,
    sleep=time.sleep,
) -> InstanceClaim:
    """Become the only logger process of this user, or activate the running one.

    ``wait_for_owner`` covers the few milliseconds between the owner taking the
    lock and publishing its port, and an owner that is just exiting.
    """
    global _active_guard, _unguarded_detail
    guard = InstanceGuard(data_dir)
    deadline = clock() + max(0.0, wait_for_owner)
    last_answer = ""
    while True:
        try:
            acquired = guard.lock.acquire()
        except OSError as exc:
            _unguarded_detail = repr(exc) or "lock unavailable"
            return InstanceClaim("unguarded", detail=repr(exc))
        if acquired:
            try:
                guard.start_server()
            except OSError as exc:
                # The lock alone still prevents a second logbook writer; only
                # the "bring to front" request is unavailable.
                write_startup_log("Einzelinstanz: Aktivierungs-Port nicht verfügbar: " + repr(exc))
            _active_guard = guard
            return InstanceClaim("primary", guard=guard)
        info = read_instance_info(guard.info_path)
        if info is not None:
            _allow_foreground(info.get("pid"))
            last_answer = request_activation(info)
            if last_answer == _ANSWER_OK:
                return InstanceClaim("activated", detail=f"PID {info.get('pid')}")
            if last_answer == _ANSWER_CLOSING:
                return InstanceClaim("closing", detail=f"PID {info.get('pid')}")
        if clock() >= deadline:
            return InstanceClaim("no_answer", detail=last_answer or "keine Antwort")
        sleep(poll_interval)


def active_instance_guard() -> InstanceGuard | None:
    return _active_guard


def instance_guard_unavailable() -> str:
    """Why this process runs without the single-instance lock ("" = guarded or not claimed)."""
    return _unguarded_detail


def already_running_exit_code(environ: dict | None = None) -> int:
    """Special exit code only under the Windows launcher (it understands it)."""
    values = os.environ if environ is None else environ
    return ALREADY_RUNNING_EXIT_CODE if str(values.get("WAVELOG_LAUNCHER_PID") or "").strip() else 0


def second_start_message(status: str, language: str) -> str:
    text = CLOSING_TEXT if status == "closing" else ALREADY_RUNNING_TEXT
    return translate_text(text, language)


def show_second_start_message(data_dir: Path, status: str) -> None:
    """Short info box of the second process (no logger window, no store)."""
    language = load_ui_preferences(Path(data_dir)).language
    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(APP_DISPLAY_NAME, second_start_message(status, language), parent=root)
    except Exception:
        pass
    finally:
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass


class AppInstanceFeatureMixin(PortConflictNoticeFeatureMixin):
    """Tk side: answer activation requests and set the taskbar relaunch data.

    Also carries the startup notice for busy local ports (feature_port_conflicts),
    the visible symptom when a second logger runs despite the guard.
    """

    def _init_app_instance_feature(self) -> None:
        self._init_port_conflict_feature()
        self._instance_guard = active_instance_guard()
        self._taskbar_relaunch_attempts = 0
        self._taskbar_relaunch_hwnd = 0
        if self._instance_guard is not None:
            self.after(300, self._poll_instance_activation)
        if sys.platform == "win32":
            # After the window has been presented (it is built withdrawn).
            self.after(1200, lambda: self.after_idle(self._apply_taskbar_relaunch_properties))

    def _poll_instance_activation(self) -> None:
        guard = self._instance_guard
        if guard is None or self.closing:
            return
        try:
            if guard.take_activation_request() and getattr(self, "_interface_built", False):
                write_startup_log("Zweiter Start erkannt: vorhandenes Fenster wird nach vorne geholt")
                self._bring_main_window_to_front()
        except Exception as exc:
            write_startup_log("Einzelinstanz-Aktivierung fehlgeschlagen: " + repr(exc))
        self.after(300, self._poll_instance_activation)

    def _bring_main_window_to_front(self) -> None:
        if self.closing:
            return
        try:
            if self.state() in ("iconic", "withdrawn"):
                self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
            self.focus_force()
        except tk.TclError:
            return
        if sys.platform == "win32":
            try:
                hwnd = int(self.wm_frame(), 16)
                user32 = ctypes.windll.user32
                user32.IsIconic.argtypes = [ctypes.c_void_p]
                user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
                user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        self.after(250, self._end_front_pulse)

    def _end_front_pulse(self) -> None:
        try:
            self.attributes("-topmost", False)
        except tk.TclError:
            pass

    def _mark_instance_closing(self) -> None:
        guard = getattr(self, "_instance_guard", None)
        if guard is not None:
            guard.mark_closing()

    def _apply_taskbar_relaunch_properties(self) -> None:
        """Pinning the window must restart the launcher EXE, not pythonw.exe."""
        if self.closing or sys.platform != "win32":
            return
        try:
            if self.state() == "withdrawn":
                self._taskbar_relaunch_attempts += 1
                if self._taskbar_relaunch_attempts < 20:
                    self.after(500, self._apply_taskbar_relaunch_properties)
                return
            launcher = current_windows_launcher()
            if launcher is None:
                return
            hwnd = int(self.wm_frame(), 16)
            if set_window_relaunch_properties(hwnd, launcher):
                self._taskbar_relaunch_hwnd = hwnd
        except Exception as exc:
            write_startup_log("Taskleisten-Neustartdaten nicht gesetzt: " + repr(exc))

    def _clear_taskbar_relaunch_properties(self) -> None:
        hwnd, self._taskbar_relaunch_hwnd = getattr(self, "_taskbar_relaunch_hwnd", 0), 0
        if not hwnd:
            return
        try:
            clear_window_relaunch_properties(hwnd)
        except Exception:
            pass
