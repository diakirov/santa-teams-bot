"""Спільний стан процесу: час старту, посилання на middleware (для скидання кешів)."""

import time

from app.middlewares import AccessMiddleware, ThrottlingMiddleware
from app.middlewares.events import EventsMiddleware, HandlerMarker

start_time = time.monotonic()
access_middleware = AccessMiddleware()
throttling_middleware = ThrottlingMiddleware()
events_middleware = EventsMiddleware()
handler_marker = HandlerMarker()


def uptime_hours() -> float:
    return (time.monotonic() - start_time) / 3600
