#!/usr/bin/env python3
"""Validate Config repository service configuration against its schema."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import yaml

TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "list": list}
NAME = re.compile(r"^[a-z][a-zA-Z0-9_]*$")
SENSITIVE = {"password", "secret", "token", "apikey", "privatekey", "credential", "account"}


def fail(message: str) -> None:
    print(f"::error::{message}", file=sys.stderr)
    raise SystemExit(1)


def load_mapping(path: Path) -> dict:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        fail(f"读取 {path} 失败: {exc}")
    if value is None:
        return {}
    if not isinstance(value, dict):
        fail(f"{path} 根节点必须是映射")
    return value


def flatten(value: object, prefix: str = "") -> dict[str, object]:
    if not isinstance(value, dict):
        fail(f"配置节点必须是映射: {prefix or '<root>'}")
    result = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key:
            fail(f"配置键非法: {prefix or '<root>'}")
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(item, dict):
            result.update(flatten(item, path))
        else:
            result[path] = item
    return result


def merge(base: dict, overlay: dict) -> dict:
    result = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def check_type(path: str, value: object, expected: str) -> None:
    if expected not in TYPES:
        fail(f"schema 字段类型非法: {path}: {expected}")
    if expected == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
        fail(f"字段类型不匹配: {path} 期望 integer")
    if expected == "number" and (not isinstance(value, (int, float)) or isinstance(value, bool)):
        fail(f"字段类型不匹配: {path} 期望 number")
    if expected in {"string", "boolean", "list"} and not isinstance(value, TYPES[expected]):
        fail(f"字段类型不匹配: {path} 期望 {expected}")


def check_sensitive(path: str) -> None:
    for segment in path.split("."):
        words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", segment)
        tokens = {token.lower() for token in re.findall(r"[A-Za-z0-9]+", words)}
        tokens.add(segment.lower())
        if tokens & SENSITIVE:
            fail(f"非敏感配置不能包含敏感字段: {path}")


def validate_business_contract(directory: Path, fields: dict[str, str]) -> None:
    if directory.name != "uniauth":
        return
    schema_file = os.environ.get("BUSINESS_SCHEMA_FILE", "").strip()
    if not schema_file:
        return
    path = Path(schema_file)
    try:
        contract = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"读取业务配置契约 {path} 失败: {exc}")
    if contract.get("schemaVersion") != 1 or not isinstance(contract.get("fields"), list):
        fail(f"业务配置契约格式非法: {path}")
    tunable = {
        item["path"]: item["type"]
        for item in contract["fields"]
        if item.get("tunable") is True and item.get("secret") is not True
    }
    if tunable != fields:
        missing = sorted(set(tunable) - set(fields))
        extra = sorted(set(fields) - set(tunable))
        mismatched = sorted(path for path in set(tunable) & set(fields) if tunable[path] != fields[path])
        fail(f"Config schema 与业务契约不一致: missing={missing} extra={extra} type_mismatch={mismatched}")


def validate_service(directory: Path) -> None:
    schema_path = directory / "schema.yaml"
    defaults_path = directory / "defaults.yaml"
    if not schema_path.is_file() or not defaults_path.is_file():
        fail(f"{directory}: 缺少 schema.yaml 或 defaults.yaml")
    schema_doc = load_mapping(schema_path)
    if schema_doc.get("schemaVersion") != 1:
        fail(f"{schema_path}: schemaVersion 必须为 1")
    raw_fields = schema_doc.get("fields")
    if not isinstance(raw_fields, dict) or not raw_fields:
        fail(f"{schema_path}: fields 必须是非空映射")
    fields: dict[str, str] = {}
    for path, spec in raw_fields.items():
        if not isinstance(path, str) or not all(NAME.fullmatch(part) for part in path.split(".")):
            fail(f"{schema_path}: 字段命名不合规: {path}")
        if isinstance(spec, str):
            expected = spec
        elif isinstance(spec, dict):
            if spec.get("secret") is True:
                fail(f"{schema_path}: 非敏感 schema 不能声明 secret 字段: {path}")
            expected = spec.get("type")
        else:
            fail(f"{schema_path}: 字段定义非法: {path}")
        if expected not in TYPES:
            fail(f"{schema_path}: 字段类型非法: {path}")
        check_sensitive(path)
        fields[path] = expected

    validate_business_contract(directory, fields)

    values_key = schema_doc.get("valuesKey", directory.name)
    defaults_doc = load_mapping(defaults_path)

    def extract_config(document: dict, path: Path) -> dict:
        if values_key in document:
            if set(document) - {values_key}:
                fail(f"{path}: 存在未识别顶层键: {', '.join(sorted(set(document) - {values_key}))}")
            section = document[values_key]
            if not isinstance(section, dict):
                fail(f"{path}: {values_key} 必须是映射")
            if set(section) - {"config", "features"}:
                fail(f"{path}: {values_key} 存在未识别键: {', '.join(sorted(set(section) - {'config', 'features'}))}")
            features = section.get("features")
            if features is not None:
                if not isinstance(features, dict):
                    fail(f"{path}: {values_key}.features 必须是映射")
                for key, value in features.items():
                    if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9_]+", key):
                        fail(f"{path}: feature flag 命名不合规: {key}")
                    if not isinstance(value, bool):
                        fail(f"{path}: feature flag 必须是布尔值: {key}")
            config = section.get("config", {})
        elif "config" in document:
            if set(document) != {"config"}:
                fail(f"{path}: 存在未识别顶层键: {', '.join(sorted(set(document) - {'config'}))}")
            config = document["config"]
        else:
            fail(f"{path}: 缺少顶层 {values_key} 或 config")
        if not isinstance(config, dict):
            fail(f"{path}: config 必须是映射")
        return config

    defaults_cfg = extract_config(defaults_doc, defaults_path)
    flat_defaults = flatten(defaults_cfg)
    for path, value in flat_defaults.items():
        if path not in fields:
            fail(f"{defaults_path}: 未在 schema 声明的字段: {path}")
        check_type(path, value, fields[path])

    env_files = sorted(
        path for path in directory.glob("*.yaml")
        if path.name not in {"schema.yaml", "defaults.yaml"}
    )
    env_names = {path.name for path in env_files}
    for required in ("uat.yaml", "prod.yaml"):
        if required not in env_names:
            fail(f"{directory}: 缺少 {required}")
    for env_path in env_files:
        env_cfg = extract_config(load_mapping(env_path), env_path)
        flat_env = flatten(env_cfg)
        for path, value in flat_env.items():
            if path not in fields:
                fail(f"{env_path}: 未在 schema 声明的字段: {path}")
            check_type(path, value, fields[path])
        resolved = flatten(merge(defaults_cfg, env_cfg))
        missing = sorted(set(fields) - set(resolved))
        if missing:
            fail(f"{env_path}: 合并后缺少 schema 字段: {', '.join(missing)}")
        for path in fields:
            if path in resolved:
                check_type(path, resolved[path], fields[path])
    print(f"validated service config: {directory.name} ({len(fields)} fields, {len(env_files)} env files)")


def main() -> int:
    root = Path("服务配置")
    if not root.is_dir():
        fail("缺少 服务配置/ 目录")
    services = sorted(path for path in root.iterdir() if path.is_dir() and not path.name.startswith("."))
    if not services:
        fail("服务配置/ 下没有服务目录")
    for service in services:
        validate_service(service)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
