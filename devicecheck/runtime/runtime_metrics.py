"""Per-run timing context shared by every execution channel."""
from contextvars import ContextVar
import functools
import time

recorder = ContextVar('devicecheck_recorder', default=None)
native_step_target = ContextVar('devicecheck_native_step_target', default=None)
settled_source_readonly = ContextVar('settled_source_readonly', default=False)
settled_source_previous_signature = ContextVar('settled_source_previous_signature', default=None)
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


def id_action(ids, action, started, located):
    finished = time.monotonic()
    timing = {
        'ids': ids,
        'lookup_ms': round((located - started) * 1000, 2),
        'trigger_ms': round((finished - located) * 1000, 2),
        'total_ms': round((finished - started) * 1000, 2),
    }
    emit('id_action_timing', action=action, **timing)
    return timing
