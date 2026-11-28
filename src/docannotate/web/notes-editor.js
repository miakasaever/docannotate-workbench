// Editor adapted from the sealed note-evaluation-draft-1.0 review app.
'use strict';
const initial=JSON.parse(document.getElementById('packet').textContent);let acknowledged=JSON.parse(document.getElementById('review-state').textContent),data=structuredClone(acknowledged.packet),active=0;
const $=id=>document.getElementById(id);const ns='http://www.w3.org/2000/svg';
const ROLE_LABELS={title:'主标题',section_heading:'章节标题',paragraph:'正文',list_item:'独立列点',list_group:'含多个列点的块',formula:'公式',caption:'图注或标签',annotation:'旁注',page_header:'页眉',page_footer:'页脚',page_number:'页码',ignored_region:'发布方忽略区域',figure:'图形',table:'表格',unknown:'待判断'};
const ROLES=['title','section_heading','paragraph','list_item','list_group','formula','caption','annotation','page_header','page_footer','page_number','ignored_region','figure','table','unknown'];
const {sameValue}=HTRReviewCore;
const {excludedIds,activeRegions,setExcluded}=HTRNoteDisposition;
const splitCatalog=JSON.parse($('split-catalog').textContent);
const {inactiveIds,archivedIds}=HTRNoteSegmentation;
function isExcluded(r,packet=data){return inactiveIds(packet).has(r.id);}
function shownExcluded(r){return !acknowledged.packet.regions.some(x=>x.id===r.id)||inactiveIds(acknowledged.packet).has(r.id);}
function message(s){$('message').textContent=s;}
function textOk(r){return r.review.text_confirmed&&typeof r.text==='string'&&(r.text.length>0||r.review.known_empty_confirmed);}
function shownReview(r){const old=acknowledged.packet.regions.find(x=>x.id===r.id);if(!old)return {text:false,bbox:false,structure:false};const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);return {text:r.review.text_confirmed&&old.review.text_confirmed&&r.text===old.text&&r.review.known_empty_confirmed===old.review.known_empty_confirmed,bbox:r.review.bbox_confirmed&&old.review.bbox_confirmed&&same(r.bbox,old.bbox),structure:r.review.structure_confirmed&&old.review.structure_confirmed&&['role','parent_id','parent_status','level','reading_order'].every(k=>same(r[k],old[k]))};}
function counts(){const regions=data.regions.filter(r=>!shownExcluded(r)),n=regions.length;return {n,t:regions.filter(r=>shownReview(r).text).length,b:regions.filter(r=>shownReview(r).bbox).length,s:regions.filter(r=>shownReview(r).structure).length};}
function syncReviewControls(){const shown=shownReview(data.regions[active]);$('text-confirm').checked=shown.text;$('bbox-confirm').checked=shown.bbox;$('structure-confirm').checked=shown.structure;}
function updateProgress(){syncReviewControls();const c=counts();const shownDeleted=excludedIds(acknowledged.packet).size;$('progress').textContent=`文字 ${c.t}/${c.n} · 框选 ${c.b}/${c.n} · 结构 ${c.s}/${c.n}${shownDeleted?' · 空白已排除'+shownDeleted:''}`;const all=sameValue(data.segmentation,acknowledged.packet.segmentation)&&sameValue([...excludedIds(data)],[...excludedIds(acknowledged.packet)])&&c.t===c.n&&c.b===c.n&&c.s===c.n&&$('quality').checked&&acknowledged.packet.quality.human_confirmed;$('completion').textContent=all?'本页已核验完成':'本页核验中';$('completion').dataset.complete=String(all);drawList();drawBoxes();updateWorkbench();}
function drawList(){
 const list=$('regions'),position=list.scrollTop;list.replaceChildren();
 data.regions.forEach((r,i)=>{
  if(shownExcluded(r))return;
  const review=shownReview(r),button=document.createElement('button');
  button.type='button';button.className='region-link'+(i===active?' active':'');button.dataset.index=String(i);
  button.dataset.complete=String(review.text&&review.bbox&&review.structure);
  const index=document.createElement('span');index.className='region-index';index.textContent=String(list.children.length+1);
  const description=document.createElement('span');description.className='region-description';
  const caption=document.createElement('span');caption.className='region-caption';caption.textContent=typeof r.text==='string'?(r.text||'空文本区域'):'文字待填写';
  const state=document.createElement('span');state.className='region-status';state.textContent=(ROLE_LABELS[r.role]||r.role)+' · '+[review.text?'✓文字':'文字待核',review.bbox?'✓框选':'框待核',review.structure?'✓结构':'结构待核'].join(' ');
  description.append(caption,state);button.append(index,description);
  button.onclick=()=>{active=i;renderDetail();updateProgress();};list.append(button);
 });
 list.scrollTop=position;drawDeletedList();
}
function drawDeletedList(){
 const box=$('deleted-regions');box.replaceChildren();
 const accepted=excludedIds(acknowledged.packet);
 for(const r of data.regions.filter(r=>excludedIds(acknowledged.packet).has(r.id))){const b=document.createElement('button');b.type='button';b.className='deleted-region-link';b.dataset.regionId=r.id;b.textContent=`${accepted.has(r.id)?'已删除空白框':'待保存的空白框标记'} · ${r.id}（可恢复）`;b.onclick=()=>{active=data.regions.findIndex(x=>x.id===r.id);renderDetail();updateProgress();};box.append(b);}
 $('deleted-count').textContent=String(excludedIds(acknowledged.packet).size);
}
let cornerDrag=null;
const bboxFields=['x1','y1','x2','y2'];
function drawBoxes(){const svg=$('boxes');svg.replaceChildren();data.regions.map((r,i)=>({r,i})).sort((a,b)=>((b.r.bbox[2]-b.r.bbox[0])*(b.r.bbox[3]-b.r.bbox[1])-(a.r.bbox[2]-a.r.bbox[0])*(a.r.bbox[3]-a.r.bbox[1]))||a.i-b.i).forEach(({r,i})=>{if(shownExcluded(r)&&i!==active)return;const rect=document.createElementNS(ns,'rect');const [x1,y1,x2,y2]=cornerDrag?.region===r.id?cornerDrag.box:r.bbox;if(!r.bbox.every(Number.isFinite))return;rect.setAttribute('x',x1);rect.setAttribute('y',y1);rect.setAttribute('width',Math.max(0,x2-x1));rect.setAttribute('height',Math.max(0,y2-y1));rect.setAttribute('fill',i===active?'rgba(35,130,90,.10)':'transparent');rect.setAttribute('stroke',i===active?'#197760':shownReview(r).bbox?'#709e80':'#82969c');rect.setAttribute('stroke-width',i===active?'4':'2');if(isExcluded(r)){rect.setAttribute('stroke','#868e96');rect.setAttribute('stroke-dasharray','8 6');}rect.dataset.index=String(i);rect.onclick=()=>{active=i;renderDetail();updateProgress();};svg.append(rect);});
 const region=data.regions[active];
 if(isExcluded(region)||shownExcluded(region)||!region.bbox.every(Number.isFinite))return;
 const box=cornerDrag?.region===region.id?cornerDrag.box:region.bbox;
 for(const [x,y] of [[0,1],[2,1],[0,3],[2,3]]){
  const handle=document.createElementNS(ns,'circle');
  handle.setAttribute('cx',box[x]);handle.setAttribute('cy',box[y]);
  handle.setAttribute('r',4/(svg.getScreenCTM()?.a||1));
  handle.setAttribute('class','bbox-corner');handle.dataset.corner=x+','+y;
  handle.style.cursor=(x===0)===(y===1)?'nwse-resize':'nesw-resize';
  svg.append(handle);
 }
}
const boxCanvas=$('boxes');
function canvasPoint(e){
 return new DOMPoint(e.clientX,e.clientY).matrixTransform(boxCanvas.getScreenCTM().inverse());
}
boxCanvas.onpointerdown=e=>{
 if(e.button!==0||cornerDrag||!e.target.dataset.corner||locked()||composing)return;
 const r=data.regions[active];
 if(isExcluded(r)||shownExcluded(r))return;
 const [x,y]=e.target.dataset.corner.split(',').map(Number);
 cornerDrag={region:r.id,pointer:e.pointerId,x,y,start:canvasPoint(e),original:[...r.bbox],box:[...r.bbox]};
 boxCanvas.setPointerCapture(e.pointerId);e.preventDefault();
};
function previewCorner(e){
 const d=cornerDrag;
 if(!d||e.pointerId!==d.pointer)return;
 const p=canvasPoint(e),b=d.original;
 const clamp=(value,min,max)=>Math.max(min,Math.min(max,value));
 d.box[d.x]=clamp(b[d.x]+Math.round(p.x-d.start.x),d.x===0?0:Math.min(b[0]+1,b[2]),d.x===0?Math.max(b[0],b[2]-1):data.image.width);
 d.box[d.y]=clamp(b[d.y]+Math.round(p.y-d.start.y),d.y===1?0:Math.min(b[1]+1,b[3]),d.y===1?Math.max(b[1],b[3]-1):data.image.height);
 drawBoxes();
}
boxCanvas.onpointermove=previewCorner;
boxCanvas.onpointerup=e=>{
 if(e.pointerId!==cornerDrag?.pointer)return;
 previewCorner(e);
 const d=cornerDrag,r=data.regions[active];cornerDrag=null;
 boxCanvas.releasePointerCapture(e.pointerId);
 if(r.id===d.region&&!$('x1').disabled&&!composing&&!isExcluded(r)&&sameValue(r.bbox,d.original)&&!sameValue(r.bbox,d.box)){
  updateRegionBox(r,d.box);bboxFields.forEach((id,i)=>{$(id).value=d.box[i];});changed();
 }else drawBoxes();
};
function cancelCorner(){
 if(!cornerDrag)return;
 const id=cornerDrag.pointer;cornerDrag=null;
 if(boxCanvas.hasPointerCapture(id))boxCanvas.releasePointerCapture(id);
 drawBoxes();
}
boxCanvas.onlostpointercapture=boxCanvas.onpointercancel=e=>{if(e.pointerId===cornerDrag?.pointer)cancelCorner();};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&cornerDrag){cancelCorner();e.preventDefault();}});
// Zoom changes the screen radius, not the geometry or identity of a corner.
new ResizeObserver(()=>{
 const scale=boxCanvas.getScreenCTM()?.a||1;
 for(const handle of boxCanvas.querySelectorAll('[data-corner]')) handle.setAttribute('r',4/scale);
}).observe(boxCanvas);

function structureChanged(r){r.review.structure_confirmed=false;r.structure_provenance='user_supplied_unverified';try{const by=new Map(data.regions.map(x=>[x.id,x]));function depth(x,seen=new Set()){if(seen.has(x.id))throw Error('父级存在循环');if(!x.parent_id)return 0;const p=by.get(x.parent_id);if(!p)throw Error('父级不存在');return 1+depth(p,new Set([...seen,x.id]));}for(const x of data.regions){if(isExcluded(x))continue;const d=x.level===null&&!x.parent_id?null:depth(x);if(x.level!==d){x.level=d;x.review.structure_confirmed=false;x.structure_provenance='user_supplied_unverified';}}message('结构已修改，请重新确认受影响区域。');}catch(e){message(e.message);}updateProgress();}
function renderDetail(){const r=data.regions[active],deleted=isExcluded(r)||shownExcluded(r);$('blank-confirm').checked=false;$('delete-blank').hidden=deleted;$('blank-option').hidden=deleted;$('restore-blank').hidden=!deleted;if(deleted)$('region-options').open=true;$('restore-blank').textContent=shownExcluded(r)?'恢复此框并重新核验':'撤销未保存的删除';$('blank-state').textContent=deleted?(excludedIds(acknowledged.packet).has(r.id)?'已删除空白框：原始记录保留，可恢复。':'空白框标记尚未保存。'):'';$('rid').textContent=r.id;$('source-category').textContent=r.source_category;$('source-text').textContent=r.source_text===null?'发布方没有转写（未知）':r.source_text;$('text').value=r.text===null?'':r.text;$('unknown').textContent=r.text===null?'当前文字未知；输入转写或明确确认已知空文本后才能完成文字核验。':'';
 const role=$('role');role.replaceChildren();for(const v of ROLES){const o=document.createElement('option');o.value=v;o.textContent=ROLE_LABELS[v]||v;role.append(o);}role.value=r.role;
 const par=$('parent');par.replaceChildren();const root=document.createElement('option');root.value='';root.textContent='页内无父级（明确根节点）';par.append(root);const unknown=document.createElement('option');unknown.value='__unknown__';unknown.textContent='父级未确定／可能跨页（未决）';par.append(unknown);for(const x of data.regions){if(x.id===r.id||x.reading_order>=r.reading_order||isExcluded(x))continue;const o=document.createElement('option');o.value=x.id;o.textContent=`${x.reading_order+1}. ${(x.text||x.role).slice(0,32)}`;par.append(o);}par.value=r.parent_id||(r.parent_status==='user_supplied_root'?'':'__unknown__');
 ['x1','y1','x2','y2'].forEach((k,i)=>{$(k).value=r.bbox[i];});const shown=shownReview(r);$('text-confirm').checked=shown.text;$('bbox-confirm').checked=shown.bbox;$('structure-confirm').checked=shown.structure;$('known-empty').checked=r.review.known_empty_confirmed;$('notes').value=r.notes||'';
 if(typeof lockControls==='function')lockControls();else if(deleted)for(const node of document.querySelectorAll('#text,#role,#parent,#up,#down,.bbox input,.checks input,#notes'))node.disabled=true;
 globalThis.HTRNoteSplitUI?.refresh();
 focusRegionInCanvas();
}
function validate(d){const excluded=inactiveIds(d);if(!['note-evaluation-draft-1.0','note-evaluation-review-1.1','note-evaluation-review-1.2'].includes(d.schema_version)||d.training_eligible!==false||d.page_id!==initial.page_id||!sameValue(d.image,initial.image)||!sameValue(d.source,initial.source)||!sameValue(d.source_relations,initial.source_relations))throw Error('导入文件与本页来源不匹配');if(d.human_verified!==false||!d.review||d.review.verified_human!==false)throw Error('此工具不接受已认证人工来源声明');const expanded=HTRNoteSegmentation.expandedOriginals(d,initial,splitCatalog);if(d.regions.length!==expanded.length)throw Error('区域数量不匹配');const originals=new Map(expanded.map(r=>[r.id,r])),by=new Map();for(const r of d.regions){if(by.has(r.id)||!originals.has(r.id))throw Error('区域ID重复或不存在');by.set(r.id,r);const orig=originals.get(r.id);if(r.source_text!==orig.source_text||!sameValue(r.poly,orig.poly)||r.source_category!==orig.source_category||r.upstream_anno_id!==orig.upstream_anno_id||r.source_record_index!==orig.source_record_index||r.source_order!==orig.source_order||r.source_ignore!==orig.source_ignore||r.source_text_field!==orig.source_text_field)throw Error('原始来源字段被修改');if(!ROLES.includes(r.role))throw Error('区域角色无效');if(r.text!==null&&typeof r.text!=='string')throw Error('文字类型无效');const b=r.bbox;if(!Array.isArray(b)||b.length!==4||!b.every(Number.isFinite)||b[0]<0||b[1]<0||b[2]<=b[0]||b[3]<=b[1]||b[2]>d.image.width||b[3]>d.image.height)throw Error('bbox越界或没有面积');if(!r.review||['text_confirmed','bbox_confirmed','structure_confirmed','known_empty_confirmed'].some(k=>typeof r.review[k]!=='boolean'))throw Error('确认状态无效');if(r.review.text_confirmed&&!textOk(r))throw Error('未知或空文本尚未明确核验');}
 const orders=d.regions.map(r=>r.reading_order).sort((a,b)=>a-b);if(orders.some((v,i)=>v!==i))throw Error('阅读顺序必须完整且无重复');for(const r of d.regions){if(!excluded.has(r.id)&&excluded.has(r.parent_id))throw Error('该空白框仍有保留中的子区域，请先调整父级');const seen=new Set([r.id]);let p=r.parent_id;while(p){if(!by.has(p))throw Error('父级不存在');if(seen.has(p))throw Error('父级循环');seen.add(p);p=by.get(p).parent_id;}if(!excluded.has(r.id)&&r.parent_id&&by.get(r.parent_id).reading_order>=r.reading_order)throw Error('父级必须先于子级');let expected=0,p2=r.parent_id;while(p2){expected++;p2=by.get(p2).parent_id;}if(!excluded.has(r.id)&&r.level!==null&&r.level!==expected)throw Error('层级与父级不一致');const normalized=[r.bbox[0]/d.image.width,r.bbox[1]/d.image.height,r.bbox[2]/d.image.width,r.bbox[3]/d.image.height];if(!Array.isArray(r.normalized_bbox)||r.normalized_bbox.length!==4||r.normalized_bbox.some((x,i)=>!Number.isFinite(x)||Math.abs(x-normalized[i])>1e-9))throw Error('归一化坐标与bbox不一致');}if(d.status==='user_reviewed_candidate'&&(!d.quality.human_confirmed||!activeRegions(d).every(r=>textOk(r)&&r.review.bbox_confirmed&&r.review.structure_confirmed)))throw Error('完成状态与逐项确认不一致');return true;}
function focusRegionInCanvas(){
 const frame=document.querySelector('.canvas-scroll'),image=$('source-image');
 if(!frame||!image.complete||!image.naturalWidth)return;
 requestAnimationFrame(()=>{
  const r=data.regions[active];if(!r.bbox.every(Number.isFinite))return;
  const box=image.getBoundingClientRect(),view=frame.getBoundingClientRect();
  const top=box.top+r.bbox[1]/initial.image.height*box.height;
  const bottom=box.top+r.bbox[3]/initial.image.height*box.height;
  const left=box.left+r.bbox[0]/initial.image.width*box.width;
  const right=box.left+r.bbox[2]/initial.image.width*box.width;
  if(top<view.top+16||bottom>view.bottom-16)frame.scrollTop+=top-view.top-Math.max(16,(frame.clientHeight-(bottom-top))/2);
  if(left<view.left+16||right>view.right-16)frame.scrollLeft+=left-view.left-Math.max(16,(frame.clientWidth-(right-left))/2);
 });
}
function updateWorkbench(){
 const regions=data.regions.filter(r=>!shownExcluded(r)),c=counts(),r=data.regions[active],review=shownReview(r);
 const complete=regions.filter(x=>{const s=shownReview(x);return s.text&&s.bbox&&s.structure;}).length;
 $('ui-region-total').textContent=String(c.n);
 $('ui-region-summary').textContent=`已核验 ${complete} / ${c.n} 个区域`;
 $('ui-region-progress').max=Math.max(1,c.n);$('ui-region-progress').value=complete;
 const position=regions.findIndex(x=>x.id===r.id);
 $('ui-region-position').textContent=position<0?'已删除的区域':`区域 ${position+1} / ${c.n}`;
 const state=$('ui-region-state'),isComplete=review.text&&review.bbox&&review.structure;
 state.textContent=shownExcluded(r)?'可恢复':isComplete?'已核验':'待核验';
 state.dataset.state=shownExcluded(r)?'deleted':isComplete?'complete':'pending';
 $('rid').title=r.id;
 document.querySelector('.confirmation-hint').textContent=shownExcluded(r)?'此区域已删除，恢复后可重新核验':isExcluded(r)?'删除尚未保存，请保存或撤销':'确认文字、框选和当前结构，进入下一待核验区域';
}
// Native disclosures keep low-frequency controls accessible without a second
// UI state store. Escape/outside click only close the two navigation menus.
document.addEventListener('keydown',e=>{if(e.key==='Escape'){for(const id of ['workspace-menu','document-picker'])$(id).open=false;}});
document.addEventListener('click',e=>{for(const id of ['workspace-menu','document-picker'])if(!$(id).contains(e.target))$(id).open=false;});
$('text').oninput=()=>{const r=data.regions[active];if(r.text===$('text').value)return;$('blank-confirm').checked=false;r.text=$('text').value;r.text_provenance='user_supplied_unverified';r.review.text_confirmed=false;r.review.known_empty_confirmed=false;r.subunits=[];$('text-confirm').checked=false;$('known-empty').checked=false;updateProgress();};
$('known-empty').onchange=()=>{const r=data.regions[active];r.review.known_empty_confirmed=$('known-empty').checked;if(r.review.known_empty_confirmed){if($('text').value.length){r.review.known_empty_confirmed=false;$('known-empty').checked=false;message('有文字时不能标记已知空文本');}else {r.text='';r.text_provenance='user_supplied_unverified';}}r.review.text_confirmed=false;$('text-confirm').checked=false;updateProgress();};
$('text-confirm').onchange=()=>{const r=data.regions[active];r.review.text_confirmed=$('text-confirm').checked;if(r.review.text_confirmed&&!textOk(r)){r.review.text_confirmed=false;$('text-confirm').checked=false;message('请先填写文字；若确实没有文字，请明确勾选已知空文本。');}else message('文字确认状态已更新。');updateProgress();};
$('bbox-confirm').onchange=()=>{data.regions[active].review.bbox_confirmed=$('bbox-confirm').checked;updateProgress();};$('structure-confirm').onchange=()=>{data.regions[active].review.structure_confirmed=$('structure-confirm').checked;updateProgress();};
$('role').onchange=()=>{const r=data.regions[active];if(r.role===$('role').value)return;r.role=$('role').value;structureChanged(r);$('structure-confirm').checked=false;};$('parent').onchange=()=>{const r=data.regions[active];r.parent_id=$('parent').value||null;structureChanged(r);$('structure-confirm').checked=false;};
function updateRegionBox(r,box){
 r.bbox=box;r.normalized_bbox=box.map((v,i)=>v/(i%2?data.image.height:data.image.width));
 r.review.bbox_confirmed=false;$('bbox-confirm').checked=false;$('blank-confirm').checked=false;updateProgress();
}
bboxFields.forEach((k,i)=>{$(k).oninput=()=>{const r=data.regions[active],value=$(k).value.trim()===''?NaN:Number($(k).value);if(Object.is(r.bbox[i],value))return;const box=[...r.bbox];box[i]=value;updateRegionBox(r,box);};});
$('notes').oninput=()=>{data.regions[active].notes=$('notes').value;};$('quality').onchange=()=>{data.quality.human_confirmed=$('quality').checked;updateProgress();};
function move(delta){const r=data.regions[active];const ordered=activeRegions(data).sort((a,b)=>a.reading_order-b.reading_order);const other=ordered[ordered.findIndex(x=>x.id===r.id)+delta];if(!other)return;[r.reading_order,other.reading_order]=[other.reading_order,r.reading_order];r.review.structure_confirmed=false;other.review.structure_confirmed=false;data.regions.sort((a,b)=>a.reading_order-b.reading_order);active=data.regions.findIndex(x=>x.id===r.id);renderDetail();updateProgress();}
$('up').onclick=()=>move(-1);$('down').onclick=()=>move(1);
async function digest(text){const bytes=new TextEncoder().encode(text);const h=await crypto.subtle.digest('SHA-256',bytes);return Array.from(new Uint8Array(h),x=>x.toString(16).padStart(2,'0')).join('');}
$('quality').checked=data.quality.human_confirmed;$('reviewer').value=data.review.reviewer||'';renderDetail();updateProgress();
