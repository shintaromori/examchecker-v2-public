from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from examchecker_v2.curriculum_assets import CurriculumAssets, ScopeAsset
from examchecker_v2.models import StageInputError, StageOutputError

_CLASSIFICATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "subject_unit_labels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string", "minLength": 1},
                    "unit": {"type": "string", "minLength": 1},
                },
                "required": ["subject", "unit"],
                "additionalProperties": False,
            },
        },
        "abstain": {"type": "boolean"},
        "rationale": {"type": "string", "minLength": 1},
    },
    "required": ["subject_unit_labels", "abstain", "rationale"],
    "additionalProperties": False,
}

@dataclass(frozen=True)
class HighSchoolMathProfile:
    assets: CurriculumAssets

    profile_id = "high_school_math"
    prompt_version = "high-school-math-stage3-split-v1"
    schema_version = "d8-subject-unit-classification-split-v1"
    classification_instructions = (
        "Classify the mathematical subject and unit of the knowledge actually "
        "used in supplied answer A and, when available, answer B, using names "
        "from the D8 reference. Classify A and B independently and return each "
        "result only in its own field. Use the question only to resolve context; "
        "do not classify the question. Do not assess answer correctness or SCOPE, "
        "and do not produce a verdict. Do not use Curriculum IDs. If no reliable "
        "subject/unit label can be assigned, set abstain=true and return an empty "
        "subject_unit_labels list. Return an object for a supplied answer and "
        "null only for an answer that was not supplied."
    )

    @property
    def reference_text(self) -> str:
        return self.assets.d8_reference_text

    @property
    def reference_id(self) -> str:
        return self.assets.d8_id

    @property
    def reference_sha256(self) -> str:
        return self.assets.d8_reference_sha256

    @property
    def reference_file_sha256(self) -> str:
        return self.assets.d8_reference_file_sha256

    @property
    def additional_output_fields(self) -> frozenset[str]:
        return frozenset({"curriculum_classification"})

    @property
    def profile_version(self) -> str:
        return self.assets.profile_version

    def output_schema(
        self,
        base_schema: dict[str, Any],
        available_answer_roles: set[str],
    ) -> dict[str, Any]:
        schema = deepcopy(base_schema)
        schema["properties"]["curriculum_classification"] = {
            "type": "object",
            "properties": {
                "target_answer_A": (
                    deepcopy(_CLASSIFICATION_SCHEMA)
                    if "target_answer" in available_answer_roles
                    else {"type": "null"}
                ),
                "independent_answer_B": (
                    deepcopy(_CLASSIFICATION_SCHEMA)
                    if "independent_answer" in available_answer_roles
                    else {"type": "null"}
                ),
            },
            "required": ["target_answer_A", "independent_answer_B"],
            "additionalProperties": False,
        }
        schema["required"] = [*schema["required"], "curriculum_classification"]
        return schema

    def classification_schema(
        self, available_answer_roles: set[str]
    ) -> dict[str, Any]:
        return self.output_schema(
            {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            available_answer_roles,
        )

    def condition_metadata(
        self,
        scope_sha256: str | None,
        *,
        require_registered_scope: bool = False,
    ) -> dict[str, Any]:
        scope_asset = (
            self.assets.scope_asset(scope_sha256) if scope_sha256 is not None else None
        )
        if (
            scope_sha256 is not None
            and scope_asset is None
            and require_registered_scope
        ):
            raise StageInputError(
                "SCOPE SHA-256 is not registered in the shared curriculum manifest: "
                f"{scope_sha256}"
            )

        return {
            "profile": {
                "id": self.profile_id,
                "version": self.profile_version,
                "prompt_version": self.prompt_version,
                "schema_version": self.schema_version,
            },
            "shared_manifest": {
                "id": self.assets.manifest_id,
                "version": self.assets.manifest_version,
                "sha256": self.assets.manifest_sha256,
            },
            "curriculum_gold": {
                "id": self.assets.gold_id,
                "version": self.assets.gold_version,
                "sha256": self.assets.gold_sha256,
            },
            "d8_reference": {
                "id": self.assets.d8_id,
                "canonical_sha256": self.assets.d8_reference_sha256,
                "file_sha256": self.assets.d8_reference_file_sha256,
                "metadata_file_sha256": self.assets.d8_metadata_file_sha256,
                "generation_prompt_sha256": self.assets.generation_prompt_sha256,
                "generation_prompt_file_sha256": (
                    self.assets.generation_prompt_file_sha256
                ),
                "generator_model": self.assets.generator_model,
                "source_entry_count": self.assets.source_entry_count,
                "reference_tokens": self.assets.reference_tokens,
            },
            "scope_catalog": {
                "id": self.assets.scope_catalog_id,
                "version": self.assets.scope_catalog_version,
                "source_manifest_sha256": (
                    self.assets.scope_source_manifest_sha256
                ),
                "baseline_input_manifest_sha256": (
                    self.assets.scope_baseline_input_manifest_sha256
                ),
                "selected_asset": self._scope_metadata(
                    scope_sha256, scope_asset
                ),
            },
        }

    def validate_output(
        self, value: dict[str, Any], available_answer_roles: set[str]
    ) -> None:
        classification = value.get("curriculum_classification")
        if not isinstance(classification, dict) or set(classification) != {
            "target_answer_A",
            "independent_answer_B",
        }:
            raise StageOutputError(
                "stage3 curriculum_classification must contain exactly "
                "target_answer_A and independent_answer_B"
            )

        errors: list[str] = []
        for field, role in (
            ("target_answer_A", "target_answer"),
            ("independent_answer_B", "independent_answer"),
        ):
            answer_classification = classification[field]
            if role not in available_answer_roles:
                if answer_classification is not None:
                    errors.append(
                        f"stage3 {field} must be null when {role} was not supplied"
                    )
                continue
            try:
                self._validate_answer_classification(field, answer_classification)
            except StageOutputError as exc:
                errors.append(str(exc))
        if errors:
            raise StageOutputError("; ".join(errors))

    @staticmethod
    def _scope_metadata(
        scope_sha256: str | None, scope_asset: ScopeAsset | None
    ) -> dict[str, Any] | None:
        if scope_sha256 is None:
            return None
        metadata: dict[str, Any] = {"sha256": scope_sha256}
        if scope_asset is None:
            metadata["asset_id"] = None
        else:
            metadata.update(
                {
                    "asset_id": scope_asset.id,
                    "scope_group": scope_asset.scope_group,
                    "label": scope_asset.label,
                    "baseline_items": scope_asset.baseline_items,
                }
            )
        return metadata

    @staticmethod
    def _validate_answer_classification(
        field: str, value: Any
    ) -> None:
        if not isinstance(value, dict) or set(value) != {
            "subject_unit_labels",
            "abstain",
            "rationale",
        }:
            raise StageOutputError(
                f"stage3 {field} classification has an invalid shape"
            )
        labels = value["subject_unit_labels"]
        abstain = value["abstain"]
        rationale = value["rationale"]
        if not isinstance(labels, list):
            raise StageOutputError(
                f"stage3 {field}.subject_unit_labels must be an array"
            )
        if type(abstain) is not bool:
            raise StageOutputError(f"stage3 {field}.abstain must be a boolean")
        if not isinstance(rationale, str) or not rationale.strip():
            raise StageOutputError(f"stage3 {field}.rationale must be non-empty")

        seen_labels: set[tuple[str, str]] = set()
        unique_labels: list[dict[str, Any]] = []
        for index, label in enumerate(labels):
            label_name = f"stage3 {field}.subject_unit_labels[{index}]"
            if not isinstance(label, dict) or set(label) != {"subject", "unit"}:
                raise StageOutputError(f"{label_name} has an invalid shape")
            subject = label["subject"]
            unit = label["unit"]
            if not isinstance(subject, str) or not subject.strip():
                raise StageOutputError(f"{label_name}.subject must be non-empty")
            if not isinstance(unit, str) or not unit.strip():
                raise StageOutputError(f"{label_name}.unit must be non-empty")
            key = (subject.strip(), unit.strip())
            if key not in seen_labels:
                seen_labels.add(key)
                unique_labels.append(label)

        if len(unique_labels) != len(labels):
            value["subject_unit_labels"] = unique_labels
        if abstain != (not unique_labels):
            raise StageOutputError(
                f"stage3 {field}.abstain must agree with subject_unit_labels"
            )
