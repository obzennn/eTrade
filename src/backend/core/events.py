import asyncio
import logging
from typing import Callable, Dict, List, Any

logger = logging.getLogger("EventBus")


class Event:
    def __init__(self, event_type: str, data: Any):
        self.event_type = event_type
        self.data = data


class EventBus:
    """Asynchronous in-memory Pub/Sub event bus."""
    def __init__(self):
        self._subscribers: Dict[str, List[Callable]] = {}
        self._lock = asyncio.Lock()
        self._background_tasks: set = set()

    def subscribe(self, event_type: str, callback: Callable):
        if event_type not in self._subscribers:
            self._subscribers[event_type] = []
        if callback not in self._subscribers[event_type]:
            self._subscribers[event_type].append(callback)

    def unsubscribe(self, event_type: str, callback: Callable):
        if event_type in self._subscribers and callback in self._subscribers[event_type]:
            self._subscribers[event_type].remove(callback)

    async def emit(self, event_type: str, data: Any):
        """Dispatches event to all subscribers non-blockingly."""
        if event_type not in self._subscribers:
            return

        callbacks = list(self._subscribers[event_type])
        for cb in callbacks:
            try:
                if asyncio.iscoroutinefunction(cb):
                    task = asyncio.create_task(cb(data))
                    self._background_tasks.add(task)

                    def _handle_done(t: asyncio.Task):
                        self._background_tasks.discard(t)
                        if not t.cancelled():
                            exc = t.exception()
                            if exc:
                                logger.error(f"Unhandled exception in EventBus callback for {event_type}: {exc}", exc_info=exc)

                    task.add_done_callback(_handle_done)
                else:
                    cb(data)
            except Exception as e:
                logger.error(f"Error in EventBus listener for {event_type}: {e}")
