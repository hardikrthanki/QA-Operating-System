from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.paths import merge_directory_without_overwrite
from app.schemas import ProjectCreate
from app.services import normalize_profile, requirement_candidates


def test_project_input_validation_rejects_empty_name():
    with pytest.raises(ValidationError):
        ProjectCreate(name=" ")


def test_project_profiles_reject_secret_shaped_fields():
    with pytest.raises(ValueError, match="Credential Manager"):
        normalize_profile({"api": {"access_token": "should-not-be-here"}})


def test_requirement_candidates_keep_heading_and_line_provenance():
    candidates = requirement_candidates("# Account access\n\nA registered user can reset an account password by email.")
    assert len(candidates) == 1
    assert candidates[0][0].startswith("A registered user")
    assert "Account access" in candidates[0][1]
    assert "Line 3" in candidates[0][1]


def test_reconnect_merges_without_overwrite_or_copying_secrets(tmp_path: Path):
    old = tmp_path / "old"
    new = tmp_path / "current"
    (old / "specs").mkdir(parents=True)
    (old / "evidence").mkdir()
    (old / "specs" / "spec.md").write_text("Recovered spec", encoding="utf-8")
    (old / "specs" / ".env").write_text("SHOULD_NOT_COPY=secret", encoding="utf-8")
    (old / "evidence" / "run.log").write_text("Recovered evidence", encoding="utf-8")
    (new / "specs").mkdir(parents=True)
    (new / "specs" / "spec.md").write_text("Current copy", encoding="utf-8")

    copied = merge_directory_without_overwrite(old, new)

    assert (new / "specs" / "spec.md").read_text(encoding="utf-8") == "Current copy"
    recovered = list((new / "specs").glob("spec.recovered-*.md"))
    assert len(recovered) == 1
    assert recovered[0].read_text(encoding="utf-8") == "Recovered spec"
    assert (new / "evidence" / "run.log").exists()
    assert not (new / "specs" / ".env").exists()
    assert len(copied) == 2
