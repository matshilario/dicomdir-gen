"""Smoke tests para a GUI — não abrem janela real."""

from __future__ import annotations

import pytest

from dicomdir_gen.gui import _compact_ranges


def test_compact_ranges_empty():
    assert _compact_ranges([]) == ""


def test_compact_ranges_contiguous():
    assert _compact_ranges([1, 2, 3, 4, 5]) == "1-5"


def test_compact_ranges_singletons():
    assert _compact_ranges([1, 3, 5]) == "1,3,5"


def test_compact_ranges_mixed():
    assert _compact_ranges([1, 2, 3, 7, 10, 11, 12]) == "1-3,7,10-12"


def test_gui_module_imports():
    import importlib
    mod = importlib.import_module("dicomdir_gen.gui")
    assert hasattr(mod, "DicomdirGenApp")
    assert hasattr(mod, "main")


def test_gui_app_instantiates(monkeypatch):
    """Constrói a app sem rodar mainloop (headless)."""
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Sem display (headless); pulando smoke test de UI.")
    try:
        from dicomdir_gen.gui import DicomdirGenApp
        app = DicomdirGenApp(root)
        assert app.root is root
        root.update()
    finally:
        root.destroy()
