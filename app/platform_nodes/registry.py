from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.graph.schemas import GraphStage


class EmptyNodeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


NodeFunction = Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class NodeRegistration:
    key: str
    stage: GraphStage
    artifact_type: str
    node_fn: NodeFunction
    config_schema: type[BaseModel] = EmptyNodeConfig
    capabilities: tuple[str, ...] = ()
    side_effect_level: str = "none"
    output_artifacts: tuple[str, ...] = ()
    title: str | None = None
    description: str | None = None
    category: str | None = None


class NodeRegistry:
    def __init__(self) -> None:
        self._nodes: dict[str, NodeRegistration] = {}

    def register(
        self,
        *,
        key: str,
        stage: GraphStage,
        artifact_type: str,
        node_fn: NodeFunction,
        config_schema: type[BaseModel] = EmptyNodeConfig,
        capabilities: tuple[str, ...] = (),
        side_effect_level: str = "none",
        output_artifacts: tuple[str, ...] | None = None,
        title: str | None = None,
        description: str | None = None,
        category: str | None = None,
    ) -> None:
        if key in self._nodes:
            raise ValueError(f"Duplicate platform node registration: {key}")
        self._nodes[key] = NodeRegistration(
            key=key,
            stage=stage,
            artifact_type=artifact_type,
            node_fn=node_fn,
            config_schema=config_schema,
            capabilities=capabilities,
            side_effect_level=side_effect_level,
            output_artifacts=output_artifacts or (artifact_type,),
            title=title,
            description=description,
            category=category,
        )

    def get(self, key: str) -> NodeRegistration:
        try:
            return self._nodes[key]
        except KeyError as exc:
            raise KeyError(f"Unknown platform node: {key}") from exc

    def has(self, key: str) -> bool:
        return key in self._nodes

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._nodes))
