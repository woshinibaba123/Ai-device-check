"""Observe a single H5 click without requesting location or collecting coordinates."""
from contextlib import contextmanager

ACTIONS = ('requestLocationPermission', 'getCurrentLocation')

# Android's injected Java methods may be read-only. Forward to the original
# bridge with its original receiver, only during the target click.
ARM = """
const target = arguments[0], key = Symbol.for('deviceCheck.location');
if (window[key]) window[key]();
const bridge = window.FlutterBridge;
if (!bridge || typeof bridge.postMessage !== 'function') return false;
let action = null;
const observer = Object.create(bridge, {postMessage: {value(...args) {
    const result = bridge.postMessage(...args);
    try {
        const msg = typeof args[0] === 'string' ? JSON.parse(args[0]) : args[0];
        if (msg.action === 'requestLocationPermission' || msg.action === 'getCurrentLocation')
            action = msg.action;
    } catch (_) {}
    return result;
}}});
function start() {
    if (window.FlutterBridge === bridge) window.FlutterBridge = observer;
}
function finish() {
    target.removeEventListener('click', start, true);
    if (window.FlutterBridge === observer) window.FlutterBridge = bridge;
    clearTimeout(timer);
    delete window[key];
    return action;
}
window[key] = finish;
const timer = setTimeout(finish, 8000);
target.addEventListener('click', start, {capture:true, once:true});
return true;
"""
READ = """
const finish = window[Symbol.for('deviceCheck.location')];
return finish ? finish() : null;
"""


@contextmanager
def observe(web, element, evidence):
    try:
        armed = web.js(ARM, [element]) is True
    except RuntimeError:
        armed = False
    try:
        yield
    finally:
        if armed:
            try:
                action = web.js(READ)
            except RuntimeError:
                action = None  # A native prompt may already own the screen.
            if action in ACTIONS:
                evidence['location_call'] = action
