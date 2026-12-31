"""UAT results imported from testing done outside PIOS.

A file is either the results JSON on its own or a zip holding results.json and screenshots/<name>.png.
Every count shown is worked out here from the checks in the file.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

MAX_UPLOAD = 400 * 1024 * 1024
MAX_JSON = 25 * 1024 * 1024
MAX_SCREENSHOT = 10 * 1024 * 1024
MAX_UNPACKED = 800 * 1024 * 1024
RESULTS = ("pass", "fail", "improve", "info", "blocked")
SEVERITIES = ("critical", "high", "medium", "low")
COVERAGE = ("done", "partial", "not_run")
SCREENSHOT_NAME = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9 _.-]{0,170}\.png$")
PNG = b"\x89PNG\r\n\x1a\n"


def _text(limit: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, max_length=limit)]


class UatError(ValueError):
    pass


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class UatCase(_Model):
    id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,60}$")]
    ref: _text(40) = ""
    module: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    result: Literal["pass", "fail", "improve", "info", "blocked"]
    severity: Literal["critical", "high", "medium", "low"] | None = None
    type: _text(80) = ""
    role: _text(80) = ""
    expected: _text(2000) = ""
    actual: _text(4000) = ""
    suggestion: _text(2000) = ""
    steps: list[_text(1000)] = Field(default_factory=list, max_length=100)
    screenshots: list[str] = Field(default_factory=list, max_length=10)


class UatCoverage(_Model):
    module: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    step: _text(20) = ""
    action: _text(400) = ""
    state: Literal["done", "partial", "not_run"]
    note: _text(1000) = ""


class UatRecord(_Model):
    module: _text(120) = ""
    name: _text(200)


_Line = _text(1000)


class UatFile(_Model):
    format: Literal["pios-uat-results"]
    version: Literal[1]
    round_key: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,80}$")]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    tested_on: _text(80) = ""
    environment: _text(200) = ""
    scope: _text(1000) = ""
    basis: _text(300) = ""
    summary: _text(4000) = ""
    urgent: list[_Line] = Field(default_factory=list, max_length=30)
    cases: list[UatCase] = Field(min_length=1, max_length=5000)
    coverage: list[UatCoverage] = Field(default_factory=list, max_length=2000)
    improvements: list[_Line] = Field(default_factory=list, max_length=200)
    observations: list[_Line] = Field(default_factory=list, max_length=200)
    questions: list[_Line] = Field(default_factory=list, max_length=200)
    remaining: list[_Line] = Field(default_factory=list, max_length=200)
    notes: list[_Line] = Field(default_factory=list, max_length=200)
    records: list[UatRecord] = Field(default_factory=list, max_length=2000)


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    if info.file_size > limit:
        raise UatError(f"{info.filename} is too large")
    with archive.open(info) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise UatError(f"{info.filename} is too large")
    return data


def _parse(raw: bytes) -> dict:
    if len(raw) > MAX_JSON:
        raise UatError("The results JSON is larger than 25 MB")
    try:
        parsed = UatFile.model_validate(json.loads(raw.decode("utf-8-sig")))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UatError("This file is not readable JSON") from exc
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise UatError(f"This is not a valid UAT results file ({where}: {first['msg']})") from exc
    data = parsed.model_dump()
    seen: set[str] = set()
    for number, case in enumerate(data["cases"], 1):
        if case["id"] in seen:
            raise UatError(f"The check id {case['id']} is used twice")
        seen.add(case["id"])
        case["ref"] = case["ref"] or f"TC-{number:03d}"
    for name in ("urgent", "improvements", "observations", "questions", "remaining", "notes"):
        data[name] = [line for line in data[name] if line]
    return data


def read_upload(filename: str, data: bytes, folder: Path) -> tuple[dict, int]:
    """Checks an upload and writes the screenshots its checks refer to into `folder`."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".json":
        results = _parse(data)
        if any(case["screenshots"] for case in results["cases"]):
            raise UatError("These results refer to screenshots. Import the zip file that holds them.")
        return results, 0
    if suffix != ".zip":
        raise UatError("Import a UAT results .zip or .json file")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = {info.filename: info for info in archive.infolist()}
            if "results.json" not in entries:
                raise UatError("The zip file has no results.json at the top level")
            results = _parse(_read(archive, entries["results.json"], MAX_JSON))
            wanted = sorted({name for case in results["cases"] for name in case["screenshots"]})
            total = 0
            plan = []
            for name in wanted:
                stem = name.split(".")[0].strip().upper()
                if (not SCREENSHOT_NAME.fullmatch(name) or ".." in name
                        or re.fullmatch(r"CON|PRN|AUX|NUL|COM\d|LPT\d", stem)):
                    raise UatError(f"Screenshot name {name[:80]!r} is not allowed; use plain PNG file names")
                info = entries.get(f"screenshots/{name}")
                if info is None:
                    raise UatError(f"Screenshot {name} is missing from the zip file")
                total += info.file_size
                if total > MAX_UNPACKED:
                    raise UatError("The screenshots in this zip file are too large")
                plan.append((name, info))
            if len({name.lower() for name in wanted}) != len(wanted):
                raise UatError("Two screenshots have names that differ only in capital letters")
            if plan:
                folder.mkdir(parents=True, exist_ok=True)
            for name, info in plan:
                image = _read(archive, info, MAX_SCREENSHOT)
                if not image.startswith(PNG):
                    raise UatError(f"Screenshot {name} is not a PNG image")
                (folder / name).write_bytes(image)
            return results, len(plan)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
        raise UatError("The zip file could not be opened") from exc


def folder_for(projects_root: Path, project_id: str, round_id: str) -> Path:
    return projects_root / project_id / "evidence" / "uat" / round_id


def finding_kind(case: dict) -> str | None:
    """Which kind of finding a check raises, if any."""
    result = case["result"]
    if result == "fail":
        return "bug"
    if result == "improve" or (result == "pass" and case.get("suggestion")):
        return "improvement"
    if result in ("info", "blocked"):
        return "observation"
    return None


def role_counts(cases: list[dict]) -> list[dict]:
    """Counts per role, in the order the roles first appear in the file."""
    roles: dict[str, dict] = {}
    for case in cases:
        role = case.get("role") or ""
        if not role:
            continue
        row = roles.setdefault(role, {"role": role, "total": 0, **{name: 0 for name in RESULTS},
                                      "bugs": {name: 0 for name in (*SEVERITIES, "unrated")}})
        row["total"] += 1
        row[case["result"]] += 1
        if case["result"] == "fail":
            row["bugs"][case.get("severity") or "unrated"] += 1
    return list(roles.values())


COVERAGE_RANK = {"not_run": 0, "partial": 1, "done": 2}


def _plain(text: str) -> str:
    text = re.sub(r"\([^)]*\)", " ", text.lower())
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _module_key(module: str) -> str:
    """Numbered modules match on their number, so "2. Organisation" and "2. Organisation (Branches)" are one."""
    numbered = re.match(r"\s*(\d+)\s*[.):-]", module)
    return f"#{int(numbered.group(1))}" if numbered else _plain(module) or module.lower()


def _step_key(step: dict) -> str:
    number = (step.get("step") or "").strip().rstrip(".").lower()
    if number:
        return str(int(number)) if number.isdecimal() else number
    return _plain(step.get("action") or "")


def overall_coverage(rounds: list[dict]) -> dict:
    """Workflow coverage across rounds, given oldest first as {id, title, basis, coverage}.

    Only rounds that share the newest round's basis are combined. Each step keeps its best state.
    """
    rounds = [row for row in rounds if row.get("coverage")]
    if not rounds:
        return {"basis": "", "rounds": [], "other_rounds": 0, "total": 0, **{name: 0 for name in COVERAGE},
                "modules": [], "steps": []}
    basis = (rounds[-1].get("basis") or "").strip()
    used = [row for row in rounds if (row.get("basis") or "").strip().lower() == basis.lower()]
    modules: dict[str, str] = {}
    steps: dict[tuple[str, str, int], dict] = {}
    for row in used:
        repeats: Counter = Counter()
        for step in row["coverage"]:
            module = _module_key(step["module"])
            modules.setdefault(module, step["module"])
            base = (module, _step_key(step))
            key = (*base, repeats[base])
            repeats[base] += 1
            seen = {"round_id": row["id"], "round": row["title"], "state": step["state"], "note": step.get("note") or ""}
            entry = steps.get(key)
            if entry is None:
                steps[key] = {"module": modules[module], "step": step.get("step") or "", "action": step.get("action") or "",
                              "state": step["state"], "rounds": [seen]}
                continue
            entry["rounds"].append(seen)
            if COVERAGE_RANK[step["state"]] > COVERAGE_RANK[entry["state"]]:
                entry["state"] = step["state"]

    module_index = {module: index for index, module in enumerate(modules)}
    step_index = {key: index for index, key in enumerate(steps)}

    def order(key: tuple[str, str, int]):
        module, step, repeat = key
        module_at = (0, int(module[1:])) if module.startswith("#") else (1, module_index[module])
        step_at = (0, int(step)) if step.isdecimal() else (1, step_index[key])
        return module_at, step_at, repeat

    ordered = [steps[key] for key in sorted(steps, key=order)]
    by_module: dict[str, dict] = {}
    for entry in ordered:
        line = by_module.setdefault(entry["module"], {"module": entry["module"], "total": 0, **{name: 0 for name in COVERAGE}})
        line["total"] += 1
        line[entry["state"]] += 1
    counts = Counter(entry["state"] for entry in ordered)
    return {
        "basis": basis,
        "rounds": [{"id": row["id"], "title": row["title"], "total": len(row["coverage"]),
                    "done": sum(step["state"] == "done" for step in row["coverage"])} for row in used],
        "other_rounds": len(rounds) - len(used),
        "total": len(ordered), **{name: counts[name] for name in COVERAGE},
        "modules": list(by_module.values()),
        "steps": ordered,
    }


def summarize(results: dict) -> dict:
    cases = results["cases"]
    counts = Counter(case["result"] for case in cases)
    bugs = Counter(case.get("severity") or "unrated" for case in cases if case["result"] == "fail")
    coverage = Counter(step["state"] for step in results["coverage"])
    modules: dict[str, dict] = {}
    for case in cases:
        row = modules.setdefault(case["module"], {"module": case["module"], "total": 0, **{name: 0 for name in RESULTS}})
        row["total"] += 1
        row[case["result"]] += 1
    kinds = Counter(finding_kind(case) for case in cases)
    return {
        "title": results["title"], "tested_on": results["tested_on"], "environment": results["environment"],
        "total": len(cases), "results": {name: counts[name] for name in RESULTS},
        "bugs": {name: bugs[name] for name in (*SEVERITIES, "unrated")},
        "coverage": {"total": len(results["coverage"]), **{name: coverage[name] for name in COVERAGE}},
        "findings": {
            "bugs": kinds["bug"],
            "improvements": kinds["improvement"] + len(results["improvements"]),
            "observations": kinds["observation"] + len(results["observations"]),
            "questions": len(results["questions"]),
        },
        "modules": list(modules.values()),
        "roles": role_counts(cases),
    }
