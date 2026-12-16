from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from examchecker_v2.models import StageInputError

_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class ScopeAsset:
    id: str
    scope_group: str
    label: str
    baseline_items: int
    sha256: str


@dataclass(frozen=True)
class CurriculumAssets:
    manifest_path: Path
    manifest_id: str
    manifest_version: str
    manifest_sha256: str
    profile_id: str
    profile_version: str
    gold_id: str
    gold_version: str
    gold_sha256: str
    d8_id: str
    d8_reference_text: str
    d8_reference_sha256: str
    d8_reference_file_sha256: str
    d8_metadata_file_sha256: str
    generation_prompt_sha256: str
    generation_prompt_file_sha256: str
    generator_model: str
    source_entry_count: int
    reference_tokens: int
    scope_catalog_id: str
    scope_catalog_version: str
    scope_source_manifest_sha256: str
    scope_baseline_input_manifest_sha256: str
    scope_assets: tuple[ScopeAsset, ...]

    def scope_asset(self, sha256: str) -> ScopeAsset | None:
        return next(
            (asset for asset in self.scope_assets if asset.sha256 == sha256),
            None,
        )


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StageInputError(f"{label} must be a JSON object")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StageInputError(f"{label} must be a non-empty string")
    return value


def _sha256(value: Any, label: str) -> str:
    digest = _text(value, label)
    if _SHA256_RE.fullmatch(digest) is None:
        raise StageInputError(f"{label} must be a lowercase SHA-256 digest")
    return digest


def _integer(value: Any, label: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise StageInputError(f"{label} must be an integer >= {minimum}")
    return value


def _required(mapping: dict[str, Any], key: str, label: str) -> Any:
    if key not in mapping:
        raise StageInputError(f"{label} is missing required field {key!r}")
    return mapping[key]


def _read_json_object(content: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StageInputError(f"{label} is not valid UTF-8 JSON: {exc}") from exc
    return _object(value, label)


def _verified_asset(
    asset_root: Path,
    entry: dict[str, Any],
    label: str,
) -> tuple[Path, bytes, str]:
    path_value = _text(_required(entry, "path", label), f"{label}.path")
    relative_path = Path(path_value)
    if relative_path.is_absolute():
        raise StageInputError(f"{label}.path must be relative to asset_root")
    try:
        path = (asset_root / relative_path).resolve(strict=True)
        if not path.is_relative_to(asset_root):
            raise StageInputError(f"{label}.path resolves outside asset_root")
        content = path.read_bytes()
    except OSError as exc:
        raise StageInputError(f"unable to read {label}: {exc}") from exc

    expected = _sha256(_required(entry, "sha256", label), f"{label}.sha256")
    actual = hashlib.sha256(content).hexdigest()
    if actual != expected:
        raise StageInputError(
            f"{label} SHA-256 mismatch: expected {expected}, got {actual}"
        )
    return path, content, actual


def load_curriculum_assets(manifest_path: str | Path | None) -> CurriculumAssets:
    if manifest_path is None:
        raise StageInputError("curriculum.manifest is required for Stage 3")

    unresolved_path = Path(manifest_path).expanduser()
    try:
        path = unresolved_path.resolve(strict=True)
        manifest_bytes = path.read_bytes()
    except OSError as exc:
        raise StageInputError(
            f"unable to read curriculum manifest {unresolved_path}: {exc}"
        ) from exc

    manifest = _read_json_object(manifest_bytes, f"curriculum manifest {path}")
    if _integer(
        _required(manifest, "schema_version", "curriculum manifest"),
        "curriculum manifest.schema_version",
    ) != 1:
        raise StageInputError("unsupported curriculum manifest schema_version")

    asset_root_value = _text(
        _required(manifest, "asset_root", "curriculum manifest"),
        "curriculum manifest.asset_root",
    )
    asset_root_path = Path(asset_root_value)
    if asset_root_path.is_absolute():
        raise StageInputError("curriculum manifest.asset_root must be relative")
    try:
        asset_root = (path.parent / asset_root_path).resolve(strict=True)
    except OSError as exc:
        raise StageInputError(
            f"unable to resolve curriculum asset_root {asset_root_value!r}: {exc}"
        ) from exc
    if not asset_root.is_dir():
        raise StageInputError("curriculum manifest.asset_root must be a directory")

    manifest_id = _text(
        _required(manifest, "manifest_id", "curriculum manifest"),
        "curriculum manifest.manifest_id",
    )
    manifest_version = _text(
        _required(manifest, "manifest_version", "curriculum manifest"),
        "curriculum manifest.manifest_version",
    )
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    consumers = _required(manifest, "consumers", "curriculum manifest")
    if not isinstance(consumers, list) or "EXAMCHECKER" not in consumers:
        raise StageInputError(
            "curriculum manifest.consumers must include EXAMCHECKER"
        )

    profile = _object(
        _required(manifest, "profile", "curriculum manifest"),
        "curriculum manifest.profile",
    )
    profile_id = _text(
        _required(profile, "id", "curriculum manifest.profile"),
        "curriculum manifest.profile.id",
    )
    profile_version = _text(
        _required(profile, "version", "curriculum manifest.profile"),
        "curriculum manifest.profile.version",
    )

    gold = _object(
        _required(manifest, "curriculum_gold", "curriculum manifest"),
        "curriculum manifest.curriculum_gold",
    )
    gold_path, gold_bytes, gold_sha256 = _verified_asset(
        asset_root, gold, "curriculum Gold"
    )
    gold_id = _text(
        _required(gold, "id", "curriculum manifest.curriculum_gold"),
        "curriculum manifest.curriculum_gold.id",
    )
    gold_version = _text(
        _required(gold, "version", "curriculum manifest.curriculum_gold"),
        "curriculum manifest.curriculum_gold.version",
    )
    gold_entry_count = _integer(
        _required(gold, "entry_count", "curriculum manifest.curriculum_gold"),
        "curriculum manifest.curriculum_gold.entry_count",
        minimum=1,
    )
    actual_gold_entry_count = sum(
        1 for line in gold_bytes.splitlines() if line.strip()
    )
    if actual_gold_entry_count != gold_entry_count:
        raise StageInputError(
            "curriculum Gold entry count mismatch: "
            f"expected {gold_entry_count}, got {actual_gold_entry_count}"
        )

    d8 = _object(
        _required(manifest, "d8_reference", "curriculum manifest"),
        "curriculum manifest.d8_reference",
    )
    d8_id = _text(
        _required(d8, "id", "curriculum manifest.d8_reference"),
        "curriculum manifest.d8_reference.id",
    )
    d8_reference_sha256 = _sha256(
        _required(d8, "canonical_reference_sha256", "curriculum manifest.d8_reference"),
        "curriculum manifest.d8_reference.canonical_reference_sha256",
    )
    d8_gold_sha256 = _sha256(
        _required(d8, "source_gold_sha256", "curriculum manifest.d8_reference"),
        "curriculum manifest.d8_reference.source_gold_sha256",
    )
    if d8_gold_sha256 != gold_sha256:
        raise StageInputError("D8 reference source Gold hash does not match curriculum Gold")

    generator_model = _text(
        _required(d8, "generator_model", "curriculum manifest.d8_reference"),
        "curriculum manifest.d8_reference.generator_model",
    )
    generation_prompt_sha256 = _sha256(
        _required(d8, "generation_prompt_sha256", "curriculum manifest.d8_reference"),
        "curriculum manifest.d8_reference.generation_prompt_sha256",
    )
    source_entry_count = _integer(
        _required(d8, "source_entry_count", "curriculum manifest.d8_reference"),
        "curriculum manifest.d8_reference.source_entry_count",
        minimum=1,
    )
    if source_entry_count != gold_entry_count:
        raise StageInputError(
            "D8 source_entry_count does not match curriculum Gold entry_count"
        )
    reference_tokens = _integer(
        _required(d8, "reference_tokens", "curriculum manifest.d8_reference"),
        "curriculum manifest.d8_reference.reference_tokens",
        minimum=1,
    )
    if _required(d8, "qa_gold_used", "curriculum manifest.d8_reference") is not False:
        raise StageInputError("D8 reference must record qa_gold_used=false")

    d8_files = _object(
        _required(d8, "files", "curriculum manifest.d8_reference"),
        "curriculum manifest.d8_reference.files",
    )
    _, reference_bytes, reference_file_sha256 = _verified_asset(
        asset_root,
        _object(
            _required(d8_files, "reference_markdown", "D8 reference files"),
            "D8 reference files.reference_markdown",
        ),
        "D8 reference Markdown",
    )
    _, metadata_bytes, metadata_file_sha256 = _verified_asset(
        asset_root,
        _object(
            _required(d8_files, "reference_metadata", "D8 reference files"),
            "D8 reference files.reference_metadata",
        ),
        "D8 reference metadata",
    )
    _, prompt_bytes, generation_prompt_file_sha256 = _verified_asset(
        asset_root,
        _object(
            _required(d8_files, "generation_prompt", "D8 reference files"),
            "D8 reference files.generation_prompt",
        ),
        "D8 generation prompt",
    )
    source_gold_path, _, source_gold_file_sha256 = _verified_asset(
        asset_root,
        _object(
            _required(d8_files, "source_gold", "D8 reference files"),
            "D8 reference files.source_gold",
        ),
        "D8 source Gold",
    )
    if source_gold_path != gold_path or source_gold_file_sha256 != gold_sha256:
        raise StageInputError(
            "D8 source Gold must be the same file and hash as curriculum Gold"
        )

    metadata = _read_json_object(metadata_bytes, "D8 reference metadata")
    reference_text = _text(
        _required(metadata, "reference_text", "D8 reference metadata"),
        "D8 reference metadata.reference_text",
    )
    try:
        reference_markdown = reference_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise StageInputError("D8 reference Markdown is not valid UTF-8") from exc
    if reference_markdown != reference_text + "\n":
        raise StageInputError(
            "D8 reference Markdown must equal metadata.reference_text plus one LF"
        )
    if hashlib.sha256(reference_text.encode("utf-8")).hexdigest() != d8_reference_sha256:
        raise StageInputError("D8 canonical reference hash does not match its text")

    metadata_expectations = {
        "reference_sha256": d8_reference_sha256,
        "source_gold_sha256": gold_sha256,
        "generation_prompt_sha256": generation_prompt_sha256,
        "generator_model": generator_model,
        "source_entry_count": source_entry_count,
        "reference_tokens": reference_tokens,
        "qa_gold_used": False,
    }
    for key, expected in metadata_expectations.items():
        if metadata.get(key) != expected:
            raise StageInputError(
                f"D8 reference metadata.{key} does not match the shared manifest"
            )

    prompt = _read_json_object(prompt_bytes, "D8 generation prompt")
    prompt_expectations = {
        "prompt_sha256": generation_prompt_sha256,
        "source_gold_sha256": gold_sha256,
        "generator_model": generator_model,
        "source_entry_count": source_entry_count,
        "qa_gold_used": False,
    }
    for key, expected in prompt_expectations.items():
        if prompt.get(key) != expected:
            raise StageInputError(
                f"D8 generation prompt.{key} does not match the shared manifest"
            )

    scope_catalog = _object(
        _required(manifest, "scope_catalog", "curriculum manifest"),
        "curriculum manifest.scope_catalog",
    )
    scope_catalog_id = _text(
        _required(scope_catalog, "id", "curriculum manifest.scope_catalog"),
        "curriculum manifest.scope_catalog.id",
    )
    scope_catalog_version = _text(
        _required(scope_catalog, "version", "curriculum manifest.scope_catalog"),
        "curriculum manifest.scope_catalog.version",
    )
    scope_source_manifest_sha256 = _sha256(
        _required(
            scope_catalog, "source_manifest_sha256", "curriculum manifest.scope_catalog"
        ),
        "curriculum manifest.scope_catalog.source_manifest_sha256",
    )
    scope_baseline_input_manifest_sha256 = _sha256(
        _required(
            scope_catalog,
            "baseline_input_manifest_sha256",
            "curriculum manifest.scope_catalog",
        ),
        "curriculum manifest.scope_catalog.baseline_input_manifest_sha256",
    )
    scope_assets_value = _required(
        scope_catalog, "assets", "curriculum manifest.scope_catalog"
    )
    if not isinstance(scope_assets_value, list) or not scope_assets_value:
        raise StageInputError("curriculum manifest.scope_catalog.assets must be non-empty")
    scope_assets: list[ScopeAsset] = []
    seen_scope_ids: set[str] = set()
    seen_scope_hashes: set[str] = set()
    for index, value in enumerate(scope_assets_value):
        label = f"curriculum manifest.scope_catalog.assets[{index}]"
        asset = _object(value, label)
        scope_id = _text(_required(asset, "id", label), f"{label}.id")
        scope_group = _text(
            _required(asset, "scope_group", label), f"{label}.scope_group"
        )
        scope_label = _text(_required(asset, "label", label), f"{label}.label")
        baseline_items = _integer(
            _required(asset, "baseline_items", label),
            f"{label}.baseline_items",
        )
        digest = _sha256(_required(asset, "sha256", label), f"{label}.sha256")
        if scope_id in seen_scope_ids or digest in seen_scope_hashes:
            raise StageInputError(
                f"{label} duplicates a SCOPE asset id or SHA-256 digest"
            )
        seen_scope_ids.add(scope_id)
        seen_scope_hashes.add(digest)
        scope_assets.append(
            ScopeAsset(
                id=scope_id,
                scope_group=scope_group,
                label=scope_label,
                baseline_items=baseline_items,
                sha256=digest,
            )
        )

    return CurriculumAssets(
        manifest_path=path,
        manifest_id=manifest_id,
        manifest_version=manifest_version,
        manifest_sha256=manifest_sha256,
        profile_id=profile_id,
        profile_version=profile_version,
        gold_id=gold_id,
        gold_version=gold_version,
        gold_sha256=gold_sha256,
        d8_id=d8_id,
        d8_reference_text=reference_markdown,
        d8_reference_sha256=d8_reference_sha256,
        d8_reference_file_sha256=reference_file_sha256,
        d8_metadata_file_sha256=metadata_file_sha256,
        generation_prompt_sha256=generation_prompt_sha256,
        generation_prompt_file_sha256=generation_prompt_file_sha256,
        generator_model=generator_model,
        source_entry_count=source_entry_count,
        reference_tokens=reference_tokens,
        scope_catalog_id=scope_catalog_id,
        scope_catalog_version=scope_catalog_version,
        scope_source_manifest_sha256=scope_source_manifest_sha256,
        scope_baseline_input_manifest_sha256=scope_baseline_input_manifest_sha256,
        scope_assets=tuple(scope_assets),
    )
