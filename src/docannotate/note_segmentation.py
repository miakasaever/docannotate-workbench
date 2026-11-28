"""Reversible, source-bound region splits for the note annotation sidecar.

Archived parents/children remain in the packet. Only the active projection is
annotated/countable; neither publisher hints nor manual splits certify truth.
"""
from copy import deepcopy
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError

VERSION = 'note-evaluation-review-1.2'


class SplitChild(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    id: str = Field(min_length=1, max_length=512)
    bbox: list[float] = Field(min_length=4, max_length=4)
    text: str = Field(max_length=200000)
    source_child_index: StrictInt | None = Field(ge=0)


class RegionSplit(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    parent_id: str = Field(min_length=1, max_length=512)
    method: Literal['publisher_merge', 'manual']
    active: StrictBool
    parent_text: str = Field(max_length=200000)
    children: list[SplitChild] = Field(min_length=2, max_length=100)


class RegionSegmentation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    schema_version: Literal['note-region-segmentation-1.0']
    splits: list[RegionSplit] = Field(max_length=2000)


def archived_ids(packet):
    if packet.get('schema_version') != VERSION:
        return set()
    result = set()
    for split in packet['segmentation']['splits']:
        result.update([split['parent_id']] if split['active'] else [c['id'] for c in split['children']])
    return result


def inactive_ids(packet):
    from .note_disposition import excluded_ids
    return archived_ids(packet) | excluded_ids(packet)


def child_id(parent_id, index):
    # A source ID never changes; derived IDs are deterministic, disjoint and
    # bound to exactly one retained split per original region (no nesting).
    from .note_contracts import sha_text
    return 'split-' + sha_text(parent_id)[:24] + '-' + str(index + 1)


def publisher_catalog(original, source):
    """Recover merge_list candidates; reject lossy/ambiguous text reconstruction."""
    result = {}
    width, height = original['image']['width'], original['image']['height']
    for region in original['regions']:
        item = source['layout_dets'][region['source_record_index']]
        merged = item.get('merge_list')
        if not isinstance(merged, list) or not 2 <= len(merged) <= 100:
            continue
        children = []
        for index, part in enumerate(merged):
            poly = part.get('poly')
            text = part.get('text')
            if (not isinstance(poly, list) or len(poly) != 8 or
                    any(type(v) not in (int, float) or not math.isfinite(v) for v in poly) or
                    type(text) is not str or not text):
                break
            box = [min(poly[::2]), min(poly[1::2]), max(poly[::2]), max(poly[1::2])]
            if not 0 <= box[0] < box[2] <= width or not 0 <= box[1] < box[3] <= height:
                break
            children.append(dict(id=child_id(region['id'], index), bbox=box, text=text,
                                 source_child_index=index))
        if len(children) == len(merged) and '\n'.join(c['text'] for c in children) == region['source_text']:
            result[region['id']] = children
    return result


def seed_region(parent, child, image, method):
    from .note_contracts import sha_text
    seed = deepcopy(parent)
    x1, y1, x2, y2 = child['bbox']
    seed.update(id=child['id'], bbox=child['bbox'],
                normalized_bbox=[x1/image['width'], y1/image['height'], x2/image['width'], y2/image['height']],
                poly=[x1,y1,x2,y1,x2,y2,x1,y2], text=child['text'],
                source_text=child['text'] if method == 'publisher_merge' else None,
                source_text_field='text' if method == 'publisher_merge' else None,
                text_sha256=sha_text(child['text']), text_provenance='user_supplied_unverified',
                role='unknown', parent_id=None, parent_status='user_explicit_unresolved', level=None,
                structure_provenance='user_supplied_unverified', subunits=[], notes='',
                original_emphasis=None, suggested_emphasis=None,
                review=dict(text_confirmed=False, bbox_confirmed=False,
                            structure_confirmed=False, known_empty_confirmed=False))
    return seed


def validate_segmented_packet(packet, original, catalog, validate_legacy):
    from .note_contracts import NoteReviewError, progress
    from .note_disposition import REVIEW_PACKET, validate_disposed_packet
    try:
        record = RegionSegmentation.model_validate(packet['segmentation']).model_dump(mode='json')
        parents = [s['parent_id'] for s in record['splits']]
        active_parents = [s["parent_id"] for s in record["splits"] if s["active"]]
        if parents != sorted(parents) or len(active_parents) != len(set(active_parents)):
            raise NoteReviewError('INVALID_SEGMENTATION')
        originals = {r['id']: r for r in original['regions']}
        expanded = deepcopy(original)
        by = {r['id']: r for r in packet['regions']}
        expected_ids = set(originals)
        generations = {}
        for split in record['splits']:
            parent = originals.get(split['parent_id'])
            if parent is None:
                raise NoteReviewError('SPLIT_SOURCE_MISMATCH')
            children = split['children']
            generation = generations.get(parent['id'], 0) + 1
            generations[parent['id']] = generation
            suffix = '' if generation == 1 else f'-v{generation}'
            if any(c['id'] != child_id(parent['id'], i) + suffix for i, c in enumerate(children)):
                raise NoteReviewError('SPLIT_SOURCE_MISMATCH')
            if split['method'] == 'publisher_merge':
                if [dict(c, id=child_id(parent['id'], i)) for i, c in enumerate(children)] != catalog.get(parent['id']) or split['parent_text'] != parent['source_text']:
                    raise NoteReviewError('SPLIT_SOURCE_MISMATCH')
            elif (any(c['source_child_index'] is not None for c in children) or
                    ''.join(c['text'] for c in children) != split['parent_text'] or
                    any(not c['text'] for c in children)):
                raise NoteReviewError('SPLIT_TEXT_COVERAGE')
            for child in children:
                if child['id'] in expected_ids:
                    raise NoteReviewError('SPLIT_SOURCE_MISMATCH')
                expected_ids.add(child['id'])
                expanded['regions'].append(seed_region(parent, child, original['image'], split['method']))
        if len(expected_ids) != len(packet['regions']) or set(by) != expected_ids or len(by) > 2000:
            raise NoteReviewError('SOURCE_COVERAGE')
        inactive = inactive_ids(packet)
        if any(r['parent_id'] in inactive for r in packet['regions'] if r['id'] not in inactive):
            raise NoteReviewError('SPLIT_HAS_ACTIVE_CHILDREN')
        # Reuse the strict legacy field/text/geometry validator over a temporary
        # expanded source projection. No projection is persisted or published.
        projection = deepcopy(packet)
        projection.pop('segmentation')
        projection['schema_version'] = REVIEW_PACKET
        projection['dispositions'] = {'schema_version': 'note-region-dispositions-1.0', 'regions': [
            dict(region_id=rid, kind='excluded_blank', confirmed=True) for rid in sorted(inactive)]}
        validate_disposed_packet(projection, expanded, validate_legacy)
        # validate_disposed_packet -> legacy checks all outer keys after removing
        # exactly the two additive fields; arbitrary fields are still rejected.
        progress(packet)
    except NoteReviewError:
        raise
    except (ValidationError, KeyError, TypeError, ValueError, IndexError) as exc:
        raise NoteReviewError('INVALID_SEGMENTATION') from exc
    return deepcopy(packet)


def validate_segmentation_update(previous, proposed):
    from .note_contracts import NoteReviewError
    from .note_disposition import excluded_ids
    if previous['schema_version'] == VERSION and proposed['schema_version'] != VERSION:
        raise NoteReviewError('SEGMENTATION_DOWNGRADE_FORBIDDEN')
    before = {(s['parent_id'], s['children'][0]['id']): s for s in previous.get('segmentation', {}).get('splits', [])}
    after = {(s['parent_id'], s['children'][0]['id']): s for s in proposed.get('segmentation', {}).get('splits', [])}
    if not before.keys() <= after.keys():
        raise NoteReviewError('SPLIT_HISTORY_REQUIRED')
    old = {r['id']: r for r in previous['regions']}
    new = {r['id']: r for r in proposed['regions']}
    reopening = set()
    for key, split in after.items():
        pid = split['parent_id']
        prior = before.get(key)
        if split['active'] and (not prior or not prior['active']) and any(
            s['parent_id'] == pid and s['active'] for s in before.values()
        ):
            raise NoteReviewError('UNDO_CURRENT_SPLIT_FIRST')
        if prior and {k:v for k,v in prior.items() if k != 'active'} != {k:v for k,v in split.items() if k != 'active'}:
            raise NoteReviewError('SPLIT_HISTORY_REQUIRED')
        if prior is None or prior['active'] != split['active']:
            if prior is None and not split['active']:
                raise NoteReviewError('SPLIT_REQUIRES_ACTIVE_CREATION')
            if split['active'] and pid in excluded_ids(previous):
                raise NoteReviewError('SPLIT_RESTORE_BLANK_FIRST')
            if split['active'] and split['parent_text'] != old[pid]['text']:
                raise NoteReviewError('SPLIT_TEXT_CHANGED')
            if prior is None:
                for child in split['children']:
                    if any(new[child['id']]['review'][k+'_confirmed'] for k in ('text','bbox','structure')):
                        raise NoteReviewError('SPLIT_RECONFIRM_REQUIRED')
                    seed = seed_region(old[pid], child, proposed['image'], split['method'])
                    actual = deepcopy(new[child['id']])
                    seed.pop('reading_order');actual.pop('reading_order')
                    if actual != seed:
                        raise NoteReviewError('SPLIT_REQUIRES_SEED_CHILDREN')
            reopening.update(c['id'] for c in split['children']) if split['active'] else reopening.add(pid)
    for rid in reopening:
        if any(new[rid]['review'][k+'_confirmed'] for k in ('text','bbox','structure')):
            raise NoteReviewError('SPLIT_RECONFIRM_REQUIRED')
    if (excluded_ids(proposed) - excluded_ids(previous)) & (archived_ids(previous) | archived_ids(proposed)):
        raise NoteReviewError('ARCHIVED_REGION_EDIT_FORBIDDEN')
    # Archived content cannot be silently changed by an import or a failed save.
    # Global ordering may shift, demoting structural confirmation only.
    for rid in (archived_ids(previous) | archived_ids(proposed)) - reopening:
        if rid not in old:
            continue
        left, right = deepcopy(old[rid]), deepcopy(new[rid])
        left.pop('reading_order');right.pop('reading_order')
        if right['review']['structure_confirmed'] and not left['review']['structure_confirmed']:
            raise NoteReviewError('ARCHIVED_REGION_EDIT_FORBIDDEN')
        left['review']['structure_confirmed'] = right['review']['structure_confirmed'] = False
        if left != right:
            raise NoteReviewError('ARCHIVED_REGION_EDIT_FORBIDDEN')
