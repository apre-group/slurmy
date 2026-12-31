'use strict';
const $ = (selector, root=document) => root.querySelector(selector);
const host = document.body.dataset.host;
const csrf = $('meta[name="csrf-token"]')?.content;
const page = document.body.dataset.page;
const params = values => new URLSearchParams({host, ...values}).toString();
const el = (tag, text, cls) => {const node=document.createElement(tag); if(text!==undefined)node.textContent=text; if(cls)node.className=cls; return node;};
const link = (text, href) => {const node=el('a',text); node.href=href; return node;};
// An archived job's page says so, with a way to restore it.
function showArchivedJob(archived){
 let banner=$('#job-archived');
 if(!archived){if(banner)banner.hidden=true;return;}
 if(!banner){
  const anchor=$('#job-attention');if(!anchor)return;
  banner=document.createElement('p');banner.id="job-archived";banner.className="panel job-attention job-archived";
  const restore=document.createElement('button');restore.type='button';restore.className='secondary';restore.textContent='Restore';
  restore.addEventListener('click',async()=>{restore.disabled=true;
   try{await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/restore?`+params({}),{});banner.hidden=true;notice('Restored the job to the Jobs list.');}
   catch(error){notice(error.message);}finally{restore.disabled=false;}});
  banner.append('This job is in the recovery archive: it is hidden from the job lists. ',restore);
  anchor.before(banner);
 }
 banner.hidden=false;
}
// The results tables' sort order is remembered per workflow on this computer: a job opens
// sorted as the workflow's results were last sorted, and its saved web pages start the same way.
let jobViewApplied=false,jobViewChanges={},jobViewTimer=null;
const JOB_VIEW_KEYS={summaryTie:'slurmy-outcome-tiebreak',matrixTie:'slurmy-matrix-tiebreak',matrixSolvers:'slurmy-matrix-columns',matrixProblems:'slurmy-matrix-problem-order'};
function applyJobView(view){
 if(!view||typeof view!=='object'||!Object.keys(view).length)return;
 try{for(const [name,key] of Object.entries(JOB_VIEW_KEYS))if(typeof view[name]==='string')localStorage.setItem(key,view[name]);if(view.summarySort)localStorage.setItem('slurmy-results-sort',JSON.stringify(view.summarySort));}catch{}
 window.applyOutcomeView?.(view);
 window.dispatchEvent(new CustomEvent('slurmy-job-view',{detail:view}));
}
window.saveJobView=changes=>{
 const job=document.body.dataset.job;if(!job)return;
 Object.assign(jobViewChanges,changes);clearTimeout(jobViewTimer);
 jobViewTimer=setTimeout(()=>{const body=jobViewChanges;jobViewChanges={};api(`/api/jobs/${encodeURIComponent(job)}/view?`+params({}),body).catch(()=>{});},400);
};
async function api(path, data) {
  const response = await fetch(path, data === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(data)});
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || `Request failed (${response.status})`);
  return value;
}
function notice(text){const node=$('#notice');node.textContent=text;node.hidden=false;setTimeout(()=>node.hidden=true,6500);}
function duration(value){if(value==null)return '—';if(value===0)return '0 s';if(value<1)return `${(value*1000).toFixed(value<.01?1:0)} ms`;if(value<60)return `${value.toFixed(2)} s`;if(value<3600)return `${Math.floor(value/60)}m ${(value%60).toFixed(0)}s`;return `${Math.floor(value/3600)}h ${Math.floor(value%3600/60)}m`;}
function memory(value){if(value==null)return '—';let i=0;const units=['B','KiB','MiB','GiB','TiB'];while(value>=1024&&i<units.length-1){value/=1024;i++;}return `${value.toFixed(i===0?0:1)} ${units[i]}`;}
const outcomeColors={'not finished':'#87938f','theorem':'#278866','unsatisfiable':'#4479b5','satisfiable':'#9367ac','countersatisfiable':'#219a98','counter satisfiable':'#219a98','timeout':'#e7b251','time limit':'#ca842c','memory limit':'#bb684a','resourceout':'#9f5241','resource out':'#9f5241','error':'#bb555b','solver error':'#bb555b'};
const szsCatalog=Object.assign(Object.create(null),JSON.parse(document.querySelector('#szs-catalog')?.textContent||'{}'));
for(const [alias,info] of Object.entries(szsCatalog))outcomeColors[alias.toLowerCase()]=outcomeColors[info.name.toLowerCase()]||({'solver-error':'#bb555b','time-limit':'#e7b251','memory-limit':'#bb684a','resource-limit':'#9f5241'}[info.category]||(info.ontology==='Success'?'#278866':'#b58d48'));
// Unfinished pairs (the outcome "Not finished") are shown as the SZS status InProgress (INP);
// a single pair's own state (queued, pending, running) is shown as it is.
function szsLabel(value){if(value==='Not finished')value='InProgress';const parts=value.match(/^Assumed\(([^,]+),([^()]+)\)$/);const info=szsCatalog[parts?'Assumed':value];if(!info||(!parts&&info.name!==value))return value;const code=parts?`ASS(${parts.slice(1).map(name=>szsCatalog[name]?.code||name).join(',')})`:info.code;return `${parts?value:info.name} (${code})`;}
function szsCode(value){if(value==='Not finished')value='InProgress';const parts=value.match(/^Assumed\(([^,]+),([^()]+)\)$/);return parts?`ASS(${parts.slice(1).map(name=>szsCatalog[name]?.code||name).join(',')})`:(szsCatalog[value]?.code||value);}

const otherOutcomeColors=['#6d70b7','#a66b8b','#628b51','#ac7650','#568d9c','#a5a047'];
let selectedOutcomes=[];
// Solvers chosen in the Solver Results Summary table; they limit the Solver-Problem Pairs table's columns.
let selectedSolvers=[];
// A count chosen in the Solutions and Following Solvers table: {solver, by, outcome, text}, or null. The
// Solver-Problem Pairs table then shows the problems counted there, for the solver and the one that follows it.
let selectedFollowing=null;
function sameFollowing(item){return Boolean(selectedFollowing)&&selectedFollowing.solver===item.solver&&selectedFollowing.by===item.by&&selectedFollowing.outcome?.label===item.outcome?.label&&selectedFollowing.outcome?.source===item.outcome?.source;}
function chooseFollowing(item){
 const chosen=!sameFollowing(item);selectedFollowing=chosen?item:null;selectedSolvers=chosen?[item.solver,...(item.by?[item.by]:[])]:[];
 selectedOutcomes=[];taskPage=0;syncTableUrl(true);updateOutcomeFilter();renderOutcomes(jobData?.outcomes);window.rerenderOutcomeTables?.();refresh();window.showPairsMatrixSelection?.(chosen);
}
// Any other choice of solvers or statuses replaces it.
function dropFollowing(){if(!selectedFollowing)return;selectedFollowing=null;selectedSolvers=[];window.rerenderOutcomeTables?.();}
function isSolverSelected(name){return selectedSolvers.includes(name);}
function chooseSolver(name){dropFollowing();selectedSolvers=isSolverSelected(name)?selectedSolvers.filter(item=>item!==name):[...selectedSolvers,name];window.rerenderOutcomeTables?.();window.showPairsMatrixSelection?.(selectedSolvers.length>0);}
const outcomeSelected=item=>selectedOutcomes.some(selected=>selected.label===item.label&&selected.source===item.source);
const outcomeSelectionKey=()=>JSON.stringify(selectedOutcomes);
function updateOutcomeFilter(){
 const panel=$('#outcome-filter');if(!panel)return;
 panel.hidden=selectedOutcomes.length===0;
 text('#outcome-filter-label',`Selected statuses: ${selectedOutcomes.map(item=>outcomeName(item)+(item.source?` (${outcomeSource(item.source)})`:'' )).join(', ')}`);
}
function chooseOutcome(item){
 dropFollowing();
 selectedOutcomes=outcomeSelected(item)?selectedOutcomes.filter(selected=>selected.label!==item.label||selected.source!==item.source):[...selectedOutcomes,{label:item.label,source:item.source}];
 taskPage=0;syncTableUrl(true);updateOutcomeFilter();renderOutcomes(jobData?.outcomes);refresh();
 window.showPairsMatrixSelection?.(true);
}
function clearOutcomeSelection(){selectedFollowing=null;selectedSolvers=[];window.rerenderOutcomeTables?.();selectedOutcomes=[];taskPage=0;syncTableUrl(true);updateOutcomeFilter();renderOutcomes(jobData?.outcomes);refresh();window.showPairsMatrixSelection?.(false);}
$('#clear-outcome-filter')?.addEventListener('click',clearOutcomeSelection);
// The exact-counts tables say "limiter"; use the same short source name everywhere.
function outcomeSource(source){return source==='resource limiter'?'limiter':source;}
// Limits found by the limiter are shown under their SZS names, as in the Solver Results tables.
function outcomeName(item){return szsLabel(item.source==='resource limiter'?({'Time limit':'Timeout','Memory limit':'MemoryOut'}[item.label]||item.label):item.label);}
// One-row summary: Success, NoSuccess and InProgress (unfinished) pairs, and all solver-problem pairs.
// Each number selects those pairs in the Solver-Problem Pairs table (Total clears the selection),
// or, in the Jobs page's overview, opens the job with them selected.
function summaryTable(items,total,open){
 const unfinished=item=>item.label==='Not finished';
 const groups=[['Success',items.filter(successOutcome)],['NoSuccess',items.filter(item=>!successOutcome(item)&&!unfinished(item))],['InProgress',items.filter(unfinished)],['Total',null]];
 const wrap=el('div',undefined,'outcome-summary');wrap.append(el('div','Summary','outcome-group-heading'));
 const table=el('table',undefined,'outcome-summary-table'),head=el('tr'),values=el('tr');
 for(const [title,members] of groups){
  const cell=el('th',title);cell.scope='col';head.append(cell);
  const count=members?members.reduce((sum,item)=>sum+item.count,0):total;
  const pick=el('button',count.toLocaleString(),'outcome-summary-button');pick.type='button';
  const active=members?members.length>0&&sameSelection(members):selectedOutcomes.length===0;
  pick.setAttribute('aria-pressed',String(active));pick.classList.toggle('selected',active);
  pick.setAttribute('aria-label',members?`Show ${title} solver-problem pairs`:'Show all solver-problem pairs');
  pick.disabled=Boolean(members)&&!members.length;
  pick.addEventListener('click',()=>(open||selectOutcomes)(!members||sameSelection(members)?[]:members));
  const value=el('td');value.append(pick);values.append(value);
 }
 const thead=el('thead'),tbody=el('tbody');thead.append(head);tbody.append(values);table.append(thead,tbody);wrap.append(table);return wrap;
}
function sameSelection(members){return members.length===selectedOutcomes.length&&members.every(outcomeSelected);}
function selectOutcomes(members){
 dropFollowing();
 selectedOutcomes=members.map(item=>({label:item.label,source:item.source}));
 taskPage=0;syncTableUrl(true);updateOutcomeFilter();renderOutcomes(jobData?.outcomes);refresh();
 window.showPairsMatrixSelection?.(members.length>0);
}
function successOutcome(item){return (!item.source||item.source==='solver')&&szsCatalog[item.label]?.ontology==='Success';}
// Mirrors orderCubeStatuses in outcome-3d.js, which keeps the order in the same localStorage key.
function orderOutcomeStatuses(items){
 let preferred=[];try{const saved=JSON.parse(localStorage.getItem('slurmy-cube-status-order')||'[]');if(Array.isArray(saved))preferred=saved.filter(key=>typeof key==='string');}catch{}
 const ordered=[...items];
 ordered.sort((a,b)=>{if(!preferred.length)return Number(b.label==='Not finished')-Number(a.label==='Not finished');const rank=item=>{const index=preferred.indexOf(JSON.stringify([item.label,item.source||'']));return index<0?preferred.length:index;};return rank(a)-rank(b);});
 return ordered;
}
window.refreshOutcomeList=()=>renderOutcomes(jobData?.outcomes);
// The job page's Results Overview; the Jobs page's overview of a job draws the same in OVERVIEW:
// {chart, breakdown, open}, where choosing statuses calls open(statuses).
function renderOutcomes(outcomes,overview){
 const chart=overview?.chart||$('#outcome-chart'),breakdown=overview?.breakdown||$('#outcome-breakdown');if(!chart||!breakdown)return;
 const counted=(outcomes||[]).filter(item=>Number.isFinite(item.count)&&item.count>0);
 // Same order and split as the exact-counts tables: Success statuses first, then the saved status order
 // (dragged in the 3D view), split after the last Success status.
 const ordered=orderOutcomeStatuses([...counted.filter(successOutcome),...counted.filter(item=>!successOutcome(item))]);
 const lastSuccess=ordered.reduce((found,item,index)=>successOutcome(item)?index:found,-1);
 const items=ordered,successful=ordered.slice(0,lastSuccess+1);
 const total=items.reduce((sum,item)=>sum+item.count,0);
 window.SlurmyPie.setSegments(chart,[]);
 chart.replaceChildren();breakdown.replaceChildren();chart.classList.toggle('is-empty',total===0);
 if(!total){chart.style.background='';chart.setAttribute('aria-label','No solver-problem pair outcomes yet');breakdown.append(el('p','No solver-problem pair outcomes yet.','muted'));if(!overview){window.outcomeCubeData=[];window.renderOutcomeCube?.([]);}return;}
 let start=0,other=0;const segments=[];const labels=[];
 // Colours and pie slices for every status, unfinished pairs included.
 for(const item of items){
  item.color=outcomeColors[item.label.toLowerCase()]||outcomeColors[item.label.split('(')[0].toLowerCase()]||otherOutcomeColors[other++%otherOutcomeColors.length];
  const end=start+item.count/total*100;segments.push(`${item.color} ${start}% ${end}%`);start=end;
  labels.push(`${outcomeName(item)}${item.source?` (${outcomeSource(item.source)})`:''}: ${item.count} (${(item.count/total*100).toFixed(1)}%)`);
 }
 // Summary across the top; then Success and NoSuccess statuses side by side, each ending with its
 // own total. Unfinished pairs appear only in the summary (and the pie), not in either list.
 const finished=item=>item.label!=='Not finished';
 const successList=successful.filter(finished),noSuccessList=items.slice(successful.length).filter(finished);
 const split=true; // both lists always shown, side by side
 breakdown.classList.toggle('outcome-breakdown-split',split);
 // The Summary sits on its own line; the two lists below share the width equally.
 breakdown.append(summaryTable(items,total,overview?.open));
 const lists=el('div',undefined,'outcome-lists');breakdown.append(lists);
 // An empty list still gets its heading, with no rows.
 const groups=[['Success statuses','Success',successList],['NoSuccess statuses','NoSuccess',noSuccessList]];
 for(const [heading,totalLabel,members] of groups){
  const group=el('div',undefined,'outcome-group');
  if(heading)group.append(el('div',heading,'outcome-group-heading'));
  for(const item of members){
   const source=item.source?` (${outcomeSource(item.source)})`:'';
   const percent=item.count/total*100;const row=el('button',undefined,'outcome-row outcome-row-button');row.type='button';row.setAttribute('aria-label',`${overview?'Show':'Toggle'} solver-problem pairs with ${item.label}${source}`);const active=outcomeSelected(item);row.setAttribute('aria-pressed',String(active));row.classList.toggle('selected',active);row.addEventListener('click',()=>overview?overview.open([item]):chooseOutcome(item));
   const name=el('span',undefined,'outcome-name');const swatch=el('span',undefined,'outcome-swatch');swatch.style.backgroundColor=item.color;swatch.setAttribute('aria-hidden','true');name.append(swatch,el('span',outcomeName(item)));if(item.source)name.append(el('small',`(${outcomeSource(item.source)})`,'outcome-source'));
   row.append(name,el('span',item.count.toLocaleString(),'outcome-count'),el('strong',`${percent.toFixed(1)}%`,'outcome-percent'));group.append(row);
  }
  if(totalLabel&&members.length){const count=members.reduce((sum,item)=>sum+item.count,0);const row=el('div',undefined,'outcome-row outcome-summary-row');row.append(el('span',totalLabel,'outcome-name'),el('span',count.toLocaleString(),'outcome-count'),el('strong',`${(count/total*100).toFixed(1)}%`,'outcome-percent'));group.append(row);}
  lists.append(group);
 }
 chart.style.background=`conic-gradient(${segments.join(',')})`;
 chart.setAttribute('aria-label',`Solver-problem pair outcomes for ${total} solver-problem pairs. ${labels.join('; ')}`);
 window.SlurmyPie.setSegments(chart,items.map((item,index)=>({fraction:item.count/total,label:labels[index]})));
 if(overview)return;
 window.outcomeCubeData=items;window.renderOutcomeCube?.(items);
 updateOutcomeFilter();
}
// States are shown with a capital only at the start: RUNNING and queued as Running and Queued. Solvers' own statuses keep their case.
function stateLabel(state){return String(state||'Unknown').toLowerCase().replaceAll('_',' ').replace(/(^|· )[a-z]/g,start=>start.toUpperCase());}
function badge(state){const value=state.toLowerCase();const info=szsCatalog[state.split('(')[0]];if(info){const cls=info.category==='solver-error'?'bad':['time-limit','memory-limit','resource-limit'].includes(info.category)?'limit':info.ontology==='Success'?'good':'';return el('span',state,`badge ${cls}`);}let cls='';if(/error|fail|incomplete|interrupted|cancel|not run/.test(value))cls='bad';else if(/limit|timeout/.test(value))cls='limit';else if(/run|pending|submit|dispatch|completing/.test(value))cls='active';else if(/done|ok|completed|theorem|unsatisfiable|satisfiable|counter/.test(value))cls='good';return el('span',state,`badge ${cls}`);}
// Status lines are kept to one line (see workflows.css), so their full text is also the tooltip.
function text(id, value){const node=$(id);if(node){node.textContent=value;if(node.matches('.status-line'))node.title=value;}}
function button(label, action, cls='secondary'){const node=el('button',label,cls);node.type='button';node.addEventListener('click',action);return node;}
function tableRow(cells){const tr=el('tr');for(const cell of cells){const td=el('td');td.append(cell instanceof Node?cell:document.createTextNode(cell??'—'));tr.append(td);}return tr;}
const tableSort={tasks:{key:'id',direction:'asc'},problem:{key:'wall',direction:'asc'},jobs:{key:'created',direction:'desc'}};
function pageSize(id){const value=Number($(id)?.value);return Number.isInteger(value)?Math.max(1,Math.min(10000,value)):100;}
function tableKind(){return page==='job'?'tasks':page==='problem'?'problem':page==='jobs'||page==='workflow'?'jobs':null;}
function currentPage(){const kind=tableKind();return kind==='tasks'?taskPage:kind==='problem'?problemPage:jobsPage;}
function setCurrentPage(value){const kind=tableKind();if(kind==='tasks')taskPage=value;else if(kind==='problem')problemPage=value;else if(kind==='jobs')jobsPage=value;}
function syncTableUrl(push=false){
 const kind=tableKind();if(!kind)return;
 const url=new URL(location.href),sizeId=kind==='tasks'?'#task-page-size':kind==='problem'?'#problem-page-size':'#jobs-page-size';
 url.searchParams.set('page',String(currentPage()+1));url.searchParams.set('per_page',String(pageSize(sizeId)));
 url.searchParams.set('sort',tableSort[kind].key);url.searchParams.set('direction',tableSort[kind].direction);
 const filter=kind==='tasks'?$('#task-filter'):kind==='jobs'?$('#job-filter'):null;
 if(filter){if(filter.value)url.searchParams.set('q',filter.value);else url.searchParams.delete('q');}
 if(kind==='tasks'){url.searchParams.delete('outcome');url.searchParams.delete('origin');for(const item of selectedOutcomes){url.searchParams.append('outcome',item.label);url.searchParams.append('origin',item.source);}}
 if(url.href!==location.href)history[push?'pushState':'replaceState'](null,'',url);
}
function restoreTableUrl(){
 const kind=tableKind();if(!kind)return;
 const query=new URLSearchParams(location.search),rawPage=Number(query.get('page'));
 setCurrentPage(Number.isInteger(rawPage)&&rawPage>0?rawPage-1:0);
 const sizeId=kind==='tasks'?'#task-page-size':kind==='problem'?'#problem-page-size':'#jobs-page-size';
 const size=Number(query.get('per_page'));if(Number.isInteger(size)&&size>=1&&size<=10000)$(sizeId).value=String(size);
 const table=document.querySelector(`table[data-sort-table="${kind}"]`);
 const key=query.get('sort');if(key&&[...table.querySelectorAll('th[data-sort]')].some(th=>th.dataset.sort===key))tableSort[kind].key=key;
 const direction=query.get('direction');if(direction==='asc'||direction==='desc')tableSort[kind].direction=direction;
 const filter=kind==='tasks'?$('#task-filter'):kind==='jobs'?$('#job-filter'):null;if(filter)filter.value=query.get('q')||'';
 if(kind==='tasks'){const labels=query.getAll('outcome'),sources=query.getAll('origin');selectedOutcomes=labels.filter(Boolean).map((label,index)=>({label,source:sources[index]||''}));updateOutcomeFilter();}
 updateSortButtons(table);
}
function updateSortButtons(table){
 const sort=tableSort[table.dataset.sortTable];
 table.querySelectorAll('thead th[data-sort]').forEach(th=>{
  const control=th.querySelector('.sort-button'),active=sort.key===th.dataset.sort;
  control.textContent=`${control.dataset.label} ${active?(sort.direction==='asc'?'↑':'↓'):'↕'}`;
  if(active)th.setAttribute('aria-sort',sort.direction==='asc'?'ascending':'descending');else th.removeAttribute('aria-sort');
 });
}
function initTableSorting(){
 document.querySelectorAll('table[data-sort-table]').forEach(table=>{
  table.querySelectorAll('thead th[data-sort]').forEach(th=>{
   const label=th.textContent.trim();
   th.textContent='';
   const control=el('button',label,'sort-button secondary');
   control.type='button';control.title=`Sort by ${label}`;control.setAttribute('aria-label',`Sort by ${label}`);
   control.dataset.label=label;
   control.addEventListener('click',()=>{
    const kind=table.dataset.sortTable,sort=tableSort[kind];
    sort.direction=sort.key===th.dataset.sort&&sort.direction==='asc'?'desc':'asc';sort.key=th.dataset.sort;
    updateSortButtons(table);
    if(kind==='tasks'){taskPage=0;syncTableUrl(true);refresh();}
    else if(kind==='problem'){problemPage=0;syncTableUrl(true);refresh();}
    else{jobsPage=0;syncTableUrl(true);renderJobs();}
   });
   th.append(control);
  });
  updateSortButtons(table);
 });
}
function initCollapsibles(){
 const elements=[...document.querySelectorAll('section, .panel, .form-card')].filter((node,index,list)=>list.indexOf(node)===index&&!node.matches('details')&&!node.closest('template'));
 elements.forEach(section=>{
  if(section.dataset.collapsibleReady)return;
  const header=section.querySelector(':scope > .section-heading, :scope > h2, :scope > h3, :scope > div:first-child');
  if(!header)return;
  const caption=header.matches('h2,h3,strong')?header:header.querySelector('h2, h3, strong');
  if(!caption)return;
  const captionText=()=>[...caption.childNodes].filter(node=>!node.classList?.contains('path-info')).map(node=>node.textContent).join('').trim(); // Without its help text.
  section.dataset.collapsibleReady='true';header.classList.add('collapse-header');caption.classList.add('collapse-caption');
  const control=el('button',undefined,'collapse-toggle');control.type='button';control.setAttribute('aria-expanded','true');control.setAttribute('aria-label',`Collapse ${captionText()}`);control.title='Collapse section';
  const toggle=()=>{const collapsed=window.SlurmySections?!window.SlurmySections.isCollapsed(section):!section.classList.contains('collapsed');if(window.SlurmySections)window.SlurmySections.toggle(section,collapsed);else section.classList.toggle('collapsed',collapsed);control.setAttribute('aria-expanded',String(!collapsed));control.setAttribute('aria-label',`${collapsed?'Expand':'Collapse'} ${captionText()}`);control.title=`${collapsed?'Expand':'Collapse'} section`;};
  control.addEventListener('click',event=>{event.stopPropagation();toggle();});
  header.addEventListener('click',event=>{if(event.target.closest('button, a, input, select, textarea, label, summary'))return;toggle();});
  caption.prepend(control);
 });
}
window.initCollapsibles=initCollapsibles;
initTableSorting();
initCollapsibles();
$('#host')?.addEventListener('change',()=>{if(!$('#host').value.trim())$('#host-form').requestSubmit();});
$('#host-form')?.addEventListener('submit',event=>{event.preventDefault();const url=new URL(location.href);url.searchParams.set('host',$('#host').value.trim());location.href=url;});

let operationTimer, currentOperationId=null, operationHidden=false, jobAction=null;
function jobActionControls(){
 if(page!=='job')return;
 const stopped=jobData?.state==='STOPPED', complete=jobData?.percent>=100;
 $('#stop-job').disabled=(stopped&&jobAction!=='resume')||complete||jobAction==='stop';
 $('#stop-job').textContent=jobAction==='stop'?'Stopping…':'Stop';
 // A job that was only prepared has not been submitted: Start does that, and there is nothing to stop or download.
 const prepared=jobData?.state==='PREPARED',resume=$('#resume-job');
 resume.disabled=Boolean(jobAction)||!prepared&&(!(jobData?.can_resume??stopped)||complete);
 resume.textContent=prepared?(jobAction?'Starting…':'Start'):'Resume';
 resume.title=prepared?'Submit this prepared job':'Keep completed results and retry unfinished solver-problem pairs';
 $('#stop-job').disabled||=prepared;
 for(const id of ['delete-job','sync','sync-debug','sync-starexec','sync-web-pages','sync-menu-toggle'])$('#'+id).disabled=Boolean(jobAction)||prepared&&id!=='delete-job';
}
function lockWorkflowActions(locked){if(page!=='workflow')return;for(const id of ['prepare','submit','submit-only','submit-menu-toggle']){const control=$('#'+id);if(control)control.disabled=locked;}}
// Slurmy's own messages about downloads and prepared files; other output stays exactly as it was printed.
function shortLogPaths(log){const root=document.body.dataset.repoRoot+'/';return log.split('\n').map(line=>/^(Downloaded |No new results |Local directory: |Prepared )/.test(line)?line.replace(root,'slurmy:'):line).join('\n');}
function operationVisibility(){const pane=$('#operation');pane.hidden=operationHidden;const reopen=$('#show-operation');if(reopen)reopen.hidden=!currentOperationId||!operationHidden;}
function updateOperationLog(value){
 const log=$('#operation-log');if(!log||log.textContent===value)return;
 const top=log.scrollTop;
 const follow=log.scrollHeight-log.clientHeight-top<=4;
 log.textContent=value;
 log.scrollTop=follow?log.scrollHeight:top;
}
// The step that a preparation or submission is at, with a bar when it is known how much of it is done.
let startProgress='';
function showProgress(progress){
 const pane=$('#operation-progress'),bar=pane?.querySelector('progress');if(!pane)return;
 const soFar=progress&&progress.percent==null&&progress.seconds>=5?`${progress.seconds<90?`${progress.seconds} s`:`${Math.round(progress.seconds/60)} min`} so far`:'';
 const detail=progress?[progress.detail,soFar].filter(Boolean).join(' · '):'';
 pane.hidden=!progress||!detail&&progress.percent==null;bar.hidden=progress?.percent==null;if(progress?.percent!=null)bar.value=progress.percent;pane.querySelector('p').textContent=detail;
 const now=page==='job'&&jobData?.state==='PREPARED'&&progress?[progress.name,detail].filter(Boolean).join(' · '):'';
 if(now!==startProgress){startProgress=now;if(jobData)renderJobCompletion(jobData);}
}
async function watchOperation(id){
  clearTimeout(operationTimer);currentOperationId=id;operationVisibility();sessionStorage.setItem('slurmy-operation',id);
  try{
    const op=await api('/api/operations/'+encodeURIComponent(id));if(currentOperationId!==id)return;text('#operation-title',op.outcome||`${op.progress?.name||op.phase} · ${op.state}`);showProgress(op.progress);updateOperationLog(shortLogPaths(op.log||'Starting…'));
    const match=op.log.match(/Slurmy job ID: ([A-Za-z0-9._-]+)/);
    $('#submitted-link')?.remove();
    if(op.prepared_job){const node=link('View prepared job →','/jobs/'+encodeURIComponent(op.prepared_job)+'?'+params({}));node.id='submitted-link';node.addEventListener('click',()=>sessionStorage.setItem('slurmy-operation-hidden',id));$('#operation').append(node);}
    if(match&&['prepare and dispatch SLURM job','dispatch prepared SLURM job'].includes(op.label)){announceJob(match[1],op.requested_name);if(page==='job'&&jobData?.state==='PREPARED'){location.replace('/jobs/'+encodeURIComponent(match[1])+'?'+params({}));return;}if($('#jobs-body'))renderJobs();const node=link('View submitted job →','/jobs/'+encodeURIComponent(match[1])+'?'+params({}));node.id='submitted-link';$('#operation').append(node);refresh();}
    if(op.scope===host+':'+document.body.dataset.job||page==='job'&&jobData?.state==='PREPARED'&&op.scope===jobData.directory){jobAction=op.state==='running'?op.label:null;jobActionControls();}
    if(op.state==='running'){text('#show-operation',page==='workflow'?'View submission progress':'View progress');lockWorkflowActions(true);operationTimer=setTimeout(()=>watchOperation(id),1500);}
    else{lockWorkflowActions(false);if(page==='workflow')window.SlurmyBatches?.refresh();sessionStorage.removeItem('slurmy-operation');text('#show-operation','View completed operation');if(op.label!=='delete')await refresh(true);}
  }catch(error){jobAction=null;jobActionControls();lockWorkflowActions(false);updateOperationLog(error.message);sessionStorage.removeItem('slurmy-operation');}
}
$('#dismiss-operation')?.addEventListener('click',()=>{operationHidden=true;if(currentOperationId)sessionStorage.setItem('slurmy-operation-hidden',currentOperationId);operationVisibility();});
$('#show-operation')?.addEventListener('click',()=>{operationHidden=false;sessionStorage.removeItem('slurmy-operation-hidden');operationVisibility();if(currentOperationId)watchOperation(currentOperationId);});
async function startOperation(url,data){if(page==='job'){if(jobAction&&!(data.action==='stop'&&['sync','sync_debug','sync_starexec','resume'].includes(jobAction)))return;clearTimeout(operationTimer);currentOperationId=null;jobAction=data.action;jobActionControls();}try{const op=await api(url,data);operationHidden=false;sessionStorage.removeItem('slurmy-operation-hidden');if(page==='new'){location.href='/workflow?'+params({directory:document.body.dataset.directory});return;}lockWorkflowActions(true);watchOperation(op.id);}catch(error){jobAction=null;jobActionControls();notice(error.message);}}
const runningOperation=sessionStorage.getItem('slurmy-operation');
if(page==='workflow'){
 api('/api/workflow/active-operation?'+params({directory:document.body.dataset.directory})).then(data=>{const id=data.operation;if(id){operationHidden=sessionStorage.getItem('slurmy-operation-hidden')===id;watchOperation(id);}}).catch(()=>{if(runningOperation){operationHidden=sessionStorage.getItem('slurmy-operation-hidden')===runningOperation;watchOperation(runningOperation);}});
}else if(runningOperation){operationHidden=sessionStorage.getItem('slurmy-operation-hidden')===runningOperation;watchOperation(runningOperation);}

let jobs=[], taskPage=0, problemPage=0, jobsPage=0, jobData=null, selectedOutput=null, hasLoadedRemote=false, refreshInFlight=false, refreshTimer=null, refreshPending=false, lastForcedRefreshStarted=0, staleTimer=null, lastLoadedAt=null, autoRefreshTotal=0, autoRefreshPercent=0, lastRefreshMeta={}, loadingSnapshot=false;
function scheduleRefresh(fresh=false){
 if(refreshInFlight){refreshPending=true;return;}
 if(refreshTimer)return;
 const delay=fresh&&hasLoadedRemote?Math.max(0,10000-(Date.now()-lastForcedRefreshStarted)):150;
 refreshTimer=setTimeout(()=>{refreshTimer=null;refresh(fresh);},delay);
}
restoreTableUrl();
function pendingJobs(){try{return JSON.parse(sessionStorage.getItem('slurmy-pending-jobs')||'[]').map(job=>({...job,created:job.created>1e12?job.created/1000:job.created})).filter(job=>job.host===host&&Number.isFinite(job.created)&&Date.now()/1000-job.created<3600);}catch{return [];}}
function savePendingJobs(value){sessionStorage.setItem('slurmy-pending-jobs',JSON.stringify(value));}
// Deleting a job always asks, and offers the recovery archive unless the job is already in it.
async function deleteJob(id, control, redirect=false, offerArchive=true, name=null){
 const originalLabel=control.textContent;
 control.disabled=true;
 try{
  const options=await api(`/api/jobs/${encodeURIComponent(id)}/delete-options?`+params({}));
  name=name||jobs.find(job=>job.id===id)?.name||jobData?.name||id;
  const choice=await SlurmyDialog.choose({title:'Delete Job?',danger:true,
   message:options.prepared?`How would you like to delete “${name}”? It has been prepared but not submitted. ${offerArchive?'Moving it to the recovery archive hides it from the job lists. ':''}Deleting it permanently deletes its prepared files; it cannot be undone. The workflow is kept.`:(offerArchive?`How would you like to delete “${name}”? Moving it to the recovery archive hides it from the job lists and keeps its cluster files and downloads; a running job is stopped first. Deleting permanently stops the job and deletes its cluster files; it cannot be undone or resumed.`
    :`“${name}” will be stopped before its cluster files are deleted. Deleted jobs cannot be resumed or restored.`)+(options.synced?' Choose whether to keep the downloaded results on this computer.':''),
   choices:[...(offerArchive?[{value:'archive',label:'Move to recovery archive',secondary:true}]:[]),
    {value:'keep',label:options.synced?'Delete permanently, keep downloads':'Delete permanently',danger:true},...(options.synced?[{value:'both',label:'Delete permanently with downloads',danger:true}]:[])]});
  if(choice===null)return;
  if(choice==='archive'){
   control.textContent='Archiving…';
   const archived=await api(`/api/jobs/${encodeURIComponent(id)}/archive?`+params({}),{});
   if(archived.id){operationHidden=false;sessionStorage.removeItem('slurmy-operation-hidden');watchOperation(archived.id);}
   savePendingJobs(pendingJobs().filter(item=>item.id!==id));
   if(redirect){location.href='/?'+params({});return;}
   jobs=jobs.filter(item=>item.id!==id);renderJobs();
   notice(`Moved “${name}” to the recovery archive${archived.id?'; it is being stopped':''}.`);
   return;
  }
  const deleteLocal=choice==='both';
  if(options.synced&&!deleteLocal&&(options.percent_complete==null||Number(options.percent_complete)<100)){
   const download=await SlurmyDialog.choose({title:'Download Latest Results?',
    message:`The last download was ${options.percent_complete==null?'not verified':`${Number(options.percent_complete).toFixed(1)}% complete`}. You can download the latest results before deleting “${name}”, or keep your current download.`,
    choices:[{value:'skip',label:'Keep current download',secondary:true},{value:'download',label:'Download latest results'}]});
   if(download===null)return;
   if(download==='download'){
    control.textContent='Downloading…';
    const op=await api(`/api/jobs/${encodeURIComponent(id)}/action?`+params({}),{action:'sync'});
    operationHidden=false;watchOperation(op.id);
    let state=op;
    while(state.state==='running'){
     await new Promise(resolve=>setTimeout(resolve,1500));
     state=await api(`/api/operations/${encodeURIComponent(op.id)}`);
    }
    if(state.state!=='done')throw new Error(`Download failed; job was not deleted. ${state.log||''}`);
   }
  }
  control.textContent='Stopping and deleting…';
  const deleting=await api(`/api/jobs/${encodeURIComponent(id)}/delete?`+params({}),{delete_local:deleteLocal});
  if(deleting.id){operationHidden=false;sessionStorage.removeItem('slurmy-operation-hidden');watchOperation(deleting.id);}
  let deletion=deleting;
  while(deletion.state==='running'){
   await new Promise(resolve=>setTimeout(resolve,1500));
   deletion=await api(`/api/operations/${encodeURIComponent(deleting.id)}`);
  }
  if(deletion.state!=='done')throw new Error('Deletion could not be confirmed. Reconnect and retry; see the progress log for details.');
  savePendingJobs(pendingJobs().filter(item=>item.id!==id));
  if(redirect){location.href='/?'+params({});return;}
  jobs=jobs.filter(item=>item.id!==id);renderJobs();
  notice(options.prepared?`Deleted prepared job ${name}.`:`Deleted job ${name} from the cluster${deleteLocal?' and this computer':''}.`);
  window.dispatchEvent(new CustomEvent('slurmy-job-deleted',{detail:id}));
 }catch(error){notice(error.message);}finally{control.disabled=false;control.textContent=originalLabel;}
}
async function renameJob(id,current){
 const proposed=await SlurmyDialog.text({title:'Rename Job',message:'Choose a display name for this job.',acceptLabel:'Save name',input:{label:'Job name',value:current||id,maxLength:100,validate:value=>/[\x00-\x1f\x7f]/.test(value)?'Use a name without control characters.':''}});
 if(proposed===null)return;
 try{
  const result=await api(`/api/jobs/${encodeURIComponent(id)}/name?`+params({}),{name:proposed});
  const item=jobs.find(job=>job.id===id);if(item){item.id=result.id;item.name=result.name;}
  savePendingJobs(pendingJobs().map(job=>job.id===id?{...job,id:result.id,name:result.name}:job));
  if(document.body.dataset.job===id){const url=new URL(location.href);url.pathname='/jobs/'+encodeURIComponent(result.id);location.href=url.href;return;}
  if($('#jobs-body'))renderJobs();
  notice(result.warning||`Job renamed to ${result.name}.`);
 }catch(error){notice(error.message);}
}
function announceJob(id,name){const known=pendingJobs();if(!known.some(job=>job.id===id))known.push({id,host,directory:document.body.dataset.directory||jobData?.directory||'',name:name||document.querySelector('h1')?.textContent||'Slurmy',state:'SUBMITTED',total:0,completed:0,percent:0,issues:0,created:Date.now()/1000});savePendingJobs(known);}
function remoteState(state){for(const panel of [$('#remote-data'),$('#results-overview')]){if(!panel)continue;panel.classList.remove('loading','refreshing','stale');if(state)panel.classList.add(state);panel.setAttribute('aria-busy',String(state==='loading'||state==='refreshing'));}}
function loadingRow(body,columns,message,failed=false){body.replaceChildren();const row=el('tr');row.className=failed?'loading-row failed-row':'loading-row';const cell=el('td');cell.colSpan=columns;if(!failed)cell.append(el('span','', 'spinner'));cell.append(document.createTextNode(' '+message));row.append(cell);body.append(row);}
function beginRefresh(){clearTimeout(staleTimer);remoteState(hasLoadedRemote?'refreshing':'loading');const refresh=$('#refresh');if(refresh){refresh.disabled=true;refresh.textContent='↻ Refreshing…';}if(hasLoadedRemote)text('#connection',`Refreshing data from ${host}… Previously loaded data remains visible.`);}
function finishRefresh(){remoteState(lastRefreshMeta.stale?'stale':'');const refresh=$('#refresh');if(refresh){refresh.disabled=false;refresh.textContent='↻ Refresh';}}
function scheduleStaleWarning(){
 clearTimeout(staleTimer);lastLoadedAt=lastLoadedAt||new Date();
 if((page==='job'||page==='problem')&&autoRefreshPercent>=100&&!lastRefreshMeta.stale)return;
 const delay=(page==='job'||page==='problem')&&autoRefreshTotal>10000?75000:25000;
 staleTimer=setTimeout(()=>{if(hasLoadedRemote&&!refreshInFlight){remoteState('stale');text('#connection',`Data may be stale · last successful refresh ${lastLoadedAt.toLocaleTimeString()} · automatic refresh is delayed`);}},delay);
}
let jobStatusTooltip = null;
function taskStatus(task){
 const state=task.finished===false?stateLabel(task.state):task.state||'Unknown',status=badge(state);status.textContent=szsCode(state);status.classList.add('task-status');status.tabIndex=0;
 const lines=[`Status: ${state}`];
 if(task.szs_code)lines.push(`SZS: ${task.szs_code} · ${task.szs_ontology}`);
 if(task.finished!==undefined)lines.push(task.finished?'Finished solver-problem pair.':'Not finished.');
 if(task.will_run)lines.push(`Will run: ${task.will_run}`);
 if(task.reason)lines.push(task.reason);
 const description=lines.join('\n');
 status.setAttribute('aria-label',state);
 const show=(x,y)=>{
  if(!jobStatusTooltip){jobStatusTooltip=el('div',undefined,'pie-tooltip');jobStatusTooltip.setAttribute('role','tooltip');document.body.append(jobStatusTooltip);}
  jobStatusTooltip.id='pair-status-tooltip';jobStatusTooltip.textContent=description;jobStatusTooltip.hidden=false;
  jobStatusTooltip.style.whiteSpace='pre-line';status.setAttribute('aria-describedby','pair-status-tooltip');
  jobStatusTooltip.style.left=`${Math.max(8,Math.min(x+12,innerWidth-jobStatusTooltip.offsetWidth-8))}px`;
  jobStatusTooltip.style.top=`${Math.max(8,Math.min(y+12,innerHeight-jobStatusTooltip.offsetHeight-8))}px`;
 };
 const hide=()=>{if(jobStatusTooltip)jobStatusTooltip.hidden=true;status.removeAttribute('aria-describedby');};
 status.addEventListener('pointermove',event=>show(event.clientX,event.clientY));
 status.addEventListener('pointerleave',hide);status.addEventListener('blur',hide);
 const inspect=()=>{const bounds=status.getBoundingClientRect();show(bounds.left,bounds.bottom);};
 status.addEventListener('focus',inspect);status.addEventListener('click',inspect);
 status.addEventListener('keydown',event=>{if(event.key==='Escape')hide();});
 return status;
}
function jobCompletionLabel(job){
 const total=job.total||0, completed=job.completed||0;
 if(total&&completed>=total)return `Complete · ${total.toLocaleString()} solver-problem pairs finished`;
 const state=stateLabel(job.state||'Pending');
 if(!total)return `${state} · Awaiting solver-problem pair count`;
 return `${state} · ${completed.toLocaleString()} / ${total.toLocaleString()} solver-problem pairs finished (${job.percent.toFixed(1)}%)`;
}
function etaDuration(seconds){
 const minutes=Math.max(1,Math.ceil(seconds/60)),days=Math.floor(minutes/1440),hours=Math.floor(minutes%1440/60),remaining=minutes%60;
 return [days?`${days}d`:'',hours?`${hours}h`:'',remaining?`${remaining}m`:''].filter(Boolean).join(' ');
}
// The (i) of every help; the same drawing as info_icon in _help.html.
const INFO_ICON='<svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true"><circle cx="10" cy="10" r="8.7" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="11.4" cy="5.5" r="1.3" fill="currentColor"/><path d="M8.6 8.6h2.9l-1.6 5.6c-.15.5.1.7.5.5.4-.2.8-.6 1.2-1.1l.5.4c-.8 1.2-1.7 2-2.9 2-1 0-1.4-.6-1.1-1.6l1.3-4.7c.1-.4-.2-.5-.9-.5z" fill="currentColor"/></svg>';
function renderJobCompletion(data,node=$('#job-completion')){
 if(startProgress&&node===$('#job-completion')){node.replaceChildren(document.createTextNode('Starting · '+startProgress));return;}
 node.replaceChildren(document.createTextNode(`${data.refresh?.stale?'Saved status: ':''}${jobCompletionLabel(data)}`));
 if(data.state!=='RUNNING'||data.completed>=data.total)return;
 const saved=data.refresh?.stale?'Saved ETA':'ETA';
 const estimate=Number.isFinite(data.eta_seconds)&&data.eta_seconds>=0?`${saved} ~${etaDuration(data.eta_seconds)} remaining`:`${saved} estimating…`;
 node.append(document.createTextNode(` · ${estimate} `));
 const help=el('span',undefined,'path-info eta-help-wrap');
 const control=el('button',undefined,'path-info-icon');control.innerHTML=INFO_ICON;control.type='button';control.setAttribute('aria-label','About the ETA');control.setAttribute('aria-describedby','eta-explanation');
 const explanation=el('span','This is a naive estimate based on the average WC time of finished solver-problem pairs and the number of currently running batches. It assumes solver-problem pairs are uniformly distributed in difficulty, so finished pairs represent those remaining, and that current parallelism stays the same.','path-info-text');
 explanation.id='eta-explanation';explanation.setAttribute('role','tooltip');
 control.addEventListener('keydown',event=>{if(event.key==='Escape')control.blur();});
 help.append(control,explanation);node.append(help);
}
function jobStatusBar(job){
 const container=el('div',undefined,'job-status-summary');
 const total=job.total||0, completed=job.completed||0;
 const description=total?`${completed.toLocaleString()} / ${total.toLocaleString()} finished${completed<total?` · ${(total-completed).toLocaleString()} unfinished`:''}`:job.provisional?'Preparing submission metadata…':'Waiting for cluster metadata…';
 const heading=el('div',undefined,'job-status-heading');
 heading.append(badge(total&&completed>=total?'Complete':stateLabel(job.state)),el('span',description,'progress-label'));
 container.append(heading);
 if(!total)return container;
 const segments=job.outcomes?.length?job.outcomes:[{label:'Finished · outcome pending',count:completed},{label:'Not finished',count:Math.max(0,total-completed)}];
 const bar=el('div',undefined,'job-status-bar');bar.setAttribute('role','group');bar.setAttribute('aria-label','Solver-problem pair status breakdown');
 let other=0;
 for(const segment of segments){
  if(!segment.count)continue;
  const label=`${(name=>typeof szsLabel==='function'?szsLabel(name):name)(segment.source==='resource limiter'?({'Time limit':'Timeout','Memory limit':'MemoryOut'}[segment.label]||segment.label):segment.label)}${segment.source?` (${segment.source==='resource limiter'?'limiter':segment.source})`:''}: ${segment.count.toLocaleString()} solver-problem pairs (${(100*segment.count/total).toFixed(1)}%)`;
  const part=el('span',undefined,'job-status-segment');part.tabIndex=0;
  part.style.width=`${100*segment.count/total}%`;
  part.style.backgroundColor=outcomeColors[segment.label.toLowerCase()]||outcomeColors[segment.label.split('(')[0].toLowerCase()]||otherOutcomeColors[other++%otherOutcomeColors.length];
  if(segment.label==='Not finished')part.classList.add('unfinished');
  part.setAttribute('aria-label',label);
  const hide=()=>{if(jobStatusTooltip)jobStatusTooltip.hidden=true;};
  const show=(x,y)=>{
   if(!jobStatusTooltip){jobStatusTooltip=el('div',undefined,'pie-tooltip');jobStatusTooltip.setAttribute('role','tooltip');document.body.append(jobStatusTooltip);}
   jobStatusTooltip.textContent=label;jobStatusTooltip.hidden=false;
   jobStatusTooltip.style.left=`${Math.max(8,Math.min(x+12,innerWidth-jobStatusTooltip.offsetWidth-8))}px`;
   jobStatusTooltip.style.top=`${Math.max(8,Math.min(y+12,innerHeight-jobStatusTooltip.offsetHeight-8))}px`;
  };
  part.addEventListener('pointermove',event=>show(event.clientX,event.clientY));
  part.addEventListener('pointerleave',hide);part.addEventListener('blur',hide);
  part.addEventListener('focus',()=>{const bounds=part.getBoundingClientRect();show(bounds.left,bounds.bottom);});
  bar.append(part);
 }
 container.append(bar);return container;
}
window.addEventListener('scroll',()=>{if(jobStatusTooltip)jobStatusTooltip.hidden=true;},true);
function renderJobs(){
 const query=$('#job-filter')?.value.toLowerCase()||'';
 const remoteIds=new Set(jobs.map(job=>job.id));
 const pending=pendingJobs().filter(job=>!remoteIds.has(job.id)&&(!document.body.dataset.directory||job.directory===document.body.dataset.directory));
 if(pending.length)savePendingJobs(pending);
 const visible=[...pending,...jobs];
 const filtered=visible.filter(j=>`${j.id} ${j.name} ${j.state}`.toLowerCase().includes(query));
 const {key,direction}=tableSort.jobs;
 filtered.sort((a,b)=>{const av=a[key]??'',bv=b[key]??'';const result=typeof av==='number'&&typeof bv==='number'?av-bv:String(av).localeCompare(String(bv),undefined,{numeric:true});return (direction==='asc'?result:-result)||String(a.id).localeCompare(String(b.id));});
 const perPage=pageSize('#jobs-page-size');jobsPage=Math.min(jobsPage,Math.max(0,Math.ceil(filtered.length/perPage)-1));
 syncTableUrl();
 if(jobStatusTooltip)jobStatusTooltip.hidden=true;
 const body=$('#jobs-body');body.replaceChildren();
 for(const job of filtered.slice(jobsPage*perPage,(jobsPage+1)*perPage)){
  const title=job.provisional?el('div',job.name,'job-link'):link(job.name,'/jobs/'+encodeURIComponent(job.id)+'?'+params({}));title.className='job-link';
  const jobTitle=el('div',undefined,'job-history-title');jobTitle.append(title);
  const workflowName=job.workflow_name||job.directory?.split('/').filter(Boolean).pop();
  if(workflowName){const origin=job.directory?link(workflowName,'/workflow?'+params({directory:job.directory})):el('span',workflowName);origin.className='job-history-workflow';jobTitle.append(origin);}
  const progress=jobStatusBar(job);
  if(job.phase)progress.append(el('small',job.phase,'submission-phase'));
  else if(job.attention)progress.append(el('small',job.attention,'submission-phase'));
  else if(job.submission_state==='submitting')progress.append(el('small',`Submitting batches: ${job.submitted_batches} / ${job.batch_count} accepted`,'submission-phase'));
  const cells=[jobTitle,progress,new Date(job.created*1000).toLocaleString()];
  const actions=el('div',undefined,'job-row-actions');
  if(job.provisional)actions.append('Awaiting submission');
  else{actions.append(button('Rename',()=>renameJob(job.id,job.name)));actions.append(button('Delete',event=>deleteJob(job.id,event.currentTarget),'danger'));}
  cells.push(actions);
  body.append(tableRow(cells));
 }
 $('#empty').hidden=filtered.length!==0;
 text('#jobs-page-label',`${filtered.length} matching jobs ·`);$('#jobs-page').value=jobsPage+1;$('#jobs-page').max=Math.max(1,Math.ceil(filtered.length/perPage));text('#jobs-page-count',Math.max(1,Math.ceil(filtered.length/perPage)));
 $('#jobs-previous').disabled=jobsPage===0;$('#jobs-next').disabled=(jobsPage+1)*perPage>=filtered.length;
 {const active=visible.filter(j=>['RUNNING','PENDING','SUBMITTED','SUBMITTING','DISPATCHING'].includes(j.state)).length;text('#stat-total',visible.length);text('#stat-active',active);if($('#jobs-summary')){const finished=visible.reduce((a,j)=>a+j.completed,0);text('#jobs-summary',`${visible.length.toLocaleString()} job${visible.length===1?'':'s'} · ${active.toLocaleString()} active · ${finished.toLocaleString()} solver-problem pair${finished===1?'':'s'} finished`);};}text('#stat-done',visible.reduce((a,j)=>a+j.completed,0).toLocaleString());
}
function watchRecovery(data){
 const id=data?.recovery_operation;
 if(id&&id!==currentOperationId){operationHidden=false;sessionStorage.removeItem('slurmy-operation-hidden');watchOperation(id);}
}
// What a failed SSH connection most likely means, in words a person can act on.
function connectionHint(reason){
 if(/timed out|no route to host|network is unreachable|connection refused|could not resolve|name or service not known|nodename nor servname/i.test(reason))
  return 'the cluster did not answer. Check your network connection: if you use a VPN, the cluster may only be reachable through your site\u2019s VPN, not another one';
 if(/permission denied|authentication|host key verification failed|too many authentication failures/i.test(reason))
  return 'SSH sign-in was refused. Check your SSH key or agent and the host key in ~/.ssh/known_hosts';
 return 'the SSH connection failed';
}
function refreshLabel(data){
 const info=data.refresh||{},stamp=info.updated||data.updated;
 lastRefreshMeta=info;
 if(stamp)lastLoadedAt=new Date(stamp*1000);
 const when=stamp?new Date(stamp*1000).toLocaleTimeString():'unknown time';
 if(info.stale&&info.refreshing)return `Saved snapshot from ${when} · refreshing from the cluster…`;
 if(info.stale&&info.error){
  // Say what went wrong and when Slurmy tries again; Refresh tries at once.
  const reason=String(info.error).split('\n').find(line=>line.trim())?.trim().slice(0,200)||'unknown error';
  const again=info.retry_in>0?`Slurmy tries again in ${info.retry_in} s, or press Refresh.`:'Slurmy tries again shortly, or press Refresh.';
  return `Saved snapshot from ${when}, possibly out of date. Could not reach ${host}: ${connectionHint(reason)} (${reason}). ${again}`;
 }
 if(info.stale)return `Saved snapshot from ${when} · might be out of date`;
 return `Last refreshed ${when}`;
}
// The commits a job's solvers, problems and axioms came from (only those in git clones).
let shownGitVersions=null;
function showGitVersions(records){
 const panel=$('#job-git-versions'),body=$('#job-git-versions-body');if(!panel||!body)return;
 records=Array.isArray(records)?records:[];panel.hidden=!records.length;
 const key=JSON.stringify(records);if(key===shownGitVersions)return;shownGitVersions=key;
 body.replaceChildren(...records.map(record=>{
  const files=Number.isFinite(record.files)?` (${record.files.toLocaleString()} file${record.files===1?'':'s'})`:'';
  const row=el('tr'),commit=el('code',String(record.commit||'').slice(0,12));commit.title=record.commit||'';
  const cell=content=>{const td=el('td');td.append(content);return td;};
  const where=el('span',record.repository||slurmyPath(record.folder||''),'path');where.title=record.folder||'';
  row.append(cell(record.kind==='solver'?record.name:(record.kind==='axioms'?'Axioms':'Problems')+files),cell(commit),cell(record.tag||record.branch||'—'),
   cell(record.changes===true?'Yes':record.changes===false?'No':'Unknown'),cell(where));
  return row;
 }));
}
// The job name first offered is one that this workflow's jobs do not have yet.
function offerJobName(name){const jobName=$('#new-job-name');if(jobName&&name&&!jobName.dataset.edited){jobName.value=name;jobName.dataset.defaultLoaded='true';fitJobName();}}
async function fetchJobs(fresh=false){const directory=document.body.dataset.directory;const data=await api('/api/jobs?'+params({...(directory?{directory}:{}),...(fresh?{fresh:'1'}:{})}));jobs=data.jobs;offerJobName(data.default_name);for(const job of jobs)job.snapshot_stale=Boolean(data.refresh?.stale);renderJobs();const recovering=jobs.reduce((latest,job)=>job.recovery_operation&&(!latest||job.recovery_started>latest.recovery_started)?job:latest,null);if(recovering)watchRecovery(recovering);text('#connection',refreshLabel(data));}
// ID · Solver · Problem · Status · CPU · WC · Memory · Node · SLURM ID, as in the pair's table row.
function showPairHeading(task){
 const title=$('#output-title'),problem=task.problem?String(task.problem).split(/[\\/]/).filter(Boolean).pop():'';
 const heading=pairHeading(task),at=problem?heading.indexOf(problem):-1;
 if(at<0){title.textContent=heading;return;}
 title.replaceChildren(document.createTextNode(heading.slice(0,at)),el('span',problem,'problem-name'),document.createTextNode(heading.slice(at+problem.length)));
}
function pairHeading(task){
 const parts=[String(task.id),task.solver,task.problem?String(task.problem).split(/[\\/]/).filter(Boolean).pop():'',task.state?szsCode(task.finished===false?stateLabel(task.state):task.state):'',
  task.cpu!=null?`CPU ${duration(task.cpu)}`:'',task.wall!=null?`WC ${duration(task.wall)}`:'',task.memory!=null?memory(task.memory):'',task.node||'',task.slurm_id||''];
 return parts.filter(Boolean).join(' · ');
}
async function openOutput(task){
 const panel=$('#call-output');showOutputDialog(panel);$('#stream').closest('label').hidden=false;showPairHeading(task);highlightShell($('#command'),`Solver command: ${task.command}\nLimiter command: ${task.limiter_command||'Unavailable for this older job'}\nWorking directory: ${slurmyPath(task.directory)}`);$('#command').hidden=false;text('#output-info',task.problem);text('#output-text','Loading saved output…');selectedOutput=null;
 try{const data=await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/output/${task.id}?`+params({}));selectedOutput=data;if($('#stream').value==='solver_combined'&&!data.streams.solver_combined?.exists)$('#stream').value='solver';renderOutput();}catch(error){text('#output-text',error.message);}
}
async function openDiagnostic(task){
 const panel=$('#call-output');showOutputDialog(panel);$('#stream').closest('label').hidden=true;
 text('#output-title',`Solver-Problem Pair ${task.id} · Batch Diagnostic`);
 highlightShell($('#command'),`Solver command: ${task.command}\nLimiter command: ${task.limiter_command}\nWorking directory: ${slurmyPath(task.directory)}`);
 $('#command').hidden=false;text('#output-info',task.reason);
 text('#output-text',task.diagnostic||'No SLURM log is available for this batch yet.');
 selectedOutput=null;
 if(!task.diagnostic&&task.diagnostic_available){
  text('#output-text','Loading batch log…');
  try{const data=await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/diagnostic/${task.id}?`+params({}));text('#output-text',data.text);}catch(error){text('#output-text',error.message);}
 }
}
function renderOutput(){if(!selectedOutput)return;const stream=selectedOutput.streams[$('#stream').value];text('#output-text',stream?.exists?(stream.content||'(Empty file)'):'(No file was saved)');text('#output-info',`${stream?.explanation||'Stream unavailable.'}${stream?.exists?` · ${memory(stream.size)}`:''}${stream?.truncated?' · Truncated: beginning and end shown':''}`);}
$('#stream')?.addEventListener('change',renderOutput);
function showOutputDialog(panel){if(!panel.open)panel.showModal();panel.scrollTop=0;}
$('#close-output')?.addEventListener('click',()=>$('#call-output').close());
// Escape closes natively; a click on the backdrop (outside the dialog box) closes too.
$('#call-output')?.addEventListener('click',event=>{if(event.target!==event.currentTarget)return;const box=event.currentTarget.getBoundingClientRect();if(event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom)event.currentTarget.close();});
$('#call-output')?.addEventListener('close',()=>{selectedOutput=null;});
function taskPlacement(task,jobId){
 if(!task.slurm_id)return '—';
 if(task.finished||task.node_historical)return task.node?`${task.node} · ${task.slurm_id}`:task.slurm_id;
 if(task.node)return link(`${task.node} · ${task.slurm_id}`,`/cluster?`+params({partition:'all',nodes:'job',job:jobId}));
 return task.state==='queued'?`Queued · ${task.slurm_id}`:task.slurm_id;
}
async function fetchJob(fresh=false){
 const jobId=document.body.dataset.job;
 const perPage=pageSize('#task-page-size'),requestedPage=taskPage,sort=tableSort.tasks.key,direction=tableSort.tasks.direction,query=$('#task-filter').value,outcomeKey=outcomeSelectionKey();
 const requestParams=new URLSearchParams({host,page:requestedPage,per_page:perPage,sort,direction,q:query,fresh:fresh?'1':'0'});
 for(const item of selectedOutcomes){requestParams.append('outcome',item.label);requestParams.append('origin',item.source);}
 const data=await api(`/api/jobs/${encodeURIComponent(jobId)}?${requestParams}`);
 if(requestedPage!==taskPage||perPage!==pageSize('#task-page-size')||sort!==tableSort.tasks.key||direction!==tableSort.tasks.direction||query!==$('#task-filter').value||outcomeKey!==outcomeSelectionKey()){scheduleRefresh();return;}
 jobData=data;if(window.renderFollowingSolvers)window.renderFollowingSolvers(data.following);else window.followingSolvers=data.following;
 if(!jobViewApplied){jobViewApplied=true;applyJobView(data.view);}
 showArchivedJob(data.archived);
 watchRecovery(data);
 const submissionDiagnostic=$('#submission-diagnostic');if(submissionDiagnostic){submissionDiagnostic.hidden=!data.controller_log;text('#submission-controller-log',data.controller_log||'');}
 const attention=$('#job-attention');if(attention){attention.hidden=!data.attention;attention.textContent=data.attention||'';}
 autoRefreshTotal=data.total;autoRefreshPercent=data.percent;
 const lastPage=Math.max(0,Math.ceil(data.matched/perPage)-1);if(taskPage>lastPage){taskPage=lastPage;syncTableUrl();scheduleRefresh();return;}
 syncTableUrl();
 showGitVersions(data.git_versions);
 const origin=$('#job-workflow-origin');if(origin){origin.replaceChildren();origin.hidden=!data.directory;if(data.directory){const workflow=link(data.workflow_name||data.directory.split('/').pop(),'/workflow?'+params({directory:data.directory}));workflow.className='job-history-workflow';origin.append(workflow);}}
 {const count=(n,word)=>Number.isFinite(n)?` · ${n.toLocaleString()} ${word}${n===1?'':'s'}`:'';text('#job-display-name',data.name+count(data.solver_count,'solver')+count(data.problem_count,'problem'));}showPublishing(data.publishing);document.title=`${data.name} · Slurmy`;
  jobActionControls();
 text('#connection',refreshLabel(data));
 renderJobCompletion(data);
 renderOutcomes(data.outcomes);
 window.refreshPairsMatrix?.();
 const tasks=$('#tasks-body');if(jobStatusTooltip)jobStatusTooltip.hidden=true;tasks.replaceChildren();
 for(const task of data.tasks){const problem=link(task.problem.split('/').pop(),`/jobs/${encodeURIComponent(jobId)}/problems/${task.id}?`+params({}));problem.classList.add('problem-name');problem.title=task.problem;const inspect=task.output?button('Inspect output',()=>openOutput(task)):(task.diagnostic||task.diagnostic_available)?button('Inspect log',()=>openDiagnostic(task)):'—';tasks.append(tableRow([String(task.id),task.solver||'—',problem,taskStatus(task),taskPlacement(task,jobId),duration(task.cpu),duration(task.wall),memory(task.memory),inspect]));}
 if(!data.tasks.length)tasks.append(tableRow(['No matching solver-problem pairs.','','','','','','','','']));
 text('#page-label',`${data.matched} matching solver-problem pairs ·`);$('#task-page').value=taskPage+1;$('#task-page').max=lastPage+1;text('#task-page-count',lastPage+1);$('#previous').disabled=taskPage===0;$('#next').disabled=(taskPage+1)*perPage>=data.matched;
 const selected=new URLSearchParams(location.search).get('call');if(selected&&data.tasks.some(task=>String(task.id)===selected)){const url=new URL(location.href);url.searchParams.delete('call');history.replaceState(null,'',url);openOutput(data.tasks.find(task=>String(task.id)===selected));}
 const diagnostic=new URLSearchParams(location.search).get('diagnostic');if(diagnostic&&data.tasks.some(task=>String(task.id)===diagnostic)){const url=new URL(location.href);url.searchParams.delete('diagnostic');history.replaceState(null,'',url);openDiagnostic(data.tasks.find(task=>String(task.id)===diagnostic));}
 window.SlurmyBatches?.refresh();
}
async function fetchProblem(fresh=false){
 const jobId=document.body.dataset.job, taskId=document.body.dataset.task;
 const perPage=pageSize('#problem-page-size'),requestedPage=problemPage,sort=tableSort.problem.key,direction=tableSort.problem.direction;
 const data=await api(`/api/jobs/${encodeURIComponent(jobId)}/problems/${taskId}?`+params({page:requestedPage,per_page:perPage,sort,direction,fresh:fresh?'1':'0'}));
 if(requestedPage!==problemPage||perPage!==pageSize('#problem-page-size')||sort!==tableSort.problem.key||direction!==tableSort.problem.direction){scheduleRefresh();return;}
 const lastPage=Math.max(0,Math.ceil(data.matched/perPage)-1);if(problemPage>lastPage){problemPage=lastPage;syncTableUrl();scheduleRefresh();return;}
 autoRefreshTotal=data.total;autoRefreshPercent=data.percent;
 syncTableUrl();
 text('#problem-name',data.problem.split('/').pop());text('#problem-path',data.problem);
 const source=$('#problem-text');
 if(source.tagName==='PRE'){
  source.classList.remove('output'); // Older server template used the generic log styling.
  source.classList.add('tptp-source');
 }
 if(typeof window.highlightTptp!=='function'){
  try{
   await new Promise((resolve,reject)=>{const script=document.createElement('script');script.src='/static/tptp.js';script.onload=resolve;script.onerror=reject;document.head.append(script);});
  }catch{ /* Plain text remains available if highlighting cannot load. */ }
 }
 if(typeof window.highlightTptp==='function')window.highlightTptp(source,data.text);
 else source.textContent=data.text;
 const truncated=$('#problem-truncated');if(truncated)truncated.hidden=!data.truncated;
 const body=$('#problem-tasks-body');if(jobStatusTooltip)jobStatusTooltip.hidden=true;body.replaceChildren();
 for(const task of data.tasks){const inspect=task.output?link('Inspect output',`/jobs/${encodeURIComponent(jobId)}?`+params({call:task.id})):(task.diagnostic||task.diagnostic_available)?link('Inspect log',`/jobs/${encodeURIComponent(jobId)}?`+params({diagnostic:task.id})):'—';body.append(tableRow([String(task.id),task.solver||'—',taskStatus(task),duration(task.cpu),duration(task.wall),memory(task.memory),inspect]));}
 text('#problem-page-label',`${data.matched} solver-problem pairs ·`);$('#problem-page').value=problemPage+1;$('#problem-page').max=lastPage+1;text('#problem-page-count',lastPage+1);
 $('#problem-previous').disabled=problemPage===0;$('#problem-next').disabled=(problemPage+1)*perPage>=data.matched;
 text('#connection',refreshLabel(data));
}
async function refresh(fresh=false){
 if(refreshInFlight)return;
 if(fresh&&hasLoadedRemote&&(page==='job'||page==='problem')&&Date.now()-lastForcedRefreshStarted<10000){scheduleRefresh(fresh);return;}
 if(refreshTimer){clearTimeout(refreshTimer);refreshTimer=null;}
 if(fresh&&(page==='job'||page==='problem'))lastForcedRefreshStarted=Date.now();
 refreshInFlight=true;beginRefresh();
 try{if(page==='jobs'||page==='workflow')await fetchJobs(fresh);else if(page==='job')await fetchJob(fresh);else if(page==='problem')await fetchProblem(fresh);hasLoadedRemote=true;loadingSnapshot=false;finishRefresh();scheduleStaleWarning();}
 catch(error){if(error.message.startsWith('Cluster refresh is running in the background')){loadingSnapshot=true;remoteState(hasLoadedRemote?'refreshing':'loading');text('#connection','Loading cluster data in the background…');return;}loadingSnapshot=false;remoteState('stale');const retained=hasLoadedRemote?'Previously loaded data is still shown.':'No server data has been loaded.';text('#connection',`Data is stale: ${error.message}. ${retained} Check the reported error; SSH failures may require reconnecting your VPN.`);if(!hasLoadedRemote){if(page==='job')loadingRow($('#tasks-body'),9,'Solver-problem pairs could not be loaded. Use Refresh to try again.',true);else if(page==='problem')loadingRow($('#problem-tasks-body'),7,'Solver-problem pairs could not be loaded. Use Refresh to try again.',true);else if(page==='jobs'||page==='workflow')loadingRow($('#jobs-body'),6,'Jobs could not be loaded. Use Refresh to try again.',true);}const refresh=$('#refresh');if(refresh){refresh.disabled=false;refresh.textContent='↻ Try again';}}
 finally{refreshInFlight=false;if(refreshPending){refreshPending=false;scheduleRefresh();}}
}
$('#refresh')?.addEventListener('click',()=>refresh(true));
$('#job-filter')?.addEventListener('input',()=>{jobsPage=0;syncTableUrl();if(hasLoadedRemote)renderJobs();});
let searchTimer;$('#task-filter')?.addEventListener('input',()=>{taskPage=0;syncTableUrl();clearTimeout(searchTimer);searchTimer=setTimeout(refresh,300);});
for(const [id,kind] of [['#task-page-size','tasks'],['#problem-page-size','problem'],['#jobs-page-size','jobs']])$(id)?.addEventListener('change',event=>{event.currentTarget.value=pageSize(id);if(kind==='tasks'){taskPage=0;syncTableUrl(true);refresh();}else if(kind==='problem'){problemPage=0;syncTableUrl(true);refresh();}else{jobsPage=0;syncTableUrl(true);renderJobs();}});
function visitPage(inputId,lastId,kind){const input=$(inputId),last=Number($(lastId).textContent),target=Number(input.value);if(!Number.isInteger(target)||target<1||target>last){input.value=currentPage()+1;return;}setCurrentPage(target-1);syncTableUrl(true);if(kind==='jobs')renderJobs();else refresh();}
for(const [input,last,kind] of [['#task-page','#task-page-count','tasks'],['#problem-page','#problem-page-count','problem'],['#jobs-page','#jobs-page-count','jobs']])$(input)?.addEventListener('change',()=>visitPage(input,last,kind));
function stepPage(delta,kind){setCurrentPage(currentPage()+delta);syncTableUrl(true);if(kind==='jobs')renderJobs();else refresh();}
$('#previous')?.addEventListener('click',()=>stepPage(-1,'tasks'));$('#next')?.addEventListener('click',()=>stepPage(1,'tasks'));
$('#problem-previous')?.addEventListener('click',()=>stepPage(-1,'problem'));$('#problem-next')?.addEventListener('click',()=>stepPage(1,'problem'));
$('#jobs-previous')?.addEventListener('click',()=>stepPage(-1,'jobs'));$('#jobs-next')?.addEventListener('click',()=>stepPage(1,'jobs'));
window.addEventListener('popstate',()=>{restoreTableUrl();if(tableKind()==='jobs'&&hasLoadedRemote)renderJobs();else if(tableKind())refresh();});
$('#sync')?.addEventListener('click',()=>startOperation(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/action?`+params({}),{action:'sync'}));
const syncMenu=$('#sync-menu'),syncMenuToggle=$('#sync-menu-toggle');
function closeSyncMenu(){if(!syncMenu)return;syncMenu.hidden=true;syncMenuToggle.setAttribute('aria-expanded','false');}
syncMenuToggle?.addEventListener('click',()=>{syncMenu.hidden=!syncMenu.hidden;syncMenuToggle.setAttribute('aria-expanded',String(!syncMenu.hidden));});
$('#sync-debug')?.addEventListener('click',()=>{closeSyncMenu();startOperation(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/action?`+params({}),{action:'sync_debug'});});
$('#sync-web-pages')?.addEventListener('click',async event=>{closeSyncMenu();const button=event.currentTarget;button.disabled=true;
 try{const result=await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/web-pages?`+params({}),{});
  // Optionally publish them with the user's own command and repeat time (both remembered per workflow), now and,
  // with a repeat time, again every so often until the job finishes.
  const key='slurmy-web-pages-copy:'+(jobData?.directory||jobData?.name||document.body.dataset.job);let saved=result.publish_command||'';if(!saved)try{saved=localStorage.getItem(key)||'';}catch{}
  const answer=await SlurmyDialog.text({title:'Web Pages Saved',message:`Saved ${result.files.slice(0,-1).join(', ')} and ${result.files.at(-1)} in ${slurmyPath(result.directory)}. Open them in any web browser; they work without Slurmy. To publish them, enter a command that copies them from that folder to your web server, e.g. scp * user@server:public_html/results.`,
   acceptLabel:'Publish',cancelLabel:'Close',input:{label:'Publish command',value:saved,placeholder:'scp * user@server:public_html/results',maxLength:1000,code:true,empty:'Enter a publish command, or choose Close.'},
   number:{label:'Repeat export and publish every (seconds)',value:result.repeating?.interval||result.publish_repeat||0,help:'0 means no repeat. Otherwise at least 60; repeating stops when the job finishes, or when you publish again with 0.',validate:value=>value&&value<60?'Repeat every 0 seconds (no repeat) or at least 60.':''}});
  if(answer){
   const command=answer.value;try{localStorage.setItem(key,command);}catch{}
   const status=$('#connection'),before=status?.textContent;if(status)status.textContent='Publishing web pages…';
   let published;try{published=await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/web-pages/publish?`+params({}),{command,repeat:answer.number});}finally{if(status&&status.textContent==='Publishing web pages…')status.textContent=before;}
   const repeat=published.repeating?`\n\nRepeating every ${published.repeating.interval} s until the job finishes.`:answer.number&&!published.running?'\n\nThe job has finished, so there is nothing to repeat.':'';
   await SlurmyDialog.inform({title:published.ok?'Web Pages Published':'Web Pages Not Published',message:published.message+(published.output.trim()?'\n\n'+published.output.trim():'')+repeat});
   showPublishing(published.repeating);
  }}
 catch(error){await SlurmyDialog.inform({title:'Web Pages Not Saved',message:error.message});}
 finally{button.disabled=false;}});
// The job page shows a running publish schedule, with a Stop button.
function showPublishing(state){
 const line=$('#publish-status');if(!line)return;line.hidden=!state;if(!state)return;
 const clock=epoch=>new Date(epoch*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
 text('#publish-status-text',`Publishing web pages every ${state.interval} s · last ${clock(state.last)} ${state.ok?'✓':'✗'} ${state.message} · next ${clock(state.next)}`);
}
$('#publish-stop')?.addEventListener('click',async()=>{try{await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/web-pages/stop?`+params({}),{});}catch{}showPublishing(null);});
// Downloads go to TOP/TYPE/JOB; TOP is job-results unless chosen here. Each download folder's
// hidden record says what it holds, so a newly chosen TOP starts with a full download.
async function showDownloadFolder(){
 const button=$('#sync');if(!button||!document.body.dataset.job)return null;
 try{const info=await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/download-folder?`+params({}));
  button.title=`Download to ${slurmyPath(info.root)}/standard/${info.folder}`;return info;}catch{return null;}
}
$('#sync-folder')?.addEventListener('click',async event=>{closeSyncMenu();const control=event.currentTarget;
 const info=await showDownloadFolder();if(!info)return;
 let chosen=null;
 try{const picked=await api('/api/native-pick',{kind:'directory',start:info.root,title:'Choose the top-level folder for this job’s downloads'});
  if(picked.cancelled)return;if(picked.path)chosen=picked.path;}catch{}
 if(!chosen){
  chosen=await SlurmyDialog.text({title:'Download Folder',
   message:`Downloads of this job go to TOP/standard/${info.folder} (and TOP/debug/…, TOP/starexec/…, TOP/web-pages/… for the other kinds). After choosing another folder, the next download there is a full one. The default is ${slurmyPath(info.default)}.`,
   acceptLabel:'Use this folder',input:{label:'Top-level download folder (TOP)',value:slurmyPath(info.root),maxLength:4096,code:true,
    validate:value=>/^(\/|~|slurmy:)/.test(value.trim())?'':'Enter an absolute path (starting with / or ~), or a slurmy: path.'}});
  if(chosen===null)return;
 }
 try{const result=await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/download-folder?`+params({}),{root:chosen});
  await showDownloadFolder();
  notice(result.root===info.root?`Downloads still go to ${slurmyPath(result.root)}.`:`Downloads now go to ${slurmyPath(result.root)}/standard/${result.folder} (and its debug, starexec and web-pages folders); the next download is a full one.`);}
 catch(error){notice(error.message);}
});
if(document.body.dataset.page==='job')showDownloadFolder();
$('#sync-starexec')?.addEventListener('click',()=>{closeSyncMenu();startOperation(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/action?`+params({}),{action:'sync_starexec'});});
// Incremental downloads: only what completed or changed since the previous download in that format.
$('#sync-all')?.addEventListener('click',()=>{closeSyncMenu();$('#sync')?.click();});
$('#sync-incremental')?.addEventListener('click',()=>{closeSyncMenu();startOperation(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/action?`+params({}),{action:'sync',incremental:true});});
$('#sync-starexec-incremental')?.addEventListener('click',()=>{closeSyncMenu();startOperation(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/action?`+params({}),{action:'sync_starexec',incremental:true});});
$('#stop-job')?.addEventListener('click',()=>startOperation(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/action?`+params({}),{action:'stop'}));
$('#resume-job')?.addEventListener('click',async event=>{const start=jobData?.state==='PREPARED';if(start&&host!=='local'&&!await reservationReady(event.currentTarget)){jobActionControls();return;}startOperation(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/action?`+params({}),{action:start?'start':'resume'});});

$('#delete-job')?.addEventListener('click',event=>deleteJob(document.body.dataset.job,event.currentTarget,true));
const submitMenu=$('#submit-menu'),submitMenuToggle=$('#submit-menu-toggle');
function closeSubmitMenu(){if(!submitMenu)return;submitMenu.hidden=true;submitMenuToggle.setAttribute('aria-expanded','false');}
submitMenuToggle?.addEventListener('click',()=>{submitMenu.hidden=!submitMenu.hidden;submitMenuToggle.setAttribute('aria-expanded',String(!submitMenu.hidden));});
document.addEventListener('click',event=>{if(submitMenu&&!event.target.closest('#submit-menu-toggle')&&!event.target.closest('#submit-menu'))closeSubmitMenu();if(syncMenu&&!event.target.closest('#sync-menu-toggle')&&!event.target.closest('#sync-menu'))closeSyncMenu();});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&submitMenu&&!submitMenu.hidden){closeSubmitMenu();submitMenuToggle.focus();}});
function fitJobName(){const input=$('#new-job-name');if(input)input.style.width=`${Math.min(60,Math.max(24,input.placeholder.length+9,(input.value||input.placeholder).length+4))}ch`;}
// A name that was typed stays when moving between the workflow's tabs, until a job is dispatched.
const jobNameKey='slurmy-job-name:'+(document.body.dataset.directory||'');
{const input=$('#new-job-name');if(input){let typed='';try{typed=sessionStorage.getItem(jobNameKey)||'';}catch{}if(typed){input.value=typed;input.dataset.edited='true';}fitJobName();
 input.addEventListener('input',()=>{input.dataset.edited=input.value.trim()?'true':'';try{sessionStorage.setItem(jobNameKey,input.value.trim());}catch{}fitJobName();});
 if(page==='new'&&document.body.dataset.directory)api('/api/jobs?'+params({directory:document.body.dataset.directory})).then(data=>offerJobName(data.default_name)).catch(()=>{});}}
function workflowAction(action){closeSubmitMenu();if(action!=='prepare')try{sessionStorage.removeItem(jobNameKey);}catch{}startOperation('/api/workflow/action?'+params({directory:document.body.dataset.directory}),{action,name:(input=>input&&(input.dataset.edited||input.dataset.defaultLoaded)?input.value:'')($('#new-job-name'))});}
$('#prepare')?.addEventListener('click',()=>workflowAction('prepare'));
// Dispatching with a SLURM reservation: check first that it exists, is current, and admits you.
async function reservationReady(button){
 const directory=document.body.dataset.directory||jobData?.directory;if(!directory)return true;
 const label=button?.textContent;if(button){button.disabled=true;button.dataset.busy='true';button.textContent='Checking reservation…';}
 try{
  const result=await api('/api/workflow/reservation-check?'+params({directory}));
  if(!result.reservation)return true;
  if(result.unavailable){
   return await SlurmyDialog.choose({title:'Reservation Not Checked',message:`${result.unavailable} Dispatch anyway? SLURM rejects the job if reservation ${result.reservation} cannot be used.`,choices:[{value:'go',label:'Dispatch anyway'}]})==='go';
  }
  if(result.errors.length){
   await SlurmyDialog.inform({title:'Reservation Cannot Be Used',message:result.errors.join(' ')+' Change or remove the reservation in 5 · SLURM Settings, then dispatch again.'});
   return false;
  }
  if(result.warnings.length){
   return await SlurmyDialog.choose({title:'Check the Reservation',message:result.warnings.join(' ')+' Dispatch anyway?',choices:[{value:'go',label:'Dispatch'}]})==='go';
  }
  return true;
 }catch(error){notice(error.message);return false;}
 finally{if(button){delete button.dataset.busy;button.disabled=false;button.textContent=label;}}
}
$('#submit')?.addEventListener('click',async event=>{if(await reservationReady(event.currentTarget))workflowAction('prepare-submit');});
$('#submit-only')?.addEventListener('click',async()=>{closeSubmitMenu();if(await reservationReady($('#submit')))workflowAction('submit');});
// Workflow names are folder names: letters, digits, hyphens and underscores, as typed.
// "Already exists" ignores letter case, as macOS folders do.
const WORKFLOW_NAME=/^[A-Za-z0-9][A-Za-z0-9_-]*$/,WORKFLOW_NAME_RULE='Use letters, numbers, hyphens and underscores, starting with a letter or number.';
window.SlurmyWorkflowName={pattern:WORKFLOW_NAME,rule:WORKFLOW_NAME_RULE};
async function renameWorkflow(directory,name,control){
 if(control.disabled)return;
 control.disabled=true;
 try{
  const chosen=await SlurmyDialog.text({title:'Rename Workflow',message:'The folder is renamed too. Previously submitted jobs remain linked.',acceptLabel:'Rename',input:{label:'Workflow name',value:name,maxLength:100,validate:value=>WORKFLOW_NAME.test(value)?'':WORKFLOW_NAME_RULE}});
  if(chosen===null||chosen===name)return;
  const data=await api('/api/workflows/name?'+params({directory}),{name:chosen});
  location.href=page==='workflow'?'/workflow?'+params({directory:data.directory}):'/workflows?'+params({});
 }catch(error){notice(error.message);}finally{control.disabled=false;}
}
document.querySelectorAll('.rename-workflow').forEach(control=>control.addEventListener('click',()=>renameWorkflow(control.dataset.directory,control.dataset.name,control)));
// A new workflow starts by naming it; the editor then opens at its first step.
window.askNewWorkflowName=async existing=>{
 const taken=new Set((existing||[]).map(name=>String(name).toLowerCase()));
 return SlurmyDialog.text({title:'New Workflow',message:'Name the new workflow. It is saved in workflows/my-workflows under this name; you can rename it later on the Workflows page.',acceptLabel:'Create workflow',
  input:{label:'Workflow name',value:'',placeholder:'my-workflow',maxLength:100,
   validate:value=>!WORKFLOW_NAME.test(value)?WORKFLOW_NAME_RULE:taken.has(value.toLowerCase())?'A workflow with this name already exists.':''}});
};
$('#new-workflow')?.addEventListener('click',async event=>{
 let existing=[];try{existing=JSON.parse(event.currentTarget.dataset.existingNames||'[]');}catch{}
 const name=await window.askNewWorkflowName(existing);
 if(name)location.href='/new?'+params({name});
});
async function duplicateWorkflow(directory,workflowName,control){
 if(control.disabled)return;
 control.disabled=true;
 try{
  // Suggest the plain workflow (folder) name, never the page title with its counts.
  const base=String(directory||'').split('/').filter(Boolean).pop()||String(workflowName||'workflow');
  const suggested=base.replace(/^example-/,'');
  const name=await SlurmyDialog.text({title:'Copy Workflow',message:'Create an editable copy in Your Workflows.',acceptLabel:'Create copy',input:{label:'New workflow name',value:suggested,maxLength:100,validate:value=>WORKFLOW_NAME.test(value)?'':WORKFLOW_NAME_RULE}});
  if(name===null)return;
  const data=await api('/api/workflows/duplicate?'+params({directory}),{name:name.trim()});location.href='/workflow?'+params({directory:data.directory});
 }catch(error){notice(error.message);}finally{control.disabled=false;}
}
$('#duplicate')?.addEventListener('click',event=>duplicateWorkflow(document.body.dataset.directory,document.querySelector('h1')?.textContent||'workflow',event.currentTarget));
document.querySelectorAll('.duplicate-workflow-card').forEach(control=>control.addEventListener('click',()=>duplicateWorkflow(control.dataset.directory,control.dataset.name,control)));
async function deleteWorkflow(directory,name,control){
 if(control.disabled)return;
 control.disabled=true;
 let cancelled=false;
 try{
  // Always asked, every time: a remembered choice could delete without confirmation.
  try{localStorage.removeItem('slurmy-workflow-delete-choice');}catch{}
  const mode=await SlurmyDialog.choose({title:'Delete Workflow?',danger:true,
   message:`How would you like to delete “${name}”? Moving it to the recovery archive lets you recover its files later. Permanent deletion cannot be undone. Submitted jobs remain in the Jobs list either way.`,
   choices:[{value:'archive',label:'Move to recovery archive',secondary:true},{value:'permanent',label:'Delete permanently',danger:true}]});
  if(mode===null){cancelled=true;return;}
  await api('/api/workflows/delete?'+params({directory}),{name,permanent:mode==='permanent'});
  location.href='/workflows?'+params({deleted:name,permanent:mode==='permanent'?'1':'0'});
 }catch(error){notice(error.message);}finally{control.disabled=false;if(cancelled)control.focus();}
}
$('#delete-workflow')?.addEventListener('click',event=>{
 // The workflow's own (folder) name: the page title also carries its solver count.
 const directory=document.body.dataset.directory;
 deleteWorkflow(directory,String(directory||'').split('/').filter(Boolean).pop()||'',event.currentTarget);
});
document.querySelectorAll('.delete-workflow-card').forEach(control=>control.addEventListener('click',()=>{
 deleteWorkflow(control.dataset.directory,control.dataset.name,control);
}));
async function poll(){
 await refresh();
 if((page==='job'||page==='problem')&&autoRefreshPercent>=100&&!lastRefreshMeta.stale)return;
 const interval=loadingSnapshot?1000:(page==='job'||page==='problem')&&autoRefreshTotal>10000?30000:10000;
 setTimeout(poll,interval);
}if(['jobs','job','workflow','problem'].includes(page))poll();

// Portable definitions include solver/runtime files, build sources and selected problems.
document.querySelectorAll('.download-workflow-card').forEach(control=>control.addEventListener('click',async()=>{
 const label=control.textContent;control.disabled=true;control.textContent='Packaging…';
 try{
  const response=await fetch('/api/workflows/export?'+params({directory:control.dataset.directory}),{method:'POST',headers:{'X-CSRF-Token':csrf}});
  if(!response.ok){const error=await response.json();throw new Error(error.error||'Could not package workflow.');}
  const blob=await response.blob(),url=URL.createObjectURL(blob),anchor=document.createElement('a');
  anchor.href=url;anchor.download=control.dataset.name+'.slurmy.tgz';document.body.append(anchor);anchor.click();anchor.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);
 }catch(error){notice(error.message);}finally{control.disabled=false;control.textContent=label;}
}));
$('#upload-workflow')?.addEventListener('click',()=>$('#workflow-upload-file').click());
$('#workflow-upload-file')?.addEventListener('change',async event=>{
 const file=event.target.files[0];if(!file)return;
 const proposed=file.name.replace(/\.slurmy\.tgz$|\.tar\.gz$|\.tgz$/i,'').replace(/[^A-Za-z0-9_-]+/g,'-').replace(/^[-_]+/,'')||'imported-workflow';
 const name=await SlurmyDialog.text({title:'Import Workflow',message:'Choose a name for the uploaded workflow.',acceptLabel:'Import workflow',input:{label:'Workflow name',value:proposed+'-imported',maxLength:100,validate:value=>WORKFLOW_NAME.test(value)?'':WORKFLOW_NAME_RULE}});
 if(name===null){event.target.value='';return;}
 const control=$('#upload-workflow');control.disabled=true;control.textContent='Importing…';
 try{
  const data=new FormData();data.append('workflow',file);data.append('name',name.trim());
  const response=await fetch('/api/workflows/import?'+params({}),{method:'POST',headers:{'X-CSRF-Token':csrf},body:data});
  const result=await response.json();if(!response.ok)throw new Error(result.error||'Could not import workflow.');
  location.href='/workflow?'+params({directory:result.directory});
 }catch(error){notice(error.message);}finally{control.disabled=false;control.textContent='↑ Upload workflow';event.target.value='';}
});

let replacingWorkflowFile=null;
document.querySelectorAll('.workflow-file-actions').forEach(actions=>actions.addEventListener('click',event=>event.stopPropagation()));
document.querySelectorAll('.replace-workflow-file').forEach(control=>control.addEventListener('click',()=>{
 replacingWorkflowFile=control.dataset.file;
 $('#workflow-file-replacement').click();
}));
$('#workflow-file-replacement')?.addEventListener('change',async event=>{
 const file=event.target.files[0],name=replacingWorkflowFile;if(!file||!name)return;
 const status=$('#workflow-file-status'),controls=[...document.querySelectorAll('.replace-workflow-file')];
 controls.forEach(control=>control.disabled=true);lockWorkflowActions(true);status.hidden=false;status.className='validation';
 status.replaceChildren(el('span',undefined,'spinner'),document.createTextNode(` Validating ${name} and updating the workflow…`));
 try{
  const data=new FormData();data.append('replacement',file);data.append('file',name);
  const response=await fetch('/api/workflows/files/replace?'+params({directory:document.body.dataset.directory}),{method:'POST',headers:{'X-CSRF-Token':csrf},body:data});
  const result=await response.json();if(!response.ok)throw new Error(result.error||'Could not replace workflow file.');
  location.reload();
 }catch(error){status.className='validation invalid';status.textContent=error.message;}
 finally{controls.forEach(control=>control.disabled=false);lockWorkflowActions(false);event.target.value='';}
});

// Per-SSH-host scheduler transport; credentials never leave the local server.
const connectionPanel=$('#connection-settings');
connectionPanel?.addEventListener('toggle',async event=>{
 if(event.newState!=='open')return;
 text('#connection-host',$('#host').value||'this computer');text('#connection-status','Loading settings…');
 try{const value=await api('/api/connection?'+params({host:$('#host').value}));if(value.mode==='local'){for(const [id,key] of [['local-max-cores','max_cores'],['local-max-batches','max_parallel_batches'],['local-memory','memory_mib'],['local-tptp-root','tptp_root']])$('#'+id).value=value[key];text('#connection-status','');return;}$('#connection-mode').value=value.mode;$('#connection-url').value=value.url;$('#connection-version').value=value.version;connectionFields();text('#connection-status','');}catch(error){text('#connection-status',error.message);}
});
function connectionFields(){$('#connection-api-fields').hidden=$('#connection-mode').value!=='rest';}
$('#connection-mode')?.addEventListener('change',connectionFields);
$('#connection-save')?.addEventListener('click',async()=>{
 const button=$('#connection-save');button.disabled=true;
 try{await api('/api/connection?'+params({host:$('#host').value}),(host==='local'?{max_cores:$('#local-max-cores').value,max_parallel_batches:$('#local-max-batches').value,memory_mib:$('#local-memory').value,tptp_root:$('#local-tptp-root').value}:{mode:$('#connection-mode').value,url:$('#connection-url').value,version:$('#connection-version').value}));text('#connection-status','Saved. New requests use this connection.');}
 catch(error){text('#connection-status',error.message);}finally{button.disabled=false;}
});
$('#connection-test')?.addEventListener('click',async()=>{
 const button=$('#connection-test');button.disabled=true;text('#connection-status','Testing saved connection…');
 try{const value=await api('/api/connection/test?'+params({host:$('#host').value}),{});text('#connection-status',value.message);}
 catch(error){text('#connection-status',error.message);}finally{button.disabled=false;}
});
// Reconnect across server restarts. Each page checks /health (which also tells a
// starting server that a tab is already open, so it doesn't open another). When a
// different server instance answers, the page reloads to get a fresh session; the
// workflow builder asks first so unsaved edits are not lost.
(()=>{let boot=null,asked=false;
 const restarted=()=>{if(document.body.dataset.page!=='new'){location.reload();return;}if(asked)return;asked=true;const node=$('#notice');if(!node)return;node.replaceChildren(document.createTextNode('Slurmy restarted. Copy any unsaved values, then '),Object.assign(el('a','reload this page'),{href:location.href}),document.createTextNode(' to keep working.'));node.hidden=false;};
 const check=async()=>{let down=false;try{const response=await fetch('/health?tab=1',{cache:'no-store'});const data=await response.json();if(boot&&data.boot&&data.boot!==boot){restarted();}else if(!boot)boot=data.boot;}catch{down=true;}setTimeout(check,down?1000:4000);};
 check();})();
// Solver-Problem Pairs table: problems × solvers (status, CPU and WC time per pair), loaded only while open.
(()=>{const pane=$('#pairs-matrix');if(!pane)return;
 // Columns with equal Success counts are ordered by average CPU or WC time (faster first), as chosen.
 // Solver columns are sorted by successes (with the tie-break) or by name.
 // The same orders as Sort solvers in the workflow editor, and by successes. Those by dependency are offered only
 // when a solver of this job uses the results of another.
 const MATRIX_ORDERS=['successes','added','name','dependency-name','dependency-added'];let matrixLinked=false;
 let matrixColumns='successes';try{const saved=localStorage.getItem('slurmy-matrix-columns');if(MATRIX_ORDERS.includes(saved))matrixColumns=saved;}catch{}
 const columnsSelect=$('#matrix-columns');
 function showMatrixColumns(){
  if(columnsSelect){
   const offered=columnsSelect.querySelector('[value="dependency-name"]');
   if(matrixLinked&&!offered)for(const [value,label] of [['dependency-name','By dependency – alphabetically'],['dependency-added','By dependency – in the order added']]){const option=el('option',label);option.value=value;columnsSelect.append(option);}
   if(!matrixLinked&&offered)columnsSelect.querySelectorAll('[value^="dependency-"]').forEach(option=>option.remove());
   columnsSelect.value=matrixLinked?matrixColumns:matrixColumns.replace('dependency-','');
  }
  const tie=$('#matrix-tiebreak')?.closest('label');if(tie)tie.hidden=matrixColumns!=='successes';
 }
 columnsSelect?.addEventListener('change',()=>{matrixColumns=columnsSelect.value;try{localStorage.setItem('slurmy-matrix-columns',matrixColumns);}catch{}window.saveJobView?.({matrixSolvers:matrixColumns});showMatrixColumns();page=0;load();});
 const matrixTieBreak=$('#matrix-tiebreak');showMatrixColumns();try{const saved=localStorage.getItem('slurmy-matrix-tiebreak');if(matrixTieBreak&&['cpu','wall'].includes(saved))matrixTieBreak.value=saved;}catch{}
 const table=$('#pairs-matrix-table'),orderSelect=$('#matrix-order'),size=$('#matrix-page-size'),label=$('#matrix-page-label'),previous=$('#matrix-previous'),next=$('#matrix-next');
 const searchField=$('#matrix-search'),pathsButton=$('#matrix-paths');
 let order='workflow',page=0,request=0,lastPage=0,lastData=null;
 // Problems are shown by file name, or by full path when chosen (remembered in this browser).
 let fullPaths=false;try{fullPaths=localStorage.getItem('slurmy-matrix-paths')==='full';}catch{}
 function showMatrixPaths(){if(pathsButton)pathsButton.textContent=fullPaths?'Show file names':'Show full paths';}
 showMatrixPaths();
 pathsButton?.addEventListener('click',()=>{fullPaths=!fullPaths;try{localStorage.setItem('slurmy-matrix-paths',fullPaths?'full':'name');}catch{}showMatrixPaths();if(lastData)render(lastData);});
 const perPage=()=>Math.max(1,Math.min(10000,Math.floor(Number(size.value))||100));
 // "154/122ms", "3.20/3.30s" or "600/598s": CPU and WC time sharing one unit.
 function pairTimes(cpu,wall){
  const values=[cpu,wall];if(values.every(value=>value==null))return '';
  const largest=Math.max(...values.filter(value=>value!=null));
  const format=largest<1?value=>String(Math.round(value*1000)):largest<100?value=>value.toFixed(2):value=>String(Math.round(value));
  return values.map(value=>value==null?'—':format(value)).join('/')+(largest<1?'ms':'s');
 }
 function cell(entry){
  const td=el('td',undefined,'matrix-cell');
  if(!entry){td.textContent='—';td.classList.add('matrix-missing');return td;}
  // Unfinished (INP) pairs show their own state (queued, pending, running) where others show times.
  const times=entry.finished===false&&entry.state?stateLabel(entry.state):pairTimes(entry.cpu,entry.wall);
  // Status on the left, the two times on the right of the cell.
  const line=el('div',undefined,'matrix-entry');line.append(el('span',entry.code,'matrix-code'));if(entry.display)line.append(el('span',entry.display,'matrix-display'));if(times)line.append(el('span',times,'matrix-times'));td.append(line);
  const unfinished=entry.finished===false||/^(pending|running|INP)$/.test(entry.code);
  td.classList.add(unfinished?'matrix-unfinished':entry.success?'matrix-success':'matrix-nosuccess');
  if(selectedOutcomes.length&&!selectedCell(entry))td.classList.add('matrix-dimmed');
  td.title=entry.finished===false?`${entry.label} · ${stateLabel(entry.state||'not finished')}\nClick to show this pair's details`:`${entry.label}${entry.display?` · ${entry.display}`:''}\nCPU ${duration(entry.cpu)} · WC ${duration(entry.wall)}\nClick to show this pair's output`;
  td.tabIndex=0;td.dataset.taskId=entry.id;td.classList.add('matrix-clickable');return td;
 }
 function render(data){
  const jobId=encodeURIComponent(document.body.dataset.job);
  const head=el('thead'),headRow=el('tr'),corner=el('th','Problem');corner.scope='col';headRow.append(corner);
  for(const [index,solver] of data.solvers.entries()){const th=el('th',data.headings?.[index]||solver);th.scope='col';th.title=solver;headRow.append(th);}
  const successRow=el('tr','', 'matrix-success-row'),successLabel=el('th','Summary');successLabel.scope='row';successLabel.title='Successes/NoSuccesses/number of problems for each solver, for the problems found by the search and the selected statuses (on all pages)';
  successRow.append(successLabel,...data.solvers.map((solver,index)=>{const counts=data.summary?.[index]||{success:data.success[index],no_success:0,problems:0};const th=el('th',`${counts.success.toLocaleString()}/${counts.no_success.toLocaleString()}/${counts.problems.toLocaleString()}`,'matrix-total');th.title=`${solver}: ${counts.success} Success, ${counts.no_success} NoSuccess, ${counts.problems} problems`;return th;}));
  // Average CPU/WC time of each solver's successful pairs (those counted in the Summary row).
  const timesRow=el('tr','','matrix-success-row matrix-times-row'),timesLabel=el('th','Success CPU/WC');timesLabel.scope='row';timesLabel.title='Average CPU/WC time of each solver’s successful solver-problem pairs';
  timesRow.append(timesLabel,...data.solvers.map((solver,index)=>{const counts=data.summary?.[index]||{};const th=el('th',pairTimes(counts.success_cpu,counts.success_wall)||'—','matrix-total');th.title=`${solver}: average CPU/WC time of its successful pairs`;return th;}));
  head.append(headRow,successRow,timesRow);
  const body=el('tbody');
  for(const row of data.rows){
   const tr=el('tr'),name=el('th');name.scope='row';const first=row.cells.find(Boolean);
   const shown=fullPaths?row.problem:row.name;
   const text=first?link(shown,`/jobs/${jobId}/problems/${first.id}?`+params({})):el('span',shown);text.classList.add('problem-name');text.title=row.problem;name.append(text);
   tr.append(name,...row.cells.map(cell));body.append(tr);
  }
  if(!data.rows.length){const tr=el('tr'),td=el('td',data.all_problems?'No matching problems.':'No solver-problem pairs yet.');td.colSpan=data.solvers.length+1;tr.append(td);body.append(tr);}
  table.replaceChildren(head,body);
  lastPage=Math.max(0,Math.ceil(data.total_problems/data.per_page)-1);
  const filtered=selectedOutcomes.length>0,someSolvers=selectedSolvers.length>0,searched=Boolean(searchField?.value.trim())||Boolean(selectedFollowing);
  label.textContent=`${filtered||searched?`${data.total_problems.toLocaleString()} of ${(data.all_problems??data.total_problems).toLocaleString()} problems match`:`${data.total_problems.toLocaleString()} problems`} · ${someSolvers?`${data.solvers.length} of ${data.all_solvers??data.solvers.length}`:data.solvers.length} solvers · page ${data.page+1} of ${lastPage+1}`;
  $('#matrix-filter').hidden=!filtered&&!someSolvers;
  $('#matrix-filter-label').textContent=[selectedFollowing?`Showing problems ${selectedFollowing.text}`:'',filtered?`Showing problems with: ${selectedOutcomes.map(item=>outcomeName(item)+(item.source?` (${outcomeSource(item.source)})`:'')).join(', ')}`:'',someSolvers&&!selectedFollowing?`Solvers: ${selectedSolvers.join(', ')}`:''].filter(Boolean).join(' · ');
  previous.disabled=data.page<=0;next.disabled=data.page>=lastPage;
 }
 // The statuses selected in the Results Overview, and the search text, filter the table (and the CSV) to matching problems.
 function query(values){const search=new URLSearchParams(params({...values,tie:matrixTieBreak?.value||'cpu',columns:matrixColumns}));for(const item of selectedOutcomes){search.append('outcome',item.label);search.append('origin',item.source||'');}for(const solver of selectedSolvers)search.append('solver',solver);if(selectedFollowing){search.set('solved',selectedFollowing.solver);if(selectedFollowing.by){search.set('by',selectedFollowing.by);search.set('bylabel',selectedFollowing.outcome.label);search.set('byorigin',selectedFollowing.outcome.source||'');}}const text=searchField?.value.trim();if(text)search.set('search',text);return search.toString();}
 const selectedCell=entry=>selectedOutcomes.some(item=>item.label===entry.outcome?.[0]&&(item.source||'')===(entry.outcome?.[1]||''));
 async function load(){
  if(!pane.open)return;const mine=++request;
  try{const data=await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/matrix?`+query({order,page,per_page:perPage()}));if(mine===request){lastData=data;if(matrixLinked!==Boolean(data.linked)){matrixLinked=Boolean(data.linked);showMatrixColumns();}render(data);}}
  catch(error){if(mine===request)label.textContent=error.message;}
 }
 async function openPair(cellNode){
  const id=cellNode?.dataset.taskId;if(!id)return;
  try{openOutput(await api(`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/tasks/${id}?`+params({})));}catch(error){notice(error.message);}
 }
 table.addEventListener('click',event=>openPair(event.target.closest('td[data-task-id]')));
 table.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){const target=event.target.closest('td[data-task-id]');if(target){event.preventDefault();openPair(target);}}});
 pane.addEventListener('toggle',()=>{if(pane.open)load();});
 matrixTieBreak?.addEventListener('change',()=>{try{localStorage.setItem('slurmy-matrix-tiebreak',matrixTieBreak.value);}catch{}window.saveJobView?.({matrixTie:matrixTieBreak.value});page=0;load();});
 orderSelect.addEventListener('change',()=>{order=orderSelect.value;try{localStorage.setItem('slurmy-matrix-problem-order',order);}catch{}window.saveJobView?.({matrixProblems:order});showProblemOrder();page=0;load();});
 // The problem order is remembered across visits, like the solver order.
 function showProblemOrder(){orderSelect.value=order;}
 try{if(localStorage.getItem('slurmy-matrix-problem-order')==='name')order='name';}catch{}showProblemOrder();
 // The workflow's last sort order (see applyJobView) replaces this browser's when the job loads.
 window.addEventListener('slurmy-job-view',event=>{const view=event.detail||{};
  if(MATRIX_ORDERS.includes(view.matrixSolvers))matrixColumns=view.matrixSolvers;
  if(matrixTieBreak&&['cpu','wall'].includes(view.matrixTie))matrixTieBreak.value=view.matrixTie;
  if(['workflow','name'].includes(view.matrixProblems))order=view.matrixProblems;
  showMatrixColumns();showProblemOrder();page=0;if(pane.open)load();});
 previous.addEventListener('click',()=>{if(page>0){page--;load();}});
 next.addEventListener('click',()=>{if(page<lastPage){page++;load();}});
 size.addEventListener('change',()=>{page=0;load();});
 let findTimer;searchField?.addEventListener('input',()=>{clearTimeout(findTimer);findTimer=setTimeout(()=>{page=0;load();},300);});
 // The CSV holds every problem (not just this page), in the current order.
 $('#matrix-download').addEventListener('click',()=>{location.href=`/api/jobs/${encodeURIComponent(document.body.dataset.job)}/matrix.csv?`+query({order});});
 $('#clear-matrix-filter').addEventListener('click',()=>clearOutcomeSelection());
 // Selections only filter the table; the user opens and scrolls to it when ready.
 window.showPairsMatrixSelection=()=>{page=0;load();};
 window.refreshPairsMatrix=()=>{if(pane.open)load();};
})();

