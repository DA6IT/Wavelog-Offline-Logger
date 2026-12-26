from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from app_common import write_startup_log
from wsjtx_sync import load_wsjtx_settings, should_wsjtx_sync_for_reason


class LifecycleFeatureMixin:
    def _init_lifecycle_feature(self) -> None:
        self.closing = False
        self.shutdown_started = False
        self.close_requested = False
        self.close_services_stopped = False

    def _begin_close_sequence(self):
        if self.closing:
            return
        # A second start during the close sequence gets "closing" instead of
        # reviving a window that is about to disappear.  (getattr: light test
        # probes compose this mixin without the single-instance feature.)
        mark_closing = getattr(self, "_mark_instance_closing", None)
        if mark_closing is not None:
            mark_closing()
        if getattr(self, "_qso_write_running", False):
            # A delete/edit is still being written; finish it before the
            # shutdown sync and before the metadata database is closed.
            self.status_var.set("Beenden wartet, bis die letzte Änderung gespeichert ist …")
            self.after(100, self._begin_close_sequence)
            return
        if not self.close_services_stopped:
            self.close_services_stopped = True
            # Freeze external input before the final sync so UDP cannot append
            # another QSO while the completion dialog is waiting for OK.
            self._stop_cat_runtime(update_ui=False)
            self._stop_rotor_runtime(update_ui=False)
            self._stop_dx_cluster_runtime(update_ui=False)
            self._stop_dx_spotter_runtime(update_ui=False)
            self._stop_udp_log_runtime(update_ui=False)
        if self.sync_busy:
            if self.sync_operation == "wsjtx":
                self.status_var.set("Beenden wartet auf den laufenden WSJT-X/WS-Abgleich …")
            elif self.sync_operation == "services":
                # The running request finishes, so its result is still stored.
                self.status_var.set("Beenden wartet auf den laufenden Online-Logbuch-Abgleich …")
                if self.online_cancel is not None:
                    self.online_cancel.set()
            else:
                self.status_var.set("Laufende Wavelog-Übertragung wird sicher abgebrochen …")
                self.cancel_active_sync()
                self._show_sync_progress(
                    "shutdown",
                    "Laufende Wavelog-Übertragung wird sicher abgebrochen …",
                )
            return
        settings = self._wavelog_online_settings()
        if settings.delta_sync_on_exit and settings.configured and self.wavelog_online:
            self.startup_full_sync_pending = False
            self.status_var.set("Delta-Abschluss-Sync läuft …")
            self._start_shutdown_delta_sync()
            return

        try:
            wsjtx_settings = load_wsjtx_settings(self.db)
        except Exception as exc:
            write_startup_log("WSJT-X Shutdown-Sync Einstellungen: " + repr(exc))
            wsjtx_settings = None

        if (
            wsjtx_settings is not None
            and wsjtx_settings.log_path is not None
            and should_wsjtx_sync_for_reason(wsjtx_settings, "shutdown")
        ):
            self._start_wsjtx_only_sync(reason="shutdown")
            return

        self._finalize_close()

    def _finalize_close(self):
        self.shutdown()
        try:
            self.destroy()
        except tk.TclError:
            pass

    def shutdown(self):
        if self.shutdown_started:
            return
        self.shutdown_started = True
        self.closing = True
        mark_closing = getattr(self, "_mark_instance_closing", None)
        if mark_closing is not None:
            mark_closing()
        clear_taskbar = getattr(self, "_clear_taskbar_relaunch_properties", None)
        if clear_taskbar is not None:
            clear_taskbar()
        self.wavelog_check_generation += 1
        for job_name in ("wavelog_check_job", "auto_sync_job", "dx_cluster_refresh_job", "online_auto_job"):
            job = getattr(self, job_name, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
                setattr(self, job_name, None)
        try:
            write_startup_log("Programm wird geschlossen")
            self._stop_cat_runtime(update_ui=False)
            self._stop_rotor_runtime(update_ui=False)
            self._stop_dx_cluster_runtime(update_ui=False)
            self._stop_dx_spotter_runtime(update_ui=False)
            self._stop_udp_log_runtime(update_ui=False)
            self._stop_wavelog_gate_runtime(update_ui=False)
            # Every database operation is committed immediately. A running
            # delete/edit write must complete before the database closes.
            self._wait_qso_write()
            if not self.sync_busy:
                self.db.close()
        except Exception as e:
            write_startup_log("Fehler beim Shutdown: " + repr(e))

    def on_close(self):
        if self.close_requested:
            return
        if self.hamlib_update_busy:
            messagebox.showinfo(
                "Hamlib-Update" if self.language != "en" else "Hamlib update",
                ("Bitte warte, bis das Hamlib-Update abgeschlossen ist."
                 if self.language != "en" else
                 "Please wait until the Hamlib update has finished."),
                parent=self,
            )
            return
        self.close_requested = True
        self._begin_close_sequence()
