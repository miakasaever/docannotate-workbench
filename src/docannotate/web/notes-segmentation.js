'use strict';
// Note-domain lineage policy. It never writes, certifies text or assigns parents.
(() => {
 const VERSION='note-evaluation-review-1.2';
 function splits(packet){return packet.schema_version===VERSION?packet.segmentation.splits:[];}
 function archivedIds(packet){const ids=new Set();for(const s of splits(packet)){if(s.active)ids.add(s.parent_id);else for(const c of s.children)ids.add(c.id);}return ids;}
 function inactiveIds(packet){return new Set([...HTRNoteDisposition.excludedIds(packet),...archivedIds(packet)]);}
 function expandedOriginals(packet,original,catalog){
  const result=structuredClone(original.regions);
  if(packet.schema_version!==VERSION)return result;
  const record=packet.segmentation;if(!record||Object.keys(record).sort().join(',')!=='schema_version,splits'||record.schema_version!=='note-region-segmentation-1.0'||!Array.isArray(record.splits))throw Error('拆分记录无效');
  let last='';
  for(const s of record.splits){
   if(Object.keys(s).sort().join(',')!=='active,children,method,parent_id,parent_text'||s.parent_id<last||typeof s.active!=='boolean'||!['publisher_merge','manual'].includes(s.method)||!Array.isArray(s.children)||s.children.length<2||s.children.length>100)throw Error('拆分记录无效');
   last=s.parent_id;const p=original.regions.find(r=>r.id===s.parent_id);if(!p)throw Error('只允许拆分原始区域');
   if(s.method==='publisher_merge'&&(!HTRReviewCore.sameValue(s.children.map((c,i)=>({...c,id:catalog[s.parent_id]?.[i]?.id})),catalog[s.parent_id])||s.parent_text!==p.source_text))throw Error('原始子框与来源不匹配');
   if(s.method==='manual'&&(s.children.some(c=>c.source_child_index!==null||typeof c.text!=='string'||!c.text.length)||s.children.map(c=>c.text).join('')!==s.parent_text))throw Error('人工拆分必须完整保留原文字和空白');
   for(const c of s.children){if(Object.keys(c).sort().join(',')!=='bbox,id,source_child_index,text')throw Error('子区域字段无效');result.push(seedRegion(p,c,original.image,s.method));}
  }
  return result;
 }
 function seedRegion(p,c,image,method){const [x1,y1,x2,y2]=c.bbox;return {...structuredClone(p),id:c.id,bbox:structuredClone(c.bbox),normalized_bbox:[x1/image.width,y1/image.height,x2/image.width,y2/image.height],poly:[x1,y1,x2,y1,x2,y2,x1,y2],text:c.text,source_text:method==='publisher_merge'?c.text:null,source_text_field:method==='publisher_merge'?'text':null,text_provenance:'user_supplied_unverified',role:'unknown',parent_id:null,parent_status:'user_explicit_unresolved',level:null,structure_provenance:'user_supplied_unverified',subunits:[],notes:'',original_emphasis:null,suggested_emphasis:null,review:{text_confirmed:false,bbox_confirmed:false,structure_confirmed:false,known_empty_confirmed:false}};}
 function applySplit(packet,definition){
  const p=packet.regions.find(r=>r.id===definition.parent_id);
  if(inactiveIds(packet).has(p.id))throw Error('请先恢复该区域');
  if(packet.regions.some(r=>!inactiveIds(packet).has(r.id)&&r.parent_id===p.id))throw Error('该框仍有层级子项，请先调整它们的父级');
  packet.schema_version=VERSION;packet.dispositions||={schema_version:'note-region-dispositions-1.0',regions:[]};packet.segmentation||={schema_version:'note-region-segmentation-1.0',splits:[]};
  const history=splits(packet).filter(s=>s.parent_id===p.id);
  if(history.some(s=>s.active))throw Error('请先撤销当前拆分');
  const s=structuredClone(definition);s.active=true;
  if(history.length)for(const child of s.children)child.id+='-v'+(history.length+1);
  packet.segmentation.splits.push(s);packet.segmentation.splits.sort((a,b)=>a.parent_id<b.parent_id?-1:a.parent_id>b.parent_id?1:0);
  const ordered=packet.regions.slice().sort((a,b)=>a.reading_order-b.reading_order),at=ordered.findIndex(r=>r.id===p.id);
  ordered.splice(at+1,0,...s.children.map(c=>seedRegion(p,c,packet.image,s.method)));
  for(let i=0;i<ordered.length;i++){const r=ordered[i];if(r.reading_order!==i)r.review.structure_confirmed=false;r.reading_order=i;}packet.regions=ordered;return s;
 }
 function toggleSplit(packet,pid,enabled,childId){
  const s=splits(packet).find(x=>x.parent_id===pid&&(!childId||x.children[0].id===childId));if(!s||s.active===enabled)throw Error('拆分状态已变化');
  const leaving=new Set(enabled?[pid]:s.children.map(c=>c.id));
  if(packet.regions.some(r=>!inactiveIds(packet).has(r.id)&&!leaving.has(r.id)&&leaving.has(r.parent_id)))throw Error('待归档区域仍有层级子项，请先调整它们的父级');
  if(enabled&&HTRNoteDisposition.excludedIds(packet).has(pid))throw Error('请先恢复空白框');
  if(enabled&&splits(packet).some(x=>x.parent_id===pid&&x.active))throw Error('请先撤销当前拆分');
  s.active=enabled;const entering=new Set(enabled?s.children.map(c=>c.id):[pid]);
  for(const r of packet.regions)if(entering.has(r.id)){r.review.text_confirmed=false;r.review.bbox_confirmed=false;r.review.structure_confirmed=false;}
 }
 globalThis.HTRNoteSegmentation=Object.freeze({VERSION,splits,archivedIds,inactiveIds,expandedOriginals,seedRegion,applySplit,toggleSplit});
})();
