'use strict';
// This controller owns persistence; editor state never becomes saved by optimistic UI updates.
let serial=0,savedSerial=0,saving=null,actionBusy=false,composing=false,imageReady=false,timer=null;
let queue=null,queueSerial=0;
const api=`/api/notes/pages/${initial.page_id}`;
const errorLabels={REVISION_CONFLICT:'版本冲突：另一页面已保存。当前草稿仍在本页，请先下载草稿或另存文字，再刷新核对。',
 INVALID_PACKET:'标注校验未通过，请检查文字、坐标、父级及顺序。',SOURCE_CHANGED:'来源文件已变化，已停止保存。',
 TEXT_RECONFIRM_REQUIRED:'请先保存文字修改，再确认文字。',BBOX_RECONFIRM_REQUIRED:'请先保存框修改，再确认bbox。',
 INVALID_DISPOSITIONS:'空白框标记无效，请重新核对本页区域。',BLANK_REQUIRES_SAVED_REGION:'请先保存文字和框坐标，再确认删除。',
 BLANK_HAS_ACTIVE_CHILDREN:'该区域仍有保留中的子区域，请先调整它们的父级。',DISPOSITION_DOWNGRADE_FORBIDDEN:'旧版文件不含删除标记，请使用新版JSON或先恢复空白框。',EXCLUDED_REGION_EDIT_FORBIDDEN:'请先恢复该空白框，再编辑其内容。',RESTORE_RECONFIRM_REQUIRED:'恢复的区域必须重新核验。',
 SPLIT_TEXT_CHANGED:'原框文字已变化，不能用旧拆分覆盖；请先核对原文。',SPLIT_HAS_ACTIVE_CHILDREN:'待归档区域仍有层级子项，请先调整父级。',SPLIT_SOURCE_MISMATCH:'子框与原始来源不匹配，不能保存。',SPLIT_RECONFIRM_REQUIRED:'拆分或恢复后，子框需要重新核验。',ARCHIVED_REGION_EDIT_FORBIDDEN:'拆分归档不能直接修改，请先恢复。',SEGMENTATION_DOWNGRADE_FORBIDDEN:'旧文件不能覆盖拆分历史，请使用拆分版JSON。',
 STRUCTURE_RECONFIRM_REQUIRED:'请先保存结构修改，再确认结构。'};
const {stable,SnapshotSaver}=HTRReviewCore;
function status(text,kind){const node=$('save-status');node.textContent=kind==='saved'?'已自动保存':text;node.title=text;node.dataset.state=kind;if(kind==='saved')$('recovery').hidden=true;}
function splitPending(){return !sameValue(data.segmentation,acknowledged.packet.segmentation);}
function locked(){return actionBusy||Boolean(saving)||!imageReady||splitPending();}
function lockControls(){
 const value=locked();
 document.querySelectorAll('input,select,textarea,button').forEach(el=>{
  // Background saves snapshot the draft. Continue typing without losing focus;
  // confirmation/import/export still own an exclusive transaction.
  const regionDeleted=isExcluded(data.regions[active])||shownExcluded(data.regions[active]);
  const regionField=el.matches('#text,#notes,#role,#parent,#up,#down,#confirm-next,#known-empty,#blank-confirm,.bbox input,.checks input');
  const editable=imageReady&&!actionBusy&&!splitPending()&&!regionDeleted&&el.matches('#text,#notes,#reviewer,.bbox input');
  const recovery=splitPending()&&imageReady&&!actionBusy&&!saving&&el.matches('#save,#split-cancel-pending,#split-close');
  el.disabled=!recovery&&((value&&!editable)||(regionDeleted&&regionField));
 });
}
function dirty(){return persistence.dirty;}
function changed(){persistence.changed();serial=persistence.sequence;status(composing?'输入法组词中，完成后自动保存…':'有未保存修改，正在等待自动保存…','pending');clearTimeout(timer);if(!composing)timer=setTimeout(()=>flush().catch(showError),400);}
function showError(error){
 const conflict=error.code==='REVISION_CONFLICT';
 status(conflict?'版本冲突':'尚未保存','error');
 nodeRecovery(error.message,conflict);
}
function nodeRecovery(text,conflict){
 $('recovery-reason').textContent=text+' 当前草稿仍在本页。';
 $('recovery').hidden=false;$('recover-save').hidden=conflict;$('recover-reload').hidden=!conflict;
}
async function responseJSON(response){
 let value;
 try{value=await response.json();}catch(_){throw Error('无法读取服务响应，请检查连接后重试。');}
 if(!response.ok)throw Object.assign(Error(errorLabels[value.error]||value.error||'请求失败'),{code:value.error});
 return value;
}
function captureDraft(){return {packet:structuredClone(data),reviewer:$('reviewer').value.trim()||null,quality:$('quality').checked};}
async function prepare(acceptedOnly=false,snapshot=captureDraft()){
 if(acceptedOnly&&!sameValue(snapshot.packet.segmentation,acknowledged.packet.segmentation))throw Error('拆分尚未保存，请先保存或撤销本次拆分，再备份');
 const out=structuredClone(snapshot.packet),reviewer=snapshot.reviewer;out.status='draft_pending_human';out.quality.human_confirmed=snapshot.quality;
 if(acceptedOnly){if([HTRNoteDisposition.VERSION,HTRNoteSegmentation.VERSION].includes(out.schema_version)){out.dispositions=structuredClone(acknowledged.packet.dispositions||{schema_version:'note-region-dispositions-1.0',regions:[]});for(let i=0;i<out.regions.length;i++)if(excludedIds(acknowledged.packet).has(out.regions[i].id))out.regions[i]=structuredClone(acknowledged.packet.regions.find(r=>r.id===out.regions[i].id));}out.quality.human_confirmed=out.quality.human_confirmed&&acknowledged.packet.quality.human_confirmed;for(const r of out.regions){if(excludedIds(acknowledged.packet).has(r.id))continue;const shown=shownReview(data.regions.find(x=>x.id===r.id));r.review.text_confirmed=shown.text;r.review.bbox_confirmed=shown.bbox;r.review.structure_confirmed=shown.structure;}}
 const c={n:activeRegions(out).length,t:0,b:0,s:0},excluded=inactiveIds(out);
 for(const r of out.regions){r.text_sha256=r.text===null?null:await digest(r.text);if(!excluded.has(r.id)){if(textOk(r))c.t++;if(r.review.bbox_confirmed)c.b++;if(r.review.structure_confirmed)c.s++;}}
 const ordered=activeRegions(out).slice().sort((a,b)=>a.reading_order-b.reading_order);
 out.relations=ordered.slice(0,-1).map((r,i)=>({source:r.id,target:ordered[i+1].id,kind:'reading_next',provenance:'user_supplied_unverified_derived'})).concat(activeRegions(out).filter(r=>r.parent_id).map(r=>({source:r.parent_id,target:r.id,kind:'parent_of',provenance:'user_supplied_unverified_derived'})));
 out.review={...out.review,reviewer,provenance:'user_supplied_unverified',text_complete:c.t===c.n,bbox_complete:c.b===c.n,structure_complete:c.s===c.n,verified_human:false};
 out.human_verified=false;out.status=c.t===c.n&&c.b===c.n&&c.s===c.n&&out.quality.human_confirmed?'user_reviewed_candidate':'draft_pending_human';validate(out);return out;
}
async function stateProof(state){if(typeof state.packet_canonical_json!=='string'||await digest(state.packet_canonical_json)!==state.packet_sha256||stable(JSON.parse(state.packet_canonical_json))!==stable(state.packet))throw Error('保存内容摘要不匹配');}
async function checkState(state,packet,operation,revision,previous=acknowledged){
 if(state.schema_version!=='note-review-state-1.0'||state.package_manifest_sha256!==previous.package_manifest_sha256||state.original_annotation_sha256!==previous.original_annotation_sha256||state.revision!==revision+1||state.last_operation_id!==operation||stable(state.packet)!==stable(packet))throw Error('保存回读不一致，未确认保存成功');
 validate(state.packet);await stateProof(state);
}
// Only this adapter knows note packets, source proofs and HTTP routes. The
// shared saver owns immutable snapshots, serialization and once-only readback.
const persistence=new SnapshotSaver({
 initialState:acknowledged,
 capture:captureDraft,
 prepare:snapshot=>prepare(false,snapshot),
 operationId:()=>crypto.randomUUID(),
 assertReady:()=>{if(composing)throw Error('请先完成中文输入法组词');if(!imageReady)throw Error('原图尚未成功加载，不能保存核验');},
 canContinue:()=>!composing,
 write:async(packet,context)=>responseJSON(await fetch(api,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:context.previous.revision,operation_id:context.operation,packet})})),
 read:async()=>responseJSON(await fetch(api)),
 verify:(state,packet,context)=>checkState(state,packet,context.operation,context.previous.revision,context.previous),
 onBusy:()=>{saving=persistence.pending;lockControls();},
 onAccepted:(state,{isCurrent})=>{
  acknowledged=state;savedSerial=persistence.savedSequence;
  if(isCurrent)data=structuredClone(state.packet);
  updateProgress();
  if(dirty())status(composing?'输入法组词中，完成后自动保存…':'新修改等待保存…','pending');
  else status(`已保存 · 修订 ${state.revision}`,'saved');
  refreshQueue().catch(()=>{if(!dirty())message('本页已保存；队列刷新失败，可点击“刷新队列”重试。');});
 }
});
async function flush(){clearTimeout(timer);return persistence.flush();}
async function refreshQueue(){
 const token=++queueSerial,value=await responseJSON(await fetch('/api/notes/pages'));if(token!==queueSerial)return;queue=value;
 $('cohort-progress').textContent=`本地候选批次：已逐项确认 ${queue.completed_pages}/${queue.page_count} 页`;
 drawQueue();
}
function drawQueue(){
 if(!queue)return;const filter=$('page-filter').value,container=$('pages');container.replaceChildren();
 const pages=queue.pages;
 for(const p of pages){if(filter==='pending'&&p.complete||filter==='complete'&&!p.complete)continue;const a=document.createElement('a');a.href='/notes/pages/'+p.page_id;a.className='queue-link'+(p.complete?' complete':'')+(p.page_id===initial.page_id?' current':'');a.dataset.page=p.page_id;a.textContent=`${p.page_id} · ${p.complete?'已逐项确认':p.revision?'核验中':'待核验'}\n文字${p.text}/${p.region_count} 框${p.bbox}/${p.region_count} 结构${p.structure}/${p.region_count}${p.excluded_region_count?' · 空白已删除'+p.excluded_region_count:''}`;a.onclick=async e=>{e.preventDefault();if(actionBusy||composing){message('请等待当前确认或输入完成。');return;}try{await flush();location.href=a.href;}catch(error){showError(error);}};container.append(a);}
}
function drawTree(){
 const box=$('structure-tree');box.replaceChildren();const by=new Map(data.regions.map(r=>[r.id,r]));
 function children(parent,seen){const list=document.createElement('ul');for(const r of data.regions.filter(r=>!shownExcluded(r)&&r.parent_id===parent).sort((a,b)=>a.reading_order-b.reading_order)){if(seen.has(r.id))continue;const item=document.createElement('li'),button=document.createElement('button');button.type='button';button.textContent=(parent===null&&r.parent_status!=='user_supplied_root'?'[父级待核] ':'')+(r.text||ROLE_LABELS[r.role]||r.id).slice(0,55);button.onclick=()=>{if(locked()||composing)return;active=data.regions.findIndex(x=>x.id===r.id);renderDetail();updateProgress();};item.append(button,children(r.id,new Set([...seen,r.id])));list.append(item);}return list;}
 box.append(children(null,new Set()));
}
const originalProgress=updateProgress;updateProgress=()=>{originalProgress();drawTree();};
// Parent options only point backwards, so ordinary UI edits cannot create cycles.
$('parent').onchange=()=>{const r=data.regions[active],choice=$('parent').value;r.parent_id=choice&&choice!=='__unknown__'?choice:null;r.parent_status=choice==='__unknown__'?'user_explicit_unresolved':choice?'user_supplied_pending':'user_supplied_root';if(!r.parent_id)r.level=choice==='__unknown__'?null:0;structureChanged(r);renderDetail();updateProgress();};
const originalMove=move;move=delta=>{const before=structuredClone(data),index=active;try{originalMove(delta);const candidate=structuredClone(data);candidate.status='draft_pending_human';validate(candidate);return stable(data)!==stable(before);}catch(error){data=before;active=index;renderDetail();updateProgress();message('不能这样移动：'+error.message);return false;}};
$('up').onclick=()=>{if(move(-1))changed();};$('down').onclick=()=>{if(move(1))changed();};
document.addEventListener('input',e=>{if(e.target.matches('#text,#notes,#reviewer,.bbox input'))changed();});
document.addEventListener('change',e=>{if(e.target.matches('#role,#parent,#quality,#known-empty'))changed();});
document.addEventListener('compositionstart',()=>{composing=true;clearTimeout(timer);});
document.addEventListener('compositionend',()=>{composing=false;if(dirty()){clearTimeout(timer);timer=setTimeout(()=>flush().catch(showError),400);}});
document.addEventListener('click',e=>{
 const target=e.target.closest('.region-link,.deleted-region-link,#boxes,#up,#down,#structure-tree button');if(target&&(locked()||composing)){e.preventDefault();e.stopImmediatePropagation();message('请等待保存或输入法组词完成。');}
},true);
document.addEventListener('pointerdown',e=>{
 if((locked()||composing)&&e.target.closest('.region-link,.deleted-region-link,#boxes,#up,#down,#structure-tree button,.queue-link')){e.preventDefault();e.stopImmediatePropagation();}
},true);
for(const [id,key] of [['text-confirm','text_confirmed'],['bbox-confirm','bbox_confirmed'],['structure-confirm','structure_confirmed']]){
 const control=$(id);control.onchange=null;
 control.addEventListener('click',e=>{
  const desired=control.checked,rid=data.regions[active].id;e.preventDefault();e.stopImmediatePropagation();
  if(actionBusy||saving||composing||!imageReady||isExcluded(data.regions[active])||shownExcluded(data.regions[active]))return;
  actionBusy=true;lockControls();
  Promise.resolve().then(async()=>{
   await flush();const r=data.regions.find(x=>x.id===rid);r.review[key]=desired;
   if(key==='text_confirmed'&&desired&&!textOk(r)){r.review[key]=false;throw Error('文字未知，或空文本未明确核验；请先填写文字或确认已知空文本。');}
   changed();renderDetail();updateProgress();await flush();message('确认状态已保存。');
  }).catch(showError).finally(()=>{actionBusy=false;lockControls();renderDetail();updateProgress();});
 });
}
$('save').onclick=async()=>{try{if(!dirty())changed();await flush();message('本页修改已保存到服务器。');}catch(error){showError(error);}};
$('recover-save').onclick=()=>$('save').click();
$('recover-backup').onclick=()=>$('backup').click();
$('recover-reload').onclick=()=>location.reload();
async function download(value,name){const blob=new Blob([JSON.stringify(value,null,2)+'\n'],{type:'application/json'}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
async function exclusive(work){if(actionBusy||saving||composing)throw Error('请等待当前保存或输入完成');actionBusy=true;lockControls();try{return await work();}finally{actionBusy=false;lockControls();}}
// One explicit action confirms the three currently displayed dimensions.
// Pending edits are committed first; geometry/text never change in the same
// revision that confirms them, and next selection waits for acceptance.
$('confirm-next').onclick=()=>{
 const rid=data.regions[active].id;
 exclusive(async()=>{
  await flush();const r=data.regions.find(x=>x.id===rid);
  if(isExcluded(r)||shownExcluded(r))throw Error('请先恢复此框，再进行核验。');
  if(typeof r.text!=='string'||(!r.text.length&&!r.review.known_empty_confirmed))throw Error('请先填写准确文字；确实为空时，在“更多区域操作”中明确处理。');
  const reviewed=shownReview(r);
  if(!reviewed.text||!reviewed.bbox||!reviewed.structure){
   r.review.text_confirmed=true;r.review.bbox_confirmed=true;r.review.structure_confirmed=true;
   changed();updateProgress();await flush();
  }
  const ordered=activeRegions(data).sort((a,b)=>a.reading_order-b.reading_order);
  const at=ordered.findIndex(x=>x.id===rid),remaining=ordered.slice(at+1).concat(ordered.slice(0,at));
  const next=remaining.find(x=>{const s=shownReview(x);return !s.text||!s.bbox||!s.structure;});
  if(next)active=data.regions.findIndex(x=>x.id===next.id);
  renderDetail();updateProgress();
  message(next?'本区域已确认，已切换到下一待核验区域。':$('quality').checked?'本页所有区域已核验。':'所有区域已核验，请再确认整页图片完整、可读。');
 }).catch(error=>{if(dirty())showError(error);else message(error.message);renderDetail();updateProgress();lockControls();});
};
$('download').onclick=()=>exclusive(async()=>{await flush();const packet=await responseJSON(await fetch(api+'/download?revision='+acknowledged.revision));if(stable(packet)!==stable(acknowledged.packet))throw Error('版本已改变，请核对后再下载');await download(packet,initial.page_id+'.review.json');message('已下载服务器保存的本页核验JSON。');}).catch(showError);
$('export-all').onclick=()=>exclusive(async()=>{await flush();const packet=await responseJSON(await fetch('/api/notes/export'));await download(packet,'note-review-candidates.json');message('已导出当前批次；完成与未完成状态分别保留。');}).catch(showError);
$('backup').onclick=()=>exclusive(async()=>{const packet=await prepare(true);await download(packet,initial.page_id+'.unsaved-draft.review.json');message('已下载未保存草稿。仅保留已经保存且内容未变的确认，其余仍待核；服务器与队列未改变。');}).catch(showError);
$('load').onchange=async()=>{
 let applied=false,owned=false;
 try{
  const file=$('load').files[0];if(!file)return;if(actionBusy||saving||composing)throw Error('请等待当前保存或输入完成');owned=true;actionBusy=true;lockControls();if(file.size>8*1024*1024)throw Error('核验文件超过8MiB');await flush();const candidate=JSON.parse(await file.text());validate(candidate);if(data.schema_version===HTRNoteSegmentation.VERSION||candidate.schema_version===HTRNoteSegmentation.VERSION){if(!sameValue(data.segmentation,candidate.segmentation))throw Error('拆分记录不同；请先在页面完成相同拆分或撤销，不能通过导入覆盖拆分历史');}
  if(data.schema_version===HTRNoteDisposition.VERSION&&candidate.schema_version!==HTRNoteDisposition.VERSION){if(excludedIds(data).size)throw Error('旧版文件不含删除标记，请先恢复全部空白框或使用新版JSON');candidate.schema_version=HTRNoteDisposition.VERSION;candidate.dispositions={schema_version:'note-region-dispositions-1.0',regions:[]};validate(candidate);}
  for(const r of candidate.regions)if(r.text_sha256!==(r.text===null?null:await digest(r.text)))throw Error('文字摘要与文件不一致');
  await responseJSON(await fetch(api+'/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({packet:candidate})}));
  // Import in two explicit revisions so changed geometry/text is pending before re-confirmation.
  const before=structuredClone(data),pending=structuredClone(candidate),wantedExcluded=excludedIds(candidate),previousExcluded=excludedIds(before),confirmations=new Map(candidate.regions.map(r=>[r.id,structuredClone(r.review)]));
  if([HTRNoteDisposition.VERSION,HTRNoteSegmentation.VERSION].includes(pending.schema_version))pending.dispositions={schema_version:'note-region-dispositions-1.0',regions:pending.dispositions.regions.filter(x=>previousExcluded.has(x.region_id))};
  for(const r of pending.regions){const old=before.regions.find(x=>x.id===r.id);if(archivedIds(before).has(r.id)&&!sameValue(old,r))throw Error('已归档区域不能通过导入修改，请先恢复');if(previousExcluded.has(r.id)&&wantedExcluded.has(r.id)&&stable(old)!==stable(r))throw Error('已删除框必须先恢复，才能修改或导入新内容');if(previousExcluded.has(r.id)&&!wantedExcluded.has(r.id)){r.review.text_confirmed=false;r.review.bbox_confirmed=false;r.review.structure_confirmed=false;}if(r.text!==old.text||r.review.known_empty_confirmed!==old.review.known_empty_confirmed)r.review.text_confirmed=false;if(stable(r.bbox)!==stable(old.bbox))r.review.bbox_confirmed=false;if(['role','parent_id','parent_status','level','reading_order'].some(k=>stable(r[k])!==stable(old[k])))r.review.structure_confirmed=false;}
  applied=true;data=pending;active=0;$('quality').checked=data.quality.human_confirmed;$('reviewer').value=data.review.reviewer||'';renderDetail();changed();updateProgress();await flush();
  for(const r of data.regions)if(!archivedIds(data).has(r.id))r.review=confirmations.get(r.id);changed();await flush();if(stable([...excludedIds(data)])!==stable([...wantedExcluded])){data.dispositions=structuredClone(candidate.dispositions);changed();await flush();}renderDetail();updateProgress();message('已导入并保存同源核验记录；来源声明仍未认证。');
 }catch(error){if(applied||dirty())showError(error);else{status(`已保存 · 修订 ${acknowledged.revision}`,'saved');message('导入被拒绝：'+error.message+'；未替换当前页面内容。');}}finally{if(owned){actionBusy=false;lockControls();}$('load').value='';}
};
// Blank decisions are explicit proposal metadata; the original region remains.
$('delete-blank').onclick=()=>{
 const rid=data.regions[active].id,confirmed=$('blank-confirm').checked;
 if(!confirmed){message('请先勾选：我确认此区域为空白、没有需要保留的内容。');return;}
 exclusive(async()=>{
  await flush();
  if(archivedIds(data).has(rid))throw Error('这是拆分归档记录，请使用撤销拆分；不能当作空白框删除');
  if(activeRegions(data).some(r=>r.parent_id===rid))throw Error('该框仍有保留中的子区域，请先调整它们的父级。');
  setExcluded(data,rid,true);changed();await flush();
  const next=activeRegions(data)[0];if(next)active=data.regions.findIndex(r=>r.id===next.id);
  renderDetail();updateProgress();message('空白框已删除并保存；可在“已删除空白框”中恢复。');
 }).catch(error=>{if(dirty())showError(error);else message(error.message);renderDetail();updateProgress();lockControls();});
};
$('restore-blank').onclick=()=>{
 const rid=data.regions[active].id;
 exclusive(async()=>{
  const pendingOnly=!excludedIds(acknowledged.packet).has(rid)&&excludedIds(data).has(rid);
  if(pendingOnly){setExcluded(data,rid,false);changed();await flush();renderDetail();updateProgress();message('未保存的删除已撤销，该框保持保留。');return;}
  await flush();const r=data.regions.find(r=>r.id===rid);
  if(r.parent_id&&excludedIds(data).has(r.parent_id))throw Error('请先恢复它的父级空白框，再恢复此框。');
  const wasSaved=excludedIds(acknowledged.packet).has(rid);setExcluded(data,rid,false);
  if(wasSaved){r.review.text_confirmed=false;r.review.bbox_confirmed=false;r.review.structure_confirmed=false;}
  changed();await flush();renderDetail();updateProgress();message('已恢复并保存，请重新核验文字、框与结构。');
 }).catch(error=>{if(dirty())showError(error);else message(error.message);renderDetail();updateProgress();lockControls();});
};
$('page-filter').onchange=drawQueue;
$('refresh-queue').onclick=()=>refreshQueue().then(()=>message('页面队列已刷新。')).catch(()=>message('队列刷新失败；本页已加载的内容仍可编辑和保存，请稍后重试。'));
$('zoom').onchange=()=>{const picture=document.querySelector('.picture');picture.classList.remove('zoom150','zoom200');if($('zoom').value!=='100')picture.classList.add('zoom'+$('zoom').value);};
window.addEventListener('beforeunload',e=>{if(dirty()||saving||actionBusy||composing){e.preventDefault();e.returnValue='';}});
async function boot(){
 lockControls();try{
  validate(data);await stateProof(acknowledged);const img=$('source-image');await img.decode();if(img.naturalWidth!==initial.image.width||img.naturalHeight!==initial.image.height)throw Error('原图尺寸不匹配');
  if(inactiveIds(data).has(data.regions[active].id)){
   const first=data.regions.findIndex(region=>!inactiveIds(data).has(region.id));
   if(first>=0){active=first;renderDetail();}
  }
  imageReady=true;updateProgress();status(`已保存 · 修订 ${acknowledged.revision}${acknowledged.revision===0?'（初稿，尚无人工操作）':''}`,'saved');
 }catch(error){imageReady=false;status('加载失败：'+error.message,'error');}finally{lockControls();}
 if(imageReady)try{await refreshQueue();}catch(error){message('页面队列加载失败；本页仍可编辑和保存，可点击“刷新队列”重试。');}
}
boot();
