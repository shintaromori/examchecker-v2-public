from __future__ import annotations

from pathlib import Path

from examchecker_v2.curriculum_assets import load_curriculum_assets
from examchecker_v2.models import StageInputError
from examchecker_v2.profiles.contracts import Stage3Profile
from examchecker_v2.profiles.high_school_math import HighSchoolMathProfile

SUPPORTED_STAGE3_PROFILES = {"high_school_math"}


def load_stage3_profile(
    profile_id: str | None,
    manifest_path: str | Path | None,
) -> Stage3Profile:
    if profile_id is None:
        raise StageInputError("curriculum.profile is required for Stage 3")
    if profile_id not in SUPPORTED_STAGE3_PROFILES:
        raise StageInputError(f"unsupported Stage 3 profile: {profile_id}")
    assets = load_curriculum_assets(manifest_path)
    if assets.profile_id != profile_id:
        raise StageInputError(
            "curriculum manifest profile does not match configured profile: "
            f"{assets.profile_id!r} != {profile_id!r}"
        )
    return HighSchoolMathProfile(assets)
