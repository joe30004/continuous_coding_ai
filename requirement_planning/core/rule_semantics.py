from __future__ import annotations

import re
from dataclasses import dataclass

_CREATE_TERMS = (
    "创建",
    "开发",
    "实现",
    "搭建",
    "构建",
    "制作",
    "build",
    "create",
    "develop",
    "implement",
)
_PRODUCT_TERMS = (
    "应用",
    "系统",
    "平台",
    "产品",
    "游戏",
    "app",
    "application",
    "system",
    "platform",
    "product",
    "game",
)
_NARROW_CHANGE_TERMS = (
    "文案",
    "标题",
    "typo",
    "copy",
    "wording",
    "label",
    "默认值",
    "default value",
)
_EXPLICIT_SMALL_SCOPE_TERMS = ("small", "minimal", "简单", "小型", "最小")
_GAME_TERMS = ("游戏", "game", "贪吃蛇", "snake")
_THREE_D_TERMS = ("3d", "三维", "three-dimensional", "rendering", "renderer", "渲染")
_REALTIME_TERMS = ("实时", "real-time", "realtime", "游戏循环", "game loop", "动画", "animation", "物理", "physics")
_CROSS_LAYER_GROUPS = (
    ("前端", "frontend", "ui"),
    ("后端", "backend", "server", "api"),
    ("数据库", "database", "db", "存储", "persistence"),
    ("部署", "deployment", "deploy", "release"),
)


@dataclass(frozen=True)
class RequirementSemanticProfile:
    broad_product_creation: bool
    game: bool
    three_d: bool
    realtime_interaction: bool
    cross_layer: bool
    narrow_change: bool
    title_only: bool

    @property
    def three_d_game(self) -> bool:
        return self.game and self.three_d

    @property
    def insufficient_context(self) -> bool:
        return self.title_only and self.broad_product_creation

    @property
    def signals(self) -> tuple[str, ...]:
        values: list[str] = []
        if self.broad_product_creation:
            values.append("broad_product_creation")
        if self.game:
            values.append("game_product")
        if self.three_d:
            values.append("three_d_rendering")
        if self.realtime_interaction:
            values.append("realtime_interaction")
        if self.three_d_game:
            values.append("three_d_game")
        if self.cross_layer:
            values.append("cross_layer_impact")
        if self.title_only:
            values.append("title_only")
        if self.insufficient_context:
            values.append("insufficient_context")
        return tuple(values)


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def classify_requirement_semantics(
    title: str,
    description: str = "",
) -> RequirementSemanticProfile:
    text = f"{title}\n{description}".casefold()
    normalized_title = re.sub(r"[\W_]+", " ", title.casefold()).strip()
    normalized_description = re.sub(r"[\W_]+", " ", description.casefold()).strip()
    title_only = not normalized_description or normalized_description == normalized_title
    narrow_change = _contains_any(text, _NARROW_CHANGE_TERMS)
    explicitly_small = _contains_any(text, _EXPLICIT_SMALL_SCOPE_TERMS)
    has_create_intent = _contains_any(text, _CREATE_TERMS)
    has_product = _contains_any(text, _PRODUCT_TERMS)
    broad_product_creation = has_create_intent and has_product and not narrow_change and not explicitly_small
    matched_layers = sum(_contains_any(text, group) for group in _CROSS_LAYER_GROUPS)
    return RequirementSemanticProfile(
        broad_product_creation=broad_product_creation,
        game=_contains_any(text, _GAME_TERMS),
        three_d=_contains_any(text, _THREE_D_TERMS),
        realtime_interaction=_contains_any(text, _REALTIME_TERMS),
        cross_layer=matched_layers >= 3,
        narrow_change=narrow_change,
        title_only=title_only,
    )
