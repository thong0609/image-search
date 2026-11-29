"""Bounded open-graph patterns; model output is data, never Cypher."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PatternNode(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^n[0-7]$")
    name: str | None = Field(default=None, min_length=1, max_length=300)
    match: Literal["exact", "prefix"] = "exact"


class PatternEdge(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: str = Field(pattern=r"^n[0-7]$")
    relation: str = Field(pattern=r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")
    target: str = Field(pattern=r"^n[0-7]$")


class GraphPattern(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    nodes: list[PatternNode] = Field(min_length=1, max_length=8)
    edges: list[PatternEdge] = Field(max_length=8)
    result_node: str = Field(pattern=r"^n[0-7]$")

    @model_validator(mode="after")
    def connected(self):
        ids = {n.id for n in self.nodes}
        if len(ids) != len(self.nodes) or self.result_node not in ids:
            raise ValueError("Pattern node ID không hợp lệ")
        reached = {self.result_node}
        for e in self.edges:
            if e.source not in ids or e.target not in ids or e.source == e.target:
                raise ValueError("Pattern edge không hợp lệ")
        for _ in self.nodes:
            for e in self.edges:
                if {e.source, e.target} & reached:
                    reached.update((e.source, e.target))
        if reached != ids or not any(n.name for n in self.nodes):
            raise ValueError("Pattern phải liên thông và có ít nhất một tên/giá trị")
        return self
