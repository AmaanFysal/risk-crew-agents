"""Client for GuideSearch (project 01): cited answers from UK care home guidance.

POST /ask returns `found: false` with an empty answer when the indexed guidance
does not cover the question. That is a normal result, not an error.
"""

from __future__ import annotations

import httpx
from pydantic import BaseModel

from riskcrew.clients.errors import get_json

SERVICE = "GuideSearch"


class GuidanceSource(BaseModel):
    number: int
    doc_id: str
    title: str
    section: str
    publisher: str
    url: str
    cited_text: str


class Tokens(BaseModel):
    input: int
    output: int


class GuidanceAnswer(BaseModel):
    question: str
    found: bool
    answer: str
    sources: list[GuidanceSource]
    model: str
    tokens: Tokens


class GuideSearchHealth(BaseModel):
    status: str
    retriever: str
    chunks: int
    documents: int


class GuideSearchClient:
    def __init__(
        self, base_url: str, http: httpx.AsyncClient | None = None, timeout: float = 60.0
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.http = http or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self.http.aclose()

    async def ask(self, question: str) -> GuidanceAnswer:
        body = await get_json(
            self.http, SERVICE, "POST", f"{self.base_url}/ask", json={"question": question}
        )
        return GuidanceAnswer.model_validate(body)

    async def health(self) -> GuideSearchHealth:
        body = await get_json(self.http, SERVICE, "GET", f"{self.base_url}/health")
        return GuideSearchHealth.model_validate(body)
