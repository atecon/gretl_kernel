"""Gretl kernel application, with ordered shutdown of Jupyter threads."""

import atexit

from ipykernel.kernelapp import IPKernelApp


class GretlKernelApp(IPKernelApp):
    """Keep IOPub available until its message producers have stopped.

    Work around ipykernel's shutdown race (ipython/ipykernel#1569):
    control and shell threads may still be publishing output or awaiting
    a flush when the IOPub thread and its sockets are torn down.
    """

    def init_iopub(self, *args, **kwargs):
        result = super().init_iopub(*args, **kwargs)
        # IPKernelApp already registers close() at initialization. IOPub
        # registers its own stop() later, which would run first at exit.
        # Let the application own the complete shutdown sequence instead.
        iopub = getattr(self, "iopub_thread", None)
        if iopub is not None:
            atexit.unregister(iopub.stop)
        return result

    def close(self):
        # Drain message handlers while IOPub and the ZMQ context are alive.
        # Older ipykernel versions have no separate shell channel thread.
        for name in ("control_thread", "shell_channel_thread"):
            thread = getattr(self, name, None)
            if thread is not None and thread.is_alive():
                thread.stop()
                thread.join()

        # Leave I/O restoration and all socket/context cleanup to ipykernel.
        return super().close()
