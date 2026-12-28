import {viewport} from './view.js';
const $=id=>document.getElementById(id);
const names={max_gap:'位置差 / mm',max_angle_degrees:'法向夹角 / °',max_curvature_gap:'曲率差 / mm⁻¹',max_curvature_rate_gap:'曲率变化率差 / mm⁻²'};
let seq=0,timer,report,view,project,history=[],at=-1;
const sliders=new Map(),dots=new Map();
const values=()=>Object.fromEntries([...sliders].map(([k,s])=>[k,s.valueAsNumber]));
function place(fn){
  project=fn;
  if(!report)return;
  for(const [key,dot] of dots){
    const [x,y]=project(report.handles[key]);
    dot.style.left=x+'px';dot.style.top=y+'px';
  }
}
function historyState(){ $('undo').disabled=at<1;$('redo').disabled=at>=history.length-1; }
function remember(){
  const state=values();
  if(JSON.stringify(state)===JSON.stringify(history[at]))return;
  history.splice(++at,Infinity,state);historyState();
}
function restore(i){
  at=i;for(const [key,s] of sliders){s.value=history[at][key];s.oninput();}
  historyState();rebuild();
}
async function post(path,body,headers={}){
  const res=await fetch('/panel/'+path,{method:'POST',headers:{'Content-Type':'application/json',...headers},body:JSON.stringify(body)});
  if(!res.ok)throw Error((await res.json()).error);
  return res;
}
function rebuild(){
  clearTimeout(timer);const ticket=++seq;
  $('export').disabled=true;$('result').textContent='求解中';$('panelChecks').replaceChildren();$('quality').replaceChildren();$('revision').textContent='更新中';$('status').textContent='正在联合求解…';
  timer=setTimeout(async()=>{
    try{
      const data=await (await post('run',values())).json();if(ticket!==seq)return;
      report=data;view.load(data);view.show({part:'panel',obstacles:[],origin:[0,0,0],axis:[1,0,0],kind:'slide'},0);
      $('result').textContent=data.ok?'通过':'未通过';$('result').className=data.ok?'good':'bad';
      $('revision').textContent='REV / '+data.revision;
      $('status').textContent=`面积 ${data.parts.panel.area.toFixed(2)} mm² · 控制点最大位移 ${data.bound_mm.toFixed(3)} mm`;
      for(const check of data.checks){
        const row=document.createElement('p'), text=document.createElement('b');row.textContent=names[check.metric];
        text.textContent=check.actual.toExponential(3)+' ≤ '+check.limit.toExponential(0);text.className=check.ok?'':'bad';row.append(text);$('panelChecks').append(row);
      }
      const quality=data.quality, labels={'surface.control_net_undulation':'控制网波动','surface.curvature_oscillation':'曲率振荡'};
      const description=document.createElement('p');
      description.textContent=quality.ok?`自交及奇异点检查通过 · ${quality.warnings.length} 条警告`:'曲面质量检查未通过';
      $('quality').append(description);
      for(const issue of [...quality.errors,...quality.warnings]){
        const p=document.createElement('p');p.className='bad';
        p.textContent=(labels[issue.code]||issue.code)+' · '+issue.message;
        $('quality').append(p);
      }
      $('export').disabled=!data.ok;
    }catch(e){if(ticket===seq){$('status').textContent=e.message;$('result').textContent='失败';}}
  },100);
}
function handle(key,s,title){
  const b=document.createElement('button');b.className='handle';b.id='pin-'+key;b.textContent=title;b.title='上下拖动或用方向键调整';
  let start;
  b.onpointerdown=e=>{start=[e.clientY,s.valueAsNumber];b.setPointerCapture(e.pointerId);};
  b.onpointermove=e=>{
    if(!start)return;
    s.value=start[1]+Math.round((start[0]-e.clientY)/3)*.5;s.oninput();
    b.style.top=(project(report.handles[key])[1]+e.clientY-start[0])+'px';
  };
  b.onpointerup=b.onpointercancel=()=>{start=null;remember();rebuild();};
  b.onkeydown=e=>{if(['ArrowUp','ArrowDown'].includes(e.key)){e.preventDefault();s.value=s.valueAsNumber+(e.key==='ArrowUp'?.5:-.5);s.oninput();remember();}};
  b.hidden=true;dots.set(key,b);$('stage').append(b);
}
try{
  view=viewport(document.querySelector('canvas'),()=>{},fn=>{place(fn);for(const b of dots.values())b.hidden=!report;});
  const schema=await (await fetch('/panel/schema')).json();
  for(const [key,p] of Object.entries(schema.parameters)){
    const label=document.createElement('label'),s=document.createElement('input');
    s.id='p-'+key;s.type='range';s.min=p.minimum;s.max=p.maximum;s.step=p.step;s.defaultValue=p.default;
    label.htmlFor=s.id;const sync=()=>label.textContent=`${p.label} · ${s.value} ${p.unit}`;
    s.oninput=()=>{sync();rebuild();};s.onchange=remember;sync();sliders.set(key,s);$('controls').append(label,s);
    if(key!=='strength')handle(key,s,p.label.slice(0,2));
  }
  $('home').onclick=view.home;$('undo').onclick=()=>restore(at-1);$('redo').onclick=()=>restore(at+1);
  $('reset').onclick=()=>{for(const s of sliders.values()){s.value=s.defaultValue;s.oninput();}remember();};
  $('rebuild').onclick=rebuild;
  $('stripes').onclick=()=>{const enabled=$('stripes').getAttribute('aria-pressed')!=='true';$('stripes').setAttribute('aria-pressed',String(enabled));view.stripes(enabled);};
  $('export').onclick=async()=>{
    const ticket=seq;$('export').disabled=true;
    try{
      const blob=await (await post('export',report.parameters,{'If-Match':report.revision})).blob();if(ticket!==seq)return;
      const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=`panel-${report.revision}.zip`;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000);
    }catch(e){if(ticket===seq)$('status').textContent=e.message;}finally{if(ticket===seq)$('export').disabled=false;}
  };
  remember();rebuild();
}catch(e){$('status').textContent=e.message;}
