'use strict';
// Versioned note-domain policy, separate from the generic snapshot saver.
(() => {
 const VERSION='note-evaluation-review-1.1',LEGACY='note-evaluation-draft-1.0';
 function excludedIds(packet){
  if(packet.schema_version===LEGACY){if('dispositions' in packet)throw Error('旧版文件不能携带删除标记');return new Set();}
  if(![VERSION,'note-evaluation-review-1.2'].includes(packet.schema_version))throw Error('不支持的核验版本');
  const view=packet.dispositions,known=new Set(packet.regions.map(r=>r.id));
  if(!view||Object.keys(view).sort().join(',')!=='regions,schema_version'||view.schema_version!=='note-region-dispositions-1.0'||!Array.isArray(view.regions))throw Error('空白框标记无效');
  const ids=[];
  for(const d of view.regions){
   if(Object.keys(d).sort().join(',')!=='confirmed,kind,region_id'||d.kind!=='excluded_blank'||d.confirmed!==true||!known.has(d.region_id))throw Error('空白框必须明确确认并绑定本页区域');
   ids.push(d.region_id);
  }
  if(ids.some((id,i)=>i>0&&ids[i-1]>=id))throw Error('空白框标记必须唯一且稳定排序');
  return new Set(ids);
 }
 function activeRegions(packet){const ids=globalThis.HTRNoteSegmentation?HTRNoteSegmentation.inactiveIds(packet):excludedIds(packet);return packet.regions.filter(r=>!ids.has(r.id));}
 function setExcluded(packet,id,excluded){
  const ids=excludedIds(packet);if(!packet.regions.some(r=>r.id===id))throw Error('区域不存在');
  if(excluded)ids.add(id);else ids.delete(id);
  if(packet.schema_version!=='note-evaluation-review-1.2')packet.schema_version=VERSION;packet.dispositions={schema_version:'note-region-dispositions-1.0',regions:[...ids].sort().map(region_id=>({region_id,kind:'excluded_blank',confirmed:true}))};
 }
 globalThis.HTRNoteDisposition=Object.freeze({VERSION,LEGACY,excludedIds,activeRegions,setExcluded});
})();
