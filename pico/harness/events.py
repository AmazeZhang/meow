from collections import defaultdict

class EventBus:
    def __init__(self):
        self._listeners = defaultdict(list)

    def subscribe(self, event_name, listener):
        self._listeners[event_name].append(listener)

    def emit(self, event_name, **kwargs):
        for listener in self._listeners.get(event_name, []):
            try:
                listener(**kwargs)
            except Exception:
                pass  # Do not let harness errors break the core loop

_global_bus = EventBus()

def subscribe(event_name, listener):
    _global_bus.subscribe(event_name, listener)

def emit(event_name, **kwargs):
    _global_bus.emit(event_name, **kwargs)
