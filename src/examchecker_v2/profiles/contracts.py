from __future__ import annotations

from typing import Any, Protocol

class Stage3Profile(Protocol):
    profile_id: str
    profile_version: str
    prompt_version: str
    schema_version: str
    classification_instructions: str

    @property
    def reference_text(self) -> str: ...

    @property
    def reference_id(self) -> str: ...

    @property
    def reference_sha256(self) -> str: ...

    @property
    def reference_file_sha256(self) -> str: ...

    @property
    def additional_output_fields(self) -> frozenset[str]: ...

    def output_schema(
        self,
        base_schema: dict[str, Any],
        available_answer_roles: set[str],
    ) -> dict[str, Any]: ...

    def classification_schema(
        self, available_answer_roles: set[str]
    ) -> dict[str, Any]: ...

    def condition_metadata(
        self, scope_sha256: str | None, *, require_registered_scope: bool = False
    ) -> dict[str, Any]: ...

    def validate_output(
        self, value: dict[str, Any], available_answer_roles: set[str]
    ) -> None: ...
