'use strict';
// Preview is local, never autosaved. Only explicit submission creates a split.
(() => {
 let proposal=null,base=null,cuts=[];
 const dialog=$('split-dialog');
 const S=HTRNoteSegmentation;
 const preview=$('split-preview'), axis=$('split-axis');
 let drag=null,prefix='';
 function dimension(){return axis.value==='x'?0:1;}
 function selectedSplit(r){
  const plans=S.splits(data),own=plans.filter(s=>s.parent_id===r.id);
  return own.find(s=>s.active)||own.at(-1)||plans.find(s=>s.children.some(c=>c.id===r.id));
 }
 function refresh(){
  const r=data.regions[active],split=selectedSplit(r);
  const archived=S.archivedIds(data).has(r.id),parent=split&&data.regions.find(x=>x.id===split.parent_id);
  $('split-publisher').hidden=Boolean(split?.active)||!splitCatalog[r.id]||isExcluded(r);
  $('split-manual').hidden=Boolean(split?.active)||!initial.regions.some(x=>x.id===r.id)||isExcluded(r);
  $('split-toggle').hidden=!split;
  $('split-toggle').textContent=split?.active?'撤销拆分，恢复原框':'重新启用已有子框';
  $('split-cancel-pending').hidden=sameValue(data.segmentation,acknowledged.packet.segmentation);
  $('split-hint').textContent=split?`原区域 ${parent.id} 的拆分记录。恢复的区域需要重新核验；已编辑子框仍保留在历史和归档中。`:splitCatalog[r.id]?`来源保留了 ${splitCatalog[r.id].length} 个子框，可预览后采用；改过原框文字时请使用人工分段。`:'来源没有可无损恢复的子框，可人工指定文字分界并调整各段坐标。';
  const container=$('split-records');container.replaceChildren();$('split-count').textContent=String(S.splits(acknowledged.packet).length);
  for(const s of S.splits(acknowledged.packet)){const b=document.createElement('button');b.type='button';b.className='split-record-link';const number=S.splits(acknowledged.packet).filter(x=>x.parent_id===s.parent_id).indexOf(s)+1;b.textContent=`方案 ${number} · ${s.method==='manual'?'人工':'来源'} · ${s.active?'已拆分':'已撤销'} · ${s.children.length} 个子框 · ${s.parent_id}`;b.onclick=()=>{if(locked()||composing)return;active=data.regions.findIndex(x=>x.id===(s.active?s.parent_id:s.children[0].id));renderDetail();updateProgress();$('split-options').open=true;};container.append(b);}
  if(archived){$('blank-state').textContent='此区域是拆分归档，不能当作空白框删除。';$('restore-blank').hidden=true;$('delete-blank').hidden=true;$('blank-option').hidden=true;$('split-options').open=true;$('ui-region-position').textContent='拆分归档';$('ui-region-state').textContent='可撤销';document.querySelector('.confirmation-hint').textContent='通过“拆分过大的区域”恢复原框或已有子框';}
 }
 async function open(method){
  try{
   if(locked()||composing)return;
   await flush();const r=data.regions[active];
   if(isExcluded(r))throw Error('请先恢复该区域');
   if(activeRegions(data).some(x=>x.parent_id===r.id))throw Error('该框仍有层级子项，请先调整它们的父级，再拆分');
   if(typeof r.text!=='string'||!r.text.length)throw Error('请先填写并保存原区域文字，再进行分段');
   base=structuredClone(r);cuts=[];drag=null;axis.value='y';
   prefix='split-'+(await digest(base.id)).slice(0,24)+'-';proposal={parent_id:r.id,method,active:true,parent_text:r.text,children:[]};
   if(method==='publisher_merge'){
    if(r.text!==initial.regions.find(x=>x.id===r.id).source_text)throw Error('原框文字已修改，不能用发布方子文字覆盖；请使用人工指定分段');
    proposal.children=structuredClone(splitCatalog[r.id]);
   }
   $('split-manual-editor').hidden=method!=='manual';$('split-text').value=r.text;$('split-error').textContent='';
   $('split-description').textContent=method==='manual'?'每个子框对应一段完整文字。点在文字分界处并添加分界，然后在原图上拖动蓝线。多段可分别调整，保存前可反复拖动。':'以下子框和文字来自原始发布记录，尚未人工核验。采用后可逐个修正；角色和父级保持待核，不自动生成层级。';
   draw();dialog.showModal();
  }catch(error){message(error.message);}
 }
 function drawSvg(){
  const svg=$('split-preview');svg.replaceChildren();
  const image=document.createElementNS(ns,'image');image.setAttribute('href',$('source-image').src);image.setAttribute('width',initial.image.width);image.setAttribute('height',initial.image.height);svg.append(image);
  // Zoom to the parent area with a source-coordinate margin; never alter bbox.
  const [x1,y1,x2,y2]=base.bbox;svg.setAttribute('viewBox',`${Math.max(0,x1-15)} ${Math.max(0,y1-15)} ${x2-x1+30} ${y2-y1+30}`);
  for(let i=0;i<proposal.children.length;i++){const c=proposal.children[i],b=c.bbox;if(!b.every(Number.isFinite))continue;const rect=document.createElementNS(ns,'rect');for(const [k,v] of Object.entries({x:b[0],y:b[1],width:b[2]-b[0],height:b[3]-b[1],fill:'rgba(245,190,60,.10)',stroke:'#147560','stroke-width':2}))rect.setAttribute(k,v);svg.append(rect);const label=document.createElementNS(ns,'text');label.setAttribute('x',b[0]+5);label.setAttribute('y',b[1]+22);label.setAttribute('fill','#0c5c48');label.setAttribute('font-size',20);label.textContent=String(i+1);svg.append(label);}

  if(proposal.method==='manual'){
   const a=dimension();
   for(let i=0;i<proposal.children.length-1;i++){
    const edge=proposal.children[i].bbox[a+2];
    if(!Number.isFinite(edge))continue;
    const line=document.createElementNS(ns,'line');
    const attrs=a===0?{x1:edge,x2:edge,y1,y2}:{x1,x2,y1:edge,y2:edge};
    for(const [key,value] of Object.entries(attrs))line.setAttribute(key,value);
    line.setAttribute('class','split-guide');svg.append(line);
    const hit=line.cloneNode();hit.setAttribute('class','split-hit');hit.dataset.boundary=i;
    hit.style.cursor=a===0?'ew-resize':'ns-resize';svg.append(hit);
   }
  }
 }
 preview.onpointerdown=e=>{
  if(e.button!==0||drag||e.target.dataset.boundary===undefined)return;
  const i=Number(e.target.dataset.boundary),a=dimension();
  const left=proposal.children[i].bbox,right=proposal.children[i+1].bbox;
  if(![...left,...right].every(Number.isFinite))return;
  drag={id:e.pointerId,i,a,before:[left[a+2],right[a]]};
  preview.setPointerCapture(e.pointerId);e.preventDefault();
 };
 function move(e){
  if(!drag||e.pointerId!==drag.id)return;
  const {i,a}=drag,left=proposal.children[i].bbox,right=proposal.children[i+1].bbox;
  const pt=new DOMPoint(e.clientX,e.clientY).matrixTransform(preview.getScreenCTM().inverse());
  const low=Math.ceil(left[a])+1,high=Math.floor(right[a+2])-1;
  if(low>high)return;
  const value=Math.max(low,Math.min(high,Math.round(a===0?pt.x:pt.y)));
  left[a+2]=right[a]=value;drawSvg();
 }
 preview.onpointermove=move;
 preview.onpointerup=e=>{
  if(e.pointerId!==drag?.id)return;
  move(e);drag=null;preview.releasePointerCapture(e.pointerId);draw();
 };
 preview.onlostpointercapture=preview.onpointercancel=e=>{
  if(e.pointerId!==drag?.id)return;
  const {i,a,before}=drag;
  proposal.children[i].bbox[a+2]=before[0];proposal.children[i+1].bbox[a]=before[1];
  drag=null;draw();
 };
 function draw(){
  drawSvg();
  const box=$('split-children');box.replaceChildren();
  for(let i=0;i<proposal.children.length;i++){const c=proposal.children[i],card=document.createElement('section');card.className='split-child';const title=document.createElement('strong');title.textContent=`子区域 ${i+1}`;const text=document.createElement('pre');text.textContent=c.text;card.append(title,text);
   if(proposal.method==='manual'){const coords=document.createElement('div');coords.className='bbox';['x1','y1','x2','y2'].forEach((name,j)=>{const label=document.createElement('label');label.textContent=name;const field=document.createElement('input');field.type='number';field.step='any';field.value=c.bbox[j];field.dataset.child=String(i);field.dataset.coordinate=name;field.oninput=()=>{c.bbox[j]=field.value.trim()===''?NaN:Number(field.value);drawPreviewOnly();};label.append(field);coords.append(label);});const details=document.createElement('details'),summary=document.createElement('summary');summary.textContent='精确坐标';details.append(summary,coords);card.append(details);}box.append(card);}
  $('split-apply').disabled=proposal.children.length<2;$('split-dialog-title').textContent=`拆分预览 · ${proposal.children.length} 个子区域`;
 }
 function drawPreviewOnly(){drawSvg();}
 function rebuildManual(inserted){
  const ends=[0,...cuts,base.text.length],n=ends.length-1,a=dimension();
  const boxes=proposal.children.map(c=>[...c.bbox]);
  if(inserted!==undefined && boxes.length){
   const box=boxes[inserted],next=[...box],mid=(box[a]+box[a+2])/2;
   box[a+2]=next[a]=mid;boxes.splice(inserted+1,0,next);
  }else{
   boxes.length=0;
   for(let i=0;i<n;i++){
    const box=[...base.bbox],span=box[a+2]-box[a];
    box[a]=base.bbox[a]+span*i/n;box[a+2]=base.bbox[a]+span*(i+1)/n;boxes.push(box);
   }
  }
  proposal.children=ends.slice(0,-1).map((v,i)=>({id:prefix+(i+1),text:base.text.slice(v,ends[i+1]),bbox:boxes[i],source_child_index:null}));draw();
 }
 axis.onchange=()=>{if(cuts.length)rebuildManual();};
 $('split-publisher').onclick=()=>open('publisher_merge');$('split-manual').onclick=()=>open('manual');
 $('split-close').onclick=()=>dialog.close();dialog.addEventListener('cancel',e=>{if(actionBusy){e.preventDefault();}});
 $('split-add-cut').onclick=async()=>{const at=$('split-text').selectionStart,t=base.text;if(at<=0||at>=t.length||cuts.includes(at)){$('split-error').textContent='请把光标放在两段文字之间，不能放在开头、末尾或已有分界处。';return;}if(at>0&&/[\uD800-\uDBFF]/.test(t[at-1])&&/[\uDC00-\uDFFF]/.test(t[at])){$('split-error').textContent='不能从一个Unicode字符中间拆开';return;}if(cuts.length>=99)return;cuts.push(at);cuts.sort((a,b)=>a-b);$('split-error').textContent='';rebuildManual(cuts.indexOf(at));};
 $('split-reset-cuts').onclick=()=>{cuts=[];proposal.children=[];draw();};
 $('split-apply').onclick=()=>exclusive(async()=>{
  if(proposal.children.length<2)throw Error('请至少划分为两个区域');
  await flush();const r=data.regions.find(x=>x.id===base.id);if(!sameValue(r,base))throw Error('原区域已变化，请关闭预览并重新拆分');
  const candidate=structuredClone(data);const committed=S.applySplit(candidate,proposal);validate(candidate);data=candidate;changed();updateProgress();await flush();active=data.regions.findIndex(x=>x.id===committed.children[0].id);dialog.close();renderDetail();updateProgress();message('拆分已保存。请逐个核验子区域的文字、框选和结构；原框可从拆分记录恢复。');
 }).catch(error=>{$('split-error').textContent=error.message;if(dirty()){dialog.close();showError(error);renderDetail();updateProgress();}else message(error.message);});
 $('split-toggle').onclick=()=>{const r=data.regions[active],s=selectedSplit(r),pid=s.parent_id;
  exclusive(async()=>{await flush();const current=S.splits(data).find(x=>x.children[0].id===s.children[0].id),enabled=!current.active;S.toggleSplit(data,pid,enabled,current.children[0].id);changed();await flush();active=data.regions.findIndex(x=>x.id===(enabled?current.children[0].id:pid));renderDetail();updateProgress();message(enabled?'已有子框已恢复，请重新核验。':'已恢复原框。可重新选择拆分方式，也可恢复原方案。');}).catch(error=>{if(dirty())showError(error);else message(error.message);renderDetail();updateProgress();});
 };
 $('split-cancel-pending').onclick=()=>exclusive(async()=>{if(sameValue(data.segmentation,acknowledged.packet.segmentation))return;data=structuredClone(acknowledged.packet);active=Math.min(active,data.regions.length-1);changed();await flush();renderDetail();updateProgress();message('未保存的拆分操作已撤销，已保存的文字和框保持。');}).catch(showError);
 globalThis.HTRNoteSplitUI=Object.freeze({refresh});refresh();
})();
