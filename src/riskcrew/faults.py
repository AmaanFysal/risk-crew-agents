"""Fault injection for worker nodes.

A fault fires on every attempt, so the graph's own retry policy runs out and
the recovery path is what the demo shows.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Awaitable, Callable
from typing import Any

from riskcrew.config import FaultMode


class InjectedFault(ConnectionError):
    """Raised by a worker whose fault mode is `error`.

    A ConnectionError, so the retry policy treats it like a failed upstream call.
    """


def inject(node: str, mode: FaultMode, fn: Callable[..., Awaitable[Any]]):
    """Wrap an async worker so it fails the way `mode` says."""
    if mode not in ("error", "timeout"):
        return fn

    @functools.wraps(fn)
    async def faulty(*args: Any, **kwargs: Any) -> Any:
        if mode == "error":
            raise InjectedFault(f"{node}: injected error")
        # timeout: hang until the node's timeout cancels the attempt
        await asyncio.Event().wait()

    return faulty


class InjectedCrash(RuntimeError):
    """The run dies, as if the process were killed. Not retried and not handled."""


def crash(fn: Callable[..., Awaitable[Any]]):
    @functools.wraps(fn)
    async def crashed(*args: Any, **kwargs: Any) -> Any:
        raise InjectedCrash("injected crash after the workers finished")

    return crashed
