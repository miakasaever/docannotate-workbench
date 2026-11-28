"""Explicit, reversible blank-region decisions; source regions are never removed."""
from copy import deepcopy
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

LEGACY_PACKET = 'note-evaluation-draft-1.0'
REVIEW_PACKET = 'note-evaluation-review-1.1'


class BlankRegionDecision(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    region_id: str = Field(min_length=1, max_length=512)
    kind: Literal['excluded_blank']
    confirmed: Literal[True]

    @field_validator('confirmed', mode='before')
    @classmethod
    def explicit_boolean(cls, value):
        if type(value) is not bool or not value:
            raise ValueError('Explicit blank confirmation required')
        return value


class RegionDispositions(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    schema_version: Literal['note-region-dispositions-1.0']
    regions: list[BlankRegionDecision] = Field(max_length=2000)


def excluded_ids(packet):
    from .note_contracts import NoteReviewError
    if packet.get('schema_version') not in (REVIEW_PACKET, 'note-evaluation-review-1.2'):
        return set()
    try:
        decisions = RegionDispositions.model_validate(packet['dispositions'])
        ids = [x.region_id for x in decisions.regions]
        if ids != sorted(set(ids)) or not set(ids).issubset({r['id'] for r in packet['regions']}):
            raise ValueError('Invalid decision coverage')
        return set(ids)
    except (ValidationError, KeyError, ValueError, TypeError) as exc:
        raise NoteReviewError('INVALID_DISPOSITIONS') from exc


def relations_for(regions, excluded=()):
    ordered = sorted((r for r in regions if r['id'] not in excluded), key=lambda r: r['reading_order'])
    return [dict(source=r['id'], target=ordered[i + 1]['id'], kind='reading_next',
                 provenance='user_supplied_unverified_derived') for i, r in enumerate(ordered[:-1])] + [
        dict(source=r['parent_id'], target=r['id'], kind='parent_of',
             provenance='user_supplied_unverified_derived') for r in ordered if r['parent_id']]


def validate_disposed_packet(packet, original, validate_legacy):
    """Validate the explicit new contract and an unchanged legacy source projection.

    The projection is validation-only; no projected values are written to disk.
    All source IDs/text/geometry remain present in the new packet for audit.
    """
    from .note_contracts import NoteReviewError, progress
    excluded = excluded_ids(packet)
    active = [r for r in packet['regions'] if r['id'] not in excluded]
    if any(r['parent_id'] in excluded for r in active):
        raise NoteReviewError('BLANK_HAS_ACTIVE_CHILDREN')
    expected = relations_for(packet['regions'], excluded)
    actual = packet['relations']
    if (any(set(x) != {'source', 'target', 'kind', 'provenance'} or type(x['provenance']) is not str for x in actual)
            or sorted((x['source'], x['target'], x['kind']) for x in actual)
            != sorted((x['source'], x['target'], x['kind']) for x in expected)):
        raise NoteReviewError('INVALID_RELATIONS')
    counts = progress(packet)
    if packet['status'] != counts['status']:
        raise NoteReviewError('COMPLETION_MISMATCH')
    for key in ('text', 'bbox', 'structure'):
        value = packet['review'][key + '_complete']
        if type(value) is not bool or value != (counts[key] == len(active)):
            raise NoteReviewError('COMPLETION_MISMATCH')
    projection = deepcopy(packet)
    projection.pop('dispositions')
    projection['schema_version'] = LEGACY_PACKET
    # Inactive hierarchy is archived metadata: it must have finite, known,
    # acyclic references, but cannot constrain the current active reading order.
    by = {r['id']: r for r in packet['regions']}
    for region in packet['regions']:
        seen = {region['id']}
        parent = region['parent_id']
        while parent:
            if parent not in by or parent in seen:
                raise NoteReviewError('INVALID_PACKET')
            seen.add(parent);parent = by[parent]['parent_id']
        if region['id'] in excluded:
            level = region['level']
            if level is not None and (type(level) is not int or level < 0):
                raise NoteReviewError('INVALID_PACKET')
    for region in projection['regions']:
        if region['id'] in excluded:
            region['parent_id'] = None
            region['level'] = 0
    projection['relations'] = relations_for(projection['regions'])
    old_counts = progress(projection)
    projection['status'] = old_counts['status']
    projection['review'].update({k + '_complete': old_counts[k] == old_counts['region_count']
                                 for k in ('text', 'bbox', 'structure')})
    validate_legacy(projection, original)
    return deepcopy(packet)


def validate_disposition_update(previous, proposed):
    from .note_contracts import NoteReviewError
    if previous['schema_version'] == REVIEW_PACKET and proposed['schema_version'] not in (REVIEW_PACKET, 'note-evaluation-review-1.2'):
        raise NoteReviewError('DISPOSITION_DOWNGRADE_FORBIDDEN')
    before, after = excluded_ids(previous), excluded_ids(proposed)
    old = {r['id']: r for r in previous['regions']}
    for region in proposed['regions']:
        rid = region['id']
        if rid not in old:
            if rid in after:
                raise NoteReviewError('BLANK_REQUIRES_SAVED_REGION')
            continue
        unchanged = region == old[rid]
        # Only explicit 1.2 topology changes may shift an existing blank's
        # global order. Its content/geometry and all other review flags stay
        # immutable; the old 1.1 edit boundary is unchanged.
        if (rid in before and proposed['schema_version'] == 'note-evaluation-review-1.2'
                and previous.get('segmentation') != proposed.get('segmentation')):
            left, right = deepcopy(old[rid]), deepcopy(region)
            left.pop('reading_order'); right.pop('reading_order')
            promotion = right['review']['structure_confirmed'] and not left['review']['structure_confirmed']
            left['review']['structure_confirmed'] = right['review']['structure_confirmed'] = False
            unchanged = left == right and not promotion
        if rid in after and not unchanged:
            raise NoteReviewError('EXCLUDED_REGION_EDIT_FORBIDDEN' if rid in before else 'BLANK_REQUIRES_SAVED_REGION')
        if rid in before - after and any(region['review'][k + '_confirmed'] for k in ('text', 'bbox', 'structure')):
            raise NoteReviewError('RESTORE_RECONFIRM_REQUIRED')
