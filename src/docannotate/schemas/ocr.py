"""Recognition and lossless, auditable correction contracts."""
from pydantic import Field, model_validator

from .common import (BoundingBox, Confidence, Contract, Identifier, Index,
                     PageInput, PositiveInt, Versioned, unique)


class RecognitionCandidate(Contract):
    rank: PositiveInt
    text: str
    score: float
    score_type: Identifier


class OCRSpan(Contract):
    id: Identifier
    text: str
    bbox: BoundingBox
    confidence: Confidence | None
    reading_order: Index
    layout_label: str | None = None
    candidates: tuple[RecognitionCandidate, ...] = ()

    @model_validator(mode="after")
    def ranked(self):
        if [c.rank for c in self.candidates] != list(range(1, len(self.candidates) + 1)):
            raise ValueError("candidate ranks must be consecutive, starting at 1")
        if self.candidates and self.candidates[0].text != self.text:
            raise ValueError("first candidate must match OCR text")
        return self


class OCRPage(Versioned):
    page: PageInput
    backend: Identifier
    backend_version: Identifier
    model: Identifier
    model_revision: Identifier
    decoder: Identifier
    spans: tuple[OCRSpan, ...]

    @model_validator(mode="after")
    def consistent(self):
        unique([s.id for s in self.spans], "span IDs")
        unique([s.reading_order for s in self.spans], "reading orders")
        for span in self.spans:
            if span.bbox.x2 > self.page.width or span.bbox.y2 > self.page.height:
                raise ValueError("span box outside preprocessed page")
        return self


class CorrectionEdit(Contract):
    start: Index
    end: Index
    original: str
    replacement: str
    reason: Identifier

    @model_validator(mode="after")
    def ordered(self):
        if self.end < self.start or self.original == self.replacement:
            raise ValueError("edit must be ordered and change text")
        return self


class CorrectedSpan(Contract):
    source_span_id: Identifier
    original_text: str
    corrected_text: str
    confidence: Confidence | None
    whether_modified: bool = Field(strict=True)
    needs_review: bool = Field(strict=True)
    edits: tuple[CorrectionEdit, ...] = ()

    @model_validator(mode="after")
    def replay(self):
        cursor, pieces = 0, []
        for edit in self.edits:
            if edit.start < cursor or edit.end > len(self.original_text):
                raise ValueError("edits must be ordered, disjoint and within source text")
            if self.original_text[edit.start:edit.end] != edit.original:
                raise ValueError("edit original does not match source slice")
            pieces.extend((self.original_text[cursor:edit.start], edit.replacement))
            cursor = edit.end
        pieces.append(self.original_text[cursor:])
        if "".join(pieces) != self.corrected_text:
            raise ValueError("edits do not reproduce corrected text")
        if self.whether_modified != (self.original_text != self.corrected_text):
            raise ValueError("whether_modified disagrees with text")
        return self


class CorrectedPage(Versioned):
    source: OCRPage
    corrector: Identifier
    corrector_version: Identifier
    spans: tuple[CorrectedSpan, ...]

    @model_validator(mode="after")
    def provenance(self):
        unique([s.source_span_id for s in self.spans], "corrected span references")
        source = {s.id: s for s in self.source.spans}
        if set(source) != {s.source_span_id for s in self.spans}:
            raise ValueError("correction must cover every OCR span exactly once")
        for span in self.spans:
            original = source[span.source_span_id]
            if span.original_text != original.text or span.confidence != original.confidence:
                raise ValueError("correction changed original OCR provenance")
        return self
