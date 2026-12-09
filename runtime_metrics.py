"""Per-run timing context shared by every execution channel."""
from contextvars import ContextVar
import functools

recorder = ContextVar('devicecheck_recorder', default=None)
settled_source_readonly = ContextVar('settled_source_readonly', default=False)
settled_source_reason = ContextVar('settled_source_reason', default='exploration')


def timed(operation):
    def decorate(fn):
        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            current = recorder.get()
            if current is None:
                return fn(*args, **kwargs)
            return current.call(operation, lambda: fn(*args, **kwargs))
        return wrapped
    return decorate


def emit(kind, **fields):
    current = recorder.get()
    if current is not None:
        current.emit(kind, **fields)
