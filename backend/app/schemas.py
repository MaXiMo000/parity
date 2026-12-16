"""Pydantic request bodies: malformed input is rejected with a 422 before a
route handler runs."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class CreateWorkspaceRequest(BaseModel):
    name: str
    schema_kind: Literal["openapi", "graphql"]
    schema_source_url: str | None = None
    raw_schema: Any = None

    @model_validator(mode="after")
    def _check(self) -> "CreateWorkspaceRequest":
        if not self.name:
            raise ValueError("name is required")
        # An empty dict or empty string raw_schema counts as "not provided".
        if bool(self.schema_source_url) == bool(self.raw_schema):
            raise ValueError("exactly one of schema_source_url or raw_schema is required")
        return self


class SetCredentialRequest(BaseModel):
    header_name: str
    value: str

    @model_validator(mode="after")
    def _check(self) -> "SetCredentialRequest":
        if not self.header_name or not self.value:
            raise ValueError("header_name and value are required")
        return self


class SendRequestRequest(BaseModel):
    method: str
    url: str
    headers: dict[str, str] = Field(default_factory=dict)
    body: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "SendRequestRequest":
        if not self.method or not self.url:
            raise ValueError("method and url are required")
        return self


class CurlParseRequest(BaseModel):
    curl: str = Field(max_length=65_536)

    @model_validator(mode="after")
    def _check(self) -> "CurlParseRequest":
        if not self.curl.strip():
            raise ValueError("curl is required")
        return self
