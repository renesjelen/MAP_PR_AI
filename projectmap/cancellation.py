"""Request-local cooperative cancellation. No shared graph mutation from reader thread."""
from contextlib import contextmanager
from contextvars import ContextVar

_current=ContextVar('projectmap_cancellation',default=None)


class RequestCancelled(Exception):
    pass


@contextmanager
def bound(event):
    token=_current.set(event)
    try:yield
    finally:_current.reset(token)


def checkpoint():
    event=_current.get()
    if event is not None and event.is_set():raise RequestCancelled('Request cancelled')
