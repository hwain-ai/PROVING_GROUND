
'use strict';
const $=id=>document.getElementById(id);
const data=JSON.parse($('dataset').textContent), rec=data.records;
const el=(tag,cl,text)=>{const x=document.createElement(tag);if(cl)x.className=cl;if(text!=null)x.textContent=text;return x};
const fmt=(val,d=2)=>val.toLocaleString('ko-KR',{maximumFractionDigits:d});
const dots=(value,n)=>{const i=el('i',n);i.style.left=value+'%';return i};
const levels={example:'예시',max:'Max',xhigh:'XHigh',ultra:'Ultra',medium:'Medium',high:'High',low:'Low'};
const names={'offline-example':'미리 만든 답안','gpt-6.3-astra':'GPT-6.3 Astra','gpt-6-astra':'GPT-6 Astra','gemini-4-neon-xhigh':'Gemini 4 Neon','claude-opus-5-6':'Claude Opus 5.6','claude-opus-5-5':'Claude Opus 5.5','demo-only':'병렬 작업 예시'};
const name=r=>names[r.model]||r.model;
const level=r=>levels[r.level]||r.level;
const key=r=>JSON.stringify([r.model,r.level,r.version,r.provider]);
const suiteKey=r=>(r.demo?'draft:':'record:')+r.suite;
const label=r=>r.date?r.date.slice(0,10).replaceAll('-','. '):'시점 미기록';
const routes=()=>location.hash==='#history'?'history':'compare';
const metrics={all:'전체',time:'소요 시간',score:'정확성',tokens:'토큰',bill:'비용'};
let metric='all';
let focus=null;
let lastSuite=null;
const path={
time:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2',
score:'M21.4 9a10 10 0 1 1-5-6M8 11l4 4 9-11',
tokens:'M2 7l10-5 10 5-10 5L2 7zm0 5 10 5 10-5M2 17l10 5 10-5',
bill:'M2 6h20v13H2zM2 10h20M6 15h3',
info:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 11v6M12 7v.1'
};
function icon(id,size=19){
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
 svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('width',size);svg.setAttribute('height',size);svg.setAttribute('aria-hidden','true');
 const line=document.createElementNS(svg.namespaceURI,'path');
 for(const [k,v] of Object.entries({d:path[id],stroke:'currentColor',fill:'none','stroke-linecap':'round','stroke-linejoin':'round','stroke-width':1.7}))line.setAttribute(k,v);
 svg.append(line);return svg;
}
function mark(provider){
 const holder=el('span','mark');
 const shape=document.createElementNS('http://www.w3.org/2000/svg','svg');
 shape.setAttribute('viewBox','0 0 24 24');shape.setAttribute('width','22');shape.setAttribute('height','22');shape.setAttribute('aria-hidden','true');
 const stroke=(d,color,width,angle=0,fill='none')=>{
  const p=document.createElementNS(shape.namespaceURI,'path');
  for(const [k,v] of Object.entries({d,fill,stroke:color,'stroke-linecap':'round','stroke-linejoin':'round','stroke-width':width,transform:`rotate(${angle} 12 12)`}))p.setAttribute(k,v);
  shape.append(p);
 };
 if(provider==='gemini'){stroke('M12 0 Q13.5 10.5 24 12 Q13.5 13.5 12 24 Q10.5 13.5 0 12 Q10.5 10.5 12 0Z','#366af3',0,0,'#4472fa');stroke('M12 0 Q13.5 10.5 24 12 Q13.5 13.5 12 24 Q18 10 12 0Z','none',0,90,'#8668f9')}
 else if(provider==='claude'){for(let i=0;i<12;i++)stroke('M12 12 L12 2.5','#d66e46',2.65,30*i+11)}
 else {for(let i=0;i<6;i++)stroke('M12 8V3 Q17 0 20 6 L20 11 L15.5 13.5','#1d2028',1.45,i*60)}
 holder.append(shape);return holder;
}
function modelBlock(r,info){
 const div=el('div','model'),txt=el('div'),title=el('strong','',name(r));
 title.append(el('span','badge',level(r)));txt.append(title,el('small','',info));div.append(mark(r.provider),txt);return div;
}
function choose(id,entries,defaultValue){
 const x=$(id);x.replaceChildren(...entries.map(([v,t])=>new Option(t,v)));
 if(entries.some(([v])=>v===defaultValue))x.value=defaultValue;
}
function setSuite(){
 const items=rec.filter(r=>$('suite').value==='*'||suiteKey(r)===$('suite').value);
 choose('model',[['*','모든 모델'],...new Map(items.map(r=>[key(r),name(r)+' · '+level(r)+' · '+r.version])).entries()]);
 choose('dates',[['latest','모델별 최신'],['*','모든 기록'],...[...new Set(items.filter(r=>r.date).map(r=>r.date.slice(0,10)))].sort().reverse().map(d=>[d,d])]);
 focus=null;
}
function visible(){
 let list=rec.filter(r=>($('suite').value==='*'||suiteKey(r)===$('suite').value)&&($('model').value==='*'||key(r)===$('model').value));
 if(focus)return [focus];
 const date=$('dates').value;
 if(date==='latest'&&routes()!=='history'){
   const latest=new Map();
   for(const r of list)if(!latest.has(key(r))||latest.get(key(r)).date<r.date)latest.set(key(r),r);
   list=[...latest.values()];
 }else if(date!=='*'&&date!=='latest')list=list.filter(r=>r.date.startsWith(date));
 return list;
}
function cash(r,u){return r.bill?.unit===u?r.bill.value:null}
const value=(arm,m,u)=>m==='bill'?cash(arm,u):arm[m];
function display(x,m,u){
 if(x==null)return '미확인';
 return m==='time'?fmt(x,x<1?3:2)+'초':m==='score'?fmt(x,1)+'%':m==='equivalent'?'$'+fmt(x,6):m==='bill'?fmt(x,8)+' '+u:fmt(x,1);
}
function delta(a,b,m,u){
 if(a==null||b==null)return ['—',''];
 const diff=b-a;
 if(!diff)return ['동일',''];
 const sign=diff>0?'+':'−';
 let d=m==='score'?fmt(Math.abs(diff),1)+'%p':a?fmt(100*Math.abs(diff)/Math.abs(a),1)+'%':display(Math.abs(diff),m,u);
 return [sign+d,m==='tokens'?'':(m==='score'?diff>0:diff<0)?'pos':'neg'];
}
function cell(arm,m,u,label,cl,row){
 const x=value(arm,m,u),item=el('div','num '+cl+(x==null?' unknown':''),display(x,m,u));
 item.dataset.label=label;
 if(m==='score'&&arm.total){
  const text=arm.passed+' / '+arm.total;
  if(arm.checks&&row.criteria.length){
    const link=action(text,()=>checklist([row],cl==='test'?'test':'base'),'score-link');
    link.setAttribute('aria-label',name(row)+' '+label+' 검사 상세 '+text);item.append(link);
  }else item.append(el('small','',text));
 }
 if(m==='bill'&&arm.bill)item.title=arm.bill.exact+' '+arm.bill.unit;
 return item;
}
function ceiling(value){
 const step=10**Math.floor(Math.log10(value||1));
 return [1,1.2,1.5,2,2.5,3,4,5,6,8,10].map(s=>step*s).find(x=>x>=value)||value;
}
function chart(rows,m,u){
 const labels=rows[0].labels,unit=m==='bill'?u:'';
 const article=el('article','metric'),top=el('div','flex'),head=el('h2');
 const exact=rows.some(r=>r.base.checks||r.test.checks);
 const lower=m==='score'?'높을수록 좋음 ↑':m==='time'?'짧을수록 좋음 ↓':['bill','equivalent'].includes(m)?'낮을수록 저렴 ↓':'입력 + 출력';
 const title=m==='equivalent'?'평균 API 환산액':m==='tokens'?'토큰 사용량':m==='bill'?'실청구액':metrics[m];
 head.append(icon(m==='equivalent'?'bill':m),el('span','',title+(unit?' · '+unit:'')),el('span','better',lower));
 const guide=el('button','help','측정 기준');guide.append(icon('info',15));guide.onclick=method;
 top.append(head,guide);article.append(top);
 const nums=rows.flatMap(r=>[value(r.base,m,u),value(r.test,m,u)]).filter(x=>x!=null);
 let note={
  time:'한 번 답을 마칠 때까지 기다린 평균 시간입니다. 외부 채점 시간은 제외했습니다.',
  score:exact?'제출한 코드가 통과한 검사 비율입니다. 두 점이 겹치면 결과가 같습니다.':'완료 조건을 모두 충족한 과제의 비율입니다. 미확인과 직접 평가는 제외합니다.',
  tokens:'토큰은 모델이 글을 나눠 읽고 쓰는 단위입니다. 한 번에 읽고 쓴 양의 평균이며, 모델마다 세는 방식이 다릅니다.',
  equivalent:'기록한 토큰을 '+data.price_date+' 표준 API 요금으로 계산한 작업 한 번의 평균입니다. 구독 청구액과 다릅니다. 가정과 모델별 단가는 측정 기준에서 확인하세요.',
  bill:nums.length?'공급자 내역에서 해당 조건만 확인할 수 있는 사용료 합계입니다.':'작업별 청구 자료가 없어 금액을 표시할 수 없습니다. 미확인은 0원과 다릅니다.'
 }[m];
 if(m==='score'&&!nums.length&&rows.some(r=>r.taskCount)){
  note='직접 평가하는 과제입니다. 이름을 가린 두 결과물을 읽고 더 나은 쪽과 이유를 기록하세요.';
 }
 article.append(el('p','',note));
 if(m==='score'&&rows[0].context.limit)article.append(el('p','caveat',rows[0].context.limit));
 if(m==='score'&&rows[0].criteria.length)article.append(action('검사별 입력과 정답 보기 →',()=>checklist(rows),'help criteria-link'));
 const min=m==='bill'?Math.min(0,...nums):0, max=m==='score'?100:ceiling(Math.max(0,...nums));
 const pos=x=>(x-min)/(max-min||1)*100;
 const line=el('div','line labels'),axis=el('div','scale');
 for(let j=0;j<=4;j++){
  const x=min+(max-min)*j/4;
  const str=fmt(x,x&&Math.abs(x)<0.01?7:3)+(m==='score'?'%':m==='time'?'s':'');
  const tick=dots(j*25,'label');tick.textContent=str;axis.append(tick);
 }
 const first=el('span','pair');first.append(el('i','dot'),labels[0]);
 const second=el('span','pair test');second.append(el('i','dot test'),labels[1]);
 line.append(el('span','','모델 · 추론 단계'),nums.length?axis:el('span'),first,second,el('span','','변화'));
 article.append(line);
 const duplicates=rows.some((r,i)=>rows.some((q,j)=>j!==i&&key(q)===key(r)));
 for(const row of rows){
  const base=value(row.base,m,u),test=value(row.test,m,u);
  const line=el('div','line data'),plot=el('div','plot'),both=base!=null&&test!=null;
  const info=(duplicates?label(row)+' '+row.date.slice(11,16)+' · ':'')+row.version+(row.complete?'':' · 일부 기록');
  line.append(modelBlock(row,info));
  if(nums.length)for(let j=0;j<=4;j++)plot.append(dots(j*25,'tick'));
  if(!nums.length)plot.append(el('span','unknown',m==='score'&&row.taskCount?'직접 평가':m==='bill'?'청구 기록 없음':'비교 수치 없음'));
  if(both){
   const bar=dots(pos(Math.min(base,test)),'span');
   bar.style.width=Math.abs(pos(base)-pos(test))+'%';plot.append(bar);
  }
  const offset=both&&base!==test&&Math.abs(pos(base)-pos(test))<5?' near':'';
  [base,test].forEach((x,index)=>{
    if(x==null)return;
    const marker=dots(pos(x),'dot'+(index?' test':'')+(both&&base===test?' same':'')+offset);
    marker.title=labels[index]+' · '+display(x,m,u);
    plot.append(marker);
  });
  const [val,tone]=delta(base,test,m,u), d=el('span','delta '+tone,val);
  d.dataset.label='변화';
  line.append(plot,cell(row.base,m,u,labels[0],'',row),cell(row.test,m,u,labels[1],'test',row),d);
  article.append(line);
 }
 if(m==='time'&&rows.some(r=>r.pairCount<r.taskCount&&(r.base.total||r.test.total))){
  const success=rows.filter(r=>r.pairCount>0).map(r=>`${name(r)} ${r.pairCount}쌍 ${display(r.base.matched,m)} → ${display(r.test.matched,m)}`);
  article.append(el('div','note','실패와 시간 초과도 대기시간에 포함됩니다. 양쪽 모두 통과한 작업만 비교하면 '+(success.length?success.join(' · '):'비교 가능한 쌍이 없습니다.')));
 }
 return article;
}


function action(label,fn,style='btn'){
 const btn=el('button',style,label);btn.type='button';btn.onclick=fn;return btn;
}
function checklist(rows,arm){
 const r=rows[0], list=r.criteria;
 const body=modal(`코드로 확인한 ${list.length}가지`);
 const trials=rows.flatMap(s=>arm?s[arm].trials:[...s.base.trials,...s.test.trials]);
 if(arm)body.append(el('h3','',name(r)+' · '+level(r)+' · '+r.labels[arm==='test'?1:0]));
 body.append(el('p','',r.context.grading),el('p','',r.context.limit));
 if(r.context.example)body.append(el('p','sample-line',r.context.example));
 const cards=el('ol','criteria');
 for(const [i,c] of list.entries()){
  const card=el('li','case');
  const seen=trials.filter(t=>t.included&&t.checked.includes(c.name));
  const passed=seen.filter(t=>!t.failed.includes(c.name)).length;
  const top=el('div','flex');
  top.append(el('strong','',`${i+1}. ${c.question}`));
  top.append(el('span','result-tag'+(seen.length!==passed?' warn':''),seen.length?`답안 ${seen.length}개 중 ${passed}개 통과`:'결과 미기록'));
  card.append(top);
  for(const [title,value] of [['입력',c.input],['정답',c.expected]]){
   const line=el('div','case-line');
   line.append(el('b','',title),el('span','',value));card.append(line);
  }
  cards.append(card);
 }
 body.append(cards);
}
function brief(rows){
 const r=rows[0],c=r.context,box=el('section','panel brief');
 const title=el('div','flex');
 title.append(el('h2','',r.phase==='skill'?'어떤 스킬을 비교했나요?':'무엇을 바꿔서 비교했나요?'));
 const links=el('div','actions');
 if(c.question)links.append(action('문제 원문',()=>modal('두 조건에 공통으로 준 문제').append(el('p','original',c.question))));
 if(r.criteria.length)links.append(action(`검사 ${r.criteria.length}개 보기`,()=>checklist(rows),'btn primary'));
 title.append(links);box.append(title);
 if(c.task)box.append(el('p','subject',c.task));
 const sides=el('div','conditions');
 for(const [index,desc] of [c.baseline,c.change].entries()){
   const panel=el('div','side');
   const badge=el('strong','pair');badge.append(el('i','dot'+(index?' test':'')),el('span','',r.labels[index]));
   panel.append(badge);
   if(desc)panel.append(el('p','',desc));
   if(index===1&&r.rule&&r.phase!=='skill')panel.append(el('blockquote','rule',r.rule));
   if(index===0&&c.example)panel.append(el('p','example',c.example));
   sides.append(panel);
 }
 box.append(sides);
 if(r.phase==='skill'&&r.rule){const common=el('details');common.append(el('summary','','양쪽에 공통으로 사용한 지침'),el('blockquote','rule',r.rule));box.append(common)}
 if(c.meaning)box.append(el('p','meaning','쉽게 말해, '+c.meaning));
 if(c.source)box.append(el('p','source',c.source));
 if(c.environment)box.append(el('p','environment',c.environment));
 if(c.grading)box.append(el('p','grading',c.grading));
 if(!r.criteria.length&&r.checks.length){
   const info=el('details');info.append(el('summary','',`검사 ${r.checks.length}개 보기`),el('p','',r.checks.join(' · ')));box.append(info);
 }
 return box;
}

function modal(title){
 const body=$('dialog-content');body.replaceChildren();$('dialog-title').textContent=title;
 if(!$('dialog').open)$('dialog').showModal();$('dialog').scrollTop=0;return body;
}
function method(){
 const rows=visible(),r=rows[0]||rec[0];if(!r)return;
 const body=modal('실험 조건과 읽는 법');
 body.append(el('h3','',r.title),el('p','',r.hint||'같은 과제에서 한 조건만 바꾸고 순서를 교대합니다.'));
 if(r.context.task)body.append(el('p','',r.context.task));
 if(r.context.source)body.append(el('p','',r.context.source));
 if(r.rule)body.append(el('h3','',r.phase==='skill'?'양쪽에 공통으로 사용한 지침':'비교 조건의 지침 원문'),el('blockquote','rule',r.rule));
 if(r.context.evidence)body.append(el('p','',r.context.evidence));
 if(r.context.grading)body.append(el('p','',r.context.grading));
 if(r.criteria.length)body.append(action('검사별 입력과 정답 보기 →',()=>checklist(rows),'help criteria-link'));
 for(const s of rows)if(s.note)body.append(el('h3','',name(s)+' · '+level(s)),el('p','',s.note));
 if(!r.criteria.length&&r.checks.length)body.append(el('h3','','채점 항목'),el('p','',r.checks.join('  ·  ')));
 body.append(el('h3','','비교 기준'),el('p','','회차별로 기록한 대기시간의 평균을 표시합니다. 실제 완료 시간에는 통합과 보조 작업 대기가 포함되며, 동시에 일한 시간은 더하지 않습니다. 실험 준비나 외부 채점은 별도입니다.'));
 body.append(el('p','','정확성 차이는 퍼센트포인트(%p)로 표시합니다. 시간과 토큰은 기본값에 비해 몇 퍼센트 변했는지 보여 줍니다. 토큰은 모델이 글을 처리하는 단위이며 모델마다 세는 방식이 다릅니다.'));
 if(rows.some(s=>s.rate)){
  body.append(el('h3','','환산에 사용한 단가 · '+data.price_date),el('p','','100만 토큰당 미국 달러로 계산합니다. 같은 단가표를 모든 시점에 적용합니다. 입력에서 재사용·저장분을 빼고 각각 한 번만 더합니다. 추론량은 출력에 포함됩니다.'));
  for(const [model,rate] of new Map(rows.filter(s=>s.rate).map(s=>[name(s),s.rate])))body.append(el('p','',model+' · '+rate));
  body.append(el('p','','단가표에 없는 모델이나 불완전한 기록은 환산하지 않습니다. 할인, 세금, 실제 구독료는 계산에 넣지 않습니다.'));
 }
 body.append(el('p','','실청구액은 공급자 사용료 내역에서 해당 조건의 금액을 확인했을 때만 표시합니다. 월 구독료나 도구가 계산한 예상 가격을 임의로 나누지 않습니다.'));
}
function table(headers,rows){
 const sc=el('div','scroll'),t=el('table'),head=el('thead'),body=el('tbody');
 function tr(tag,values){const x=el('tr');for(const s of values)x.append(el(tag,'',s));return x}
 head.append(tr('th',headers));for(const row of rows)body.append(tr('td',row));
 t.append(head,body);sc.append(t);return sc;
}
function breakdown(row){
 const details=el('details'),s=el('summary','',`${name(row)} · ${level(row)}　${label(row)} ${row.date.slice(11,16)}`);
 details.append(s);
 const values=[];
 for(const [i,arm] of ['base','test'].entries())for(const t of row[arm].trials){
  values.push([row.labels[i],t.task+' #'+t.repeat,t.status+(t.included?'':' · 비교 제외'),display(t.time,'time'),display(t.input),display(t.output),t.agents??'미확인']);
 }
 details.append(table(['조건','과제','결과','시간','입력','출력','작업자'],values));
 if(row.note)details.append(el('p','',row.note));
 for(const [i,arm] of ['base','test'].entries())for(const t of row[arm].trials){
  if(t.failed.length)details.append(el('p','',row.labels[i]+' · 미통과 항목　'+t.failed.join(', ')));
  if(t.estimate!=null)details.append(el('p','',row.labels[i]+` · 도구의 예상 요금 ${fmt(Number(t.estimate),6)} USD (실청구액에서 제외)`));
 }
 return details;
}
function delegation(record){
 const info=record.delegation;
 const box=el('section','panel');
 box.append(el('h2','',name(record)+' · 보조 AI 검증'),el('p','',info.message));
 const data=info.agents.map((a,i)=>[i===0?'본체':'보조 AI '+i,a.level,fmt(a.requests)+'회',fmt(a.input),fmt(a.cached),fmt(a.output),fmt(a.input+a.output)]);
 if(info.verified){
  const total=k=>info.agents.reduce((sum,a)=>sum+a[k],0);
  data.push(['전체','—',fmt(total('requests'))+'회',fmt(total('input')),fmt(total('cached')),fmt(total('output')),fmt(total('input')+total('output'))]);
 }
 box.append(table(['역할','추론','모델 응답','입력','재사용분','출력','토큰 합계'],data));
 box.append(el('p','note','별도 실행 '+display(info.seconds,'time')+' · '+(info.verified?'저장된 본체와 보조 AI의 기록을 대조했습니다.':'연결 또는 종료 기록을 확인 중입니다.')+' 재사용분은 입력에 포함됩니다. 이 결과는 위 지침 비교와 별도로 집계했습니다.'));
 return box;
}
function historyRows(rows){
 const box=el('div','panel');box.append(el('h2','','과거 실험'),el('p','','같은 문제와 조건의 기록을 날짜별로 비교하세요. 모의 자료는 실측과 분리됩니다.'));
 for(const r of [...rows].sort((a,b)=>b.date.localeCompare(a.date))){
  const line=el('div','history-title');
  line.append(modelBlock(r,label(r)+' '+r.date.slice(11,16)+' · '+r.version),el('span','mute',(r.demo?'[예시] ':'')+r.title));
  const time=el('span','pair',`${display(r.base.time,'time')} → ${display(r.test.time,'time')}`);line.append(time);
  const btn=el('button','btn','이 기록 보기');btn.onclick=()=>{lastSuite=suiteKey(r);focus=r;location.hash='compare';paint()};line.append(btn);box.append(line);
 }
 $('work').append(box);
}
function paint(){
 const history=routes()==='history',w=$('work');
 w.replaceChildren();
 const any=$('suite').options[0]?.value==='*';
 if(history&&!any){lastSuite=$('suite').value;choose('suite',[['*','모든 실험'],...suites]);setSuite();$('dates').value='*'}
 if(!history&&any){const keep=focus;choose('suite',[...suites],lastSuite);setSuite();focus=keep}
 const rows=visible();
 [[$('compareBtn'),!history],[$('histBtn'),history]].forEach(([btn,on])=>on?btn.setAttribute('aria-current','page'):btn.removeAttribute('aria-current'));
 $('views').hidden=history;$('sub').hidden=true;$('links').hidden=true;$('kind').hidden=!rows.length;$('save').disabled=!rows.length;
 $('heading').textContent=history?'실험 기록':'모델별 성능 비교';
 if(!rows.length){
  $('meta').textContent=rec.length?'조건에 맞는 기록이 없습니다.':'완료된 작업이 없습니다. 실행 도중 중단된 경우 터미널의 오류 안내를 확인하세요.';
  $('method').disabled=true;return
 }
 $('method').disabled=false;
 const r=rows[0];
 $('kind').className='pill'+(r.demo?' demo':'');
 $('kind').textContent=r.demo?'모의 데이터':'실측';
 const dates=new Set(rows.map(label)),runs=rows.reduce((n,r)=>n+r.base.n+r.test.n,0);
 $('meta').textContent=r.title+(r.date?'　·　'+(dates.size===1?label(r):dates.size+'개 날짜'):'')+'　·　'+runs+(r.demo?'개 예시':'회 실행');
 if(history){
     $('links').hidden=true;
     if($('suite').value==='*'){$('kind').hidden=true;$('method').disabled=true;$('meta').textContent=rows.length+'개 비교 기록 · '+runs+'회 실행'}
     historyRows(rows);return
 }
 $('links').hidden=!rows.some(x=>x.active)||!data.detail;
 const excluded=rows.reduce((n,x)=>n+x.excluded,0);
 if(excluded)w.append(el('div','panel','실행 '+runs+'회 중 '+excluded+'회는 같은 조건으로 비교할 상대가 없거나 실행 기록이 불완전해 평균과 통과율에서 뺐습니다. 아래 실행별 수치에서 확인하세요.'));
 const sub=$('sub');
 if(r.hint||r.demo||focus){
  sub.replaceChildren(icon('info',16),el('span','',(r.demo?'미리 만든 예시입니다. 실제 모델 평가 수치가 아닙니다. ':'')+(r.hint||'')));
  if(focus){const b=el('button','help','전체 비교로 돌아가기');b.onclick=()=>{focus=null;paint()};sub.append(b)}
  sub.hidden=false;
 }
 const hasBrief=r.rule||r.checks.length||Object.keys(r.context).length;
 if(hasBrief)w.append(brief(rows));
 const currencies=[...new Set(rows.flatMap(x=>[x.base.bill?.unit,x.test.bill?.unit]).filter(Boolean))];
 for(const m of Object.keys(metrics).slice(1))if(metric==='all'||metric===m){
  if(m==='bill'&&rows.some(r=>r.base.equivalent!=null||r.test.equivalent!=null))w.append(chart(rows,'equivalent',''));
  if(m==='bill'&&currencies.length)for(const unit of currencies)w.append(chart(rows,m,unit));
  else w.append(chart(rows,m,''));
 }
 if(metric==='all'||metric==='tokens')for(const s of rows)if(s.delegation?.agents?.length)w.append(delegation(s));
 const details=el('div','panel');details.id='readout';
 details.append(el('h3','','실행별 상세 수치'));
 for(const row of rows)details.append(breakdown(row));w.append(details);
}
function exportData(){
 const lines=[['유형','실험','시각(KST)','모델','추론','버전','조건','과제','반복','채점','대기시간(초)','입력','출력','도구 추정액(USD)','표준 API 환산액(USD)','조건별 사용료','통화','정확성 통과','정확성 전체']];
 for(const r of visible())for(const [i,arm] of ['base','test'].entries()){
  const x=r[arm];
  x.trials.forEach((t,index)=>lines.push([r.demo?'예시':'실측',r.title,r.date,r.model,r.level,r.version,r.labels[i],t.task,t.repeat,t.status+(t.included?'':' · 비교 제외'),t.time,t.input,t.output,t.estimate,t.equivalent,index===0?x.bill?.exact:'',index===0?x.bill?.unit:'',index===0?x.passed:'',index===0?x.total:'']));
 }
 const csv=lines.map(a=>a.map(v=>{let s=String(v??'');if(typeof v==='string'&&/^[\s]*[=@+\-]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"'}).join(',')).join('\r\n');
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8'}));a.download='proving-ground.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
function resetFocus(){focus=null;paint()}
$('compareBtn').onclick=()=>{location.hash='compare';resetFocus()};
$('histBtn').onclick=()=>{location.hash='history';$('dates').value='*';resetFocus()};
window.addEventListener('hashchange',()=>{if(routes()==='history')focus=null;paint()});
$('save').onclick=exportData;$('method').onclick=method;$('close').onclick=()=>$('dialog').close();
$('dialog').onclick=e=>{if(e.target===$('dialog')&&(e.clientX<$('dialog').getBoundingClientRect().left||e.clientX>$('dialog').getBoundingClientRect().right))$('dialog').close()};
const suites=new Map();
for(const r of rec){
 const k=suiteKey(r);if(!suites.has(k))suites.set(k,(r.demo?'예시 · ':'')+r.title);
}
for(const [k,t] of Object.entries(metrics)){
 const btn=el('button','',t);btn.dataset.metric=k;btn.setAttribute('aria-pressed',String(k===metric));
 btn.onclick=()=>{metric=k;for(const c of $('views').children)c.setAttribute('aria-pressed',String(c===btn));paint()};
 $('views').append(btn);
}
if(data.detail){
 if(data.design){const link=el('a','','실험 설계와 문제 출처 ↗');link.href='design.html';$('links').append(link);}
 for(const [url,text] of [['quality.html','코드 품질 ↗'],['blind.html','이름 가리고 비교 ↗'],['evidence.html','원본 수치 ↗']]){
  const link=el('a','',text);link.href=url;$('links').append(link);
 }
}
choose('suite',[...suites]);setSuite();
$('suite').onchange=()=>{if($('suite').value!=='*')lastSuite=$('suite').value;setSuite();if(routes()==='history')$('dates').value='*';paint()};$('model').onchange=resetFocus;$('dates').onchange=resetFocus;
paint();
