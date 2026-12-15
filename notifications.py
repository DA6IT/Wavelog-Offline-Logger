from __future__ import annotations

import ctypes
import os
import queue
import re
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


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def _clean(value: object) -> str:
    """Drop control characters (UDP data can carry them; XML forbids most)."""
    return _CONTROL_CHARS.sub("", str(value or "")).strip()


def qso_notification_text(qso: dict, language: str = "de") -> tuple[str, str]:
    call = _clean(qso.get("call")).upper() or "—"
    details = " · ".join(
        value for value in (
            _clean(qso.get("band")),
            _clean(qso.get("mode")).upper(),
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


# --- Taskbar pin / relaunch identity of the main window (Windows) -----------
# With an explicit AUMID, pinning the running window would pin pythonw.exe
# without the script.  These per-window properties tell the taskbar to start
# the user's launcher EXE instead (Microsoft Learn: "System.AppUserModel.
# RelaunchCommand"; set via SHGetPropertyStoreForWindow).
_PKEY_APPUSERMODEL_FMTID = "9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"
PID_RELAUNCH_COMMAND = 2
PID_RELAUNCH_ICON_RESOURCE = 3
PID_RELAUNCH_DISPLAY_NAME_RESOURCE = 4
PID_APP_USER_MODEL_ID = 5
_IID_IPROPERTYSTORE = "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"
_VT_EMPTY = 0
_VT_LPWSTR = 31


class _ComGuid(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def parse(cls, text: str) -> "_ComGuid":
        import uuid

        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _ComGuid), ("pid", ctypes.c_uint32)]


class _PropVariantVector(ctypes.Structure):
    _fields_ = [("cElems", ctypes.c_uint32), ("pElems", ctypes.c_void_p)]


class _PropVariantData(ctypes.Union):
    # The largest members decide the size: 16 bytes on 64-bit, 8 on 32-bit.
    _fields_ = [
        ("pwszVal", ctypes.c_void_p), ("uhVal", ctypes.c_uint64), ("ca", _PropVariantVector),
    ]


class _PropVariant(ctypes.Structure):
    _fields_ = [
        ("vt", ctypes.c_uint16), ("wReserved1", ctypes.c_uint16),
        ("wReserved2", ctypes.c_uint16), ("wReserved3", ctypes.c_uint16),
        ("data", _PropVariantData),
    ]


def window_relaunch_properties(launcher: Path) -> list[tuple[int, str]]:
    """Values in set order: relaunch data first, the window's AUMID last."""
    path = str(launcher)
    return [
        (PID_RELAUNCH_COMMAND, f'"{path}"'),
        (PID_RELAUNCH_DISPLAY_NAME_RESOURCE, APP_DISPLAY_NAME),
        (PID_RELAUNCH_ICON_RESOURCE, f"{path},0"),
        (PID_APP_USER_MODEL_ID, APP_USER_MODEL_ID),
    ]


def _com_method(pointer: int, index: int, restype, *argtypes):
    vtable = ctypes.cast(ctypes.c_void_p(pointer), ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    function = prototype(vtable[index])
    return lambda *args: function(pointer, *args)


def _with_window_property_store(hwnd: int, action) -> object:
    """Run action(get_value, set_value) on the window's IPropertyStore."""
    ole32 = ctypes.windll.ole32
    shell32 = ctypes.windll.shell32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    shell32.SHGetPropertyStoreForWindow.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(_ComGuid), ctypes.POINTER(ctypes.c_void_p),
    ]
    shell32.SHGetPropertyStoreForWindow.restype = ctypes.c_long
    hr_init = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED, Tk thread
    try:
        store = ctypes.c_void_p()
        iid = _ComGuid.parse(_IID_IPROPERTYSTORE)
        hr = shell32.SHGetPropertyStoreForWindow(ctypes.c_void_p(hwnd), ctypes.byref(iid), ctypes.byref(store))
        if hr < 0 or not store.value:
            raise OSError(f"SHGetPropertyStoreForWindow HRESULT 0x{hr & 0xFFFFFFFF:08X}")
        pointer = store.value
        release = _com_method(pointer, 2, ctypes.c_uint32)
        try:
            get_value = _com_method(
                pointer, 5, ctypes.c_long, ctypes.POINTER(_PropertyKey), ctypes.POINTER(_PropVariant),
            )
            set_value = _com_method(
                pointer, 6, ctypes.c_long, ctypes.POINTER(_PropertyKey), ctypes.POINTER(_PropVariant),
            )
            commit = _com_method(pointer, 7, ctypes.c_long)
            return action(get_value, set_value, commit)
        finally:
            release()
    finally:
        if hr_init in (0, 1):  # S_OK / S_FALSE: balance our CoInitializeEx
            ole32.CoUninitialize()


def _app_model_key(pid: int) -> _PropertyKey:
    return _PropertyKey(_ComGuid.parse(_PKEY_APPUSERMODEL_FMTID), pid)


def _set_window_properties(hwnd: int, values: list[tuple[int, str | None]]) -> bool:
    def action(_get_value, set_value, commit) -> bool:
        for pid, text in values:
            variant = _PropVariant()
            buffer = None
            if text is None:
                variant.vt = _VT_EMPTY
            else:
                # SetValue copies the value, so a Python-owned buffer is fine
                # and must not be freed with PropVariantClear.
                buffer = ctypes.create_unicode_buffer(text)
                variant.vt = _VT_LPWSTR
                variant.data.pwszVal = ctypes.cast(buffer, ctypes.c_void_p).value
            key = _app_model_key(pid)
            hr = set_value(ctypes.byref(key), ctypes.byref(variant))
            del buffer
            if hr < 0:
                raise OSError(f"IPropertyStore::SetValue({pid}) HRESULT 0x{hr & 0xFFFFFFFF:08X}")
        hr = commit()
        if hr < 0:
            raise OSError(f"IPropertyStore::Commit HRESULT 0x{hr & 0xFFFFFFFF:08X}")
        return True

    return bool(_with_window_property_store(hwnd, action))


def set_window_relaunch_properties(hwnd: int, launcher: Path | None) -> bool:
    """Best effort; False (nothing set) without a usable launcher EXE."""
    if sys.platform != "win32" or not hwnd or launcher is None:
        return False
    if not Path(launcher).is_file():
        return False
    return _set_window_properties(int(hwnd), list(window_relaunch_properties(Path(launcher))))


def clear_window_relaunch_properties(hwnd: int) -> bool:
    """Remove the properties again before the window is destroyed."""
    if sys.platform != "win32" or not hwnd:
        return False
    return _set_window_properties(int(hwnd), [
        (PID_RELAUNCH_COMMAND, None),
        (PID_RELAUNCH_DISPLAY_NAME_RESOURCE, None),
        (PID_RELAUNCH_ICON_RESOURCE, None),
        (PID_APP_USER_MODEL_ID, None),
    ])


def read_window_app_properties(hwnd: int) -> dict[int, str | None]:
    """Read the four AppUserModel window properties back (diagnostics/tests)."""
    if sys.platform != "win32" or not hwnd:
        return {}
    ole32 = ctypes.windll.ole32
    ole32.PropVariantClear.argtypes = [ctypes.POINTER(_PropVariant)]
    ole32.PropVariantClear.restype = ctypes.c_long

    def action(get_value, _set_value, _commit) -> dict[int, str | None]:
        result: dict[int, str | None] = {}
        for pid in (
            PID_RELAUNCH_COMMAND, PID_RELAUNCH_ICON_RESOURCE,
            PID_RELAUNCH_DISPLAY_NAME_RESOURCE, PID_APP_USER_MODEL_ID,
        ):
            variant = _PropVariant()
            key = _app_model_key(pid)
            if get_value(ctypes.byref(key), ctypes.byref(variant)) < 0:
                result[pid] = None
                continue
            try:
                if variant.vt == _VT_LPWSTR and variant.data.pwszVal:
                    result[pid] = ctypes.wstring_at(variant.data.pwszVal)
                else:
                    result[pid] = None
            finally:
                ole32.PropVariantClear(ctypes.byref(variant))
        return result

    return _with_window_property_store(int(hwnd), action)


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
# is full the oldest pending notification is dropped, never the QSO.  Five
# slots leave room for one DX-alarm batch (2 alerts + summary) next to
# pending QSO notifications.
_queue: "queue.Queue[tuple[str, str, int]]" = queue.Queue(maxsize=5)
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
        if _worker is None:
            _worker = threading.Thread(target=_notify_loop, name="qso-notification", daemon=True)
            _worker.start()


def _notify_loop() -> None:
    global _worker
    while True:
        try:
            title, message, window_id = _queue.get(timeout=30)
        except queue.Empty:
            # Leave only under the lock and only with an empty queue, so an
            # item enqueued right now always gets a worker.
            with _worker_lock:
                if _queue.empty():
                    _worker = None
                    return
            continue
        _notify_worker(title, message, window_id)


def _notify_worker(title: str, message: str, window_id: int) -> None:
    try:
        if not _identity_ready:
            prepare_app_identity(None)
        if sys.platform == "win32":
            if not _toast_usable() or not _notify_windows_toast(title, message, _identity_icon):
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
        + "<text>" + _xml_escape(_clean(title)[:120]) + "</text>"
        + "<text>" + _xml_escape(_clean(message)[:250]) + "</text>"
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
_TOAST_COMMAND = "; ".join(line.strip() for line in _TOAST_SCRIPT.strip().splitlines() if line.strip())

# After this many toast failures in a row (PowerShell blocked, Constrained
# Language Mode, no notification platform) the session uses the balloon
# directly instead of paying a PowerShell start before every balloon.
_TOAST_MAX_FAILURES = 2
_toast_failures = 0


def _toast_usable() -> bool:
    return _toast_failures < _TOAST_MAX_FAILURES


def _powershell_exe() -> str | None:
    root = Path(os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows")
    # A 32-bit Python (x86 build) on 64-bit Windows sees SysWOW64 under
    # System32; Sysnative reaches the native 64-bit PowerShell there.
    for folder in ("Sysnative", "System32"):
        candidate = root / folder / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _notify_windows_toast(title: str, message: str, icon_png: Path | None) -> bool:
    """Real Windows 10/11 toast under our AUMID; False lets the caller fall back."""
    global _toast_failures
    ok = _run_toast(title, message, icon_png)
    _toast_failures = 0 if ok else _toast_failures + 1
    return ok


def _run_toast(title: str, message: str, icon_png: Path | None) -> bool:
    powershell = _powershell_exe()
    if not powershell:
        return False
    env = dict(os.environ)
    env["DA6IT_TOAST_XML"] = toast_xml(title, message, icon_png)
    env["DA6IT_TOAST_AUMID"] = APP_USER_MODEL_ID
    # Plain, constant script text (no -EncodedCommand: security tools flag
    # hidden encoded PowerShell); the window is suppressed by CREATE_NO_WINDOW.
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", _TOAST_COMMAND],
            env=env,
            check=False,
            timeout=20,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _ensure_ico(icon_png: Path) -> Path:
    """ICO next to the PNG, written atomically (a torn file would stick)."""
    ico = Path(icon_png).with_name(_NOTIFICATION_ICO_NAME)
    if not ico.is_file() or ico.stat().st_mtime < Path(icon_png).stat().st_mtime:
        from PIL import Image

        tmp = ico.with_name(ico.name + ".tmp")
        with Image.open(icon_png) as image:
            image.save(tmp, format="ICO", sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64)])
        os.replace(tmp, ico)
    return ico


def _balloon_icons(icon_png: Path | None) -> tuple[int | None, int | None]:
    """(small tray HICON, large balloon HICON) of the DA6IT mark, or Nones."""
    if icon_png is None:
        return None, None
    try:
        ico = _ensure_ico(icon_png)
        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        small = user32.GetSystemMetrics(49) or 16  # SM_CXSMICON
        large = user32.GetSystemMetrics(11) or 32  # SM_CXICON
        # 1 = IMAGE_ICON, 0x10 = LR_LOADFROMFILE
        return (
            user32.LoadImageW(None, str(ico), 1, small, small, 0x00000010) or None,
            user32.LoadImageW(None, str(ico), 1, large, large, 0x00000010) or None,
        )
    except Exception:
        return None, None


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
    own_icon, own_large = _balloon_icons(icon_png)
    data = NOTIFYICONDATAW()
    data.cbSize = ctypes.sizeof(data)
    data.hWnd = wintypes.HWND(window_id)
    data.uID = 0xDA61
    data.uFlags = 0x00000002 | 0x00000004 | 0x00000010  # NIF_ICON | NIF_TIP | NIF_INFO
    data.hIcon = own_icon or user32.LoadIconW(None, ctypes.cast(32516, wintypes.LPCWSTR))  # IDI_INFORMATION
    data.szTip = APP_DISPLAY_NAME
    data.szInfo = message[:255]
    data.szInfoTitle = title[:63]
    if own_large:
        data.hBalloonIcon = own_large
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
        for handle in (own_icon, own_large):
            if handle:
                user32.DestroyIcon(handle)


def notify(title: str, message: str, *, enabled: bool = True, window_id: int = 0) -> None:
    """Best-effort desktop notification with any title/text (e.g. DX-Alarm).

    Uses the same single worker and small drop-oldest queue as the QSO
    notification, so a burst never starts several PowerShells in parallel.
    Never raises: callers run on the Tk thread.
    """
    if not enabled:
        return
    try:
        clean_title = _clean(title)[:120] or APP_DISPLAY_NAME
        clean_message = _clean(message)[:250]
        _enqueue((clean_title, clean_message, int(window_id or 0)))
    except Exception:
        pass
