"""Versioned contracts for source-bound OCR transcription annotations.

OCR strings are suggestions only. ``human_text`` enters a benchmark candidate
only after the annotator explicitly confirms the region.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .schemas.common import BoundingBox, Contract, Identifier
from .schemas.ocr import OCRPage

Digest = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
SampleId = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{32}$")]
RegionId = Annotated[str, Field(strict=True, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")]
Filename = Annotated[str, Field(strict=True, min_length=1, max_length=255, pattern=r"^[^/\\\x00]+$")]
Positive = Annotated[int, Field(strict=True, gt=0)]


class AnnotationAction(Contract):
    action_id: Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{32}$")]
    region_id: RegionId
    kind: Literal["text_edited", "suggestion_applied", "confirmed", "ignored", "restored", "bbox_changed", "bbox_reviewed", "region_added"]
    before_sha256: Digest | None = None
    after_sha256: Digest | None = None
    at_utc: datetime


class AnnotatedRegion(Contract):
    id: RegionId
    source_span_id: Identifier | None
    source_bbox: BoundingBox | None
    bbox: BoundingBox
    suggestion_text: str | None
    suggestion_confidence: float | None = Field(default=None, ge=0, le=1)
    suggestion_score_type: Identifier | None = None
    alternatives: tuple[str, ...] = ()
    human_text: str | None = None
    text_origin: Literal["manual", "ocr_suggestion", "ocr_alternative"] | None = None
    status: Literal["unreviewed", "confirmed", "ignored"] = "unreviewed"
    bbox_review_status: Literal["pending", "confirmed"] = "pending"

    @model_validator(mode="after")
    def explicit_human_confirmation(self):
        if self.status == "confirmed" and (self.human_text is None or self.text_origin is None):
            raise ValueError("confirmed regions require an explicit human text value and origin")
        if self.status == "ignored" and self.human_text is not None:
            raise ValueError("ignored regions cannot contribute a human transcription")
        if self.source_span_id is None and self.suggestion_text is not None:
            raise ValueError("manual regions cannot claim an OCR suggestion")
        return self


class AnnotationPage(Contract):
    schema_version: Literal["ocr-annotation-1.1"] = "ocr-annotation-1.1"
    sample_id: SampleId
    source_image_name: Filename
    source_image_sha256: Digest
    source_image_path: Literal["source/image"] = "source/image"
    source_ocr_name: Filename
    source_ocr_sha256: Digest
    source_ocr_path: Literal["source/ocr-page.json"] = "source/ocr-page.json"
    width: Positive
    height: Positive
    ocr_backend: Identifier
    ocr_backend_version: Identifier
    ocr_model: Identifier
    ocr_model_revision: Identifier
    ocr_decoder: Identifier
    dataset_id: Identifier | None = None
    dataset_version: Identifier | None = None
    split: Literal["train", "validation", "test", "development", "synthetic", "unknown"] = "unknown"
    membership_sha256: Digest | None = None
    revision: Annotated[int, Field(strict=True, ge=0)] = 0
    regions: tuple[AnnotatedRegion, ...]
    actions: tuple[AnnotationAction, ...] = ()

    @model_validator(mode="after")
    def geometry_and_identity(self):
        ids = [region.id for region in self.regions]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate annotation region id")
        source_ids = [region.source_span_id for region in self.regions if region.source_span_id is not None]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("duplicate OCR source span id")
        for region in self.regions:
            box = region.bbox
            if box.x2 > self.width or box.y2 > self.height:
                raise ValueError("annotation bbox exceeds source image bounds")
            if region.source_bbox is not None and (region.source_bbox.x2 > self.width or region.source_bbox.y2 > self.height):
                raise ValueError("source bbox exceeds source image bounds")
        if len({action.action_id for action in self.actions}) != len(self.actions):
            raise ValueError("duplicate annotation action id")
        known = set(ids)
        if any(action.region_id not in known for action in self.actions):
            raise ValueError("annotation action references an unknown region")
        return self

    @property
    def complete(self) -> bool:
        return bool(self.regions) and all(region.status != "unreviewed" for region in self.regions)

    @property
    def bbox_review_complete(self) -> bool:
        return bool(self.regions) and all(region.bbox_review_status == "confirmed" for region in self.regions)


class AnnotationExportRecord(Contract):
    sample_id: SampleId
    source_image_name: Filename
    source_image_sha256: Digest
    source_ocr_sha256: Digest
    source_image_path: str
    source_ocr_path: str
    dataset_id: Identifier | None
    dataset_version: Identifier | None
    split: Literal["train", "validation", "test", "development", "synthetic", "unknown"]
    membership_sha256: Digest | None
    width: Positive
    height: Positive
    annotation_revision: Annotated[int, Field(strict=True, ge=0)]
    complete: bool
    bbox_review_complete: bool
    regions: tuple[AnnotatedRegion, ...]

    @model_validator(mode="after")
    def completion_matches_regions(self):
        if self.complete != (bool(self.regions) and all(region.status != "unreviewed" for region in self.regions)):
            raise ValueError("sample completion flag disagrees with region statuses")
        if self.bbox_review_complete != (bool(self.regions) and all(region.bbox_review_status == "confirmed" for region in self.regions)):
            raise ValueError("bbox review completion flag disagrees with region review statuses")
        return self


class AnnotationExport(Contract):
    schema_version: Literal["ocr-transcription-benchmark-candidate-1.1"] = "ocr-transcription-benchmark-candidate-1.1"
    purpose: Literal["human_transcription_reference_candidate"] = "human_transcription_reference_candidate"
    source_text_is_authoritative: Literal[False] = False
    human_confirmed_text_is_authoritative: Literal[True] = True
    training_eligible: Literal[False] = False
    records: tuple[AnnotationExportRecord, ...]


def parse_annotation_page(raw: bytes | str) -> AnnotationPage:
    """Parse current pages and explicitly upgrade the previous 1.0 record shape.

    The migration is in-memory until a user makes a new annotation action. It
    preserves source/text/history and treats old ignored regions as already
    reviewed; all other old boxes require an explicit bbox confirmation.
    """
    def pairs_no_duplicates(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate annotation JSON key")
            result[key] = value
        return result

    text = raw.decode("utf-8", errors="strict") if isinstance(raw, bytes) else raw
    payload = json.loads(text, object_pairs_hook=pairs_no_duplicates,
                         parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid JSON number {value}")))
    if not isinstance(payload, dict):
        raise ValueError("annotation page must be a JSON object")
    if payload.get("schema_version") == "ocr-annotation-1.0":
        regions = payload.get("regions")
        if not isinstance(regions, list):
            raise ValueError("legacy annotation regions must be an array")
        for region in regions:
            if not isinstance(region, dict) or "bbox_review_status" in region:
                raise ValueError("legacy annotation page contains fields outside version 1.0")
            region["bbox_review_status"] = "confirmed" if region.get("status") == "ignored" else "pending"
        payload["schema_version"] = "ocr-annotation-1.1"
    return AnnotationPage.model_validate(payload)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_annotation_page(image_name: str, image_bytes: bytes, ocr_name: str, ocr_bytes: bytes,
                          width: int, height: int, *, dataset_id: str | None = None,
                          dataset_version: str | None = None, split: str = "unknown",
                          membership_sha256: str | None = None) -> AnnotationPage:
    """Validate one imported image/OCRPage pair and create an unreviewed page."""
    ocr = OCRPage.model_validate_json(ocr_bytes)
    if (ocr.page.width, ocr.page.height) != (width, height):
        raise ValueError("OCRPage dimensions do not match the imported image")
    image_sha, ocr_sha = sha256_bytes(image_bytes), sha256_bytes(ocr_bytes)
    if ocr.page.source_sha256 != image_sha:
        raise ValueError("OCRPage source image hash does not match the imported image")
    identity = json.dumps([image_sha, ocr_sha, dataset_id, dataset_version, split, membership_sha256],
                          ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    sample_id = hashlib.sha256(identity).hexdigest()[:32]
    regions = tuple(AnnotatedRegion(
        id=span.id,
        source_span_id=span.id,
        source_bbox=span.bbox,
        bbox=span.bbox,
        suggestion_text=span.text,
        suggestion_confidence=span.confidence,
        suggestion_score_type=(span.candidates[0].score_type if span.candidates else None),
        alternatives=tuple(candidate.text for candidate in span.candidates[1:]),
    ) for span in sorted(ocr.spans, key=lambda item: (item.reading_order, item.id)))
    return AnnotationPage(
        sample_id=sample_id,
        source_image_name=image_name,
        source_image_sha256=image_sha,
        source_ocr_name=ocr_name,
        source_ocr_sha256=ocr_sha,
        width=width,
        height=height,
        ocr_backend=ocr.backend,
        ocr_backend_version=ocr.backend_version,
        ocr_model=ocr.model,
        ocr_model_revision=ocr.model_revision,
        ocr_decoder=ocr.decoder,
        dataset_id=dataset_id,
        dataset_version=dataset_version,
        split=split,
        membership_sha256=membership_sha256,
        regions=regions,
    )


def validate_annotation_update(previous: AnnotationPage, proposed: AnnotationPage) -> AnnotationPage:
    """Enforce immutable source binding and append-only region identity rules."""
    if proposed.sample_id != previous.sample_id or proposed.schema_version != previous.schema_version:
        raise ValueError("annotation identity/version changed")
    immutable = ("source_image_name", "source_image_sha256", "source_image_path", "source_ocr_name",
                 "source_ocr_sha256", "source_ocr_path", "width", "height", "ocr_backend",
                 "ocr_backend_version", "ocr_model", "ocr_model_revision", "ocr_decoder",
                 "dataset_id", "dataset_version", "split", "membership_sha256")
    if any(getattr(previous, key) != getattr(proposed, key) for key in immutable):
        raise ValueError("source binding is immutable")
    old_by_id = {region.id: region for region in previous.regions}
    proposed_ids = {region.id for region in proposed.regions}
    if not set(old_by_id).issubset(proposed_ids):
        raise ValueError("regions are retained; use ignored status instead of deleting")
    proposed_existing_ids = [region.id for region in proposed.regions if region.id in old_by_id]
    if proposed_existing_ids != [region.id for region in previous.regions]:
        raise ValueError("original OCR region order is immutable")
    for region in proposed.regions:
        prior = old_by_id.get(region.id)
        if prior is None:
            if (not region.id.startswith("manual-") or region.source_span_id is not None
                    or region.source_bbox is not None or region.suggestion_text is not None
                    or region.suggestion_confidence is not None or region.suggestion_score_type is not None
                    or region.alternatives):
                raise ValueError("new regions cannot claim OCR source identity")
            if region.bbox_review_status != "pending":
                raise ValueError("new bbox regions must begin pending confirmation")
            continue
        if (prior.source_span_id, prior.source_bbox, prior.suggestion_text,
                prior.suggestion_confidence, prior.suggestion_score_type, prior.alternatives) != (
                region.source_span_id, region.source_bbox, region.suggestion_text,
                region.suggestion_confidence, region.suggestion_score_type, region.alternatives):
            raise ValueError("OCR suggestion and original bbox are immutable")
    if proposed.revision != previous.revision + 1:
        raise ValueError("revision must increase by exactly one")
    if proposed.actions[:len(previous.actions)] != previous.actions:
        raise ValueError("annotation action history is append-only")
    if len(proposed.actions) < len(previous.actions):
        raise ValueError("annotation action history cannot shrink")
    new_actions = proposed.actions[len(previous.actions):]
    kinds_by_region: dict[str, set[str]] = {}
    for event in new_actions:
        kinds_by_region.setdefault(event.region_id, set()).add(event.kind)
    for region in proposed.regions:
        prior = old_by_id.get(region.id)
        kinds = kinds_by_region.get(region.id, set())
        if prior is None:
            if "region_added" not in kinds:
                raise ValueError("new regions require an append-only region_added action")
            continue
        if prior.bbox != region.bbox:
            if "bbox_changed" not in kinds:
                raise ValueError("bbox changes require an append-only bbox_changed action")
            if region.bbox_review_status != "pending":
                raise ValueError("changed bbox must return to pending confirmation")
        if prior.bbox_review_status != region.bbox_review_status:
            if region.bbox_review_status == "confirmed":
                allowed_bbox = {"bbox_reviewed"}
            else:
                allowed_bbox = {"bbox_changed", "restored"}
            if not (allowed_bbox & kinds):
                raise ValueError("bbox review status changes require an explicit bbox action")
        if "bbox_reviewed" in kinds and (prior.bbox_review_status != "pending" or
                                            region.bbox_review_status != "confirmed"):
            raise ValueError("bbox_reviewed action must confirm a pending bbox")
        if prior.human_text != region.human_text and not ({"text_edited", "suggestion_applied", "confirmed"} & kinds):
            raise ValueError("human text changes require an explicit annotation action")
        if prior.status != region.status:
            if region.status == "unreviewed":
                allowed = {"restored"} if prior.status == "ignored" else {"text_edited", "suggestion_applied"}
            else:
                allowed = {"confirmed"} if region.status == "confirmed" else {"ignored"}
            if not (allowed & kinds):
                raise ValueError("status changes require an explicit human action")
    return proposed


def export_record(page: AnnotationPage) -> AnnotationExportRecord:
    # Drafts are useful for autosave in the working store, but they must never
    # be mistaken for reference text in an exported benchmark candidate.
    exported_regions = []
    for region in page.regions:
        values = region.model_dump(mode="json")
        if region.status != "confirmed":
            values["human_text"] = None
            values["text_origin"] = None
        exported_regions.append(AnnotatedRegion.model_validate(values))
    return AnnotationExportRecord(
        sample_id=page.sample_id,
        source_image_name=page.source_image_name,
        source_image_sha256=page.source_image_sha256,
        source_ocr_sha256=page.source_ocr_sha256,
        source_image_path=f"samples/{page.sample_id}/source/image",
        source_ocr_path=f"samples/{page.sample_id}/source/ocr-page.json",
        dataset_id=page.dataset_id,
        dataset_version=page.dataset_version,
        split=page.split,
        membership_sha256=page.membership_sha256,
        width=page.width,
        height=page.height,
        annotation_revision=page.revision,
        complete=page.complete,
        bbox_review_complete=page.bbox_review_complete,
        regions=tuple(exported_regions),
    )
