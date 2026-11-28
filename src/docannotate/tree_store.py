"""Source-bound CAS/history persistence for document-wide hierarchy review."""
from pathlib import Path
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime,timezone
import fcntl,hashlib,os,re,stat,tempfile,threading
from .tree_contracts import Packet,State,Request,ReviewError,Conflict,canonical,digest,json_value,validate_packet,validate_update,progress

def sha(raw):return hashlib.sha256(raw).hexdigest()
def safe(path,writing=False):
    path=Path(os.path.abspath(path))
    if any(p.is_symlink() for p in [path,*path.parents]) or (writing and 'raw' in {p.name.lower() for p in [path,*path.parents]}):raise ReviewError('UNSAFE_PATH')
    if path.exists():
        st=path.stat()
        if not stat.S_ISDIR(st.st_mode) and not stat.S_ISREG(st.st_mode):raise ReviewError('UNSAFE_PATH')
        if writing and stat.S_ISREG(st.st_mode) and st.st_nlink!=1:raise ReviewError('UNSAFE_PATH')
    return path

def encode(x):return (canonical(x)+'\n').encode()
class TreeReviewStore:
    def __init__(self,package,workspace):
        self.package=safe(package);self.root=safe(workspace,True)
        if self.root==self.package or self.root.is_relative_to(self.package) or self.package.is_relative_to(self.root):raise ReviewError('SOURCE_OUTPUT_OVERLAP')
        raw=safe(self.package/'manifest.json').read_bytes();self.package_sha=sha(raw);self.manifest=json_value(raw);self.members={};self.originals={};self.lock=threading.RLock()
        if self.manifest.get('schema_version')!='hierarchy-review-package-1.0' or self.manifest.get('training_eligible')is not False:raise ReviewError('PACKAGE_VERSION')
        for m in self.manifest['documents']:
            id=m['doc_id']
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}',id) or id in self.members:raise ReviewError('PACKAGE_ID')
            self.members[id]=m;source=self._source(id);validate_packet(source['initial'],source);self.originals[id]=source
        if not self.members:raise ReviewError('EMPTY_PACKAGE')
        self.root.mkdir(parents=True,exist_ok=True);identity=dict(schema_version='hierarchy-review-workspace-1.0',package_sha256=self.package_sha,documents={id:m['sha256'] for id,m in self.members.items()},training_eligible=False,human_verified=False,selection='error_focused_exposed_cohort')
        p=safe(self.root/'workspace.json',True)
        if p.exists():
            if json_value(p.read_bytes())!=identity:raise ReviewError('WORKSPACE_BINDING')
        else:
            if list(self.root.iterdir()):raise ReviewError('WORKSPACE_NOT_EMPTY')
            with p.open('xb') as f:f.write(encode(identity))
        self.identity=identity
    def _source(self,id):
        if id not in self.members:raise ReviewError('UNKNOWN_DOCUMENT')
        if sha(safe(self.package/'manifest.json').read_bytes())!=self.package_sha:raise ReviewError('PACKAGE_CHANGED')
        m=self.members[id];rel=Path(m['path'])
        if rel.is_absolute() or '..' in rel.parts:raise ReviewError('PACKAGE_PATH')
        raw=safe(self.package/rel).read_bytes()
        if sha(raw)!=m['sha256']:raise ReviewError('SOURCE_CHANGED')
        source=json_value(raw)
        if source['doc_id']!=id:raise ReviewError('SOURCE_ID')
        return source
    def source(self,id):return deepcopy(self._source(id))
    @contextmanager
    def transaction(self):
        with self.lock:
            fd=os.open(safe(self.root/'.lock',True),os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
            try:fcntl.flock(fd,fcntl.LOCK_EX);yield
            finally:fcntl.flock(fd,fcntl.LOCK_UN);os.close(fd)
    def _get(self,id):
        source=self._source(id)
        if json_value(safe(self.root/'workspace.json',True).read_bytes())!=self.identity:raise ReviewError('WORKSPACE_CHANGED')
        p=safe(self.root/id/'current.json',True)
        if not p.exists():return dict(schema_version='hierarchy-review-state-1.0',doc_id=id,package_sha256=self.package_sha,source_sha256=self.members[id]['sha256'],revision=0,last_operation_id=None,saved_at=None,packet_sha256=digest(source['initial']),packet_canonical_json=canonical(source['initial']),packet=deepcopy(source['initial']))
        state=State.model_validate(json_value(p.read_bytes())).model_dump()
        if set(state)!=set(['schema_version','doc_id','package_sha256','source_sha256','revision','last_operation_id','saved_at','packet_sha256','packet_canonical_json','packet']) or state['schema_version']!='hierarchy-review-state-1.0' or type(state['revision'])is not int or state['revision']<1 or state['doc_id']!=id or state['package_sha256']!=self.package_sha or state['source_sha256']!=self.members[id]['sha256']:raise ReviewError('STATE_BINDING')
        validate_packet(state['packet'],source)
        if canonical(state['packet'])!=state['packet_canonical_json'] or digest(state['packet'])!=state['packet_sha256'] or not re.fullmatch(r'[0-9a-f-]{36}',state['last_operation_id'] or ''):raise ReviewError('STATE_DIGEST')
        history=safe(self.root/id/'history'/(state['last_operation_id']+'.json'),True);row=json_value(history.read_bytes())
        before=State.model_validate(row['before']).model_dump()
        validate_packet(before['packet'],source);validate_update(before['packet'],state['packet'])
        if row['after']!=state or before['revision']!=state['revision']-1 or before['package_sha256']!=self.package_sha or before['source_sha256']!=self.members[id]['sha256']:raise ReviewError('STATE_HISTORY')
        return state
    def get(self,id):
        with self.transaction():return self._get(id)
    def save(self,id,request):
        req=Request.model_validate(request).model_dump()
        with self.transaction():
            old=self._get(id);source=self._source(id)
            if req['package_sha256']!=self.package_sha or req['source_sha256']!=self.members[id]['sha256']:raise ReviewError('REQUEST_SOURCE_BINDING')
            packet=validate_packet(req['packet'],source)
            if old['last_operation_id']==req['operation_id']:
                if old['revision']==req['expected_revision']+1 and old['packet']==packet:return old
                raise Conflict('OPERATION_REUSE')
            if old['revision']!=req['expected_revision']:raise Conflict('REVISION_CONFLICT')
            validate_update(old['packet'],packet)
            new=dict(old,revision=old['revision']+1,last_operation_id=req['operation_id'],saved_at=datetime.now(timezone.utc).isoformat(),packet_sha256=digest(packet),packet_canonical_json=canonical(packet),packet=packet)
            new=State.model_validate(new).model_dump()
            directory=safe(self.root/id,True);history=safe(directory/'history',True);history.mkdir(parents=True,exist_ok=True);h=safe(history/(req['operation_id']+'.json'),True)
            if h.exists():
                record=json_value(h.read_bytes())
                if record['before']!=old or record['after']['packet']!=packet:raise Conflict('OPERATION_REUSE')
                candidate=State.model_validate(record['after']).model_dump()
                if any(candidate[k]!=new[k] for k in ('revision','last_operation_id','package_sha256','source_sha256','doc_id','packet_sha256','packet_canonical_json')):raise Conflict('OPERATION_REUSE')
                new=candidate
            else:
                with h.open('xb') as f:f.write(encode(dict(before=old,after=new)));f.flush();os.fsync(f.fileno())
            current=safe(directory/'current.json',True);fd,tmp=tempfile.mkstemp(prefix='.pending-',dir=directory)
            try:
                with os.fdopen(fd,'wb') as f:f.write(encode(new));f.flush();os.fsync(f.fileno())
                os.replace(tmp,current)
            except BaseException:
                # Retain temporary/history evidence after actual I/O failures.
                raise
            return self._get(id)
    def queue(self):
        with self.transaction():
            rows=[]
            for id,m in self.members.items():
                state=self._get(id);rows.append(dict(doc_id=id,priority=m['priority'],priority_reason=m['priority_reason'],cohort=m['cohort'],revision=state['revision'],saved_at=state['saved_at'],**progress(state['packet'])))
            return dict(schema_version='hierarchy-review-queue-1.0',documents=rows,total=len(rows),priority_total=sum(x['priority'] for x in rows),completed=sum(x['complete'] for x in rows),human_verified=False,training_eligible=False)
    def export(self):
        with self.transaction():return dict(schema_version='hierarchy-review-export-1.0',package_sha256=self.package_sha,documents=[self._get(id) for id in self.members],training_eligible=False,human_verified=False,reference_exposure='original_reference_prefilled; model comparisons optionally shown',scope='user_reviewed_candidates_only; no automatic reference freeze or model ingestion')
    def previous(self,id):
        with self.transaction():
            state=self._get(id)
            if state['revision']==0:raise ReviewError('NO_PREVIOUS_REVISION')
            return json_value(safe(self.root/id/'history'/(state['last_operation_id']+'.json'),True).read_bytes())['before']['packet']
    def image(self,id,page):
        raw, _ = self.image_file(id, page)
        return raw
    def image_file(self,id,page):
        source=self._source(id);p=next((p for p in source['pages'] if p['page']==page),None)
        if p is None:raise ReviewError('UNKNOWN_PAGE')
        rel=Path(p['path'])
        if rel.is_absolute() or '..' in rel.parts:raise ReviewError('IMAGE_PATH')
        portable=self.manifest.get('image_root_base')=='package'
        root=Path(self.manifest['image_root'])
        extensions=('.png','.jpg') if portable else ('.png',)
        if root.is_absolute() or '..' in root.parts or rel not in {root/id/f'{page}{ext}' for ext in extensions}:
            raise ReviewError('IMAGE_PATH')
        raw=safe(self.package/rel if portable else rel).read_bytes()
        if sha(raw)!=p['sha256']:raise ReviewError('IMAGE_CHANGED')
        from .server import image_info
        width,height,mime=image_info(raw)
        if (width,height)!=(p['width'],p['height']):raise ReviewError('IMAGE_DIMENSIONS')
        return raw,mime
