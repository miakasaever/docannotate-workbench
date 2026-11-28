"""Evaluation draft validator promoted unchanged from the sealed candidate package.

The HTTP boundary below adds source-dependent whitelists without rewriting old packets.
"""
import hashlib,json,math
ROLES={'title','section_heading','paragraph','list_item','list_group','formula','caption','annotation','page_header','page_footer','page_number','ignored_region','figure','table','unknown'}
def canonical(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def sha_text(x):return hashlib.sha256(x.encode()).hexdigest()
def validate_draft(d,original=None):
 def need(v,code):
  if not v:raise ValueError(code)
 need(d.get('schema_version')=='note-evaluation-draft-1.0','version')
 need(d.get('training_eligible') is False and d.get('human_verified') is False and d['review'].get('verified_human') is False,'provenance')
 need(d['status'] in ['draft_pending_human','user_reviewed_candidate'],'status')
 w,h=d['image']['width'],d['image']['height'];need(type(w) is int and type(h) is int and min(w,h)>0,'image_size')
 regions=d['regions'];ids=[r['id'] for r in regions];need(len(ids)==len(set(ids)),'duplicate_id');by={r['id']:r for r in regions}
 need(sorted(r['reading_order'] for r in regions)==list(range(len(regions))) and all(type(r['reading_order']) is int for r in regions),'order')
 for r in regions:
  need(r['role'] in ROLES,'role');b=r['bbox'];need(len(b)==4 and all(type(x) in (int,float) and math.isfinite(x) for x in b),'bbox_nonfinite')
  need(0<=b[0]<b[2]<=w and 0<=b[1]<b[3]<=h,'bbox_bounds')
  norm=[b[0]/w,b[1]/h,b[2]/w,b[3]/h];need(len(r['normalized_bbox'])==4 and all(type(a) in (int,float) and math.isfinite(a) and abs(a-v)<1e-9 for a,v in zip(r['normalized_bbox'],norm)),'normalization')
  text=r['text'];need(text is None or type(text) is str,'text_type');need(r['text_sha256']==(sha_text(text) if text is not None else None),'text_hash')
  for k in ['text_confirmed','bbox_confirmed','structure_confirmed','known_empty_confirmed']:need(type(r['review'][k]) is bool,'review_type')
  if r['review']['text_confirmed']:need(type(text) is str and (bool(text) or r['review']['known_empty_confirmed']),'unknown_empty')
  need(not r['review']['known_empty_confirmed'] or text=='','empty_confirmation')
  seen={r['id']};parent=r['parent_id'];depth=0
  while parent:
   need(parent in by,'unknown_parent');need(parent not in seen,'parent_cycle');seen.add(parent);depth+=1;parent=by[parent]['parent_id']
  need(r['level'] is None or type(r['level']) is int and r['level']==depth,'level')
  if r['parent_id']:need(by[r['parent_id']]['reading_order']<r['reading_order'],'parent_order')
  offset=0
  for sub in r['subunits']:
   need(text is not None and type(sub['start']) is int and type(sub['end']) is int and sub['start']==offset and offset<sub['end']<=len(text),'span')
   offset=sub['end']
  if r['subunits']:need(offset==len(text),'span_coverage')
 order=sorted(regions,key=lambda r:r['reading_order']);expected={(order[i]['id'],order[i+1]['id'],'reading_next') for i in range(len(order)-1)}|{(r['parent_id'],r['id'],'parent_of') for r in regions if r['parent_id']}
 actual=[(x['source'],x['target'],x['kind']) for x in d['relations']];need(len(actual)==len(set(actual)) and set(actual)==expected,'relations')
 complete=bool(d['quality']['human_confirmed']) and all(r['review']['text_confirmed'] and r['review']['bbox_confirmed'] and r['review']['structure_confirmed'] for r in regions)
 need(d['status']!='user_reviewed_candidate' or complete,'false_completion')
 if original:
  need(d['image']==original['image'] and d['source']==original['source'] and d['source_relations']==original['source_relations'],'source_binding')
  orig={r['id']:r for r in original['regions']};need(set(by)==set(orig),'source_coverage')
  for rid,r in by.items():
   for k in ['source_record_index','upstream_anno_id','source_category','source_order','source_ignore','poly','source_text','source_text_field']:need(r[k]==orig[rid][k],'immutable_source')
 return True


from copy import deepcopy
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


class NoteReviewError(ValueError):
    """Finite public error codes; never return a transcription in HTTP errors."""


class RevisionConflict(NoteReviewError):
    pass


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    expected_revision: StrictInt = Field(ge=0)
    operation_id: str = Field(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    packet: dict[str, Any]


class ReviewState(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    schema_version: Literal['note-review-state-1.0'] = 'note-review-state-1.0'
    package_manifest_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    original_annotation_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    revision: StrictInt = Field(ge=0)
    last_operation_id: str | None = Field(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    saved_at: str | None = Field(max_length=100)
    packet_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    packet_canonical_json: str
    packet: dict[str, Any]

    @model_validator(mode='after')
    def bindings(self):
        if self.packet_canonical_json != canonical(self.packet) or self.packet_sha256 != digest(self.packet):
            raise ValueError('packet digest mismatch')
        if (self.revision == 0) != (self.last_operation_id is None and self.saved_at is None):
            raise ValueError('revision provenance mismatch')
        if self.revision > 0 and (self.last_operation_id is None or self.saved_at is None):
            raise ValueError('missing save identity')
        return self


def json_value(raw: bytes):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise NoteReviewError('INVALID_JSON')
            result[key] = value
        return result
    def constant(_):
        raise NoteReviewError('INVALID_JSON')
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NoteReviewError('INVALID_JSON') from exc


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def _same_except(value, original, editable):
    if not isinstance(value, dict) or set(value) != set(original):
        raise NoteReviewError('INVALID_FIELDS')
    def equal(a, b):
        if isinstance(a, bool) or isinstance(b, bool):
            return type(a) is type(b) and a == b
        if isinstance(a, dict) and isinstance(b, dict):
            return set(a) == set(b) and all(equal(a[k], b[k]) for k in a)
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
        return a == b
    if any(not equal(value[k], original[k]) for k in original if k not in editable):
        raise NoteReviewError('IMMUTABLE_SOURCE')


def progress(packet):
    from .note_disposition import REVIEW_PACKET, excluded_ids
    from .note_segmentation import VERSION, inactive_ids, archived_ids
    excluded = excluded_ids(packet)
    regions = [r for r in packet['regions'] if r['id'] not in inactive_ids(packet)]
    counts = {key: sum(r['review'][key + '_confirmed'] for r in regions)
              for key in ('text', 'bbox', 'structure')}
    complete = bool(packet['quality']['human_confirmed']) and all(
        counts[key] == len(regions) for key in counts)
    result = dict(page_id=packet['page_id'], region_count=len(regions), **counts,
                image_confirmed=packet['quality']['human_confirmed'], complete=complete,
                status='user_reviewed_candidate' if complete else 'draft_pending_human')
    if packet['schema_version'] in (REVIEW_PACKET, VERSION):
        result.update(total_region_count=len(packet['regions']), excluded_region_count=len(excluded),
                      packet_schema_version=packet['schema_version'])
    if packet['schema_version'] == VERSION:
        result.update(archived_region_count=len(archived_ids(packet)),
                      split_count=sum(s['active'] for s in packet['segmentation']['splits']))
    return result


def validate_packet(packet, original, split_catalog=None):
    """Strict, source-dependent boundary around the existing external draft contract."""
    try:
        from .note_disposition import REVIEW_PACKET, validate_disposed_packet
        from .note_segmentation import VERSION, validate_segmented_packet
        if packet.get('schema_version') == VERSION:
            return validate_segmented_packet(packet, original, split_catalog or {}, validate_packet)
        if packet.get('schema_version') == REVIEW_PACKET:
            return validate_disposed_packet(packet, original, validate_packet)
        _same_except(packet, original, {'status', 'regions', 'relations', 'quality', 'review'})
        _same_except(packet['quality'], original['quality'], {'human_confirmed'})
        _same_except(packet['review'], original['review'],
                     {'reviewer', 'notes', 'provenance', 'text_complete', 'bbox_complete',
                      'structure_complete'})
        if type(packet['quality']['human_confirmed']) is not bool:
            raise NoteReviewError('INVALID_REVIEW')
        reviewer = packet['review']['reviewer']
        if reviewer is not None and (type(reviewer) is not str or len(reviewer) > 256):
            raise NoteReviewError('INVALID_REVIEW')
        if type(packet['review']['notes']) is not str or len(packet['review']['notes']) > 10000:
            raise NoteReviewError('INVALID_REVIEW')
        if packet['review']['provenance'] not in ('not_started', 'user_supplied_unverified'):
            raise NoteReviewError('INVALID_REVIEW')
        regions = packet['regions']
        if type(regions) is not list or len(regions) != len(original['regions']) or len(regions) > 2000:
            raise NoteReviewError('SOURCE_COVERAGE')
        originals = {r['id']: r for r in original['regions']}
        editable = {'bbox', 'normalized_bbox', 'text', 'text_sha256', 'text_provenance',
                    'role', 'parent_id', 'parent_status', 'level', 'reading_order',
                    'structure_provenance', 'subunits', 'notes', 'review'}
        for region in regions:
            prior = originals[region['id']]
            _same_except(region, prior, editable)
            _same_except(region['review'], prior['review'], set(prior['review']))
            if type(region['notes']) is not str or len(region['notes']) > 10000:
                raise NoteReviewError('INVALID_REVIEW')
            if region['parent_id'] is not None and region['parent_id'] not in originals:
                raise NoteReviewError('UNKNOWN_PARENT')
            if region['text_provenance'] not in (prior['text_provenance'], 'user_supplied_unverified'):
                raise NoteReviewError('INVALID_REVIEW')
            if region['structure_provenance'] not in (prior['structure_provenance'], 'user_supplied_unverified'):
                raise NoteReviewError('INVALID_REVIEW')
            if region['parent_status'] not in (prior['parent_status'], 'user_supplied_pending',
                                               'user_supplied_root', 'user_explicit_unresolved'):
                raise NoteReviewError('INVALID_REVIEW')
            if region['subunits'] != [] and not (
                region['text'] == prior['text'] and region['subunits'] == prior['subunits']):
                raise NoteReviewError('SOURCE_SPANS')
        validate_draft(packet, original)
        counts = progress(packet)
        if packet['status'] != counts['status']:
            raise NoteReviewError('COMPLETION_MISMATCH')
        for key in ('text', 'bbox', 'structure'):
            value = packet['review'][key + '_complete']
            if type(value) is not bool or value != (counts[key] == counts['region_count']):
                raise NoteReviewError('COMPLETION_MISMATCH')
        for relation in packet['relations']:
            if set(relation) != {'source', 'target', 'kind', 'provenance'} or type(relation['provenance']) is not str:
                raise NoteReviewError('INVALID_RELATIONS')
        canonical(packet)  # also rejects non-finite values anywhere in metadata
    except NoteReviewError:
        raise
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise NoteReviewError('INVALID_PACKET') from exc
    return deepcopy(packet)


def validate_update(previous, proposed):
    from .note_segmentation import validate_segmentation_update
    validate_segmentation_update(previous, proposed)
    from .note_disposition import validate_disposition_update
    validate_disposition_update(previous, proposed)
    before = {r['id']: r for r in previous['regions']}
    for region in proposed['regions']:
        if region['id'] not in before:
            continue  # New split children are independently checked above.
        old = before[region['id']]
        if (region['text'] != old['text'] or region['review']['known_empty_confirmed'] != old['review']['known_empty_confirmed']) and region['review']['text_confirmed']:
            raise NoteReviewError('TEXT_RECONFIRM_REQUIRED')
        if region['bbox'] != old['bbox'] and region['review']['bbox_confirmed']:
            raise NoteReviewError('BBOX_RECONFIRM_REQUIRED')
        if any(region[k] != old[k] for k in ('role', 'parent_id', 'parent_status', 'level', 'reading_order')) and region['review']['structure_confirmed']:
            raise NoteReviewError('STRUCTURE_RECONFIRM_REQUIRED')
