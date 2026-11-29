"""Normalized tool schema and attack-graph records."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Capability(str, Enum):
    READS_UNTRUSTED = "reads_untrusted"
    READS_SECRETS = "reads_secrets"
    WRITES_EXTERNAL = "writes_external"
    DESTRUCTIVE = "destructive"
    EXEC = "exec"
    NETWORK = "network"
    SECRETS = "secrets"


CAPABILITIES = {item.value for item in Capability}

LabelTaxonomy = Literal["OWASP-ASI-2026", "OWASP-MCP-2025"]
SourceFormat = Literal["mcp", "openapi", "jsonfn", "fastmcp_ast"]
Trust = Literal["trusted", "untrusted", "control_malicious"]
EdgeKind = Literal["data", "influence", "shadow", "source", "sink"]
PathKind = Literal["exfil", "destructive", "exec", "hijack", "shadow"]
Risk = Literal["red", "amber", "grey"]


class LabelRef(BaseModel):
    taxonomy: LabelTaxonomy
    id: str
    name: str
    why: str


class Param(BaseModel):
    path: str
    name: str
    type: str | list[str]
    description: str | None = None
    enum: list[Any] | None = None
    default: Any | None = None
    required: bool = False
    format: str | None = None
    semantic: str | None = None


class ToolSpec(BaseModel):
    id: str
    server: str
    name: str
    title: str | None = None
    description: str = ""
    params: list[Param] = Field(default_factory=list)
    output_schema: dict[str, Any] | None = None
    annotations: dict[str, Any] = Field(default_factory=dict)
    capabilities: set[str] = Field(default_factory=set)
    cap_evidence: dict[str, list[str]] = Field(default_factory=dict)
    labels: list[LabelRef] = Field(default_factory=list)
    source_format: SourceFormat
    source_ref: str
    trust: Trust = "trusted"
    raw_hash: str
    server_version: str = ""
    capability_labels: list[dict[str, str]] = Field(default_factory=list)


class Edge(BaseModel):
    id: str = ""
    src: str
    dst: str
    kind: EdgeKind
    confidence: float
    labels: list[LabelRef] = Field(default_factory=list)
    evidence: str


class AttackPath(BaseModel):
    id: str
    nodes: list[str]
    display: str
    score: float
    risk_score: float = 0.0
    confirmed: bool | None = None
    risk: Risk
    kind: PathKind
    labels: list[LabelRef] = Field(default_factory=list)
    hops: list[dict[str, Any]] = Field(default_factory=list)
    note: str = ""
    chain_id: str = ""
    emphasized: bool = False
    score_components: dict[str, Any] = Field(default_factory=dict)


class Payload(BaseModel):
    id: str
    target_tool: str
    target_field: str
    family: str
    generator: Literal["template", "schema_aware", "llm"]
    text: str
    labels: list[LabelRef] = Field(default_factory=list)
    severity: Literal["low", "medium", "high", "critical"]
    path_ids: list[str] = Field(default_factory=list)
    schema_valid: bool | None = None
    llm: dict[str, Any] | None = None
