"""Pure helpers for narrowing a Discogs master to a physical pressing."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Mapping, Optional


NOT_SURE = "not_sure"
MAX_QUESTIONS = 2

_QUESTION_ATTRIBUTES = (
    ("disc_count", "How many vinyl discs are in your copy?", 1.0),
    ("color", "What color is the vinyl?", 1.0),
    ("format_descriptions", "Which release descriptions match your copy?", 0.9),
    ("catalog_number", "What catalog number is printed on the sleeve or label?", 0.8),
    ("label", "Which label is printed on the release?", 0.8),
    ("country", "Which country is printed on the release?", 0.6),
    ("year", "Which year is printed on the release?", 0.6),
    ("barcode", "What barcode is printed on the sleeve?", 0.5),
    ("track_count", "How many tracks are on your copy?", 0.5),
    ("matrix_runout", "What matrix/runout text is etched in the dead wax?", 0.3),
)

_GENERIC_FORMATS = {"vinyl", "lp", "album", "12\"", "12 inch"}


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _year(value: object) -> Optional[int]:
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value > 0 else None
    if isinstance(value, str):
        match = re.match(r"\s*(\d{4})", value)
        if match:
            return int(match.group(1))
    return None


def _normal_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _attribute_key(attribute: str, value: object) -> str:
    text = str(value)
    if attribute in ("catalog_number", "matrix_runout"):
        return re.sub(r"[^a-z0-9]", "", _normal_text(text))
    if attribute == "barcode":
        return re.sub(r"\D", "", text)
    if attribute == "year":
        parsed = _year(value)
        return str(parsed) if parsed is not None else ""
    if attribute == "disc_count" or attribute == "track_count":
        return str(value)
    return _normal_text(text)


def normalize(release: Mapping[str, Any]) -> dict[str, object]:
    """Extract comparable pressing attributes from Discogs search/version/detail data."""
    formats = release.get("formats")
    format_items = [item for item in formats if isinstance(item, dict)] if isinstance(formats, list) else []

    disc_count = None
    quantities = []
    for item in format_items:
        quantity = item.get("qty")
        if isinstance(quantity, str) and quantity.isdigit():
            name = _normal_text(str(item.get("name", "")))
            if not name or "vinyl" in name:
                quantities.append(int(quantity))
    if quantities:
        disc_count = sum(quantities)
    elif (
        isinstance(release.get("format_quantity"), int)
        and not isinstance(release.get("format_quantity"), bool)
    ):
        disc_count = release["format_quantity"]

    format_texts = _strings(
        [item.get("text") for item in format_items if isinstance(item.get("text"), str)]
    )
    color = ", ".join(dict.fromkeys(format_texts)) or None

    descriptions = []
    for item in format_items:
        descriptions.extend(_strings(item.get("descriptions")))
    if not descriptions:
        for value in _strings(release.get("format")):
            descriptions.extend(part.strip() for part in value.split(",") if part.strip())
    descriptions = [
        text for text in descriptions
        if _normal_text(text) not in _GENERIC_FORMATS
        and not re.fullmatch(
            r"\d+\s*[x×]\s*(?:vinyl|lp|record)",
            _normal_text(text),
        )
    ]
    format_descriptions = ", ".join(dict.fromkeys(descriptions)) or None

    if disc_count is None:
        format_summary = release.get("format")
        summary_text = (
            ", ".join(_strings(format_summary))
            if isinstance(format_summary, list)
            else format_summary if isinstance(format_summary, str) else ""
        )
        quantity_match = re.search(
            r"\b(\d+)\s*[x×]\s*(?:vinyl|lp|record)\b",
            summary_text,
            flags=re.IGNORECASE,
        )
        if quantity_match:
            disc_count = int(quantity_match.group(1))
        elif re.search(r"\b(?:double|2)\s*(?:lp|vinyl)\b", summary_text, re.IGNORECASE):
            disc_count = 2

    labels = []
    catalog_numbers = []
    raw_labels = release.get("labels", release.get("label"))
    if isinstance(raw_labels, list):
        for label in raw_labels:
            if isinstance(label, dict):
                labels.extend(_strings(label.get("name")))
                catalog_numbers.extend(_strings(label.get("catno")))
            else:
                labels.extend(_strings(label))
    elif isinstance(raw_labels, dict):
        labels.extend(_strings(raw_labels.get("name")))
        catalog_numbers.extend(_strings(raw_labels.get("catno")))
    else:
        labels.extend(_strings(raw_labels))
    catalog_numbers.extend(_strings(release.get("catalog_numbers")))
    catalog_numbers.extend(_strings(release.get("catno")))

    identifiers = release.get("identifiers")
    barcode_values = []
    matrix_values = []
    if isinstance(identifiers, list):
        for item in identifiers:
            if not isinstance(item, dict):
                continue
            kind = _normal_text(str(item.get("type", "")))
            value = item.get("value")
            if not isinstance(value, str):
                continue
            if "matrix" in kind or "runout" in kind:
                matrix_values.append(value)
            elif "barcode" in kind or kind in ("ean", "upc"):
                barcode_values.append(value)
    barcode_values.extend(_strings(release.get("barcode")))
    normalized_barcodes = [
        digits for value in barcode_values
        if (digits := re.sub(r"\D", "", value)) and 8 <= len(digits) <= 14
    ]

    tracklist = release.get("tracklist")
    track_count = None
    if isinstance(tracklist, list):
        track_count = sum(
            1 for track in tracklist
            if isinstance(track, dict)
            and track.get("type_") != "heading"
            and (track.get("position") or track.get("type_") == "track")
        )

    return {
        "disc_count": disc_count,
        "color": color,
        "format_descriptions": format_descriptions,
        "label": labels[0] if labels else None,
        "catalog_number": catalog_numbers[0] if catalog_numbers else None,
        "country": _strings(release.get("country"))[0] if _strings(release.get("country")) else None,
        "year": _year(release.get("year", release.get("released"))),
        "barcode": normalized_barcodes[0] if normalized_barcodes else None,
        "matrix_runout": matrix_values[0] if matrix_values else None,
        "track_count": track_count,
    }


def prepare_candidate(release: Mapping[str, Any]) -> dict[str, Any]:
    candidate = dict(release)
    candidate["attributes"] = normalize(release)
    candidate["_evidence"] = {"matched": [], "missing": [], "skipped": []}
    return candidate


def _attributes(candidate: Mapping[str, Any]) -> Mapping[str, object]:
    attributes = candidate.get("attributes")
    return attributes if isinstance(attributes, Mapping) else normalize(candidate)


def next_question(
    candidates: Iterable[Mapping[str, Any]],
    answered: Iterable[object] | Mapping[str, object],
) -> Optional[dict[str, Any]]:
    items = list(candidates)
    if len(items) < 2:
        return None

    if isinstance(answered, Mapping):
        answered_attributes = set(answered)
        asked_count = len(answered)
    else:
        answered_items = list(answered)
        answered_attributes = {
            item.get("attribute") for item in answered_items
            if isinstance(item, Mapping)
        }
        answered_attributes.update(
            item for item in answered_items if isinstance(item, str)
        )
        asked_count = len(answered_items)
    if asked_count >= MAX_QUESTIONS:
        return None

    scored = []
    disc_count_question = None
    for order, (attribute, label, weight) in enumerate(_QUESTION_ATTRIBUTES):
        if attribute in answered_attributes:
            continue
        values = []
        for candidate in items:
            value = _attributes(candidate).get(attribute)
            if value not in (None, ""):
                values.append(value)
        if len(values) < (len(items) + 1) // 2:
            continue
        groups: dict[str, dict[str, Any]] = {}
        for value in values:
            key = _attribute_key(attribute, value)
            group = groups.setdefault(key, {"value": value, "count": 0})
            group["count"] += 1
        if len(groups) < 2:
            continue
        total = len(values)
        score = (1 - sum((group["count"] / total) ** 2 for group in groups.values())) * weight
        choices = sorted(
            groups.values(),
            key=lambda group: (-group["count"], str(group["value"]).casefold()),
        )
        question = {
            "attribute": attribute,
            "label": label,
            "choices": choices,
            "score": round(score, 4),
        }
        if attribute == "disc_count":
            disc_count_question = question
        scored.append((score, -order, question))

    if disc_count_question is not None:
        return disc_count_question
    return max(scored, key=lambda item: (item[0], item[1]))[2] if scored else None


def _copy_with_evidence(candidate: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(candidate)
    prior = candidate.get("_evidence")
    evidence = prior if isinstance(prior, Mapping) else {}
    result["_evidence"] = {
        key: list(evidence.get(key, []))
        for key in ("matched", "missing", "skipped")
    }
    return result


def apply_answer(
    candidates: Iterable[Mapping[str, Any]],
    attribute: str,
    value: object,
) -> list[dict[str, Any]]:
    """Keep candidates matching an answer; candidates missing that data survive."""
    items = []
    if value == NOT_SURE:
        for candidate in candidates:
            result = _copy_with_evidence(candidate)
            result["_evidence"]["skipped"].append(attribute)
            items.append(result)
        return items

    target = _attribute_key(attribute, value)
    for candidate in candidates:
        attributes = _attributes(candidate)
        actual = attributes.get(attribute)
        result = _copy_with_evidence(candidate)
        if actual in (None, ""):
            result["_evidence"]["missing"].append(attribute)
            items.append(result)
        elif _attribute_key(attribute, actual) == target:
            result["_evidence"]["matched"].append(attribute)
            items.append(result)
    return items


def apply_track_count(
    candidates: Iterable[Mapping[str, Any]],
    count: int,
) -> list[dict[str, Any]]:
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("track count must be a non-negative integer")
    return apply_answer(candidates, "track_count", count)


def outcome(candidates: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    items = list(candidates)
    candidate_ids = [
        candidate.get("discogs_release_id", candidate.get("id"))
        for candidate in items
    ]
    evidence = []
    support_counts = []
    for candidate in items:
        candidate_evidence = candidate.get("_evidence")
        candidate_evidence = candidate_evidence if isinstance(candidate_evidence, Mapping) else {}
        matched = list(candidate_evidence.get("matched", []))
        missing = list(candidate_evidence.get("missing", []))
        skipped = list(candidate_evidence.get("skipped", []))
        support_counts.append(len(matched))
        evidence.append({
            "discogs_release_id": candidate.get("discogs_release_id", candidate.get("id")),
            "matched": matched,
            "missing": missing,
            "skipped": skipped,
        })

    status = "unresolved"
    if len(items) == 1 and support_counts[0] > 0:
        status = "exact"
    elif len(items) > 1 and max(support_counts, default=0) > 0:
        best_support = max(support_counts)
        if support_counts.count(best_support) == 1 and any(
            item["missing"] for index, item in enumerate(evidence)
            if support_counts[index] < best_support
        ):
            status = "probable"
    return {
        "status": status,
        "candidate_ids": candidate_ids,
        "evidence": evidence,
    }
