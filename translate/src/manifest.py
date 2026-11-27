"""Selection manifest shared by both writers. No target prose, no paragraph count."""

from __future__ import annotations

from .schemas import RetrievalHit, SelectedUnit, SelectionManifest, SourceRef, Unit


def build_manifest(
    *,
    source_hash: str,
    source_language: str,
    units: list[Unit],
    selection: dict,
    hits: list[RetrievalHit],
    context_mode: str = "full",
) -> SelectionManifest:
    by_id = {u.unit_id: u for u in units}
    selected: list[SelectedUnit] = []
    reasons = []
    for item in selection.get("selected") or []:
        unit = by_id.get(item["unit_id"])
        if unit is None:
            continue
        selected.append(
            SelectedUnit(
                unit_id=unit.unit_id,
                source_refs=unit.source_refs,
                kind=unit.kind,
                required=bool(item.get("required", True)),
                speaker=unit.speaker,
                court_treatment=unit.court_treatment,
                qualifier_refs=unit.qualifier_refs,
                facts=unit.facts,
                reason=str(item.get("reason") or ""),
            )
        )
        if item.get("reason"):
            reasons.append({"unit_id": unit.unit_id, "reason": item["reason"]})
    omitted_ids = []
    for item in selection.get("omitted") or []:
        uid = item["unit_id"] if isinstance(item, dict) else str(item)
        if uid in by_id and uid not in {s.unit_id for s in selected}:
            omitted_ids.append(uid)
            if isinstance(item, dict) and item.get("reason"):
                reasons.append({"unit_id": uid, "reason": "weggelassen: " + item["reason"]})
    return SelectionManifest(
        source_hash=source_hash,
        source_language=source_language,
        selected_units=selected,
        omitted_unit_ids=omitted_ids,
        uncertainties=list(selection.get("uncertainties") or []),
        alternative_foci=list(selection.get("alternative_foci") or []),
        reference_case_ids=[h.export_id for h in hits],
        reasons=reasons,
        ui_theme=str(selection.get("ui_theme") or ""),
        context_mode=context_mode,
    )


def apply_manual(
    manifest: SelectionManifest,
    units: list[Unit],
    *,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
) -> SelectionManifest:
    """User toggles are stored on the manifest. They do not regenerate the other language."""
    by_id = {u.unit_id: u for u in units}
    exclude = set(exclude or [])
    include = list(include or [])
    kept = [s for s in manifest.selected_units if s.unit_id not in exclude]
    have = {s.unit_id for s in kept}
    for uid in include:
        unit = by_id.get(uid)
        if unit is None or uid in have:
            continue
        kept.append(
            SelectedUnit(
                unit_id=unit.unit_id,
                source_refs=unit.source_refs,
                kind=unit.kind,
                required=True,
                speaker=unit.speaker,
                court_treatment=unit.court_treatment,
                qualifier_refs=unit.qualifier_refs,
                facts=unit.facts,
                reason="manuell hinzugefügt",
            )
        )
        have.add(uid)
    omitted = [uid for uid in manifest.omitted_unit_ids if uid not in have]
    for uid in exclude:
        if uid not in omitted:
            omitted.append(uid)
    manifest.selected_units = kept
    manifest.omitted_unit_ids = omitted
    return manifest


def manifest_for_prompt(manifest: SelectionManifest) -> dict:
    return {
        "source_hash": manifest.source_hash,
        "source_language": manifest.source_language,
        "selected_units": [
            {
                "unit_id": s.unit_id,
                "kind": s.kind,
                "required": s.required,
                "speaker": s.speaker,
                "court_treatment": s.court_treatment,
                "qualifier_refs": s.qualifier_refs,
                "facts": s.facts,
                "source_refs": [r.model_dump() for r in s.source_refs],
            }
            for s in manifest.selected_units
        ],
        "omitted_unit_ids": manifest.omitted_unit_ids,
        "uncertainties": manifest.uncertainties,
    }


def refs_as_models(raw_refs: list[dict] | None) -> list[SourceRef]:
    return [SourceRef(**r) if isinstance(r, dict) else r for r in (raw_refs or [])]
