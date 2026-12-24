"""Statistics page wiring: tabs, lazy rendering, confirm-service setting."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from types import SimpleNamespace
from unittest import TestCase, main, mock, skipIf

import feature_stats
from feature_stats import STATS_TABS, StatsFeatureMixin


def _display_available() -> bool:
    try:
        root = tk.Tk()
        root.destroy()
        return True
    except Exception:
        return False


_HAS_DISPLAY = _display_available()

CTY = {
    "DL1ABC": ("Fed. Rep. of Germany", "EU", "14", "28", "DL"),
    "JA1AAA": ("Japan", "AS", "25", "45", "JA"),
    "K1ABC": ("United States", "NA", "5", "8", "K"),
}


class _Settings:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=""):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = "" if value is None else str(value)


class _CountryDB:
    def lookup(self, call):
        row = CTY.get(call)
        if not row:
            return None
        country, cont, cqz, ituz, prefix = row
        return SimpleNamespace(country=country, cont=cont, cqz=cqz, ituz=ituz, primary_prefix=prefix)


def _qso(lid, call, band, mode, grid, date, time_on, sent="-10", rcvd="-05"):
    return {"local_id": lid, "call": call, "band": band, "mode": mode, "gridsquare": grid,
            "my_gridsquare": "JO31EJ", "qso_date": date, "time_on": time_on, "rst_sent": sent,
            "rst_rcvd": rcvd, "operator_call": "DA6IT", "country": "", "adif_extra": {}}


QSOS = [
    _qso("a", "DL1ABC", "20m", "FT8", "JN58TD", "2026-01-05", "063000"),
    _qso("b", "JA1AAA", "20m", "FT8", "PM95VQ", "2026-02-07", "081500", "-18", "-21"),
    _qso("c", "K1ABC", "40m", "USB", "FN42", "2026-03-01", "220000", "59", "57"),
    _qso("d", "K1ABC", "20m", "CW", "FN42", "2026-03-02", "230000", "599", "579"),
]


if _HAS_DISPLAY:
    class Harness(StatsFeatureMixin, tk.Tk):
        def __init__(self, settings=None):
            tk.Tk.__init__(self)
            self._worker_calls = []
            self.geometry("900x580+0+0")
            self.closing = False
            self.language = "de"
            self.db = _Settings(settings)
            self.country_db = _CountryDB()
            self.pages = {}
            self.current_page = "stats"
            self._qso_view_loaded = True
            self._qso_view_dirty = False
            self._qso_cache_generation = 1
            self._qso_cached_qsos = list(QSOS)
            self._qso_cached_meta_by_id = {"a": {"wavelog_id": 1}, "b": {"wavelog_id": 2}}
            self._qso_cached_qsl_by_wid = {1: {"lotw": "confirmed"}, 2: {"dcl": "confirmed"}}
            self._responsive_card_frames = []
            self._init_stats_feature()
            container = tk.Frame(self)
            container.pack(fill="both", expand=True)
            container.columnconfigure(0, weight=1)
            container.rowconfigure(0, weight=1)
            self.page_container = container
            self._build_stats_page()

        def _new_page(self, name):
            frame = tk.Frame(self.page_container)
            frame.grid(row=0, column=0, sticky="nsew")
            self.pages[name] = frame
            return frame

        def _card(self, parent, **grid):
            frame = tk.Frame(parent)
            frame.grid(**grid)
            return frame

        def _tr(self, value):
            return "" if value is None else str(value)

        def _canonical_choice(self, value, canonical_values):
            return value

        def refresh_qsos(self, *args, **kwargs):
            pass

        def after(self, ms, func=None, *args):
            # Without a running mainloop Tk refuses calls from the worker
            # thread; queue them and run them in wait_result().
            if threading.current_thread() is not threading.main_thread():
                self._worker_calls.append(func)
                return None
            return tk.Tk.after(self, ms, func, *args)

        def wait_result(self, timeout=10.0):
            deadline = time.time() + timeout
            while self._stats_refresh_running and time.time() < deadline:
                while self._worker_calls:
                    self._worker_calls.pop(0)()
                self.update()
                time.sleep(0.01)
            self.update()


@skipIf(not _HAS_DISPLAY, "no display for Tk")
class StatsPageTests(TestCase):
    def make(self, settings=None, map_view=None):
        with mock.patch.object(feature_stats, "StatsMapView", map_view):
            app = Harness(settings)
        self.addCleanup(self._destroy, app)
        app.update()
        return app

    @staticmethod
    def _destroy(app):
        app.closing = True
        try:
            app.destroy()
        except tk.TclError:
            pass

    def select(self, app, key):
        app.stats_notebook.select(app.stats_tabs[key])
        app.update()

    def test_tabs_and_default_confirm_services(self):
        app = self.make()
        titles = [app.stats_notebook.tab(tab, "text") for tab in app.stats_notebook.tabs()]
        self.assertEqual(titles, [title for _key, title in STATS_TABS])
        selected = {svc for svc, var in app.stats_confirm_vars.items() if var.get()}
        self.assertEqual(selected, {"lotw", "qrz", "eqsl", "clublog"})

    def test_refresh_renders_only_visible_tab_then_lazily(self):
        app = self.make()
        app.refresh_stats()
        app.wait_result()
        self.assertEqual(app.stats_metric_vars[0].get(), "4")
        self.assertEqual(app.stats_metric_vars[1].get(), "3")  # DXCC from CTY.DAT
        self.assertEqual(set(app._stats_tab_rendered), {"overview"})
        for key, _title in STATS_TABS[1:]:
            self.select(app, key)
            self.assertIn(key, app._stats_tab_rendered)
        # DXCC matrix: total row + 3 entities; LoTW confirms DL on 20m
        tree = app.stats_dxcc_tree
        rows = tree.get_children()
        self.assertEqual(rows[0], "__total__")
        self.assertEqual(len(rows), 4)
        dl = next(iid for iid in rows if tree.set(iid, "entity") == "Fed. Rep. of Germany")
        self.assertEqual(tree.set(dl, "band:20m"), "✓")
        k = next(iid for iid in rows if tree.set(iid, "entity") == "United States")
        self.assertEqual(tree.set(k, "band:40m"), "●")
        self.assertEqual(tree.set("__total__", "band:20m"), "3/1")
        # sorting keeps the total row on top
        app._stats_dxcc_sort_by("count")
        self.assertEqual(tree.get_children()[0], "__total__")
        self.assertEqual(tree.set(tree.get_children()[1], "entity"), "United States")
        # canvases drew something
        self.assertTrue(app.stats_months_canvas.find_all())
        self.assertTrue(app.stats_heatmap_canvas.find_all())
        self.assertNotEqual(app.stats_reach_tiles["odx"][0].get(), "–")
        # a new result re-renders only the visible tab again
        app._qso_cache_generation = 2
        app.refresh_stats()
        app.wait_result()
        self.assertEqual(set(app._stats_tab_rendered), {"map"})

    def test_confirm_services_are_loaded_persisted_and_part_of_the_key(self):
        app = self.make({"stats_confirm_services": "dcl"})
        app.refresh_stats()
        app.wait_result()
        selected = {svc for svc, var in app.stats_confirm_vars.items() if var.get()}
        self.assertEqual(selected, {"dcl"})
        awards = app._stats_result["extended"]["awards"]
        self.assertEqual(awards["dxcc"]["confirmed"], 1)  # JA via DCL
        app.stats_confirm_vars["lotw"].set(True)
        app._stats_confirm_changed()
        self.assertEqual(app.db.values["stats_confirm_services"], "lotw,dcl")
        app.wait_result()
        self.assertEqual(app._stats_result["key"][3], ("lotw", "dcl"))
        self.assertEqual(app._stats_result["extended"]["awards"]["dxcc"]["confirmed"], 2)
        # switching profile (new db object) reloads the choice
        app.db = _Settings({"stats_confirm_services": ""})
        app._stats_load_confirm_services()
        self.assertFalse(any(var.get() for var in app.stats_confirm_vars.values()))

    def test_map_tab_feeds_the_map_view(self):
        calls = []

        class FakeMap(tk.Frame):
            def __init__(self, master, *, tr):
                super().__init__(master)
                self.tr = tr

            def set_data(self, points, home):
                calls.append((points, home))

        app = self.make(map_view=FakeMap)
        app.refresh_stats()
        app.wait_result()
        self.assertEqual(calls, [])  # map tab not visible yet
        self.select(app, "map")
        self.assertEqual(len(calls), 1)
        points, home = calls[0]
        self.assertEqual({p["grid"] for p in points}, {"JN58", "PM95", "FN42"})
        self.assertEqual(home["grid"], "JO31EJ")

    def test_missing_map_module_shows_placeholder(self):
        app = self.make(map_view=None)
        self.assertIsNone(app._stats_map_view)
        texts = []

        def walk(widget):
            for child in widget.winfo_children():
                try:
                    texts.append(child.cget("text"))
                except tk.TclError:
                    pass
                walk(child)

        walk(app.stats_tabs["map"])
        self.assertIn("Die Weltkarte ist in dieser Version nicht verfügbar.", texts)


if __name__ == "__main__":
    main()
