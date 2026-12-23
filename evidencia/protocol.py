"""The System One wire format of the HTTP decision backend: ``POST /v1/systemone`` and ``/v1/systemone/batch``."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

# statuses that refuse the request content; an auth or routing error means the backend is unusable instead
RefusedStatus = Literal[400, 413, 422]
# requests a server takes in one batch: the local model is locked for all of them
MAX_BATCH_REQUESTS = 64


class Request(BaseModel):
    """What both routes accept; the decision backend validates the questions themselves."""

    state: str | dict | list | int | float | bool
    model: Any = "kev-latest"
    questions: dict[str, Any] = Field(min_length=1)


class Reply(BaseModel):
    model: Any = None
    answers: dict[str, dict[str, Any]]


class BatchItem(Reply):
    """A reply inside a batch. An extra field makes it malformed, so an error is never read as an answer."""

    model_config = ConfigDict(extra="forbid")


class ItemError(BaseModel):
    """A state of a batch that the server refuses. A server that cannot answer fails the whole batch instead."""

    model_config = ConfigDict(extra="forbid")

    status: RefusedStatus
    message: str


class BatchRequest(RootModel[list[Any]]):
    """A list of Requests. Each item is validated on its own, so that an invalid one does not fail the others."""

    root: list[Any] = Field(max_length=MAX_BATCH_REQUESTS)


class BatchReply(RootModel[list[BatchItem | ItemError]]):
    """One item for each request, in the order of the requests."""
