"""The Claude client, wrapped so LangSmith traces each call when tracing is on.

Tracing is switched on by LANGSMITH_TRACING=true with LANGSMITH_API_KEY (and optionally
LANGSMITH_PROJECT) in the environment or .env; without them the wrapper does nothing.
"""

from __future__ import annotations

from anthropic import AsyncAnthropic
from langsmith.wrappers import wrap_anthropic


def claude() -> AsyncAnthropic:
    return wrap_anthropic(AsyncAnthropic())
