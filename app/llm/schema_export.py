"""Pydantic Schema → strict JSON Schema 裁剪（PRD 7.7）。

OpenAI 系 strict structured output 只接受 JSON Schema 子集：每个对象必须
additionalProperties=false 且所有字段进 required，不接受 default/examples/format。
对 `T | None` 做降级：去掉 null 分支，保留 T；这会要求模型必须给出 T 类型的值，
属于已知取舍，必须在真实模型上验证。复杂 anyOf 原样保留，靠实测确认兼容性。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

_DROP_KEYS = {"title", "default", "examples", "$schema", "format", "deprecated", "discriminator"}


def to_strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})
    return _strict(schema, defs, frozenset())


def _strict(node: Any, defs: dict[str, Any], seen: frozenset[str]) -> Any:
    if not isinstance(node, dict):
        return node

    if "$ref" in node:
        name = str(node["$ref"]).split("/")[-1]
        if name in seen:
            raise ValueError(f"strict schema 不支持循环引用: {name}")
        target = defs.get(name)
        if target is None:
            raise ValueError(f"未找到 Schema 定义: {name}")
        merged = {key: value for key, value in node.items() if key != "$ref"}
        merged.update(target)
        return _strict(merged, defs, seen | {name})

    if "anyOf" in node:
        variants = [item for item in node["anyOf"] if item.get("type") != "null"]
        if len(variants) == 1:
            inner = _strict(variants[0], defs, seen)
            if isinstance(inner, dict):
                for key in ("description", "enum", "minimum", "maximum"):
                    if key in node:
                        inner[key] = node[key]
            return inner
        return {**{k: v for k, v in node.items() if k not in _DROP_KEYS},
                "anyOf": [_strict(item, defs, seen) for item in variants]}

    result: dict[str, Any] = {}
    for key, value in node.items():
        if key in _DROP_KEYS or key in {"required", "additionalProperties"}:
            continue
        if key == "properties":
            result[key] = {name: _strict(item, defs, seen) for name, item in value.items()}
            result["required"] = list(value.keys())
            result["additionalProperties"] = False
        elif key == "items":
            result[key] = _strict(value, defs, seen)
        else:
            result[key] = value

    if result.get("type") == "object" and "properties" in result:
        result["additionalProperties"] = False
        result["required"] = list(result["properties"].keys())
    return result
