'use strict';
const $=id=>document.getElementById(id), clone=x=>structuredClone(x), core=HTRReviewCore;
let source=null,draft=null,saver=null,active=null,pageNumber=0,queue=[],timer=null,actionBusy=false,loading=false,composing=false,imageReady=false,drawMode=false,drag=null;
const uuid=()=>crypto.randomUUID(), node=()=>draft?.nodes.find(n=>n.id===active), byId=()=>Object.fromEntries((draft?.nodes||[]).map(n=>[n.id,n]));
const flagText={front_backmatter_has_nonroot_gold_parent_review:'前后置章节的参考父级需核查',numbered_section_nested_under_abstract_review:'编号章节位于Abstract下，核查真实层级',caption_literal_in_publisher_heading_set:'可能是图注或表注，请核查是否作为标题',decimal_prefix_parent_differs_from_gold_review:'编号与参考父关系不同，请核查',adjacent_same_parent_heading_lines_possible_wrap_review:'可能是同一标题的换行，检查是否合并',publisher_heading_region_has_no_native_section_line:'原生标注非标题，需核查'};
function status(text,state='ok'){$('save-status').textContent=text;$('save-status').dataset.state=state;}
function showError(error){
 const conflict=String(error.message).startsWith('REVISION_CONFLICT');
 $('error').hidden=false;
 $('error-message').textContent=conflict?'另一页面已保存较新的版本。当前草稿仍在本页，请备份后重载。'
  :'操作未完成：'+(error.message||String(error))+'。草稿仍保留。';
 $('recover-save').hidden=conflict;$('recover-reload').hidden=!conflict;
 status(conflict?'版本冲突':'未保存 · 需要处理','error');
}
function clearError(){$('error').hidden=true;$('error-message').textContent='';}
async function jsonResponse(response){let value;try{value=await response.json();}catch(e){throw Error('服务器响应无法读取');}if(!response.ok)throw Error((value.error||response.status)+(value.fields?'：'+value.fields.map(x=>x.location.join('.')+' '+x.message).join('；'):''));return value;}
async function get(url){return jsonResponse(await fetch(url,{cache:'no-store'}));}
async function hash(text){return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(text)))).map(v=>v.toString(16).padStart(2,'0')).join('');}
function setBusy(){const busy=actionBusy||loading;document.querySelectorAll('input,textarea,select,button').forEach(e=>{e.disabled=busy;});if(!busy){$('restore').disabled=!node()||node().active;$('exclude').disabled=!node()||!node().active;$('confirm-next').disabled=!node()||!node().active||!imageReady;$('finish').disabled=!saver||!!localIssues().length||!allConfirmed()||!pagesReady();$('undo').disabled=!saver||saver.state.revision===0;} }
function changed(){if(!saver)return;draft.completion_requested=false;saver.changed();status('有修改，等待保存','dirty');clearTimeout(timer);timer=setTimeout(()=>{if(!composing&&!actionBusy)flush().catch(showError);},450);renderNav();renderOverlay();renderProgress();setBusy();}
function clearStructures(roots=null){const by=byId();let affected=new Set(roots||Object.keys(by));for(;;){const count=affected.size;for(const n of draft.nodes)if(affected.has(n.parent_id))affected.add(n.id);if(count===affected.size)break;}for(const n of draft.nodes)if(affected.has(n.id))n.checks.structure=false;}
function localIssues(){if(!draft)return[];const by=byId(),order=draft.order.filter(k=>by[k].active),pos=Object.fromEntries(order.map((k,i)=>[k,i])),list=[];
 for(const id of order){const n=by[id];if(!n.text.trim())list.push('标题文字为空');if(n.uncertain)list.push('有待讨论项');if(n.parent_id&&!by[n.parent_id]?.active)list.push('有父级已被排除');else if(n.parent_id&&pos[n.parent_id]>=pos[id])list.push('父级在子项之后');}
 const children={ROOT:[]};for(const id of order)children[id]=[];for(const id of order){const p=by[id].parent_id||'ROOT';if(children[p])children[p].push(id);}const walked=[],seen=new Set();function walk(id){if(seen.has(id))return;seen.add(id);for(const c of children[id]||[]){walked.push(c);walk(c);}}walk('ROOT');if(core.stable(walked)!==core.stable(order))list.push('阅读顺序与层级尚不一致');return [...new Set(list)];}
function allConfirmed(){return !!draft&&draft.nodes.filter(n=>n.active).every(n=>Object.values(n.checks).every(Boolean)&&!n.uncertain);}
function pagesReady(){
 const needed=source.selection==='imported_document' ? source.pages.map(p=>p.page)
  : [...source.headings.map(h=>h.page),...draft.nodes.filter(n=>n.active).map(n=>n.page)];
 return needed.every(n=>draft.pages_reviewed.includes(n));
}
async function flush(){clearTimeout(timer);if(composing)throw Error('请先完成输入法组词');if(!saver)return;await saver.flush();if(!saver.dirty)status('已保存 · 修订 '+saver.state.revision);}
async function exclusive(fn){if(actionBusy||loading)return;actionBusy=true;setBusy();try{clearError();await fn();}catch(e){if(draft){$('pages').value=String(pageNumber);$('documents').value=draft.doc_id;}showError(e);}finally{actionBusy=false;setBusy();}}
async function refreshQueue(){const value=await get('/api/queue');queue=value.documents;renderDocuments();$('cohort-progress').textContent=`重点 ${queue.filter(x=>x.priority&&x.complete).length}/${value.priority_total} · 全部 ${value.completed}/${value.total} 篇已核验`;}
function renderDocuments(){const filter=$('filter').value;const rows=queue.filter(x=>filter==='priority'?x.priority:filter==='pending'?!x.complete:filter==='done'?x.complete:true);$('documents').replaceChildren();for(const row of rows){const option=new Option(`${row.complete?'✓':'○'} ${row.doc_id}　${row.confirmed}/${row.total}${row.priority?' · 重点':''}`,row.doc_id);$('documents').add(option);}if(draft){if(!rows.some(x=>x.doc_id===draft.doc_id))$('documents').add(new Option('当前：'+draft.doc_id,draft.doc_id));$('documents').value=draft.doc_id;}}
async function openDocument(id){await flush();loading=true;setBusy();clearTimeout(timer);try{const loaded=await get('/api/documents/'+encodeURIComponent(id));source=loaded.source;draft=clone(loaded.state.packet);active=draft.order.find(k=>source.headings.find(h=>h.id===k)?.audit_flags?.length&&draft.nodes.find(n=>n.id===k)?.active&&!Object.values(draft.nodes.find(n=>n.id===k).checks).every(Boolean))||draft.order.find(k=>source.headings.find(h=>h.id===k)?.focus&&draft.nodes.find(n=>n.id===k)?.active&&!Object.values(draft.nodes.find(n=>n.id===k).checks).every(Boolean))||draft.order.find(k=>draft.nodes.find(n=>n.id===k)?.active&&!Object.values(draft.nodes.find(n=>n.id===k).checks).every(Boolean))||draft.order[0]||null;pageNumber=node()?.page??source.pages[0].page;imageReady=false;
 saver=new core.SnapshotSaver({initialState:loaded.state,capture:()=>clone(draft),prepare:async p=>p,operationId:uuid,write:async(packet,context)=>jsonResponse(await fetch('/api/documents/'+encodeURIComponent(context.previous.doc_id),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({schema_version:'hierarchy-review-request-1.0',package_sha256:context.previous.package_sha256,source_sha256:context.previous.source_sha256,expected_revision:context.previous.revision,operation_id:context.operation,packet})})),read:context=>get('/api/documents/'+encodeURIComponent(context.previous.doc_id)+'/state'),verify:async(state,packet,context)=>{if(state.schema_version!=='hierarchy-review-state-1.0'||state.doc_id!==context.previous.doc_id||state.revision!==context.previous.revision+1||state.last_operation_id!==context.operation||state.package_sha256!==context.previous.package_sha256||state.source_sha256!==context.previous.source_sha256||!core.sameValue(state.packet,packet)||!core.sameValue(JSON.parse(state.packet_canonical_json),packet)||await hash(state.packet_canonical_json)!==state.packet_sha256)throw Error('保存结果与提交不一致，不能标为已保存');},onBusy:busy=>{if(busy)status('正在保存…','saving');setBusy();},onAccepted:(state,meta)=>{if(meta.isCurrent){draft=clone(state.packet);clearError();status('已保存 · 修订 '+state.revision);}renderNav();renderOverlay();renderChecks();renderProgress();refreshQueue().catch(e=>{ $('doc-info').textContent='当前文档已保存，队列刷新失败：'+e.message;});},canContinue:()=>!composing});
 $('reviewer').value=draft.reviewer;$('document-note').value=draft.document_note;$('doc-info').textContent=(source.priority?'重点核验 · ':'')+source.cohort+' · 原参考为待核初稿';$('pages').replaceChildren(...source.pages.map(p=>new Option('第 '+(p.page+1)+' 页',p.page)));renderAll();status('已保存 · 修订 '+loaded.state.revision);
 }finally{loading=false;setBusy();}}
function renderProgress(){if(!draft)return;const state=saver.state.packet,activeNodes=state.nodes.filter(n=>n.active),done=activeNodes.filter(n=>Object.values(n.checks).every(Boolean)&&!n.uncertain).length;$('node-progress').textContent=`${done}/${activeNodes.length}`;$('complete-status').textContent=state.completion_requested?'✓ 本篇已核验':'本篇待核验';const problems=localIssues();$('validation').textContent=problems.length?'待处理：'+problems.join('；'):!allConfirmed()?'逐项核验文字、框选和结构后可完成本篇。':!pagesReady()?'请核查本批要求确认的页面，包括空白页。':'各项已准备好，可完成本篇核验。';}
function renderNav(){if(!draft)return;const accepted=Object.fromEntries(saver.state.packet.nodes.map(n=>[n.id,n])),by=byId();$('nodes').replaceChildren();for(const [i,id] of draft.order.entries()){const n=by[id],h=source.headings.find(x=>x.id===id),saved=accepted[id],same=saved&&core.sameValue(saved,n),done=same&&n.active&&Object.values(saved.checks).every(Boolean)&&!saved.uncertain;if($('focus-only').checked&&!h?.focus&&(!n.active||done))continue;const button=document.createElement('button');button.className='node'+(id===active?' selected':'')+(done?' confirmed':'')+(!n.active?' excluded':'');button.dataset.node=id;button.textContent=`${done?'✓':'○'} ${i+1}. `+(n.text.slice(0,75)||'（待填标题）');if(h?.focus){const b=document.createElement('span');b.className='badge';b.textContent='重点';button.append(b);}const small=document.createElement('small');small.textContent=`第${n.page+1}页 · ${!n.active?'已排除 / 已合并':['text','bbox','structure'].map((k,j)=>['文字','框选','结构'][j]+(same&&saved.checks[k]?'✓':'待核')).join(' · ')}`;button.append(small);button.onclick=()=>exclusive(async()=>{await flush();active=id;if(pageNumber!==n.page){pageNumber=n.page;loadImage();}renderEditor();renderNav();renderOverlay();});$('nodes').append(button);}}
function renderChecks(){const n=node(),saved=saver?.state.packet.nodes.find(v=>v.id===active);for(const key of ['text','bbox','structure'])$('check-'+key).checked=!!saved&&core.sameValue(saved,n)&&saved.checks[key];}
function focusBox(){const n=node();if(!n||n.page!==pageNumber||!imageReady)return;const box=$('image-scroll').getBoundingClientRect(),p=$('overlay').createSVGPoint();p.x=(n.bbox[0]+n.bbox[2])/2;p.y=(n.bbox[1]+n.bbox[3])/2;const screen=p.matrixTransform($('overlay').getScreenCTM());$('image-scroll').scrollTop+=screen.y-box.top-box.height*.4;}
function renderEditor(){const n=node();$('editor-fields').hidden=!n;$('selection').textContent=n?'节点 '+(draft.order.indexOf(n.id)+1)+' / '+draft.order.length:'本页暂无标题，可框选新增';if(!n){setBusy();return;}const original=source.headings.find(h=>h.id===n.id);$('text').value=n.text;$('kind').value=n.kind;$('note').value=n.note;$('uncertain').checked=n.uncertain;$('confirm-next').textContent=n.uncertain?'保存待讨论并继续 →':'确认本项并继续 →';['x1','y1','x2','y2'].forEach((id,i)=>$(id).value=n.bbox[i]);$('reason').value=n.reason&&n.reason!=='merged'?n.reason:'caption';$('parent').replaceChildren(new Option('ROOT · 明确无上级', ''));const by=byId();for(const id of draft.order){const candidate=by[id];let cursor=id,seen=new Set(),desc=false;while(cursor&&by[cursor]&&!seen.has(cursor)){if(cursor===n.id){desc=true;break;}seen.add(cursor);cursor=by[cursor].parent_id;}if(!candidate.active||desc)continue;$('parent').add(new Option(`${draft.order.indexOf(id)+1}. ${candidate.text.replace(/\s+/g,' ').slice(0,70)}（页${candidate.page+1}）`,id));}if(n.parent_id&&!Array.from($('parent').options).some(o=>o.value===n.parent_id))$('parent').add(new Option('⚠ 已排除的父级：'+n.parent_id,n.parent_id));$('parent').value=n.parent_id||'';
 $('merge-with').replaceChildren();for(const id of draft.order){const other=by[id];if(other.id!==n.id&&other.active&&other.page===n.page)$('merge-with').add(new Option(`${draft.order.indexOf(id)+1}. ${other.text.replace(/\s+/g,' ').slice(0,70)}`,id));}
 const hints=[];if(original?.audit_flags?.length)hints.push(...original.audit_flags.map(x=>flagText[x]||x));if(original?.focus)hints.push('原参考与模型存在分歧，请按原图确认');if(original?.mixed_region)hints.push('原区域含非标题行，检查是否应缩框、删去正文或拆分');if(!n.active)hints.push('此项已排除或并入其他标题，可恢复；原始来源保留');$('focus-reasons').textContent=hints.join('；');$('original-text').textContent=original?.source_text??'人工新增节点';$('source-note').textContent=n.id+' · '+(original?'原始文字与框只读保留':'不含虚构的来源ID');renderChecks();renderComparison();setBusy();focusBox();}
function renderComparison(){const n=node();if(!n)return;const i=source.heading_ids.indexOf(n.id);$('comparison-content').replaceChildren();if(i<0){$('comparison-content').textContent='人工新增，无原模型对照';return;}for(const [name,p] of Object.entries(source.comparisons)){const line=document.createElement('div');line.className='comparison-row';const parent=p.parents[i],h=source.headings.find(h=>h.id===parent);line.textContent=name+'：'+(parent?h?.source_text.slice(0,100)||parent:'ROOT')+'；深度 '+p.depths[i];$('comparison-content').append(line);}}
function renderOverlay(){if(!source)return;const p=source.pages.find(p=>p.page===pageNumber),svg=$('overlay');svg.setAttribute('viewBox',`0 0 ${p.width} ${p.height}`);svg.replaceChildren();const accepted=Object.fromEntries((saver?.state.packet.nodes||[]).map(n=>[n.id,n]));for(const n of draft.nodes.filter(n=>n.page===pageNumber)){const r=document.createElementNS(svg.namespaceURI,'rect'),h=source.headings.find(h=>h.id===n.id);r.setAttribute('x',n.bbox[0]);r.setAttribute('y',n.bbox[1]);r.setAttribute('width',n.bbox[2]-n.bbox[0]);r.setAttribute('height',n.bbox[3]-n.bbox[1]);r.dataset.node=n.id;const saved=accepted[n.id],done=saved&&core.sameValue(saved,n)&&Object.values(saved.checks).every(Boolean)&&n.active;r.setAttribute('class',(h?.focus?'focus ':'')+(done?'confirmed ':'')+(n.id===active?'selected ':'')+(!n.active?'excluded':''));svg.append(r);}}
function loadImage(){stopDrawing();imageReady=false;$('pages').value=pageNumber;$('page-reviewed').checked=draft.pages_reviewed.includes(pageNumber);$('page-hint').textContent='绿色：已保存且已核验　黄色：重点　灰色虚线：已排除';const expected=source.doc_id+'/'+pageNumber;$('image').dataset.expected=expected;$('image').onload=()=>{if($('image').dataset.expected===expected){imageReady=true;setBusy();focusBox();}};$('image').onerror=()=>{imageReady=false;showError(Error('原图加载失败，请重试切换页面'));};$('image').src='/api/documents/'+encodeURIComponent(source.doc_id)+'/images/'+pageNumber;renderOverlay();setBusy();}
function renderAll(){loadImage();renderNav();renderEditor();renderProgress();renderDocuments();}
function rebuildSources(){const by=byId();for(const n of draft.nodes)n.source_ids=source.heading_ids.filter(id=>id===n.id||by[id].merged_into===n.id);}
async function confirmCurrent(next=true){await flush();const n=node();if(!n?.active)return;if(!imageReady)throw Error('请等待原图加载');if(!n.text.trim())throw Error('标题为空，请填写或排除');if(!n.uncertain){n.checks={text:true,bbox:true,structure:true};changed();await flush();}if(next){const ids=draft.order,from=ids.indexOf(active),candidates=[...ids.slice(from+1),...ids.slice(0,from)],by=byId();const target=candidates.find(id=>by[id].active&&(!Object.values(by[id].checks).every(Boolean)||by[id].uncertain));if(target){active=target;pageNumber=by[target].page;loadImage();}}renderEditor();renderNav();renderProgress();}
for(const field of ['text','note','document-note','reviewer']){$(field).addEventListener('compositionstart',()=>composing=true);$(field).addEventListener('compositionend',()=>{composing=false;if(saver?.dirty)changed();});}
for(const [id,key,axis] of [['text','text','text'],['note','note',null],['kind','kind','structure']])$(id).addEventListener(id==='kind'?'change':'input',()=>{const n=node();if(!n)return;const v=$(id).value;if(n[key]===v)return;n[key]=v;if(axis)n.checks[axis]=false;if(axis==='structure')clearStructures([n.id]);changed();});
$('parent').onchange=()=>{const n=node(),v=$('parent').value||null;if(n&&v!==n.parent_id){n.parent_id=v;clearStructures([n.id]);changed();}};
$('uncertain').onchange=()=>{const n=node();if(n){n.uncertain=$('uncertain').checked;n.checks.structure=false;$('confirm-next').textContent=n.uncertain?'保存待讨论并继续 →':'确认本项并继续 →';changed();}};
for(const [i,id] of ['x1','y1','x2','y2'].entries())$(id).oninput=()=>{const n=node();if(!n)return;const raw=$(id).value;if(raw==='')return;const v=Number(raw);if(!Number.isFinite(v))return;if(n.bbox[i]!==v){n.bbox[i]=v;n.checks.bbox=false;changed();}};
for(const axis of ['text','bbox','structure'])$('check-'+axis).onchange=()=>{const requested=$('check-'+axis).checked;renderChecks();exclusive(async()=>{await flush();const n=node();if(!n.active)throw Error('请先恢复该项');if(axis==='structure'&&n.uncertain)throw Error('待讨论项不能确认结构');if(axis==='bbox'&&!imageReady)throw Error('原图尚未加载');if(axis==='text'&&!n.text.trim())throw Error('标题为空，请填写或排除');n.checks[axis]=requested;changed();await flush();renderChecks();});};
$('save').onclick=()=>exclusive(async()=>{await flush();renderProgress();});$('confirm-next').onclick=()=>exclusive(()=>confirmCurrent());
$('recover-save').onclick=()=>$('save').click();
$('recover-backup').onclick=()=>$('backup').click();
$('recover-reload').onclick=()=>location.reload();
$('finish').onclick=()=>exclusive(async()=>{await flush();if(localIssues().length||!allConfirmed()||!pagesReady())throw Error('仍有待核项目或未核页面');draft.completion_requested=true;saver.changed();await flush();renderProgress();await refreshQueue();});
$('reviewer').oninput=()=>{if(draft&&draft.reviewer!==$('reviewer').value){draft.reviewer=$('reviewer').value;changed();}};$('document-note').oninput=()=>{if(draft&&draft.document_note!==$('document-note').value){draft.document_note=$('document-note').value;changed();}};
$('page-reviewed').onchange=()=>{if(!imageReady){$('page-reviewed').checked=false;return;}const set=new Set(draft.pages_reviewed);if($('page-reviewed').checked)set.add(pageNumber);else set.delete(pageNumber);draft.pages_reviewed=[...set].sort((a,b)=>a-b);changed();};
$('filter').onchange=()=>renderDocuments();$('documents').onchange=()=>{const id=$('documents').value;exclusive(()=>openDocument(id));};$('focus-only').onchange=renderNav;
$('pages').onchange=()=>exclusive(async()=>{await flush();pageNumber=Number($('pages').value);active=draft.order.find(id=>byId()[id].page===pageNumber&&byId()[id].active)||draft.order.find(id=>byId()[id].page===pageNumber)||null;loadImage();renderEditor();renderNav();});
$('exclude').onclick=()=>exclusive(async()=>{await flush();const n=node();n.active=false;n.reason=$('reason').value;n.merged_into=null;n.checks={text:false,bbox:false,structure:false};clearStructures([n.id]);rebuildSources();changed();await flush();renderEditor();});
$('restore').onclick=()=>exclusive(async()=>{await flush();const n=node(),oldTarget=n.merged_into;n.active=true;n.reason=null;n.merged_into=null;n.checks={text:false,bbox:false,structure:false};rebuildSources();clearStructures([n.id,...(oldTarget?[oldTarget]:[])]);if(oldTarget){const t=byId()[oldTarget];t.checks.text=false;t.checks.bbox=false;}changed();await flush();renderEditor();});
$('merge').onclick=()=>exclusive(async()=>{await flush();const by=byId(),chosen=new Set([active,...Array.from($('merge-with').selectedOptions).map(x=>x.value)]),items=draft.order.filter(id=>chosen.has(id)).map(id=>by[id]);if(items.length<2||items.some(n=>!n.active||n.page!==pageNumber))throw Error('请选择至少两个同页活动标题');const activeOrder=draft.order.filter(id=>by[id].active),positions=items.map(n=>activeOrder.indexOf(n.id));if(Math.max(...positions)-Math.min(...positions)+1!==items.length)throw Error('只允许合并阅读顺序相邻的标题');const target=items[0],removed=new Set(items.slice(1).map(n=>n.id));target.text=items.map(n=>n.text).join('\n');target.bbox=[Math.min(...items.map(n=>n.bbox[0])),Math.min(...items.map(n=>n.bbox[1])),Math.max(...items.map(n=>n.bbox[2])),Math.max(...items.map(n=>n.bbox[3]))];target.checks={text:false,bbox:false,structure:false};for(const n of items.slice(1)){n.active=false;n.reason='merged';n.merged_into=target.id;n.checks={text:false,bbox:false,structure:false};}for(const n of draft.nodes)if(n.active&&removed.has(n.parent_id))n.parent_id=target.id;for(const n of draft.nodes)if(n.merged_into&&removed.has(n.merged_into))n.merged_into=target.id;rebuildSources();clearStructures([target.id,...removed]);active=target.id;changed();await flush();renderEditor();renderNav();});
for(const [id,direction] of [['up',-1],['down',1]])$(id).onclick=()=>exclusive(async()=>{await flush();const i=draft.order.indexOf(active),j=i+direction;if(j<0||j>=draft.order.length)return;[draft.order[i],draft.order[j]]=[draft.order[j],draft.order[i]];clearStructures();changed();await flush();renderNav();renderEditor();});
$('comparison').ontoggle=()=>{if($('comparison').open&&draft&&!draft.model_comparison_seen){draft.model_comparison_seen=true;saver.changed();clearTimeout(timer);timer=setTimeout(()=>flush().catch(showError),450);}};
function download(value,name){const a=document.createElement('a');const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
$('backup').onclick=()=>download({schema_version:'hierarchy-review-unsaved-backup-1.0',package_sha256:saver?.state.package_sha256,source_sha256:saver?.state.source_sha256,base_revision:saver?.state.revision,packet:clone(draft),confirmed_on_disk_only:clone(saver?.state.packet)},(draft?.doc_id||'draft')+'.unsaved.json');
$('download').onclick=()=>exclusive(async()=>{await flush();download(await get('/api/documents/'+encodeURIComponent(draft.doc_id)+'/state'),draft.doc_id+'.hierarchy-review.json');});$('export').onclick=()=>exclusive(async()=>{await flush();download(await get('/api/export'),'hierarchy-review-candidates.json');});
$('undo').onclick=()=>exclusive(async()=>{await flush();const old=await get('/api/documents/'+encodeURIComponent(draft.doc_id)+'/previous');const seen=draft.model_comparison_seen;draft=clone(old.packet);draft.model_comparison_seen||=seen;draft.completion_requested=false;for(const n of draft.nodes)n.checks={text:false,bbox:false,structure:false};active=draft.order[0]||null;pageNumber=node()?.page??pageNumber;changed();await flush();renderAll();});
$('zoom').onchange=()=>{$('image-frame').style.width=$('zoom').value+'%';focusBox();};
const overlay=$('overlay');
function stopDrawing(){
 const pointer=drag?.pointer;
 drag=null;drawMode=false;overlay.classList.remove('drawing');
 overlay.querySelector('.preview')?.remove();
 if(pointer!==undefined&&overlay.hasPointerCapture(pointer))overlay.releasePointerCapture(pointer);
}
$('draw-new').onclick=()=>{
 if(actionBusy||loading||!imageReady)return;
 if(drawMode){stopDrawing();$('page-hint').textContent='已取消新增框选';return;}
 drawMode=true;overlay.classList.add('drawing');
 $('page-hint').textContent='在原图上拖拽框选新标题，按 Esc 可取消。';
};
function point(e){
 const p=overlay.createSVGPoint();p.x=e.clientX;p.y=e.clientY;
 return p.matrixTransform(overlay.getScreenCTM().inverse());
}
overlay.onpointerdown=e=>{
 if(e.button!==0||!drawMode||drag||actionBusy||loading||!imageReady)return;
 drag={start:point(e),pointer:e.pointerId,document:source.doc_id,page:pageNumber};
 overlay.setPointerCapture(e.pointerId);e.preventDefault();
};
overlay.onpointermove=e=>{
 if(drag?.pointer!==e.pointerId)return;
 const p=point(e),start=drag.start;
 overlay.querySelector('.preview')?.remove();
 const r=document.createElementNS(overlay.namespaceURI,'rect');
 r.setAttribute('class','preview');
 r.setAttribute('x',Math.min(p.x,start.x));r.setAttribute('y',Math.min(p.y,start.y));
 r.setAttribute('width',Math.abs(p.x-start.x));r.setAttribute('height',Math.abs(p.y-start.y));
 overlay.append(r);
};
overlay.onpointercancel=overlay.onlostpointercapture=e=>{
 if(drag?.pointer===e.pointerId)stopDrawing();
};
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&drawMode){stopDrawing();$('page-hint').textContent='已取消新增框选';e.preventDefault();}
});
overlay.onpointerup=e=>{
 if(drag?.pointer!==e.pointerId)return;
 const {document, page, start}=drag,p=point(e);
 stopDrawing();
 if(document!==source.doc_id||page!==pageNumber||!imageReady)return;
 const bounds=source.pages.find(x=>x.page===page);
 const box=[Math.max(0,Math.min(start.x,p.x)),Math.max(0,Math.min(start.y,p.y)),
  Math.min(bounds.width,Math.max(start.x,p.x)),Math.min(bounds.height,Math.max(start.y,p.y))];
 if(box[2]-box[0]<2||box[3]-box[1]<2)return;
 exclusive(async()=>{
  await flush();
  if(document!==draft.doc_id||page!==pageNumber||!imageReady)return;
  const id=document+':manual:'+uuid().replaceAll('-','');
  draft.nodes.push({id,page,text:'',bbox:box,parent_id:null,kind:'heading',active:true,reason:null,
   merged_into:null,source_ids:[],checks:{text:false,bbox:false,structure:false},uncertain:false,note:''});
  const position=draft.order.indexOf(active);
  draft.order.splice(position>=0?position+1:draft.order.length,0,id);
  active=id;changed();await flush();renderEditor();renderNav();$('text').focus();
 });
};
$('overlay').onclick=e=>{if(drawMode||drag||actionBusy||loading)return;const p=point(e),hits=draft.nodes.filter(n=>n.page===pageNumber&&p.x>=n.bbox[0]&&p.x<=n.bbox[2]&&p.y>=n.bbox[1]&&p.y<=n.bbox[3]).sort((a,b)=>(a.bbox[2]-a.bbox[0])*(a.bbox[3]-a.bbox[1])-(b.bbox[2]-b.bbox[0])*(b.bbox[3]-b.bbox[1]));if(hits[0])exclusive(async()=>{await flush();active=hits[0].id;renderEditor();renderNav();renderOverlay();});};
window.addEventListener('beforeunload',e=>{if(saver&&(saver.dirty||saver.pending)){e.preventDefault();e.returnValue='';}});
window.treeReview={get draft(){return clone(draft);},get state(){return saver?clone(saver.state):null;},get busy(){return !!(actionBusy||loading||saver?.pending);},get dirty(){return !!saver?.dirty;},flush};
(async()=>{try{await refreshQueue();const id=queue.find(x=>x.priority&&!x.complete)?.doc_id||queue[0]?.doc_id;if(id)await openDocument(id);}catch(e){showError(e);}})();
