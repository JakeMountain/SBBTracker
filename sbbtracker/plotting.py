"""
matplotlib, loaded when it is first needed instead of at start-up.

Importing it takes a few hundred milliseconds (and much longer the first time ever, when it builds its font list),
and nothing needs it until a graph is on screen. The main window starts `PreloadThread` once it is showing, so the
import happens in the background; the graph widgets then get their canvases through `new_canvas`. A graph that is
asked for before the background import has finished simply waits for it.
"""
import logging
from types import SimpleNamespace

from PySide6.QtCore import QThread

_loaded = None


def preload():
    """The slow part of the import, none of which touches Qt: safe on any thread."""
    import matplotlib.figure  # noqa: F401
    import matplotlib.ticker  # noqa: F401
    import matplotlib.backends.backend_agg  # noqa: F401


def load():
    """matplotlib's pieces the tracker uses, with the tracker's graph style set. GUI thread only (the Qt canvas
    module is imported here). The first call does the importing; if a preload is running, it waits for it."""
    global _loaded
    if _loaded is None:
        import matplotlib
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        from matplotlib.ticker import MaxNLocator
        from sbbtracker.windows.constants import graph_style
        matplotlib.rcParams.update(graph_style)
        _loaded = SimpleNamespace(Figure=Figure, FigureCanvasQTAgg=FigureCanvasQTAgg, MaxNLocator=MaxNLocator)
    return _loaded


def new_canvas(**figure_options):
    """A Qt canvas and its one set of axes. GUI thread only."""
    mpl = load()
    canvas = mpl.FigureCanvasQTAgg(mpl.Figure(**figure_options))
    return canvas, canvas.figure.subplots()


class PreloadThread(QThread):
    def run(self):
        try:
            preload()
        except Exception:
            logging.exception("Couldn't load the graph library")
