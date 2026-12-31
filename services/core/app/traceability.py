from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from io import BytesIO
from pathlib import Path

from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import case_writer
from .analysis_insights import _quote, document_insights, document_summary, explain_rule
from .audit import record_event
from .models import BusinessRule, Project, ProjectSetting, Requirement, SourceRegistry, TestCase
from .schemas import SourceAnalysis
from .security import EXTRA_SECURITY_TYPES, SECURITY_CATEGORIES, is_security_type, security_meta, security_steps, security_test_data

DETAILS_VERSION = 12
ANALYSIS_VERSION = 4
GENERIC_STEPS = {
    "open the application",
    "provide valid information",
    "submit the action",
    "provide invalid or missing information",
    "use the minimum and maximum allowed values",
    "submit each boundary value",
    "complete the action once",
    "repeat the same action",
    "review the resulting state",
    "prepare valid data for:",
    "perform the documented action.",
    "observe the immediate system response.",
    "confirm the stored or displayed result matches the requirement.",
    "attempt the action with invalid or missing information for:",
    "enter the lowest allowed value for:",
    "enter the highest allowed value for:",
    "complete this action once:",
    "repeat the same action.",
    "compare the resulting state with the first result.",
}
RULE_HINTS = ("must", "shall", "should", "cannot", "required", "only after", "only if", "never")
DEPENDENCY_HINTS = ("stripe", "payment", "email", "broker", "invoice", "api", "database", "notification", "audit")
RISK_HINTS = ("fail", "refund", "delete", "conflict", "loss", "disconnect", "retry", "grace", "unauthorized")
QUESTION_HINTS = ("tbd", "unresolved", "to be confirmed", "conflict", "not specified", "?")
GAP_HINTS = ("tbd", "to be confirmed", "to be finalized", "not specified", "not defined", "missing", "unclear", "where applicable", "if applicable")
ANALYSIS_SECTIONS = (
    ("understanding", "flows"),
    ("business_rules", "business_rules"),
    ("dependencies", "dependencies"),
    ("risks", "risks"),
    ("questions", "questions"),
    ("assumptions", "assumptions"),
    ("gaps", "gaps"),
)


HEADER_ROLES: list[tuple[str, tuple[str, ...]]] = [
    ("outcome", ("done when", "expected", "result", "outcome", "output", "acceptance")),
    ("next", ("next step", "next")),
    ("where", ("where", "menu", "navigation", "path", "location")),
    ("actor", ("who", "role", "owner", "responsible", "performed by", "user", "uses it", "team")),
    ("number", ("step", "#", "no", "no.", "sr", "s.no", "sl", "seq", "order")),
    ("phase", ("phase", "stage", "section", "category", "group")),
    ("action", ("what", "description", "details", "action", "task", "purpose", "does", "need to do", "function", "rule", "requirement")),
    ("name", ("module", "feature", "name", "screen", "title", "item", "control", "check", "field")),
]


NUMBERED_BOX = re.compile(r"^\d+[.)]\s")
ARROWS = {"→", "->", "←", "<-", "↓", "↑"}


def _is_navigation(filled: list[str]) -> bool:
    if all(not re.search(r"[A-Za-z]", cell) for cell in filled):
        return True
    linked = filled[0].startswith(("←", "<-")) or filled[-1].endswith(("→", "->"))
    return linked and all(len(cell) <= 70 for cell in filled)


def _readable_sheet(name: str) -> str:
    text_value = re.sub(r"^\d+[_\-\s.]*", "", name).replace("_", " ").strip()
    return text_value or name


def _cell(value: object) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _header_role(header: str) -> str:
    lowered = header.casefold().strip(" :")
    for role, words in HEADER_ROLES:
        for word in words:
            if lowered == word or re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", lowered):
                return role
    return "other"


def _looks_like_header(cells: list[str]) -> bool:
    filled = [cell for cell in cells if cell]
    if len(filled) < 3 or any(len(cell) > 45 for cell in filled):
        return False
    if any(NUMBERED_BOX.match(cell) for cell in filled):
        return False
    if sum(cell.replace(".", "").isdigit() for cell in filled) > 0:
        return False
    return sum(_header_role(cell) != "other" for cell in filled) >= 2


def _row_sentence(cells: list[str], headers: list[str]) -> str:
    roles: dict[str, str] = {}
    extras: list[str] = []
    for index, value in enumerate(cells):
        if not value:
            continue
        header = headers[index] if index < len(headers) else ""
        role = _header_role(header) if header else "other"
        if role in ("number", "next") or value in {"→", "->"}:
            continue
        if role in roles or role == "other":
            extras.append(f"{header}: {value}" if header else value)
        else:
            roles[role] = value.rstrip(". ")
    name, action = roles.get("name"), roles.get("action")
    main = f"{name}: {action}" if name and action else (action or name or "")
    details = []
    if roles.get("actor"):
        details.append(f"Who: {roles['actor']}")
    if roles.get("where"):
        details.append(f"Where: {roles['where']}")
    if roles.get("outcome"):
        details.append(f"Done when: {roles['outcome']}")
    details.extend(extras)
    if not main:
        return "; ".join(details)
    return main + (" — " + "; ".join(details) if details else "")


def extract_excel_text(path: Path) -> str:
    workbook = load_workbook(str(path), data_only=True, read_only=True)
    try:
        blocks: list[str] = []
        for sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
            title = _readable_sheet(sheet_name)
            sheet_blocks: list[str] = []
            headers: list[str] = []
            for row_index, row in enumerate(sheet.iter_rows(values_only=True), 1):
                cells = [_cell(value) for value in row]
                filled = [cell for cell in cells if cell]
                if not filled or _is_navigation(filled):
                    continue
                if sum(bool(NUMBERED_BOX.match(cell)) for cell in filled) >= 3:
                    continue
                if _looks_like_header(cells):
                    headers = cells
                    continue
                if len(filled) == 1:
                    text_value = filled[0]
                    if len(text_value.split()) <= 8 and not text_value.endswith((".", "→")):
                        sheet_blocks.append(f"# {title} - {text_value}"[:100] if not text_value.startswith(title) else f"# {text_value}"[:100])
                    elif not text_value.endswith("→"):
                        sheet_blocks.append(f"{text_value}  [Row {row_index} · {title}]")
                    continue
                if headers:
                    sentence = _row_sentence(cells, headers)
                else:
                    sentence = " — ".join(cell for cell in filled if cell not in {"→", "->"})
                phase = ""
                if headers:
                    for index, header in enumerate(headers):
                        if header and _header_role(header) == "phase" and index < len(cells) and cells[index]:
                            phase = cells[index]
                            break
                section = f"{title} - {phase}" if phase else title
                if sentence and len(sentence.split()) >= 3:
                    sheet_blocks.append(f"{sentence}  [Row {row_index} · {section[:90]}]")
            if sheet_blocks:
                blocks.append(f"# {title}")
                blocks.extend(sheet_blocks)
        return "\n".join(blocks)
    finally:
        workbook.close()


def _table_rows(rows: list[list[str]], section: str, start: int = 0) -> list[str]:
    """Table rows in the same labelled form as Excel rows."""
    blocks: list[str] = []
    headers: list[str] = []
    for offset, row in enumerate(rows, 1):
        cells = [_cell(value) for value in row]
        filled = [cell for cell in cells if cell]
        if not filled or _is_navigation(filled):
            continue
        if _looks_like_header(cells):
            headers = cells
            continue
        if headers:
            sentence = _row_sentence(cells, headers)
        elif len(filled) == 2 and filled[0].casefold().strip(" :") in {"what it does", "purpose", "overview", "before you start",
                                                                       "prerequisites", "pre-requisites", "after you finish"}:
            sentence = f"{filled[0].strip(' :')} — {filled[1]}"
        else:
            sentence = " — ".join(filled)
        if sentence and len(sentence.split()) >= 3:
            blocks.append(f"{sentence}  [Row {start + offset} · {section[:90]}]")
    return blocks


def extract_docx_text(path: Path, split_lines: bool = True) -> str:
    """Paragraphs and table rows in document order. Paragraph numbers count only body paragraphs."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(str(path))
    blocks, heading, index, row_count = [], None, 0, 0
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "tbl":
            table = Table(child, document)
            rows = []
            for row in table.rows:
                cells, previous = [], None
                for cell in row.cells:
                    # Merged cells repeat the same cell; keep the text once.
                    cells.append("" if cell._tc is previous else cell.text)
                    previous = cell._tc
                rows.append(cells)
            blocks.extend(_table_rows(rows, (heading or "Document").replace("]", ")"), row_count))
            row_count += len(rows)
            continue
        if tag != "p":
            continue
        index += 1
        paragraph = Paragraph(child, document)
        content = paragraph.text.strip()
        if not content:
            continue
        if paragraph.style is not None and (paragraph.style.name or "").lower().startswith("heading"):
            heading = content[:100]
            blocks.append(f"# {content}")
            continue
        citation = f"  [Paragraph {index}" + (f" · {heading}" if heading else "") + "]"
        for part in content.splitlines() if split_lines else [content]:
            part = part.strip()
            if part:
                blocks.append(part + citation)
    return "\n".join(blocks)


def extract_csv_text(path: Path, name: str) -> str:
    import csv

    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    title = _readable_sheet(Path(name).stem).replace("]", ")")
    return "\n".join([f"# {title}", *_table_rows(rows, title)])


def extract_source_text(source: SourceRegistry) -> str:
    path = Path(source.stored_file_path)
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        return extract_excel_text(path)
    if path.suffix.lower() == ".docx":
        return extract_docx_text(path)
    return path.read_text(encoding="utf-8-sig")


def _analysis_name(source_id: str) -> str:
    return f"source_analysis:{source_id}"


def load_analysis(db: Session, project_id: str, source_id: str) -> SourceAnalysis | None:
    setting = db.scalars(select(ProjectSetting).where(
        ProjectSetting.project_id == project_id,
        ProjectSetting.name == _analysis_name(source_id),
    )).first()
    if setting is None:
        return None
    payload = json.loads(setting.value_json)
    if "gaps" not in payload:
        source = db.get(SourceRegistry, source_id)
        payload["gaps"] = extract_gaps(extract_source_text(source)) if source else []
        analysis = SourceAnalysis.model_validate(payload)
        save_analysis(db, project_id, analysis)
        return analysis
    return SourceAnalysis.model_validate(payload)


def save_analysis(db: Session, project_id: str, analysis: SourceAnalysis) -> None:
    setting = db.scalars(select(ProjectSetting).where(
        ProjectSetting.project_id == project_id,
        ProjectSetting.name == _analysis_name(analysis.source_id),
    )).first()
    payload = analysis.model_dump_json()
    if setting is None:
        from uuid import uuid4
        db.add(ProjectSetting(id=str(uuid4()), project_id=project_id, name=_analysis_name(analysis.source_id), value_json=payload))
    else:
        setting.value_json = payload


def _paragraphs(extracted: str) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    section = "Document"
    for index, raw in enumerate(extracted.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            section = line.lstrip("# ")[:100]
            continue
        citation = re.search(r"\[(Paragraph|Row)\s+(\d+)(?:\s*·\s*([^\]]+))?\]", line)
        text_value = re.sub(r"\s*\[(?:Paragraph|Row|Line)\s+\d+(?:\s*·\s*[^\]]+)?\]\s*$", "", line).strip()
        if citation:
            ref = f"{citation.group(1)} {citation.group(2)}" + (f" · {citation.group(3).strip()}" if citation.group(3) else f" · {section}")
        else:
            ref = f"Line {index} · {section}"
        if text_value:
            rows.append((text_value, ref))
    return rows


def _item(title: str, description: str, ref: str, basis: str = "explicit", severity: str | None = None, **extra: object) -> dict:
    return {
        "title": title[:200],
        "description": description[:4000],
        "source_refs": [ref] if ref else [],
        "basis": basis,
        "severity": severity,
        **{key: value for key, value in extra.items() if value},
    }


def build_source_analysis(source: SourceRegistry, extracted: str) -> SourceAnalysis:
    rows = _paragraphs(extracted)
    flows, rules, dependencies, risks, questions, assumptions, gaps = [], [], [], [], [], [], []
    seen: set[str] = set()

    def add(bucket: list, title: str, description: str, ref: str, basis: str = "explicit", severity: str | None = None, limit: int = 40, **extra: object) -> None:
        key = f"{id(bucket)}|{title}|{description[:80]}".casefold()
        if key in seen or len(bucket) >= limit:
            return
        seen.add(key)
        bucket.append(_item(title, description, ref, basis, severity, **extra))

    headings = [line.lstrip("# ").strip() for line in extracted.splitlines() if line.startswith("#")]
    insights = document_insights(rows, headings)
    buckets = {"flows": flows, "rules": rules, "dependencies": dependencies, "risks": risks, "questions": questions, "assumptions": assumptions, "gaps": gaps}
    for name, items in insights.items():
        for item in items:
            before = len(buckets[name])
            add(buckets[name], item["title"], item["description"], item["source_refs"][0] if item["source_refs"] else "", item["basis"], item["severity"], limit=100,
                evidence=item.get("evidence"), reason=item.get("reason"), impact=item.get("impact"))
            if len(buckets[name]) > before and item["source_refs"]:
                buckets[name][-1]["source_refs"] = item["source_refs"][:12]
    specific = {name: len(items) >= 3 for name, items in insights.items()}

    if not specific["flows"]:
        for heading in headings[:12]:
            related = next((text for text, ref in rows if heading.casefold() in ref.casefold() or heading.casefold() in text.casefold()), heading)
            flow_ref = next((ref for text, ref in rows if heading.casefold() in ref.casefold()), heading)
            add(flows, heading[:80], related if related != heading else f"The document describes the {heading} journey.", flow_ref,
                evidence=_quote(related, flow_ref) if related != heading else f"The document has a section called '{heading}'.",
                reason=f"'{heading}' is its own section in the document, so we treat it as one journey a user goes through.",
                impact=f"Go through '{heading}' from start to end once.\nThen, for each rule in this section, try to break it — the system should stop you.")

    for text_value, ref in rows:
        lowered = text_value.casefold()
        words = text_value.split()
        if len(words) < 4:
            continue
        quote = _quote(text_value, ref)

        def hit(hints: tuple[str, ...]) -> str:
            return next((hint for hint in hints if hint in lowered), "")

        section = ref.split("·", 1)[1].strip() if "·" in ref else "the document"
        if not specific["rules"] and hit(RULE_HINTS):
            reason, impact = explain_rule(text_value, f"'{section}'", ref)
            add(rules, text_value[:80], text_value, ref, evidence=quote, reason=reason, impact=impact)
        clean = re.sub(r"[()]", "", text_value).strip("•·-– ").rstrip(".").strip()
        short = clean if len(clean) <= 90 else clean[:89].rsplit(" ", 1)[0] + "…"
        brief = clean if len(clean) <= 50 else clean[:49].rsplit(" ", 1)[0] + "…"
        if not specific["dependencies"] and (word := hit(DEPENDENCY_HINTS)):
            found = re.search(re.escape(word), text_value, re.I)
            name = found.group(0) if found.start() > 0 and found.group(0)[:1].isupper() else f"the {word}"
            add(dependencies, f"{section}: depends on {name}",
                f"“{short}” only works if {name} is working. If {name} is down, slow or returns an error, this part of {section} fails too.",
                ref, "inferred", evidence=quote,
                reason=f"This part needs {name} to work, and {name} is a separate part of the system.",
                impact=f"Should work: with {name} working, “{short}” happens.\nShould fail safely: turn {name} off — a clear message appears and nothing is half-saved.")
        if not specific["risks"] and (word := hit(RISK_HINTS)):
            severity = "high" if any(term in lowered for term in ("delete", "loss", "conflict", "fail")) else "medium"
            add(risks, f"{section}: {brief}",
                f"The document promises: “{short}”. If the system handles this '{word}' case differently, the user gets a result the document does not allow.",
                ref, "inferred", severity, evidence=quote,
                reason=f"The document itself talks about a '{word}' situation, so it is expected to happen in real use.",
                impact=f"Make the '{word}' situation happen and check the result matches the document.\nDo it twice in a row — nothing is lost or doubled.")
        if not specific["questions"] and (word := hit(QUESTION_HINTS)):
            add(questions, f"{section}: not decided yet — {brief}",
                f"The document has not decided this yet: “{short}”. Someone needs to give the final answer.",
                ref, "inferred", evidence=quote,
                reason=f"The document leaves this open (it says '{word}').",
                impact="Ask the team to decide this.\nUntil they do, tests that depend on it have no clear expected result.")
        if not specific["gaps"] and (word := hit(GAP_HINTS)):
            add(gaps, f"{section}: missing detail — {brief}",
                f"The document says “{short}” but leaves out the actual detail (it says '{word}'). Until the team fills it in, testers do not know the expected result.",
                ref, "inferred", "medium", evidence=quote,
                reason=f"The document says '{word}' here instead of giving the detail.",
                impact="Ask the team for the missing detail.\nThen write one test where it works and one where it should be blocked.")

    if not flows and rows:
        add(flows, "Main document flow", rows[0][0], rows[0][1])
    if not rules:
        for text_value, ref in rows[:8]:
            if len(text_value.split()) >= 6:
                add(rules, text_value[:80], text_value, ref, "inferred")
    if not assumptions:
        add(assumptions, "First-pass reading", "This analysis was generated locally from the uploaded document and still needs human review.", rows[0][1] if rows else "Document", "inferred")
    summary_bits = [text for text, _ref in rows[:4]]
    summary = " ".join(summary_bits)[:2000] or f"{source.file_name} was uploaded and is ready for review."
    if source.file_name.lower().endswith((".xlsx", ".xlsm")):
        sheets = [heading for heading in headings if " - " not in heading]
        listed = ", ".join(sheets[:15]) + (f" and {len(sheets) - 15} more" if len(sheets) > 15 else "")
        intro = " ".join(text for text, _ref in rows[:2])
        summary = (f"{source.file_name} is an Excel workbook with {len(sheets)} sheets ({listed}). "
                   f"{len(rows)} rows were read; each row is shown with its column labels (Who, Where, Done when). {intro}")[:2000]
    summary = document_summary(source.file_name, rows, headings) or summary
    return SourceAnalysis(
        source_id=source.id,
        source_hash=source.file_hash,
        source_file_name=source.file_name,
        analyzed_at=datetime.now(timezone.utc),
        status="draft",
        summary=summary,
        flows=flows[:50],
        business_rules=rules[:100],
        dependencies=dependencies[:100],
        risks=risks[:100],
        questions=questions[:100],
        assumptions=assumptions[:100],
        gaps=gaps[:100],
        analysis_note="Generated locally after upload. Review every tab against the source document before approval.",
        generator_version=ANALYSIS_VERSION,
    )


def extract_gaps(extracted: str) -> list[dict]:
    gaps: list[dict] = []
    seen: set[str] = set()
    for text_value, ref in _paragraphs(extracted):
        lowered = text_value.casefold()
        if len(text_value.split()) < 4 or not any(hint in lowered for hint in GAP_HINTS):
            continue
        key = text_value[:80].casefold()
        if key in seen or len(gaps) >= 40:
            continue
        seen.add(key)
        gaps.append(_item(text_value[:80], text_value, ref, "inferred", "medium"))
    return gaps


def ensure_analysis(db: Session, project_id: str, source: SourceRegistry, extracted: str | None = None) -> SourceAnalysis:
    existing = load_analysis(db, project_id, source.id)
    if existing is not None:
        sync_business_rules(db, project_id, existing)
        return existing
    analysis = build_source_analysis(source, extracted or extract_source_text(source))
    save_analysis(db, project_id, analysis)
    record_event(db, project_id=project_id, action="source.analysis.created", entity_type="source_analysis", entity_id=source.id, details={"business_rules": len(analysis.business_rules), "gaps": len(analysis.gaps), "questions": len(analysis.questions)})
    sync_business_rules(db, project_id, analysis)
    return analysis


def _match_requirement(requirements: list[Requirement], rule_text: str, page_ref: str | None) -> Requirement | None:
    needle = _normalize_text(rule_text)
    best: tuple[int, Requirement] | None = None
    for item in requirements:
        score = 0
        haystack = _normalize_text(item.rule_text)
        if page_ref and item.page_ref and page_ref.casefold() == item.page_ref.casefold():
            score += 4
        rule_section = page_ref.split("·", 1)[1].strip().casefold() if page_ref and "·" in page_ref else ""
        req_section = item.page_ref.split("·", 1)[1].strip().casefold() if item.page_ref and "·" in item.page_ref else ""
        if rule_section and req_section and rule_section == req_section:
            score += 2
        if needle and haystack and (needle in haystack or haystack in needle):
            score += 3
        overlap = len(_tokens(rule_text) & _tokens(item.rule_text))
        if overlap >= 2:
            score += overlap
        if score and (best is None or score > best[0]):
            best = (score, item)
    return best[1] if best else None


def sync_business_rules(db: Session, project_id: str, analysis: SourceAnalysis) -> None:
    from uuid import uuid4

    existing = db.scalars(select(BusinessRule).where(BusinessRule.project_id == project_id, BusinessRule.source_id == analysis.source_id)).all()
    by_text = {item.rule_text.casefold(): item for item in existing}
    requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.source_id == analysis.source_id)).all()
    for item in analysis.business_rules:
        text_value = (item.description or item.title).strip()
        if not text_value:
            continue
        page_ref = item.source_refs[0] if item.source_refs else None
        match = _match_requirement(requirements, text_value, page_ref)
        rule = by_text.get(text_value.casefold())
        if rule is None:
            rule = BusinessRule(
                id=str(uuid4()), project_id=project_id, source_id=analysis.source_id,
                requirement_id=match.id if match else None, page_ref=page_ref, rule_text=text_value,
                provenance="imported", approval_status="pending",
            )
            db.add(rule)
            by_text[text_value.casefold()] = rule
        else:
            rule.requirement_id = match.id if match else rule.requirement_id
            rule.page_ref = page_ref or rule.page_ref
    db.flush()
    rules_by_requirement = {rule.requirement_id: rule for rule in by_text.values() if rule.requirement_id}
    for case in db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.requirement_id.is_not(None))).all():
        linked = rules_by_requirement.get(case.requirement_id)
        if linked:
            case.rule_id = linked.id


def _tokens(value: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9]{4,}", value.casefold())}


def _doc_paragraphs(value: str | None) -> set[int]:
    if not value:
        return set()
    numbers: set[int] = set()
    for match in re.finditer(r"(?:paragraph|¶)\s*(\d+)(?:\s*[–-]\s*(\d+))?", value.casefold()):
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if end < start:
            start, end = end, start
        if end - start <= 400:
            numbers.update(range(start, end + 1))
        else:
            numbers.update({start, end})
    return numbers


def _item_paragraphs(item) -> set[int]:
    refs = item.source_refs if hasattr(item, "source_refs") else (item.get("source_refs") or [])
    paragraphs: set[int] = set()
    for ref in refs:
        paragraphs |= _doc_paragraphs(ref)
    return paragraphs


def _paragraph_distance(requirement_paragraphs: set[int], item_paragraphs: set[int]) -> int:
    if not requirement_paragraphs or not item_paragraphs:
        return 999
    if requirement_paragraphs & item_paragraphs:
        return 0
    return min(abs(left - right) for left in requirement_paragraphs for right in item_paragraphs)


def _use_cases(value: str | None) -> set[str]:
    if not value:
        return set()
    return set(re.findall(r"use case\s+(\d+)", value.casefold()))


def _normalize_text(value: str) -> str:
    cleaned = value.lstrip("*-• \t").strip()
    return re.sub(r"\s+", " ", cleaned).casefold()


def locate_requirement_ref(extracted: str, rule_text: str, current_ref: str | None = None) -> str | None:
    needle = _normalize_text(rule_text)
    if not needle:
        return None
    current_section = current_ref.split("·", 1)[1].strip().casefold() if current_ref and "·" in current_ref else ""
    matches: list[tuple[int, str]] = []
    for text_value, ref in _paragraphs(extracted):
        haystack = _normalize_text(text_value)
        exact = needle == haystack
        contained = len(needle) >= 8 and needle in haystack
        if not exact and not contained:
            continue
        score = 2 if exact else 1
        if current_section and current_section in ref.casefold():
            score += 2
        matches.append((score, ref))
    if not matches:
        return None
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def repair_requirement_refs(requirements: list[Requirement], extracted: str) -> int:
    updated = 0
    for item in requirements:
        located = locate_requirement_ref(extracted, item.rule_text, item.page_ref)
        if located and item.page_ref != located:
            item.page_ref = located
            updated += 1
    return updated


def related_findings(analysis: SourceAnalysis | None, requirement: Requirement | None, case: TestCase | None = None) -> dict[str, list[dict]]:
    related = {name: [] for name, _field in ANALYSIS_SECTIONS}
    if analysis is None:
        return related
    page_ref = requirement.page_ref if requirement else None
    section = page_ref.split("·", 1)[1].strip() if page_ref and "·" in page_ref else ""
    haystack = " ".join(filter(None, [
        requirement.rule_text if requirement else "",
        page_ref or "",
        section,
        case.title if case else "",
        case.expected_result if case else "",
    ]))
    common = {"overlay", "strategists", "portfolio", "document", "paragraph", "users", "user", "plan", "plans"}
    tokens = _tokens(haystack) - common
    req_paras = _doc_paragraphs(page_ref)

    def score_item(item) -> tuple[int, dict] | None:
        refs_text = " ".join(item.source_refs)
        item_paras: set[int] = set()
        for ref in item.source_refs:
            item_paras |= _doc_paragraphs(ref)
        overlap = len(tokens & (_tokens(f"{item.title} {item.description} {refs_text}") - common))
        ref_hit = bool(req_paras & item_paras)
        section_hit = bool(section) and section.casefold() in refs_text.casefold()
        if ref_hit or section_hit or overlap >= 2:
            return ((8 if ref_hit else 0) + (3 if section_hit else 0) + overlap, item.model_dump(mode="json"))
        if overlap >= 1:
            return (overlap, item.model_dump(mode="json"))
        return None

    for name, field in ANALYSIS_SECTIONS:
        items = analysis.flows if field == "flows" else getattr(analysis, field)
        scored = [pair for pair in (score_item(item) for item in items) if pair and pair[0] >= 2]
        scored.sort(key=lambda pair: (_paragraph_distance(req_paras, _item_paragraphs(pair[1])), -pair[0]))
        related[name] = [item for _score, item in scored[:3]]

    use_cases = set()
    understanding_items = analysis.flows
    paragraph_journeys = []
    for item in understanding_items:
        item_paras: set[int] = set()
        for ref in item.source_refs:
            item_paras |= _doc_paragraphs(ref)
        if req_paras & item_paras:
            paragraph_journeys.append(item.model_dump(mode="json"))
            use_cases |= _use_cases(" ".join(item.source_refs))
    if paragraph_journeys:
        related["understanding"] = paragraph_journeys[:3]
    elif related["understanding"]:
        related["understanding"] = related["understanding"][:3]
        for item in related["understanding"]:
            use_cases |= _use_cases(" ".join(item.get("source_refs") or []))

    if use_cases:
        for name, field in ANALYSIS_SECTIONS:
            if name == "understanding":
                continue
            items = analysis.flows if field == "flows" else getattr(analysis, field)
            matched = [
                (_paragraph_distance(req_paras, _item_paragraphs(item)), item.model_dump(mode="json"))
                for item in items
                if _use_cases(" ".join(item.source_refs)) & use_cases
            ]
            if not matched:
                continue
            matched.sort(key=lambda pair: pair[0])
            nearest = [item for _distance, item in matched]
            existing = {item.get("title") for item in nearest}
            extras = [item for item in related[name] if item.get("title") not in existing]
            related[name] = (nearest + extras)[:3]

    for name, field in ANALYSIS_SECTIONS:
        if related[name]:
            continue
        items = analysis.flows if field == "flows" else getattr(analysis, field)
        scored = [pair for pair in (score_item(item) for item in items) if pair]
        scored.sort(key=lambda pair: (_paragraph_distance(req_paras, _item_paragraphs(pair[1])), -pair[0]))
        related[name] = [item for _score, item in scored[:2]]
    return related


def _numbers(text_value: str) -> list[str]:
    return re.findall(r"\$?\d+(?:\.\d+)?%?", text_value)[:6]


def details_are_stale(details: dict) -> bool:
    if details.get("version") != DETAILS_VERSION:
        return True
    steps = details.get("steps") or []
    if not steps:
        return True
    generic_bits = (
        "stays ready for the next action",
        "perform the documented action",
        "prepare valid data for",
        "complete this action once",
        "open plan changes.",
    )
    return any(any(bit in str(step.get("action") or "").casefold() or bit in str(step.get("expected") or "").casefold() for bit in generic_bits) for step in steps)


def _heading(page_ref: str | None) -> str:
    if page_ref and "·" in page_ref:
        return page_ref.split("·", 1)[1].strip()
    return ""


def _upgrade_path(heading: str) -> tuple[str, str] | None:
    for separator in ("→", "->"):
        if separator in heading:
            left, right = heading.split(separator, 1)
            if left.strip() and right.strip():
                return left.strip(), right.strip()
    return None


def _rule_sentence(rule: str) -> str:
    return rule if rule.endswith((".", "!", "?")) else f"{rule}."


def _short_rule(rule: str, limit: int = 88) -> str:
    text_value = re.sub(r"\s+", " ", (rule or "").strip())
    if len(text_value) <= limit:
        return text_value
    return text_value[: limit - 1].rstrip(" ,;:") + "…"


def _context(rule: str, page_ref: str | None, related: dict[str, list[dict]]) -> dict:
    heading = _heading(page_ref)
    journey = related["understanding"][0] if related.get("understanding") else {}
    business = related["business_rules"][0] if related.get("business_rules") else {}
    dependency = related["dependencies"][0] if related.get("dependencies") else {}
    risk = related["risks"][0] if related.get("risks") else {}
    path = _upgrade_path(heading)
    blob = " ".join(filter(None, [rule, heading, journey.get("title"), journey.get("description"), business.get("title"), business.get("description")])).casefold()
    local = " ".join(filter(None, [rule, heading])).casefold()
    return {
        "rule": rule,
        "rule_sentence": _rule_sentence(rule),
        "page_ref": page_ref or "the uploaded specification",
        "heading": heading,
        "journey": heading or journey.get("title") or "the documented journey",
        "journey_detail": journey.get("description") or "",
        "business_rule": business.get("title") or "",
        "business_detail": business.get("description") or "",
        "dependency": dependency.get("title") or "",
        "risk": risk.get("title") or "",
        "from_plan": path[0] if path else "",
        "to_plan": path[1] if path else "",
        "numbers": _numbers(f"{rule} {heading}"),
        "is_upgrade": bool(path) or "upgrade" in local or "prorat" in local,
        "is_payment": any(word in local for word in ("pay", "payment", "stripe", "charge", "billing", "invoice")),
        "is_trial": "trial" in local,
        "is_cancel": any(word in local for word in ("cancel", "refund")),
        "is_downgrade": "downgrade" in local,
    }


def _setup_step(ctx: dict) -> tuple[str, str]:
    if ctx["from_plan"] and ctx["to_plan"]:
        return (
            f"Sign in with a non-production account that is currently on {ctx['from_plan']}, then open the upgrade to {ctx['to_plan']}.",
            f"The account is on {ctx['from_plan']} and the upgrade path to {ctx['to_plan']} is available.",
        )
    place = ctx["heading"] or ctx["journey"]
    if ctx["is_trial"]:
        flow = place if "trial" in place.casefold() else f"{place} trial"
        return (
            f"Open the {flow} flow.",
            f"The {flow} options are visible.",
        )
    if ctx["is_cancel"]:
        return (
            f"Sign in with a paid non-production account and open {place}.",
            "The cancellation or refund options for the current paid plan are visible.",
        )
    return (
        f"Open {place}.",
        f"{place} is ready for this check.",
    )


def build_scenario_steps(scenario: str, rule: str, page_ref: str | None, related: dict[str, list[dict]]) -> list[dict]:
    ctx = _context(rule, page_ref, related)
    written = case_writer.write(scenario, rule, page_ref)
    if written:
        own = list(written["steps"])
        if own and own[0][0].startswith(("Sign in", "Set up")):
            own = [own[0], _setup_step(ctx), *own[1:]]
        else:
            own = [_setup_step(ctx), *own]
        return [{"number": index, "action": action, "expected": expected} for index, (action, expected) in enumerate(own[:5], 1)]
    short = _short_rule(ctx["rule"])
    ref = ctx["page_ref"]
    steps: list[tuple[str, str]] = [_setup_step(ctx)]

    if scenario == "negative":
        if ctx["from_plan"] and ctx["to_plan"]:
            steps.extend([
                (f"Try the {ctx['from_plan']} to {ctx['to_plan']} upgrade with a failed or missing payment.", f"The account stays on {ctx['from_plan']}."),
                ("Reload billing and confirm the upgrade did not apply.", f"'{short}' is not treated as completed."),
            ])
        elif ctx["is_payment"]:
            steps.extend([
                ("Submit the payment with invalid, missing, or failed details.", "The payment is rejected and the reason is shown."),
                ("Reload the account or billing screen.", f"The documented result does not occur: {short}"),
            ])
        else:
            steps.extend([
                (f"Try the {ctx['journey']} action with invalid or missing data.", "The application blocks the invalid attempt."),
                ("Read the error or blocked state.", "No successful change is saved."),
            ])
        expected_last = f"The invalid attempt for '{short}' is blocked and explained."
    elif scenario == "boundary":
        if ctx["from_plan"] and ctx["to_plan"]:
            values = ", ".join(ctx["numbers"]) if ctx["numbers"] else "cycle start and the day before renewal"
            steps.extend([
                (f"Run the {ctx['from_plan']} to {ctx['to_plan']} upgrade at the lower boundary ({values}).", f"The lower-boundary result follows {ref}."),
                ("Run the same upgrade at the upper boundary, just before renewal.", f"The upper-boundary result follows {ref}."),
            ])
        elif ctx["numbers"]:
            steps.extend([
                (f"Use the lowest documented value {ctx['numbers'][0]}.", f"{ctx['numbers'][0]} is accepted or rejected exactly as documented."),
                (f"Use the highest documented value {ctx['numbers'][-1]}.", f"{ctx['numbers'][-1]} is accepted or rejected exactly as documented."),
            ])
        else:
            steps.extend([
                ("Run the smallest valid case of this rule.", f"The smallest valid case still follows {ref}."),
                ("Run the largest valid case of this rule.", f"The largest valid case still follows {ref}."),
            ])
        expected_last = f"Boundary values for '{short}' follow {ref} without data loss."
    elif scenario == "logic":
        if ctx["from_plan"] and ctx["to_plan"]:
            steps.extend([
                (f"Complete the {ctx['from_plan']} to {ctx['to_plan']} upgrade once.", f"The first upgrade succeeds and follows {ref}."),
                ("Submit the same upgrade again.", "The second request is rejected or treated as already done."),
                ("Compare plan, charge, and access after the repeat.", f"The account stays on {ctx['to_plan']} and is not charged twice."),
            ])
        else:
            steps.extend([
                (f"Complete the {ctx['journey']} action once.", ctx["rule_sentence"]),
                ("Repeat the same action.", "No second charge, record, or access change is created unless the document allows it."),
                ("Compare the first and second results.", f"The saved state stays consistent with {ref}."),
            ])
        expected_last = f"Repeating '{short}' leaves the account consistent with {ref}."
    elif scenario == "business_rule":
        steps.extend([
            (f"Verify the rule under an eligible condition for {ctx['journey']}.", ctx["rule_sentence"]),
            (f"Attempt the same {ctx['journey']} action when the business rule condition is not met.", "The action is blocked or transitions according to the documented rule."),
        ])
        expected_last = f"Business rule '{short}' is enforced accurately in both eligible and ineligible states."
    elif scenario == "notification":
        steps.extend([
            (f"Trigger the documented notification event for {ctx['journey']}.", "The event completes without error."),
            ("Check email and in-app notification channels.", f"Notification for '{short}' is delivered with accurate timing and content."),
        ])
        expected_last = f"Notification for '{short}' is sent as documented in {ref}."
    elif scenario == "audit_logging":
        steps.extend([
            (f"Perform or trigger the documented {ctx['journey']} event.", ctx["rule_sentence"]),
            ("Open the audit log or activity history.", f"An audit entry records '{short}' with actor, outcome, and timestamp."),
        ])
        expected_last = f"Audit log accurately records '{short}'."
    elif scenario == "concurrency":
        steps.extend([
            (f"Trigger the {ctx['journey']} action concurrently from two sessions or rapid clicks.", "Requests are handled safely without race errors."),
            ("Inspect resulting records, invoices, and account state.", f"Only one valid result exists for '{short}' with no duplicate records or charges."),
        ])
        expected_last = f"Concurrent requests for '{short}' produce a single consistent outcome with no duplicates."
    elif scenario == "edge_case":
        steps.extend([
            (f"Set up the boundary timing or recovery state for {ctx['journey']}.", "The prerequisite edge state is active."),
            ("Perform the action right before or after the documented transition.", f"The system handles the transition cleanly and preserves data integrity for '{short}'."),
        ])
        expected_last = f"Edge-case transition for '{short}' completes cleanly as documented in {ref}."
    elif scenario == "performance":
        steps.extend([
            (f"Start the {ctx['journey']} action and record the start time.", "The action starts and the timer is recorded."),
            ("Wait for the screen, payment, or saved result.", "The result appears without a hang or timeout."),
            ("Check the response time for one user.", f"'{short}' finishes in an acceptable time."),
        ])
        expected_last = f"'{short}' responds in an acceptable time and still follows {ref}."
    elif scenario == "security":
        steps.extend([
            ("Try the action while signed out or as a different account.", "The unauthorized attempt is blocked."),
            ("Retry with a valid signed-in account.", f"Only the authorized account can complete '{short}'."),
            ("Check the screen and saved records for exposed account or payment data.", "Protected data stays hidden from the wrong user."),
        ])
        expected_last = f"Unauthorized access cannot complete '{short}', and protected data stays hidden."
    elif scenario == "usability":
        steps.extend([
            (f"Read the {ctx['journey']} screen before taking action.", "The required action and result are visible."),
            ("Complete the documented action using only the on-screen labels.", "The tester can finish without hidden steps."),
            ("Read the success or error message.", f"The message makes it clear whether '{short}' succeeded."),
        ])
        expected_last = f"A tester can understand and complete '{short}' from the {ctx['journey']} screen."
    elif scenario == "responsive":
        steps.extend([
            ("Open the path on a desktop viewport and complete the action.", "The required controls and result work on desktop."),
            ("Repeat the same path on a mobile viewport.", "The same controls and result remain usable on mobile."),
        ])
        expected_last = f"'{short}' remains usable and correct on desktop and mobile."
    elif scenario == "accessibility":
        steps.extend([
            ("Move through the path with the keyboard only.", "Focus reaches every required control in order."),
            ("Check that buttons, fields, and results have readable names.", "Each control can be identified without relying on color alone."),
            ("Complete the documented action.", ctx["rule_sentence"]),
        ])
        expected_last = f"'{short}' can be completed with keyboard access and readable names."
    elif scenario == "navigation":
        steps.extend([
            (f"Start from the normal entry point and open the {ctx['journey']} screen.", f"The tester reaches the screen for {ref}."),
            ("Complete or open the documented action.", "The destination keeps the required plan, amount, or account state."),
            ("Go back and reopen the same path.", "The required state is still present."),
        ])
        expected_last = f"Navigation to and from '{short}' keeps the required state."
    elif scenario == "non_functional":
        steps.extend([
            ("Run the path, then interrupt it with a refresh, retry, or temporary failure.", "The interruption is visible and does not silently corrupt the account."),
            ("Recover by retrying or reloading the same path.", f"The recovered state still follows {ref}."),
        ])
        expected_last = f"After interruption, '{short}' recovers to a stable documented state."
    elif scenario in EXTRA_SECURITY_TYPES:
        steps.extend(security_steps(scenario, lambda action, expected: (action, expected), short, ref))
        expected_last = steps[-1][1]
    elif ctx["from_plan"] and ctx["to_plan"]:
        steps.extend([
            (f"Confirm the account is on {ctx['from_plan']} and the requested plan is {ctx['to_plan']}.", f"The upgrade summary shows {ctx['from_plan']} changing to {ctx['to_plan']}."),
            (f"Review the amount due today against {ref}.", f"Checkout shows the amount required by '{short}'."),
            (f"Complete payment for {ctx['to_plan']}.", "Payment succeeds and the upgrade is applied."),
            (f"Confirm the stored plan, charge, and access for: {short}", ctx["rule_sentence"]),
        ])
        expected_last = ctx["rule_sentence"]
    elif ctx["is_payment"]:
        steps.extend([
            (f"Prepare a valid payment for {ctx['journey']} in {ref}.", "The review shows the documented plan, amount, and renewal details."),
            ("Submit the payment.", f"The billing response matches: {short}"),
            ("Reload the account and confirm the saved result.", ctx["rule_sentence"]),
        ])
        expected_last = ctx["rule_sentence"]
    else:
        steps.extend([
            (f"Carry out the valid {ctx['journey']} action from {ref}.", "The application accepts the valid action."),
            ("Check the immediate screen or saved result.", ctx["rule_sentence"]),
        ])
        expected_last = ctx["rule_sentence"]

    if steps:
        last_action, _last_expected = steps[-1]
        steps[-1] = (last_action, expected_last)
    return [{"number": index, "action": action, "expected": expected} for index, (action, expected) in enumerate(steps, 1)]


ACTOR_PATTERN = re.compile(
    r"^\s*(?:the\s+|all\s+|only\s+)?(administrators?|admins?|account owners?|users?|customers?|subscribers?|members?|managers?|support agents?|agents?|guests?|visitors?)\b",
    re.IGNORECASE,
)
STOP_WORDS = {"must", "should", "shall", "will", "with", "from", "that", "this", "their", "after", "before", "every", "each", "only", "into", "when", "have", "been", "being", "other"}


def _facets(ctx: dict) -> dict:
    rule = ctx["rule"]
    local = f"{rule} {ctx['heading']}".casefold()
    match = ACTOR_PATTERN.search(rule)
    actor = match.group(1).lower() if match else ""
    return {
        "actor": actor,
        "actor_one": re.sub(r"s$", "", actor) if actor else "",
        "privileged": bool(re.search(r"admin|manager|owner|support agent", actor)),
        "audit": bool(re.search(r"\b(log|logs|logged|logging|audit)", local)),
        "retention": bool(re.search(r"\b(retention|retain|retained|archiv|purge)", local)),
        "notify": bool(re.search(r"\b(e-?mail|notification|notify|notified|invoice|receipt|sms)", local)),
        "validation": bool(re.search(r"\b(required|mandatory|format|must contain|at least|at most|maximum|minimum)", local)),
    }


def _relevant_dependencies(rule: str, related: dict[str, list[dict]]) -> list[str]:
    words = {word for word in re.findall(r"[a-z]{4,}", rule.casefold()) if word not in STOP_WORDS}
    picked = []
    for item in related.get("dependencies", []):
        title = item.get("title") or ""
        if SequenceMatcher(None, title.casefold().strip(" ."), rule.casefold().strip(" .")).ratio() > 0.8:
            continue
        overlap = words & {word for word in re.findall(r"[a-z]{4,}", title.casefold()) if word not in STOP_WORDS}
        if len(overlap) >= 2:
            picked.append(_short_rule(title, 70))
    return picked[:2]


def _build_preconditions(scenario: str, ctx: dict, related: dict[str, list[dict]]) -> list[str]:
    journey = ctx["heading"] or ctx["journey"]
    short = _short_rule(ctx["rule"])
    facets = _facets(ctx)
    actor = facets["actor"]
    preconditions: list[str] = []

    if ctx["from_plan"] and ctx["to_plan"]:
        preconditions.append(f"Non-production account is currently active on {ctx['from_plan']} and eligible to switch to {ctx['to_plan']}.")
    elif ctx["is_cancel"]:
        preconditions.append(f"Non-production account with an active paid subscription, signed in on {journey}.")
    elif ctx["is_trial"]:
        preconditions.append(f"Non-production account is in a valid state for the {journey} trial flow.")
    elif ctx["is_payment"]:
        preconditions.append(f"Non-production account is signed in on {journey} with test-mode billing enabled.")
    elif facets["audit"]:
        preconditions.append(f"You can read the audit log (or a log export) for {journey} in the test environment.")
    elif facets["retention"]:
        preconditions.append("A test record exists with a known creation date, close to the end of its retention period.")
    elif facets["notify"]:
        preconditions.append("The test account uses a mailbox you can read (for example a qa+ alias).")
    else:
        preconditions.append(f"Test environment is open on {journey}.")

    if facets["privileged"]:
        preconditions.append(f"A test {facets['actor_one']} account and a standard user account are both available.")
    elif actor:
        preconditions.append(f"Signed in as a test {facets['actor_one']}.")

    written = case_writer.write(scenario, ctx["rule"], ctx["page_ref"])
    if written and written.get("given"):
        preconditions.append(written["given"])
    elif scenario == "negative":
        if facets["privileged"]:
            preconditions.append(f"The standard user account (no {actor} rights) is signed in to attempt the same action.")
        elif ctx["is_trial"]:
            preconditions.append("A test account that has already used a trial is ready, to check the second attempt is refused.")
        elif ctx["is_payment"]:
            preconditions.append("A declined, expired, or incomplete test payment method is ready to trigger the failure path.")
        elif ctx["is_cancel"]:
            preconditions.append("An ineligible, already-cancelled, or invalid state is prepared to verify rejection.")
        else:
            preconditions.append(f"Invalid, missing, or out-of-policy input is prepared for '{short}' so rejection can be verified.")
    elif scenario == "boundary":
        if ctx["numbers"]:
            preconditions.append(f"Test environment allows setting inputs at the documented limits ({ctx['numbers'][0]} and {ctx['numbers'][-1]}).")
        elif ctx["from_plan"] and ctx["to_plan"]:
            preconditions.append("Account billing date can be tested at cycle start and just before renewal.")
        elif facets["retention"]:
            preconditions.append("Record dates can be set to the last day of retention and the day after.")
        elif ctx["is_trial"]:
            preconditions.append("Trial dates can be set to the first day, the last day, and the day after expiry.")
        else:
            preconditions.append("Inputs can be set to the minimum and maximum valid values, and just outside them.")
    elif scenario == "logic":
        if facets["audit"]:
            preconditions.append("The number of log entries is noted before the event is triggered twice.")
        elif facets["notify"]:
            preconditions.append("The number of messages in the test mailbox is noted before repeating the action.")
        elif ctx["is_payment"] or ctx["is_trial"] or ctx["is_cancel"]:
            preconditions.append("Current plan, charges, and saved records are noted before repeating the action.")
        else:
            preconditions.append("The current saved state is noted before repeating the action.")
    elif scenario == "performance":
        preconditions.append(f"Browser DevTools Network/Performance timing is open on {journey} with no competing load.")
    elif scenario == "security":
        preconditions.append("Two non-production accounts exist (Account A: owner, Account B: unauthorized peer) plus a signed-out session.")
        preconditions.append("Run security checks only in a non-production environment you are allowed to test.")
    elif scenario in EXTRA_SECURITY_TYPES:
        preconditions.append("Run security checks only in a non-production environment you are allowed to test.")
        preconditions.append(f"Target endpoint or screen for '{short}' is reachable with a non-production test account.")
    elif scenario == "usability":
        preconditions.append(f"Tester opens {journey} without external instructions to verify on-screen labels and feedback.")
    elif scenario == "responsive":
        preconditions.append(f"Browser DevTools responsive mode is ready for desktop (1440x900) and mobile (375x812) on {journey}.")
    elif scenario == "accessibility":
        preconditions.append(f"Keyboard-only navigation (Tab, Shift+Tab, Enter, Space, Esc) and accessible-name inspection are ready on {journey}.")
    elif scenario == "navigation":
        preconditions.append(f"Tester starts from the standard entry screen before {journey} with a known saved state.")
    elif scenario == "non_functional":
        preconditions.append(f"Browser DevTools network throttling/offline toggle is ready to interrupt '{short}' mid-action.")
    elif facets["audit"]:
        preconditions.append("The time of the last existing log entry is noted, so new entries are easy to spot.")
    elif facets["retention"]:
        preconditions.append("The record's current retention end date is noted before the action.")
    elif facets["notify"]:
        preconditions.append("The test mailbox is empty, so the new message is easy to find.")
    else:
        preconditions.append(f"Valid data is ready to complete '{short}' end to end.")

    dependencies = _relevant_dependencies(ctx["rule"], related)
    if dependencies:
        preconditions.append("Also in place: " + "; ".join(dependencies))
    return preconditions


def _build_test_data(scenario: str, ctx: dict) -> list[str]:
    short = _short_rule(ctx["rule"])
    numbers = ctx["numbers"]
    facets = _facets(ctx)
    actor = facets["actor"]
    data: list[str] = []
    if actor:
        data.append(f"Acting account: test {facets['actor_one']}")
    if ctx["from_plan"] and ctx["to_plan"]:
        data.append(f"Plan transition: {ctx['from_plan']} -> {ctx['to_plan']}")
    if numbers:
        data.append("Documented values: " + ", ".join(numbers))

    if scenario == "negative":
        if facets["privileged"]:
            data.append(f"Same action attempted by a standard user (no {actor} rights) - must be refused.")
        elif facets["audit"]:
            data.append("A failed or declined attempt - it must still be logged, with result 'failed'.")
        elif facets["retention"]:
            data.append("Extension or access request outside the allowed retention rules (no reason, or past the limit).")
        elif facets["notify"]:
            data.append("Invalid, bounced, or missing recipient email address.")
        elif ctx["is_trial"]:
            data.append("Account input: account that already used a trial or does not meet trial eligibility.")
        elif ctx["is_payment"]:
            data.append("Payment input: declined test card, expired card, or missing required billing fields.")
        elif ctx["is_cancel"]:
            data.append("Account input: already-cancelled or unpaid subscription, or invalid refund amount.")
        else:
            data.append(f"Invalid input: empty required field, wrong format, or out-of-policy value for '{short}'.")
    elif scenario == "boundary":
        if numbers:
            data.append(f"Lower edge: {numbers[0]} (and just below limit).")
            data.append(f"Upper edge: {numbers[-1]} (and just above limit).")
        elif ctx["from_plan"] and ctx["to_plan"]:
            data.append("Timing edges: day 0 of billing cycle and final day before renewal.")
        elif ctx["is_trial"]:
            data.append("Trial day 1, the last trial day, and one day after expiry.")
        elif facets["retention"]:
            data.append("Records on the last day of retention and one day after it.")
        elif facets["audit"]:
            data.append("Several events triggered within the same second - none may be missing from the log.")
        else:
            data.append("Edge inputs: smallest valid value (minimum) and largest valid value (maximum).")
    elif scenario == "logic":
        if facets["audit"]:
            data.append("The same event triggered twice - expect two separate log entries, none merged or lost.")
        elif facets["notify"]:
            data.append("The same action repeated - expect exactly one message per action, no duplicates.")
        else:
            data.append(f"Request 1: valid submission for '{short}'.")
            data.append("Request 2: identical repeat/double-click submission immediately after Request 1.")
    elif scenario == "performance":
        data.append(f"Workload: single-user timing run on {ctx['journey']}.")
        if facets["audit"]:
            data.append("Target: the log entry appears within the documented time (or under 5 seconds).")
        elif facets["notify"]:
            data.append("Target: the message arrives within the documented time (or under 1 minute).")
        else:
            data.append("Target metric: end-to-end response time (documented SLA or < 2s p95).")
    elif scenario == "security":
        data.append("Session 1: signed-out / unauthenticated request.")
        data.append("Session 2: Account B attempting to access or trigger Account A's action.")
    elif scenario == "usability":
        data.append(f"Observed copy: field labels, helper text, and success/error message on {ctx['journey']}.")
    elif scenario == "responsive":
        data.append("Desktop viewport: 1440x900.")
        data.append("Mobile viewport: 375x812.")
    elif scenario == "accessibility":
        data.append("Keyboard sequence: Tab, Shift+Tab, Enter, Space, Escape.")
        data.append("Checks: visible focus order, readable accessible names, no color-only status.")
    elif scenario == "navigation":
        data.append(f"Route path: entry screen -> {ctx['journey']} -> destination -> browser Back -> Reload.")
    elif scenario == "non_functional":
        data.append(f"Interruption 1: browser refresh (F5) during '{short}'.")
        data.append("Interruption 2: temporary offline/network drop followed by retry.")
    elif scenario in EXTRA_SECURITY_TYPES:
        data.append(security_test_data(scenario))
    else:
        if facets["audit"]:
            data.append("Events to trigger: one successful and one failed attempt.")
            data.append("Each log entry must show: user, time, event type, and result.")
        elif ctx["is_trial"]:
            data.append("Eligible new non-production account with no prior trial.")
        elif ctx["is_cancel"]:
            data.append("Active paid non-production subscription eligible for cancellation/refund.")
        elif facets["retention"]:
            data.append("Test record near its retention end date, plus the documented reason for the action.")
        elif facets["notify"]:
            data.append("Recipient: the test mailbox. Check subject, amount or plan, and date in the message.")
        elif ctx["is_payment"]:
            data.append("Valid test payment method and active non-production billing account.")
        else:
            data.append(f"Valid inputs satisfying '{short}'.")
    data.append(f"Source: {ctx['page_ref']}")
    return data


def build_case_details(case: TestCase, requirement: Requirement | None, analysis: SourceAnalysis | None, source: SourceRegistry | None) -> dict:
    rule = (requirement.rule_text if requirement else case.title).strip()
    scenario = case.scenario_type
    related = related_findings(analysis, requirement, case)
    ctx = _context(rule, requirement.page_ref if requirement else None, related)
    preconditions = _build_preconditions(scenario, ctx, related)
    test_data = _build_test_data(scenario, ctx)
    steps = build_scenario_steps(scenario, rule, requirement.page_ref if requirement else None, related)

    return {
        "version": DETAILS_VERSION,
        "preconditions": preconditions,
        "test_data": test_data,
        "steps": steps,
        "security": security_meta(scenario),
        "related": related,
        "trace": {
            "source_file": source.file_name if source else None,
            "source_id": source.id if source else None,
            "page_ref": requirement.page_ref if requirement else None,
            "requirement_id": requirement.id if requirement else case.requirement_id,
            "requirement_text": requirement.rule_text if requirement else None,
            "requirement_status": requirement.approval_status if requirement else None,
            "scenario_id": case.id,
            "scenario_type": case.scenario_type,
        },
    }


def scenario_case_id(case: TestCase, requirement: Requirement | None = None, page_ref: str | None = None, requirement_text: str | None = None) -> str:
    ref = page_ref or (requirement.page_ref if requirement else None) or ""
    text_value = requirement_text or (requirement.rule_text if requirement else None) or case.title
    page_match = re.search(r"(?:Paragraph|Row|Line)\s+(\d+)", ref)
    page = f"P{page_match.group(1)}" if page_match else "GEN"
    type_code = {
        "positive": "FUN", "negative": "NEG", "boundary": "BND", "logic": "LOG",
        "business_rule": "BRV", "notification": "NTF", "audit_logging": "AUD", "concurrency": "CNC", "edge_case": "EDG",
        "performance": "PRF", "security": "SEC", "usability": "USE", "responsive": "RSP",
        "accessibility": "ACC", "navigation": "NAV", "non_functional": "NFT",
        **{name: meta["code"] for name, meta in SECURITY_CATEGORIES.items()},
    }.get(case.scenario_type, re.sub(r"[^A-Z0-9]", "", case.scenario_type.upper())[:3] or "SCN")
    slug = re.sub(r"[^A-Z0-9]+", "-", text_value.upper()).strip("-")[:48] or "CASE"
    return f"TC-{page}-{type_code}-{slug}"


def format_steps_cell(steps: list[dict]) -> str:
    lines = []
    for step in steps:
        lines.append(f"{step.get('number')}. {step.get('action')}")
        if step.get("expected"):
            lines.append(f"   Expected: {step.get('expected')}")
    return "\n".join(lines)


def case_details(case: TestCase) -> dict:
    raw = getattr(case, "details_json", None) or "{}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = {}
    return data if isinstance(data, dict) else {}


def enrich_case(db: Session, case: TestCase, force: bool = False) -> dict:
    existing = case_details(case)
    stale = details_are_stale(existing)
    if existing.get("steps") and not force and not stale:
        current_ref = (existing.get("trace") or {}).get("page_ref")
        requirement = db.get(Requirement, case.requirement_id) if case.requirement_id else None
        if requirement is None or current_ref == requirement.page_ref:
            return existing
    requirement = db.get(Requirement, case.requirement_id) if case.requirement_id else None
    source = db.get(SourceRegistry, requirement.source_id) if requirement and requirement.source_id else None
    analysis = load_analysis(db, case.project_id, source.id) if source else None
    details = build_case_details(case, requirement, analysis, source)
    if requirement and case.approval_status == "pending":
        written = case_writer.write(case.scenario_type, requirement.rule_text, requirement.page_ref)
        if written:
            case.title = written["title"]
    if "live" in existing:
        # The live check plan is written by a person; regenerated details must never erase it.
        details["live"] = existing["live"]
    case.details_json = json.dumps(details, ensure_ascii=False)
    current_steps = json.loads(case.steps_json or "[]")
    generated_like = current_steps and all(
        any(marker in step.strip().casefold() for marker in GENERIC_STEPS) or step.strip().casefold().startswith("open ")
        for step in current_steps
    )
    if force or stale or not current_steps or generated_like:
        case.steps_json = json.dumps([step["action"] for step in details["steps"]])
        case.expected_result = details["steps"][-1]["expected"]
    return details


def enrich_project_cases(db: Session, project_id: str, approved_only: bool = False, force: bool = False) -> int:
    query = select(TestCase).where(TestCase.project_id == project_id)
    if approved_only:
        query = query.where(TestCase.approval_status == "approved")
    updated = 0
    for case in db.scalars(query).all():
        if case.requirement_id is None and case.eligibility == "AUTO":
            continue
        enrich_case(db, case, force=force)
        updated += 1
    return updated


def _issue(severity: str, area: str, message: str) -> dict:
    return {"severity": severity, "area": area, "message": message}


def _check(key: str, label: str, status: str, detail: str, examples: list[str] | None = None) -> dict:
    return {"key": key, "label": label, "status": status, "detail": detail, "examples": examples or []}


def upload_checks(source: SourceRegistry, analysis: SourceAnalysis | None, requirements: list[Requirement], *,
                  missing_refs: int, noisy: int, duplicates: int, missing_cases: int, generic: int,
                  missing_details: int, orphans: int) -> list[dict]:
    import hashlib

    checks: list[dict] = []
    stored = Path(source.stored_file_path)
    if not stored.is_file():
        checks.append(_check("file", "File stored safely", "fail", "The uploaded file is missing from project storage."))
        return checks
    actual = hashlib.sha256(stored.read_bytes()).hexdigest()
    if actual == source.file_hash:
        checks.append(_check("file", "File stored safely", "pass", f"Fingerprint {actual[:8]} matches the file that was uploaded."))
    else:
        checks.append(_check("file", "File stored safely", "fail", "The stored file no longer matches the uploaded fingerprint."))

    try:
        extracted = extract_source_text(source)
    except OSError:
        checks.append(_check("text", "Text read from the document", "fail", "The document could not be re-read."))
        return checks
    paragraphs = _paragraphs(extracted)
    checks.append(_check("text", "Text read from the document", "pass" if paragraphs else "fail", f"{len(paragraphs)} paragraphs read from {source.file_name}."))

    from_source = [item for item in requirements if item.source_id == source.id]
    active = [item for item in from_source if item.approval_status != "rejected"]
    checks.append(_check("extract", "Requirements extracted", "pass" if from_source else "fail",
                         f"{len(from_source)} lines found · {len(active)} kept · {len(from_source) - len(active)} rejected as headings, labels, or duplicates."))
    checks.append(_check("refs", "Every requirement points to the document", "pass" if not missing_refs else "fail",
                         "Every requirement has a paragraph or line reference." if not missing_refs else f"{missing_refs} requirement(s) have no source reference."))

    document_text = _normalize_text(" ".join(text for text, _ref in paragraphs))
    checkable = [item for item in active if (item.page_ref or "").startswith(("Paragraph", "Row", "Line")) and item.provenance != "ai_suggested"]
    not_found = [item for item in checkable if _normalize_text(item.rule_text).rstrip(".") not in document_text]
    checks.append(_check(
        "match", "Requirement wording matches the document",
        "pass" if not not_found else "warn",
        f"{len(checkable) - len(not_found)} of {len(checkable)} requirements appear word-for-word in the document."
        + (" The rest were edited or split; check them against the source." if not_found else ""),
        [f"{item.page_ref}: {item.rule_text[:90]}" for item in not_found[:5]],
    ))
    checks.append(_check("labels", "Headings and labels filtered out", "pass" if not noisy else "warn",
                         "No headings or labels remain as requirements." if not noisy else f"{noisy} line(s) still look like headings or labels."))
    checks.append(_check("duplicates", "No duplicate approved rules", "pass" if not duplicates else "fail",
                         "No approved rule repeats in the same section." if not duplicates else f"{duplicates} approved rule(s) repeat in the same section."))

    if analysis is None:
        checks.append(_check("analysis", "Document review prepared", "fail", "No review tabs were saved for this document."))
    else:
        open_questions = sum(1 for item in analysis.questions if item.status == "open")
        open_gaps = sum(1 for item in analysis.gaps if item.status == "open")
        unreferenced = sum(1 for _name, field in ANALYSIS_SECTIONS for item in getattr(analysis, field) if not item.source_refs)
        status = "pass" if not unreferenced and not open_questions and not open_gaps else "warn"
        checks.append(_check("analysis", "Document review prepared", status,
                             f"{len(analysis.business_rules)} business rules · {open_questions} open questions · {open_gaps} open gaps"
                             + (f" · {unreferenced} finding(s) without a source reference" if unreferenced else "") + "."))

    checks.append(_check("coverage", "Approved requirements have scenarios", "pass" if not missing_cases else "fail",
                         "Every approved requirement has at least one scenario." if not missing_cases else f"{missing_cases} approved requirement(s) have no scenario yet."))
    checks.append(_check("steps", "Scenarios use specific steps", "pass" if not generic else "warn",
                         "No scenario uses placeholder steps." if not generic else f"{generic} scenario(s) still use placeholder steps."))
    checks.append(_check("details", "Approved test cases are fully written", "pass" if not missing_details else "warn",
                         "Every approved test case has preconditions, test data, and numbered steps." if not missing_details else f"{missing_details} approved test case(s) are missing details."))
    checks.append(_check("links", "Every scenario links to a requirement", "pass" if not orphans else "fail",
                         "No scenario is orphaned." if not orphans else f"{orphans} scenario(s) are not linked to a requirement."))
    return checks


def validate_project(db: Session, project_id: str, include_traces: bool = True, include_checks: bool = False) -> dict:
    project = db.get(Project, project_id)
    sources = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == project_id).order_by(SourceRegistry.imported_at.desc())).all()
    requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id)).all()
    cases = db.scalars(select(TestCase).where(TestCase.project_id == project_id)).all()
    source = sources[0] if sources else None
    analysis = load_analysis(db, project_id, source.id) if source else None
    issues: list[dict] = []

    if not source:
        issues.append(_issue("high", "upload", "No specification has been uploaded yet."))
    elif not Path(source.stored_file_path).is_file():
        issues.append(_issue("high", "upload", "The uploaded specification file is missing from project storage."))
    if source and analysis is None:
        issues.append(_issue("high", "analysis", "The document was uploaded, but no analysis tabs have been saved."))
    if analysis:
        for name, field in ANALYSIS_SECTIONS:
            items = analysis.flows if field == "flows" else getattr(analysis, field)
            if not items:
                issues.append(_issue("medium", "analysis", f"{name.replace('_', ' ').title()} has no findings."))
            missing_refs = [item.title for item in items if not item.source_refs]
            if missing_refs:
                issues.append(_issue("medium", "traceability", f"{len(missing_refs)} {name.replace('_', ' ')} finding(s) have no source reference."))
        if analysis.status != "reviewed":
            issues.append(_issue("low", "analysis", "Document review is still in draft."))

    missing_refs = [item.id for item in requirements if not item.page_ref]
    from .classify import classify_requirement
    noisy = [item.id for item in requirements if item.approval_status != "rejected" and classify_requirement(item.rule_text, item.page_ref)[0] == "label"]
    cited = [item.id for item in requirements if "[Paragraph" in item.rule_text]
    if missing_refs:
        issues.append(_issue("high", "requirements", f"{len(missing_refs)} requirement(s) have no source reference."))
    if noisy:
        issues.append(_issue("medium", "requirements", f"{len(noisy)} remaining line(s) look like labels rather than requirements."))
    if cited:
        issues.append(_issue("medium", "requirements", f"{len(cited)} requirement(s) still contain inline paragraph citations."))
    if source and source.file_name.lower().endswith(".docx"):
        stale_lines = [item.id for item in requirements if (item.page_ref or "").startswith("Line ")]
        if stale_lines:
            issues.append(_issue("medium", "traceability", f"{len(stale_lines)} requirement(s) still use line numbers instead of document paragraph references. Re-check the uploaded document."))
        cited_paragraphs = {int(match) for item in requirements for match in re.findall(r"Paragraph\s+(\d+)", item.page_ref or "")}
        if len(cited_paragraphs) < 50:
            try:
                extracted = extract_source_text(source)
                source_paragraphs = {int(match) for match in re.findall(r"Paragraph\s+(\d+)", extracted)}
                missing_later = sorted(paragraph for paragraph in source_paragraphs if paragraph > 270 and paragraph not in cited_paragraphs)
                if missing_later:
                    issues.append(_issue("medium", "requirements", "Later document sections are not yet linked to extracted requirements. Re-check the uploaded document."))
            except OSError:
                issues.append(_issue("medium", "upload", "The uploaded specification could not be re-read for completeness."))

    approved_requirements = [item for item in requirements if item.approval_status == "approved"]
    cases_by_requirement: dict[str, list[TestCase]] = {}
    for case in cases:
        if case.requirement_id:
            cases_by_requirement.setdefault(case.requirement_id, []).append(case)
    from .classify import requirement_section
    from .services import applicable_scenario_types

    def normalize_rule(text: str) -> str:
        return re.sub(r"\s+", " ", (text or "").strip().casefold())

    missing_cases = [item.id for item in approved_requirements if not any(case.approval_status != "rejected" for case in cases_by_requirement.get(item.id, []))]
    if missing_cases:
        issues.append(_issue("high", "scenarios", f"{len(missing_cases)} approved requirement(s) have no generated scenarios."))

    seen_rules: dict[tuple[str, str], str] = {}
    duplicate_approved = 0
    for item in approved_requirements:
        key = (normalize_rule(item.rule_text), requirement_section(item.page_ref))
        if key in seen_rules:
            duplicate_approved += 1
        else:
            seen_rules[key] = item.id
    if duplicate_approved:
        issues.append(_issue("high", "consistency", f"{duplicate_approved} approved requirement(s) repeat the same rule in the same section."))

    generic = []
    missing_details = []
    orphan_cases = []
    stale_types = 0
    requirement_map = {item.id: item for item in requirements}
    type_cache: dict[str, list[str]] = {}
    for case in cases:
        if case.requirement_id is None:
            if case.eligibility != "AUTO":
                orphan_cases.append(case.id)
            continue
        if case.approval_status == "rejected":
            continue
        steps = json.loads(case.steps_json or "[]")
        if steps and all(step.strip().casefold() in GENERIC_STEPS for step in steps):
            generic.append(case.id)
        if case.approval_status == "approved" and '"steps"' not in (case.details_json or ""):
            missing_details.append(case.id)
        requirement = requirement_map.get(case.requirement_id)
        if requirement is None:
            orphan_cases.append(case.id)
        elif case.approval_status == "approved" and requirement.approval_status != "approved":
            issues.append(_issue("high", "traceability", f"Scenario {case.title[:60]} is approved, but its requirement is not."))
        elif requirement:
            allowed = type_cache.get(requirement.id)
            if allowed is None:
                allowed = applicable_scenario_types(requirement.rule_text, requirement.page_ref)
                type_cache[requirement.id] = allowed
            if case.scenario_type not in allowed:
                stale_types += 1
    if stale_types:
        issues.append(_issue("medium", "consistency", f"{stale_types} active scenario(s) use a testing type that does not match the requirement. Run QA to retire them."))
    if generic:
        issues.append(_issue("medium", "scenarios", f"{len(generic)} scenario(s) still use generic placeholder steps."))
    if missing_details:
        issues.append(_issue("medium", "test_cases", f"{len(missing_details)} approved scenario(s) do not yet have a detailed test case."))
    if orphan_cases:
        issues.append(_issue("high", "traceability", f"{len(orphan_cases)} scenario(s) are not linked to a requirement."))

    traces = []
    if include_traces:
        for requirement in requirements:
            related_cases = [case for case in cases_by_requirement.get(requirement.id, []) if case.approval_status != "rejected"]
            traces.append({
                "requirement_id": requirement.id,
                "requirement_text": requirement.rule_text,
                "page_ref": requirement.page_ref,
                "approval_status": requirement.approval_status,
                "scenario_count": len(related_cases),
                "approved_scenarios": sum(1 for case in related_cases if case.approval_status == "approved"),
                "detailed_cases": sum(1 for case in related_cases if case.approval_status == "approved" and '"steps"' in (case.details_json or "")),
            })

    analysis_counts = {}
    if analysis:
        analysis_counts = {
            "understanding": len(analysis.flows),
            "business_rules": len(analysis.business_rules),
            "dependencies": len(analysis.dependencies),
            "risks": len(analysis.risks),
            "questions": len(analysis.questions),
            "assumptions": len(analysis.assumptions),
            "gaps": len(analysis.gaps),
            "status": analysis.status,
        }

    checks: list[dict] = []
    if include_checks and source:
        checks = upload_checks(
            source, analysis, requirements, missing_refs=len(missing_refs), noisy=len(noisy),
            duplicates=duplicate_approved, missing_cases=len(missing_cases), generic=len(generic),
            missing_details=len(missing_details), orphans=len(orphan_cases),
        )

    high_issues = [item for item in issues if item["severity"] == "high"]
    return {
        "checks": checks,
        "project_id": project_id,
        "project_name": project.name if project else "",
        "source": None if source is None else {"id": source.id, "file_name": source.file_name, "file_hash": source.file_hash},
        "analysis": analysis_counts,
        "requirements": {
            "total": len(requirements),
            "pending": sum(1 for item in requirements if item.approval_status == "pending"),
            "approved": len(approved_requirements),
            "rejected": sum(1 for item in requirements if item.approval_status == "rejected"),
            "missing_source_ref": len(missing_refs),
        },
        "scenarios": {
            "total": len([case for case in cases if case.requirement_id and case.approval_status != "rejected"]),
            "pending": sum(1 for case in cases if case.requirement_id and case.approval_status == "pending"),
            "approved": sum(1 for case in cases if case.requirement_id and case.approval_status == "approved"),
            "rejected": sum(1 for case in cases if case.requirement_id and case.approval_status == "rejected"),
            "generic_steps": len(generic),
            "detailed": sum(1 for case in cases if case.requirement_id and case.approval_status == "approved" and '"steps"' in (case.details_json or "")),
        },
        "traceability": traces,
        "issues": issues,
        "ready_for_export": bool(source) and not high_issues,
    }


def _write_sheet(workbook: Workbook, title: str, headers: list[str], rows: list[list[object]], widths: dict[str, int] | None = None, row_height: int | None = None) -> None:
    sheet = workbook.create_sheet(title[:31])
    header_fill = PatternFill("solid", fgColor="0B1D38")
    header_font = Font(color="F4F8FF", bold=True)
    for index, header in enumerate(headers, 1):
        cell = sheet.cell(1, index, header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row_index, row in enumerate(rows, 2):
        for column, value in enumerate(row, 1):
            cell = sheet.cell(row_index, column, "" if value is None else value)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        if row_height:
            sheet.row_dimensions[row_index].height = row_height
    for index, header in enumerate(headers, 1):
        sheet.column_dimensions[get_column_letter(index)].width = (widths or {}).get(header, min(max(len(header) + 4, 18), 48))
    sheet.auto_filter.ref = sheet.dimensions
    sheet.freeze_panes = "A2"
    sheet.row_dimensions[1].height = 22


def export_workbook(db: Session, project_id: str) -> bytes:
    sources = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == project_id).order_by(SourceRegistry.imported_at.desc())).all()
    source = sources[0] if sources else None
    analysis = load_analysis(db, project_id, source.id) if source else None
    requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id).order_by(Requirement.created_at.asc())).all()
    cases = db.scalars(select(TestCase).where(TestCase.project_id == project_id).order_by(TestCase.created_at.asc())).all()
    requirement_map = {item.id: item for item in requirements}

    workbook = Workbook()
    workbook.remove(workbook.active)
    detail_rows = []
    used_ids: set[str] = set()
    for case in cases:
        if case.approval_status != "approved":
            continue
        requirement = requirement_map.get(case.requirement_id) if case.requirement_id else None
        if case.requirement_id and (requirement is None or requirement.approval_status != "approved"):
            continue
        details = case_details(case) or (build_case_details(case, requirement, analysis, source) if case.requirement_id else {})
        steps = details.get("steps") or [{"number": index, "action": action, "expected": case.expected_result} for index, action in enumerate(json.loads(case.steps_json or "[]"), 1)]
        trace = details.get("trace") or {}
        display_id = scenario_case_id(
            case,
            requirement,
            trace.get("page_ref") or (requirement.page_ref if requirement else None),
            trace.get("requirement_text") or (requirement.rule_text if requirement else None),
        )
        if display_id in used_ids:
            display_id = f"{display_id}-{case.id[:4].upper()}"
        used_ids.add(display_id)
        detail_rows.append([
            display_id,
            case.title,
            case.scenario_type,
            case.approval_status,
            trace.get("requirement_text") or (requirement.rule_text if requirement else ""),
            trace.get("page_ref") or (requirement.page_ref if requirement else ""),
            "\n".join(details.get("preconditions") or []),
            "\n".join(details.get("test_data") or []),
            format_steps_cell(steps),
            case.expected_result,
        ])
    _write_sheet(
        workbook,
        "Test cases",
        ["Test case ID", "Scenario", "Type", "Approval", "Requirement", "Source reference", "Preconditions", "Test data", "Steps", "Expected result"],
        detail_rows,
        widths={
            "Test case ID": 42,
            "Scenario": 36,
            "Type": 12,
            "Approval": 12,
            "Requirement": 36,
            "Source reference": 32,
            "Preconditions": 36,
            "Test data": 32,
            "Steps": 72,
            "Expected result": 36,
        },
        row_height=96,
    )

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
