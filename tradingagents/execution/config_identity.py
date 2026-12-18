"""Secret-free semantic configuration identity shared by execution and resume."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from tradingagents.observability.redaction import (
    RedactionRecord,
    remove_credentials_recursive,
)

LOCATION_ONLY_CONFIG_KEYS = frozenset(
    {"project_dir", "results_dir", "data_cache_dir", "memory_log_path"}
)


class SemanticConfigError(ValueError):
    """Effective configuration is invalid or has no safe semantic identity."""


@dataclass(frozen=True)
class SemanticConfigProjection:
    value: dict[str, Any]
    removed_credentials: tuple[RedactionRecord, ...]


def normalize_endpoint_identity(value: Any) -> dict[str, Any] | None:
    """Return endpoint semantics without user-info, query, or fragment."""
    if value is None or str(value).strip() == "":
        return None
    try:
        parsed = urlsplit(str(value).strip())
        port = parsed.port
    except ValueError as exc:
        raise SemanticConfigError("backend_url contains an invalid port") from exc
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not scheme or not host:
        raise SemanticConfigError("backend_url must include scheme and host")
    if port is None:
        if scheme == "https":
            port = 443
        elif scheme == "http":
            port = 80
    return {
        "scheme": scheme,
        "host": host,
        "port": port,
        "path": parsed.path or "/",
    }


def restore_endpoint_identity(value: Mapping[str, Any]) -> str | None:
    """Rebuild a frozen secret-free endpoint for resumed/auxiliary clients."""
    scheme, host = value.get("scheme"), value.get("host")
    if not isinstance(scheme, str) or not isinstance(host, str) or not scheme or not host:
        return None
    port = value.get("port")
    if port is not None and (type(port) is not int or not 1 <= port <= 65535):
        return None
    path = value.get("path") if isinstance(value.get("path"), str) else "/"
    default_port = 443 if scheme == "https" else 80 if scheme == "http" else None
    host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    authority = host if port in {None, default_port} else f"{host}:{port}"
    return f"{scheme}://{authority}{path or '/'}"


def project_effective_config(
    effective_config: Mapping[str, Any],
) -> SemanticConfigProjection:
    """Remove credentials/location-only roots and validate canonical JSON."""
    stripped = remove_credentials_recursive(effective_config)
    if not isinstance(stripped.value, Mapping):
        raise SemanticConfigError("effective_config must be a mapping")
    pruned = prune_removed_credential_shells(effective_config, stripped.value)
    prepared = {
        key: value
        for key, value in pruned.items()
        if key not in LOCATION_ONLY_CONFIG_KEYS
    }
    if "backend_url" in prepared:
        prepared["backend_url"] = normalize_endpoint_identity(prepared["backend_url"])
    try:
        json.dumps(
            prepared,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise SemanticConfigError(
            "effective_config is not canonical JSON data"
        ) from exc
    return SemanticConfigProjection(prepared, stripped.manifest)


def prepare_effective_config(effective_config: Mapping[str, Any]) -> dict[str, Any]:
    return project_effective_config(effective_config).value


def prune_removed_credential_shells(original: Any, stripped: Any) -> Any:
    """Remove containers that exist only because credential leaves were removed."""
    if isinstance(stripped, Mapping) and isinstance(original, Mapping):
        output = {}
        for key, child in stripped.items():
            original_child = original.get(key)
            pruned = prune_removed_credential_shells(original_child, child)
            was_nonempty_container = isinstance(
                original_child, (Mapping, list, tuple)
            ) and bool(original_child)
            is_empty_container = isinstance(pruned, (Mapping, list, tuple)) and not pruned
            if was_nonempty_container and is_empty_container:
                continue
            output[key] = pruned
        return output
    if isinstance(stripped, list) and isinstance(original, (list, tuple)):
        output = []
        for original_child, child in zip(original, stripped, strict=True):
            pruned = prune_removed_credential_shells(original_child, child)
            if (
                isinstance(original_child, (Mapping, list, tuple))
                and bool(original_child)
                and isinstance(pruned, (Mapping, list, tuple))
                and not pruned
            ):
                continue
            output.append(pruned)
        return output
    return stripped


def native_effective_config(config, workflow_version):
    """Freeze current search options, rejecting retired workflow identities."""
    if workflow_version != "evidence-production-v9":
        raise SemanticConfigError("unsupported research version")
    value = dict(config)
    enabled = value.setdefault("evidence_search_enabled", True)
    if type(enabled) is not bool:
        raise SemanticConfigError("evidence_search_enabled must be boolean")
    if type(value.get('stop_after_initial_insights', False)) is not bool:
        raise SemanticConfigError('stop_after_initial_insights must be boolean')
    jev_enabled = value.get('jev_verification_enabled', False)
    if type(jev_enabled) is not bool:
        raise SemanticConfigError('jev_verification_enabled must be boolean')
    model = value.get('jev_model')
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise SemanticConfigError('jev_model must be a nonempty model ID')
    limit = value.get('jev_candidate_limit', 126)
    if type(limit) is not int or not 0 < limit <= 126:
        raise SemanticConfigError('jev_candidate_limit must be an integer within 1..126')
    challenge_enabled = value.pop('challenge_enabled', True)
    if type(challenge_enabled) is not bool:
        raise SemanticConfigError('challenge_enabled must be boolean')
    if not challenge_enabled:
        if value.get('jev_verification_enabled', False):
            raise SemanticConfigError('jev_verification_enabled requires challenge_enabled=True')
        # Omitted and explicit default True keep the identity of pre-ablation runs.
        value['challenge_enabled'] = False
    return prepare_effective_config(value)
