"""Versioned document-wide human review candidates, separate from canonical IR."""
from copy import deepcopy
from typing import Literal
import hashlib,json,math,re
from pydantic import BaseModel,ConfigDict,Field,model_validator

class ReviewError(ValueError):pass
class Conflict(ReviewError):pass
class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)
class Checks(Strict):
    text:bool=False
    bbox:bool=False
    structure:bool=False
class Node(Strict):
    id:str=Field(min_length=1,max_length=160)
    page:int=Field(ge=0)
    text:str=Field(max_length=100000)
    bbox:list[float|int]=Field(min_length=4,max_length=4)
    parent_id:str|None=None
    kind:Literal['heading','list_item','caption','body','other']='heading'
    active:bool=True
    reason:Literal['caption','body','blank','duplicate','fragment','merged','other']|None=None
    merged_into:str|None=None
    source_ids:list[str]=[]
    checks:Checks=Checks()
    uncertain:bool=False
    note:str=Field(default='',max_length=10000)
class Packet(Strict):
    schema_version:Literal['hierarchy-review-packet-1.0']='hierarchy-review-packet-1.0'
    doc_id:str=Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')
    nodes:list[Node]=Field(max_length=1000)
    order:list[str]=Field(max_length=1000)
    pages_reviewed:list[int]=[]
    reviewer:str=Field(default='',max_length=200)
    document_note:str=Field(default='',max_length=20000)
    completion_requested:bool=False
    model_comparison_seen:bool=False
class Request(Strict):
    schema_version:Literal['hierarchy-review-request-1.0']='hierarchy-review-request-1.0'
    package_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    source_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    expected_revision:int=Field(ge=0)
    operation_id:str=Field(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    packet:Packet

class State(Strict):
    schema_version:Literal['hierarchy-review-state-1.0']='hierarchy-review-state-1.0'
    doc_id:str=Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')
    package_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    source_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    revision:int=Field(ge=0)
    last_operation_id:str|None
    saved_at:str|None
    packet_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    packet_canonical_json:str
    packet:Packet
    @model_validator(mode='after')
    def coherent(self):
        if self.doc_id!=self.packet.doc_id or self.packet_canonical_json!=canonical(self.packet.model_dump()) or self.packet_sha256!=digest(self.packet.model_dump()):raise ValueError('STATE_PACKET_BINDING')
        if self.revision==0:
            if self.last_operation_id is not None or self.saved_at is not None:raise ValueError('STATE_INITIAL_METADATA')
        else:
            from datetime import datetime
            if self.last_operation_id is None or not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',self.last_operation_id) or self.saved_at is None or datetime.fromisoformat(self.saved_at).tzinfo is None:raise ValueError('STATE_SAVED_METADATA')
        return self

def canonical(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(x):return hashlib.sha256(canonical(x).encode()).hexdigest()
def json_value(raw):
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise ReviewError('DUPLICATE_JSON_KEY')
            out[k]=v
        return out
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda x:(_ for _ in ()).throw(ReviewError('NONFINITE_JSON')))
def issues(packet):
    p=packet.model_dump() if isinstance(packet,Packet) else packet;by={n['id']:n for n in p['nodes']};active=[by[k] for k in p['order'] if by[k]['active']];positions={n['id']:i for i,n in enumerate(active)};result=[]
    for n in active:
        if not n['text'].strip():result.append(dict(id=n['id'],code='EMPTY_ACTIVE_TEXT',message='标题为空：请填写文字或排除此项'))
        if n['uncertain']:result.append(dict(id=n['id'],code='UNRESOLVED',message='该项仍标为待讨论'))
        parent=n['parent_id']
        if parent and not by[parent]['active']:result.append(dict(id=n['id'],code='INACTIVE_PARENT',message='父级已排除或合并，请重新选择'))
        elif parent and positions[parent]>=positions[n['id']]:result.append(dict(id=n['id'],code='PARENT_AFTER_CHILD',message='父级在子项之后，请调整顺序或父级'))
    children={None:[]}
    for n in active:children.setdefault(n['id'],[])
    for n in active:
        if n['parent_id'] in children:children[n['parent_id']].append(n['id'])
    walked=[]
    pending=list(reversed(children[None]))
    while pending:
        child=pending.pop();walked.append(child);pending.extend(reversed(children[child]))
    if walked!=[n['id'] for n in active]:result.append(dict(id=None,code='PREORDER',message='阅读顺序与父级结构尚不一致，可继续保存草稿并调整'))
    return result

def validate_packet(value,source):
    p=Packet.model_validate(value).model_dump();original={h['id']:h for h in source['headings']};by={n['id']:n for n in p['nodes']};pages={x['page']:x for x in source['pages']}
    if p['doc_id']!=source['doc_id'] or len(by)!=len(p['nodes']) or not set(original)<=set(by) or set(p['order'])!=set(by) or len(p['order'])!=len(by):raise ReviewError('NODE_OR_ORDER_COVERAGE')
    if len(set(p['pages_reviewed']))!=len(p['pages_reviewed']) or any(type(x)is not int or x not in pages for x in p['pages_reviewed']):raise ReviewError('PAGE_REVIEW_REFERENCE')
    for n in p['nodes']:
        if n['id'] not in original and not re.fullmatch(re.escape(p['doc_id'])+r':manual:[0-9a-f]{32}',n['id']):raise ReviewError('NEW_NODE_ID')
        if n['page'] not in pages:raise ReviewError('PAGE_REFERENCE')
        if n['id'] in original and n['page']!=original[n['id']]['page']:raise ReviewError('SOURCE_PAGE_IMMUTABLE')
        b=n['bbox'];page=pages[n['page']]
        if any(type(v)not in (int,float) or not math.isfinite(v) for v in b) or not 0<=b[0]<b[2]<=page['width'] or not 0<=b[1]<b[3]<=page['height']:raise ReviewError('BBOX_BOUNDS')
        if n['parent_id'] is not None and n['parent_id'] not in by:raise ReviewError('UNKNOWN_PARENT')
        if n['active'] and (n['reason'] is not None or n['merged_into'] is not None):raise ReviewError('ACTIVE_EXCLUSION')
        if not n['active'] and n['reason'] is None:raise ReviewError('EXCLUSION_REASON_REQUIRED')
        if n['merged_into'] is not None:
            target=by.get(n['merged_into'])
            if n['active'] or n['reason']!='merged' or target is None or not target['active'] or target['id']==n['id'] or target['page']!=n['page']:raise ReviewError('INVALID_MERGE')
        elif n['reason']=='merged':raise ReviewError('MERGE_TARGET_REQUIRED')
        expected=[id for id in source['heading_ids'] if id==n['id'] or by[id]['merged_into']==n['id']]
        if n['source_ids']!=expected:raise ReviewError('SOURCE_MEMBERSHIP')
        seen={n['id']};parent=n['parent_id']
        while parent is not None:
            if parent in seen:raise ReviewError('PARENT_CYCLE')
            seen.add(parent);parent=by[parent]['parent_id']
        if n['uncertain'] and n['checks']['structure']:raise ReviewError('UNCERTAIN_CONFIRMED')
    problems=issues(p)
    active=[n for n in p['nodes'] if n['active']];needed={n['page'] for n in active}|{h['page'] for h in source['headings']}
    if source.get('selection')=='imported_document':
        needed=set(pages)
    if p['completion_requested'] and (problems or any(not all(n['checks'].values()) for n in active) or not needed<=set(p['pages_reviewed'])):raise ReviewError('DOCUMENT_NOT_READY')
    return p

def validate_update(before,after):
    old={n['id']:n for n in before['nodes']};new={n['id']:n for n in after['nodes']};common=set(old)&set(new);affected=set(new)-set(old)
    reordered=[k for k in before['order'] if k in common]!=[k for k in after['order'] if k in common]
    for id,n in new.items():
        prev=old.get(id)
        if prev is None:
            if any(n['checks'].values()):raise ReviewError('NEW_NODE_CONFIRMATION')
            continue
        for fields,axis in [(('text',),'text'),(('bbox','page'),'bbox'),(('parent_id','kind','active','reason','merged_into','source_ids','uncertain'),'structure')]:
            if any(prev[k]!=n[k] for k in fields) and n['checks'][axis]:raise ReviewError('EDIT_REQUIRES_RECONFIRMATION')
        if any(prev[k]!=n[k] for k in ['parent_id','kind','active','merged_into','source_ids']):affected.add(id)
    if reordered:affected=set(new)
    for mapping in [old,new]:
        while True:
            more={id for id,n in mapping.items() if n['parent_id'] in affected}
            if more<=affected:break
            affected|=more
    if any(new[id]['checks']['structure'] for id in affected if id in new):raise ReviewError('STRUCTURE_CHANGE_REQUIRES_RECONFIRMATION')
    if before['model_comparison_seen'] and not after['model_comparison_seen']:raise ReviewError('EXPOSURE_CANNOT_BE_REVOKED')
    changed=any(before[k]!=after[k] for k in ['nodes','order','pages_reviewed','document_note','reviewer'])
    if changed and after['completion_requested']:raise ReviewError('COMPLETION_REQUIRES_SEPARATE_SAVE')

def progress(packet):
    active=[n for n in packet['nodes'] if n['active']];verified=sum(all(n['checks'].values()) and not n['uncertain'] for n in active)
    return dict(total=len(active),confirmed=verified,pending=len(active)-verified,excluded=len(packet['nodes'])-len(active),complete=packet['completion_requested'],issues=issues(packet),training_eligible=False,human_verified=False)
