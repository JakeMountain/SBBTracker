"""Code that runs inside each simulator worker process. Keep imports light: every worker imports this module."""
import multiprocessing
import os
import threading


def watch_parent():
    """Exit when the tracker exits. A pool worker holds both ends of its own task queue, so it never sees the
    queue close and would otherwise wait forever if the tracker crashed or was killed."""
    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def wait_then_exit():
        parent.join()
        os._exit(0)

    threading.Thread(target=wait_then_exit, daemon=True).start()
