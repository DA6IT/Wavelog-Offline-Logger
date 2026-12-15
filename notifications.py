from __future__ import annotations

import base64
import ctypes
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

APP_DISPLAY_NAME = "DA6IT.de Wavelog Offline Logger"
# Stable Windows identity (AppUserModelID).  Windows names a notification after
# the AUMID of its sender; without one the logger runs as pythonw.exe and every
# notification said "Python".  Never change this value: Windows keeps the
# user's notification settings (on/off, banner, sound) per AUMID.
APP_USER_MODEL_ID = "DA6IT.WavelogOfflineLogger"
_AUMID_REGISTRY_KEY = "Software\\Classes\\AppUserModelId\\" + APP_USER_MODEL_ID
_NOTIFICATION_ICON_NAME = "notification-icon.png"
_NOTIFICATION_ICO_NAME = "notification-icon.ico"

_identity_lock = threading.Lock()
_identity_icon: Path | None = None
_identity_ready = False


def qso_notification_text(qso: dict, language: str = "de") -> tuple[str, str]:
    call = str(qso.get("call") or "—").strip().upper()
    details = " · ".join(
        value for value in (
            str(qso.get("band") or "").strip(),
            str(qso.get("mode") or "").strip().upper(),
        ) if value
    )
    title = "New QSO logged" if str(language).lower() == "en" else "Neues QSO geloggt"
    return title, f"{call}{' · ' + details if details else ''}"


def _resource_icon_png() -> Path:
    resource_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return resource_root / "assets" / "da6it-icon.png"


def _stable_icon_copy(data_dir: Path | None) -> Path | None:
    """Copy the app icon to a path that survives version updates.

    The Windows launcher unpacks every version into its own folder, while the
    registered notification identity must keep pointing at an existing file.
    """
    source = _resource_icon_png()
    if not source.is_file():
        return None
    if data_dir is None:
        return source
    try:
        target = Path(data_dir) / _NOTIFICATION_ICON_NAME
        payload = source.read_bytes()
        if not target.is_file() or target.read_bytes() != payload:
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_bytes(payload)
            os.replace(tmp, target)
        return target
    except OSError:
        return source


def prepare_app_identity(data_dir: Path | None = None) -> None:
    """Give the process the logger's own name and icon for the desktop shell.

    Must run before the first Tk window exists: Windows assigns the
    AppUserModelID of a window when it is created.  Best effort and silent;
    nothing here may stop the logger from starting.
    """
    global _identity_icon, _identity_ready
    with _identity_lock:
        try:
            _identity_icon = _stable_icon_copy(data_dir)
        except Exception:
            _identity_icon = None
        if sys.platform != "win32":
            _identity_ready = True
            return
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:
            pass
        try:
            register_windows_app_identity(_identity_icon)
        except Exception:
            pass
        _identity_ready = True


def register_windows_app_identity(icon_png: Path | None) -> bool:
    """Register DisplayName/IconUri for our AUMID under HKCU (no admin rights).

    This is what Windows reads to title a toast for an unpackaged desktop app
    (Microsoft Learn: "Send a local toast notification from other types of
    unpackaged apps", step 1).  Writes only values that differ.
    """
    if sys.platform != "win32":
        return False
    import winreg

    wanted = {"DisplayName": APP_DISPLAY_NAME}
    if icon_png is not None:
        wanted["IconUri"] = str(icon_png)
        wanted["IconBackgroundColor"] = "FFFFFFFF"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _AUMID_REGISTRY_KEY, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        for name, value in wanted.items():
            try:
                current, _kind = winreg.QueryValueEx(key, name)
            except OSError:
                current = None
            if current != value:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    return True


def notify_qso_logged(
    qso: dict, *, enabled: bool = True, window_id: int = 0, language: str = "de",
) -> None:
    """Show a best-effort native notification without affecting QSO storage."""
    if not enabled:
        return
    title, message = qso_notification_text(qso, language)
    _enqueue((title, message, int(window_id or 0)))


# One worker shows notifications one after another.  Fast logging (contest,
# UDP bursts) must not start a PowerShell per QSO in parallel; when the queue
# is full the oldest pending notification is dropped, never the QSO.
_queue: "queue.Queue[tuple[str, str, int]]" = queue.Queue(maxsize=3)
_worker_lock = threading.Lock()
_worker: threading.Thread | None = None


def _enqueue(item: tuple[str, str, int]) -> None:
    global _worker
    while True:
        try:
            _queue.put_nowait(item)
            break
        except queue.Full:
            try:
                _queue.get_nowait()
            except queue.Empty:
                pass
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_notify_loop, name="qso-notification", daemon=True)
            _worker.start()


def _notify_loop() -> None:
    while True:
        try:
            title, message, window_id = _queue.get(timeout=30)
        except queue.Empty:
            return
        _notify_worker(title, message, window_id)


def _notify_worker(title: str, message: str, window_id: int) -> None:
    try:
        if not _identity_ready:
            prepare_app_identity(None)
        if sys.platform == "win32":
            if not _notify_windows_toast(title, message, _identity_icon):
                _notify_windows_balloon(title, message, window_id, _identity_icon)
        elif sys.platform == "darwin":
            subprocess.run(
                [
                    "osascript",
                    "-e", "on run argv",
                    "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                    "-e", "end run",
                    title, message,
                ],
                check=False,
                timeout=8,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            notify_send = shutil.which("notify-send")
            if notify_send:
                command = [notify_send, f"--app-name={APP_DISPLAY_NAME}"]
                if _identity_icon is not None:
                    command.append(f"--icon={_identity_icon}")
                subprocess.run(
                    command + [title, message],
                    check=False,
                    timeout=8,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
    except Exception:
        # Notifications are an optional convenience. A saved QSO must never be
        # reported as failed because the desktop has no notification service.
        pass


def toast_xml(title: str, message: str, icon_png: Path | None) -> str:
    """ToastGeneric payload: app logo, title and the QSO line."""
    logo = ""
    if icon_png is not None:
        logo = (
            '<image placement="appLogoOverride" src="'
            + _xml_escape(Path(icon_png).resolve().as_uri(), {'"': "&quot;"})
            + '"/>'
        )
    return (
        '<toast duration="short"><visual><binding template="ToastGeneric">'
        + logo
        + "<text>" + _xml_escape(title[:120]) + "</text>"
        + "<text>" + _xml_escape(message[:250]) + "</text>"
        + "</binding></visual></toast>"
    )


# Data reaches PowerShell only through environment variables, never through
# the command line, so a call sign can never become script code.
_TOAST_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($env:DA6IT_TOAST_XML)
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
$toast.Tag = 'qso'
$toast.Group = 'da6it-wol'
$toast.ExpirationTime = [DateTimeOffset]::Now.AddHours(1)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:DA6IT_TOAST_AUMID).Show($toast)
"""


def _powershell_exe() -> str | None:
    root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    candidate = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(candidate) if candidate.is_file() else None


def _notify_windows_toast(title: str, message: str, icon_png: Path | None) -> bool:
    """Real Windows 10/11 toast under our AUMID; False lets the caller fall back."""
    powershell = _powershell_exe()
    if not powershell:
        return False
    env = dict(os.environ)
    env["DA6IT_TOAST_XML"] = toast_xml(title, message, icon_png)
    env["DA6IT_TOAST_AUMID"] = APP_USER_MODEL_ID
    encoded = base64.b64encode(_TOAST_SCRIPT.encode("utf-16-le")).decode("ascii")
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
            env=env,
            check=False,
            timeout=20,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _balloon_icon(icon_png: Path | None):
    """HICON of the DA6IT mark for the legacy balloon, or None."""
    if icon_png is None:
        return None
    try:
        ico = Path(icon_png).with_name(_NOTIFICATION_ICO_NAME)
        if not ico.is_file() or ico.stat().st_mtime < Path(icon_png).stat().st_mtime:
            from PIL import Image

            with Image.open(icon_png) as image:
                image.save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])
        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        handle = user32.LoadImageW(None, str(ico), 1, 32, 32, 0x00000010)  # IMAGE_ICON, LR_LOADFROMFILE
        return handle or None
    except Exception:
        return None


def _notify_windows_balloon(title: str, message: str, window_id: int, icon_png: Path | None = None) -> None:
    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
            ("uTimeoutOrVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD), ("guidItem", GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    shell32 = ctypes.windll.shell32
    user32 = ctypes.windll.user32
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.LoadIconW.restype = wintypes.HICON
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    own_icon = _balloon_icon(icon_png)
    data = NOTIFYICONDATAW()
    data.cbSize = ctypes.sizeof(data)
    data.hWnd = wintypes.HWND(window_id)
    data.uID = 0xDA61
    data.uFlags = 0x00000002 | 0x00000004 | 0x00000010  # NIF_ICON | NIF_TIP | NIF_INFO
    data.hIcon = own_icon or user32.LoadIconW(None, ctypes.cast(32516, wintypes.LPCWSTR))  # IDI_INFORMATION
    data.szTip = APP_DISPLAY_NAME
    data.szInfo = message[:255]
    data.szInfoTitle = title[:63]
    if own_icon:
        data.hBalloonIcon = own_icon
        data.dwInfoFlags = 0x00000004 | 0x00000020  # NIIF_USER | NIIF_LARGE_ICON
    else:
        data.dwInfoFlags = 0x00000001  # NIIF_INFO
    try:
        if shell32.Shell_NotifyIconW(0x00000000, ctypes.byref(data)):  # NIM_ADD
            try:
                time.sleep(6)
            finally:
                shell32.Shell_NotifyIconW(0x00000002, ctypes.byref(data))  # NIM_DELETE
    finally:
        if own_icon:
            user32.DestroyIcon(own_icon)
