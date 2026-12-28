import {viewport} from './view.js';
const $=id=>document.getElementById(id);
const status=msg=>{$('status').textContent=msg;};
const fields=new Map();
let report,view,timer,animation,sequence=0;
const current=()=>report.scenarios[$('scenario').selectedIndex];
function stop(){ clearInterval(animation); animation=null; $('play').textContent='播放'; }
function show(i,witness){
  const run=current(), f=witness || run.frames[i], motion=run.spec.motion;
  $('frame').value=i;
  $('position').textContent=(f.time_s===undefined?'':f.time_s.toFixed(3)+' s · ')+
    f.position.toFixed(2)+(motion.kind==='slide'?' mm':'°');
  view.show(motion,f.position);
}
function select(){
  stop();
  const run=current();
  $('frame').max=run.frames.length-1;
  $('engine').textContent=(run.backend.engine==='mujoco' ? `MuJoCo ${run.backend.version} · ${run.backend.proxy} · ${run.backend.verified_steps} 个验收位姿` : '运动学扫描')+
    ` · ${run.frames.length} 帧`;
  $('checks').replaceChildren();
  for(const c of run.checks){
    const b=document.createElement('button');
    b.className=c.ok?'good':'bad';
    b.textContent=`${c.ok?'✓':'×'}  ${c.metric}\n${c.actual.toFixed(4)}  ${c.op}  ${c.limit}\n${c.part}${c.obstacle?' / '+c.obstacle:''} · ${c.solver_step===undefined?'帧 '+(c.frame+1):'步 '+c.solver_step}`;
    b.onclick=()=>{stop();show(c.frame,c);}; $('checks').append(b);
  }
  show(0);
}
async function request(path,values,headers={}){
  const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json',...headers},body:JSON.stringify(values)});
  if(!response.ok)throw Error((await response.json()).error);
  return response;
}
function invalidate(delay=320){
  const ticket=++sequence;
  stop(); clearTimeout(timer);
  for(const id of ['play','frame','export','scenario'])$(id).disabled=true;
  $('result').textContent='待验证'; $('result').className=''; $('checks').replaceChildren();
  $('engine').textContent=''; $('revision').textContent=report?'上次构建 · 未更新':'CAD / mm';
  if(!$('parameters').checkValidity()){status('请检查范围和步长');return;}
  status('正在重建几何并验证…');
  timer=setTimeout(async()=>{
    try{
      const values=Object.fromEntries([...fields].map(([k,v])=>[k,v.valueAsNumber]));
      const data=await (await request('/run',values)).json();
      if(ticket!==sequence)return;
      const index=$('scenario').selectedIndex;
      report=data; view.load(report);
      $('scenario').replaceChildren(...report.scenarios.map(s=>new Option(`${s.ok?'✓':'×'} ${s.spec.name}`)));
      $('scenario').selectedIndex=index>=0 && index<report.scenarios.length?index:0;
      select();
      $('revision').textContent='REV / '+report.revision;
      $('result').textContent=report.ok?'全部通过':'未通过'; $('result').className=report.ok?'good':'bad';
      const failed=report.scenarios.find(s=>!s.ok);
      if(failed){$('scenario').selectedIndex=report.scenarios.indexOf(failed);select();const c=failed.checks.find(c=>!c.ok);show(c.frame,c);}
      status(`${Object.keys(report.parts).length} 个实体 · ${report.scenarios.length} 项试验${report.ok?'':' · 请查看失败项'}`);
      for(const id of ['play','frame','export','scenario'])$(id).disabled=false;
    }catch(e){if(ticket===sequence)status('构建失败：'+e.message);}
  },delay);
}
$('export').onclick=async()=>{
  const ticket=sequence;
  $('export').disabled=true;
  try{
    const res=await request('/export',report.parameters,{'If-Match':report.revision});
    const blob=await res.blob(); if(ticket!==sequence)return;
    const link=document.createElement('a'); link.href=URL.createObjectURL(blob);
    link.download=`cadflow-${report.ok?'pass':'failed'}-${report.revision}.zip`; link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),5000);
  }catch(e){if(ticket===sequence)status('导出失败：'+e.message);}
  finally{if(ticket===sequence)$('export').disabled=false;}
};
$('play').onclick=()=>{
  if(animation){stop();return;}
  if(+$('frame').value===+$('frame').max)show(0);
  $('play').textContent='暂停';
  animation=setInterval(()=>{show(+$('frame').value+1);if($('frame').value===$('frame').max)stop();},65);
};
$('scenario').onchange=select;
$('frame').oninput=()=>{stop();show(+$('frame').value);};
$('rebuild').onclick=()=>invalidate(0);
$('reset').onclick=()=>{$('parameters').reset();invalidate(0);};
$('parameters').onsubmit=e=>{e.preventDefault();invalidate(0);};
try{
  view=viewport(document.querySelector('canvas'),name=>{
    $('part').textContent=name?`${name} · ${report.parts[name].volume.toFixed(2)} mm³ · ${report.parts[name].topology.faces} 个面`:'拖动旋转 · 滚轮缩放 · 点击查看零件';
  });
  $('home').onclick=view.home;
  const schema=await (await fetch('/schema')).json(); $('project').textContent=schema.project;
  for(const [key,p] of Object.entries(schema.parameters)){
    const row=document.createElement('div'), label=document.createElement('label');
    row.className='field';label.textContent=p.label+(p.unit?' / '+p.unit:'');label.htmlFor='p-'+key;
    const input=type=>{
      const el=document.createElement('input'); el.type=type; el.min=p.minimum;el.max=p.maximum;
      el.step=p.step;el.defaultValue=p.default;el.required=true;el.setAttribute('aria-label',p.label+' '+type);return el;
    };
    const number=input('number'), slider=input('range'); number.id=label.htmlFor;fields.set(key,number);
    number.oninput=()=>{if(number.validity.valid)slider.value=number.value;invalidate();};
    slider.oninput=()=>{number.value=slider.value;invalidate();};
    row.append(label,number); $('parameters').append(row,slider);
  }
  invalidate(0);
}catch(e){status(e.message);}
