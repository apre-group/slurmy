// The data to save, and the suggested batch size with its explanation.
import {form, fullPath} from './editor-base.js';
import {postField} from './editor-checks.js';
import {workflowResourceValues} from './editor-open.js';
import {sourceValue} from './editor-problem-names.js';
import {solverCards} from './editor-solver-list.js';
import {rootValue, updateStepStates} from './editor-status.js';
import {step} from './editor-steps.js';

 function fields(card){return Object.fromEntries([...card.querySelectorAll('[name]')].map(n=>[n.name,n.type==='checkbox'?n.checked:n.value]));}
 function payload(){const names=['name','partition','account','reservation','batch_size','max_outstanding','pair_order','mode','jobpairs','configurations_file','building_mode','building_file','limiter_mode','limiter_file','limiter'];const data=Object.fromEntries(names.map(n=>[n,rootValue(n)]));data.host=rootValue('host');data.postprocessor=Object.fromEntries(['mode','directory','command','timeout'].map(key=>[key,postField($('#workflow-postprocessing'),key).value]));data.get_computer_info=form.querySelector('[name="get_computer_info"]').checked;const cards=solverCards();data.configurations=cards.map(card=>{const row=fields(card);for(const key of Object.keys(row))if(key.startsWith('build_'))delete row[key];row.cpus='auto';return row;});data.resources=[...document.querySelectorAll('.resource')].sort((a,b)=>Number(a.dataset.resourceOrder)-Number(b.dataset.resourceOrder)).filter(node=>data.mode!=='interactive'||node.dataset.resourceRole==='limiter').map(node=>({...fields(node),...(node._rootInput?{root:node._rootInput.value}:{}),role:node.dataset.resourceRole}));if(data.mode==='interactive'&&data.building_mode==='create'){const seen=new Map();for(const card of cards){const value=fields(card);const resource={role:'solver',root:value.solver_directory,mode:value.build_mode,source:value.build_source,script:value.build_script,build_policy:value.build_policy,build_parallel:value.build_parallel,artifact:value.build_mode==='script'?solverArtifact(value.command,value.solver_directory):''};const previous=seen.get(resource.root);if(previous){if(resource.mode!=='none'&&previous.mode!=='none'&&JSON.stringify(resource)!==JSON.stringify(previous))throw new Error(`Conflicting build settings for solver root ${resource.root}`);if(previous.mode==='none'&&resource.mode!=='none')Object.assign(previous,resource);}else{seen.set(resource.root,resource);data.resources.push(resource);}}}data.globs=[...document.querySelectorAll('[name="glob"]')].map(sourceValue);data.problem_selections=[...document.querySelectorAll('[name="problem_selection"]')].map(n=>n.value);data.problem_selection_files=[...document.querySelectorAll('#globs .glob-row')].map(row=>row._nameFiles||[]);data.problem_selection_modes=[...document.querySelectorAll('.problem-names-mode')].map(n=>n.value);data.pair_resources=workflowResourceValues();data.axiom_mode='custom';data.axiom_globs=[...document.querySelectorAll('[name="axiom_glob"]')].map(sourceValue);return data;}
 function solverArtifact(command,root){if(/^(?:\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*|exec)\s+)*\s*cluster:/.test(command))throw new Error('A cluster: executable already exists on the cluster; choose No build for this solver.');const executable=command.trim().match(/^(?:'([^']+)'|"([^"]+)"|(\S+))/)?.slice(1).find(Boolean)||'';if(!executable)throw new Error('Enter the solver command before configuring its build.');root=fullPath(root);const path=executable.startsWith(root+'/')?executable.slice(root.length+1):executable.replace(/^\.\//,'');if(path.startsWith('/')||path==='..'||path.startsWith('../')||path.includes('/../')||path.includes('{{'))throw new Error('For a remote build, start the solver command with an executable relative to the solver root.');return path;}
 const batchInput=form.querySelector('[name="batch_size"]');
 let batchRequest=0,batchTimer=null,lastBatchSuggestion=null;
 const batchDialog=$('#batch-explanation-dialog');let lastBatchPlan=null;
 function renderBatchExplanation(data){
  if(rootValue('host')==='local'){text('#batch-explanation-content',`There are ${data.total_pairs} solver-problem pairs. Using half the local CPU capacity gives ${data.assumed_parallelism} parallel batches; dividing the pairs by that capacity and rounding up suggests ${data.batch_size} pairs per batch. Local batches queue automatically without a SLURM submission or WC time limit. CPU and memory budgets are configured under Connection on the Local Status page.`);return;}
  const content=$('#batch-explanation-content');content.replaceChildren();
  const flow=el('div',undefined,'batch-math-flow');content.append(flow);
  const amount=(number,singular,plural=singular+'s')=>`${number.toLocaleString()} ${number===1?singular:plural}`;
  function calculation(value){
   const code=el('code',undefined,'batch-calculation');let offset=0;
   for(const match of value.matchAll(/\b(?:floor|ceil|min|max)(?=\s*\()|\d[\d,]*(?:\.\d+)?|[÷×=+−<>()]/g)){
    if(match.index>offset)code.append(el('span',value.slice(offset,match.index),'math-unit'));
    code.append(el('span',match[0],/^(floor|ceil|min|max)$/.test(match[0])?'math-function':/^\d/.test(match[0])?'math-number':'math-operator'));
    offset=match.index+match[0].length;
   }
   if(offset<value.length)code.append(el('span',value.slice(offset),'math-unit'));
   return code;
  }
  function card(title,formula,explanation){const node=el('article',undefined,'batch-math-card');node.append(el('h3',title),calculation(formula),el('p',explanation));flow.append(node);return node;}
  function explain(node,formula,meaning){node.append(calculation(formula),el('p',meaning));}
  const pairs=amount(data.total_pairs,'solver-problem pair');
  const accountLimit=data.account_submit_limit===undefined?null:data.account_submit_limit;
  const accountSlots=accountLimit===null?'':`, ${amount(accountLimit,'account task slot')}`;
  // null: this job has no maximum (the setting is 0), or nothing limits its submitted tasks.
  const jobLimit=data.workflow_submit_limit,jobSlots=jobLimit===null?'':`, ${amount(jobLimit,'workflow task slot')}`,noLimit=data.submission_budget===null;
  card('1. Count the Work',data.problem_count===null?pairs:`${amount(data.configuration_count,'solver configuration')} × ${amount(data.problem_count,'distinct problem')} = ${pairs}`,data.problem_count===null?'Each explicit solver-problem pair is one row in the input file.':'Every solver is paired with every selected problem. Overlapping problem sources count only once.');
  const hardware=card('2. Find Parallel Capacity',amount(data.hardware_parallelism,'parallel batch','parallel batches')+' at full capacity',`${amount(data.node_count,'compute node')} in the selected partition. For each solver, calculate how many batches its cores and placement allow. Use the smallest capacity across solvers. This counts total capacity, not currently idle nodes.`);
  data.configuration_parallelism.forEach((count,index)=>{
   hardware.append(el('p',data.configuration_names[index],'batch-solver-name'));
   const groups=data.capacity_breakdown?.[index];
   const formula=groups?.map(group=>`${amount(group.nodes,'compute node')} × ${group.formula}`).join(' + ')||'Hardware capacity';
   hardware.append(calculation(`${formula} = ${amount(count,'parallel batch','parallel batches')}`));
  });
  const halfFormula=data.hardware_parallelism<2?`max(1 parallel batch, floor(${amount(data.hardware_parallelism,'parallel batch','parallel batches')} ÷ 2))`:`floor(${amount(data.hardware_parallelism,'parallel batch','parallel batches')} ÷ 2)`;
  const conservative=card('3. Assume Half the Capacity Is Available',`${halfFormula} = ${amount(data.assumed_hardware_parallelism,'assumed parallel batch','assumed parallel batches')}`,'Divide the hardware capacity by 2 to leave room for other cluster users. floor rounds DOWN to a whole batch; always allow at least one. This is a conservative assumption, not a measurement of current availability.');
  if(noLimit)conservative.append(el('p','This job has no maximum number of submitted SLURM tasks, and no account limit was reported, so only the hardware capacity counts.'));
  else explain(conservative,`min(${amount(data.assumed_hardware_parallelism,'assumed parallel batch','assumed parallel batches')}${jobSlots}${accountSlots}) = ${amount(data.assumed_parallelism,'parallel batch','parallel batches')}`,`A batch uses one SLURM task. min chooses the smallest allowance: the assumed hardware capacity${jobLimit===null?' and the reported account limit. This job has no maximum of its own.':', your workflow submission limit, and any reported account limit.'}`);
  const quotient=data.total_pairs/data.assumed_parallelism;
  const fraction=quotient.toLocaleString(undefined,{maximumSignificantDigits:4});
  explain(conservative,`ceil(${pairs} ÷ ${amount(data.assumed_parallelism,'parallel batch','parallel batches')}) = ${amount(data.balance_batch_size,'pair','pairs')}/batch`,`Dividing the pairs among the assumed parallel batches gives ${fraction} pairs per batch. ceil rounds UP so the batch size is a whole number: ${amount(data.balance_batch_size,'solver-problem pair')} per batch.${data.total_pairs<data.assumed_parallelism?' There are fewer pairs than parallel slots, so some slots are unused; no empty batches are created.':''}`);
  const fit=card('4. Fit the Submission Window',data.fit_batch_size?`At least ${amount(data.fit_batch_size,'solver-problem pair')} per batch`:'No batch size fits immediately','Any reported account limit includes your running and pending SLURM tasks in that account, including tasks outside Slurmy.');
  if(accountLimit===null){fit.append(el('p',`No account submission cap was reported for ${data.account||'the selected account'}. ${jobLimit===null?'This job has no maximum either, so all its batches can be submitted at once':'The workflow submission window applies'}; SLURM still enforces any account or QOS policy.`));}
  else if(data.account_active_tasks!==null){
   explain(fit,`max(0 task slots, ${amount(accountLimit,'account task slot')} − ${amount(data.account_active_tasks,'submitted task')}) = ${amount(data.account_free_slots,'free task slot')}`,'Subtract tasks already submitted by your cluster user. Do not count a negative number of free slots.');
  }else fit.append(el('p',`Current account usage is unknown; this estimate assumes ${accountLimit} free task slots.`));
  if(accountLimit!==null&&jobLimit!==null)explain(fit,`min(${amount(data.account_free_slots,'free account task slot')}, ${amount(jobLimit,'workflow task slot')}) = ${amount(data.submission_budget,'usable task slot')}`,'This is how many batches can be submitted together under both limits. Availability can change.');
  fit.append(el('p',`${amount(data.minimum_batches,'separate group')} must be kept separate because their SLURM allocation settings differ. Round each group’s batch count UP, then add the counts. ${noLimit?'Any batch size fits, because nothing limits the number of submitted tasks.':'Find the smallest batch size whose total fits the usable task slots.'}`));
  function groupCount(node,size,total){
   const counts=data.group_pair_counts||[data.total_pairs];
   const terms=counts.slice(0,6).map(count=>`ceil(${amount(count,'pair')} ÷ ${amount(size,'pair','pairs')}/batch)`);
   if(counts.length>6)terms.push('…');
   explain(node,`${terms.join(' + ')} = ${amount(total,'SLURM batch','SLURM batches')}`,counts.length>6?`The sum includes all ${amount(counts.length,'group')}; only the first six terms are shown.`:'Each rounded-up term is the number of batches for one group.');
  }
  if(data.fit_batch_size){
   const counts=data.group_pair_counts||[data.total_pairs];
   groupCount(fit,data.fit_batch_size,counts.reduce((sum,count)=>sum+Math.ceil(count/data.fit_batch_size),0));
  }
  if(data.wall_limit_seconds){
   const time=card('5. Respect the SLURM WC Time Limit',`${amount(data.wall_limit_seconds,'second')}/batch = ${data.wall_limit_label||'reported SLURM limit'}/batch`,'Use the largest WC (wall-clock) limit of any pair as a conservative bound. Include the same startup and per-pair overhead as the submission planner.');
   if(data.wall_time_unknown)time.append(el('p','A zero WC limit is unbounded, so no finite batch size can be guaranteed to finish within the reported SLURM time limit. The capacity/window estimate is retained; SLURM may stop an unfinished batch at its allocation limit.'));
   else{
    (data.configuration_wall_seconds||[]).forEach((wall,index)=>explain(time,`${data.configuration_names[index]}: ${amount(wall,'second')}/pair WC + ${amount(data.pair_overhead_seconds,'second')}/pair overhead + ${amount(data.configuration_postprocessor_seconds[index],'second')}/pair postprocessing = ${amount(wall+data.pair_overhead_seconds+data.configuration_postprocessor_seconds[index],'second')}/pair`,'Active postprocessing reserves timeout + 5 seconds; disabled postprocessing reserves zero.'));
    explain(time,`floor((${amount(data.wall_limit_seconds,'second')}/batch − ${amount(data.batch_startup_seconds,'second')}/batch startup) ÷ ${amount(data.max_pair_budget_seconds,'second')}/pair combined budget) = ${amount(data.wall_time_capacity,'pair')}/batch`,'Postprocessing reserves timeout + 5 seconds per active pair; None adds zero. The capacity uses the largest combined pair budget. Faster pairs may finish sooner.');
    if(!data.wall_single_pair_fits)time.append(el('p','Even one pair can exceed this budget. A batch size of 1 is suggested, but finishing before the SLURM limit cannot be guaranteed.'));
   }
  }
  const chosen=data.wall_time_capacity!=null?`min(${amount(data.unconstrained_batch_size,'pair','pairs')}/batch, ${amount(Math.max(1,data.wall_time_capacity),'pair','pairs')}/batch) = ${amount(data.batch_size,'pair','pairs')}/batch`:
   data.fit_batch_size?`max(${amount(data.balance_batch_size,'pair','pairs')}/batch, ${amount(data.fit_batch_size,'pair','pairs')}/batch) = ${amount(data.batch_size,'pair','pairs')}/batch`:`Use ${amount(data.batch_size,'pair')} per batch as the half-capacity estimate`;
  const final=card(data.wall_limit_seconds?'6. Choose the Batch Size':'5. Use the Larger Size',chosen,'Start with the larger capacity/window estimate, then cap it by the WC time budget when a finite bound is available. If the time cap requires more batches than the submission window, later batches must wait locally.');
  if(data.linked_pairs>1)final.append(el('p',`Solvers that use each other’s results and have the same core settings run in the same batch, up to ${amount(data.linked_pairs,'pair','pairs')} for each problem, and are never split. So the size is rounded to a multiple of ${data.linked_pairs}, and never less.`));
  if(!(data.linked_pairs>1))groupCount(final,data.batch_size,data.suggested_batches);
  final.append(el('p',noLimit?'All batches can be submitted at once.':data.suggested_fits?`${amount(data.suggested_batches,'batch','batches')} fit the ${amount(data.submission_budget,'usable task slot')}.`:'Some batches must wait. Keep the local server running until all batches are accepted.'));
  final.append(el('p','Each batch runs its pairs sequentially; different batches can run in parallel.'));
  const picture=el('div',undefined,'batch-window-picture');picture.setAttribute('aria-label',`${data.suggested_batches} suggested batches; ${noLimit?'no limit on':data.submission_budget} available submission slots`);
  const shown=Math.min(data.suggested_batches,100);for(let i=0;i<shown;i++){const fits=noLimit||i<data.submission_budget,square=el('span',String(i+1),fits?'batch-slot fits':'batch-slot waits');square.title=`Batch ${i+1}: ${fits?'fits the current submission window':'must wait for a free submission slot'}`;picture.append(square);}content.append(picture,el('p','Each numbered box is one SLURM batch.'+(data.suggested_batches>100?' Only the first 100 are shown.':'')+' Account usage can change after this calculation.','muted'));
 }
 function updateBatchTimeWarning(){
  const warning=$('#batch-time-warning'),data=lastBatchPlan,size=Number(batchInput.value);
  if(!data||!data.wall_limit_seconds||!Number.isInteger(size)||size<1){warning.hidden=true;return;}
  const budget=data.wall_time_unknown?604800:data.batch_startup_seconds+Math.max(size,data.linked_pairs||1)*data.max_pair_budget_seconds;
  warning.hidden=budget<=data.wall_limit_seconds;
  warning.textContent=warning.hidden?'':`This batch size may need more than the ${data.wall_limit_label||'reported'} SLURM limit for ${data.account||'the selected account'}. Slurmy will cap the requested time at that limit. SLURM may stop unfinished work; completed solver-problem pairs are kept and the rest can be resumed.`;
 }
 // submission_budget is null when neither the job nor the account limits submitted tasks.
 function fitsSubmissionWindow(plan){return plan.submission_budget===null||plan.estimated_batches<=plan.submission_budget;}
 async function suggestBatchSize(){
  const request=++batchRequest, status=$('#batch-suggestion'), use=$('#use-batch-suggestion');
  status.className='validation';status.textContent='Checking partition nodes and counting solver-problem pairs…';use.hidden=true;
  try{
   const data=await api('/api/suggest-batch-size',payload());
   if(request!==batchRequest)return;
   lastBatchSuggestion=data.batch_size;lastBatchPlan=data;renderBatchExplanation(data);updateBatchTimeWarning();
   status.className='validation valid';
   status.textContent=`Suggested: ${data.batch_size} ${data.batch_size===1?'pair':'pairs'} per batch · ${data.suggested_batches} ${data.suggested_batches===1?'batch':'batches'}. ${Number(batchInput.value)>0?`Your batch size creates ${data.estimated_batches} batches. ${fitsSubmissionWindow(data)?'Fits the current submission window.':'Some batches will need to wait.'}`:(data.suggested_fits?'Fits the current submission window.':'Some batches will need to wait.')} ${data.account_submit_limit===null?`No submission cap was reported for ${data.account||'the selected account'}; ${data.workflow_submit_limit===null?'this job has no maximum either.':`your ${data.workflow_submit_limit}-task setting applies.`}`:`Account submission cap: ${data.account_submit_limit??50} tasks.`}${data.wall_time_policy?.policy_verified===false?' Account/QOS policy could not be fully verified; the reported limits are used conservatively.':''}`;
   use.hidden=Number(batchInput.value)===data.batch_size;
   updateStepStates();
  }catch(error){if(request!==batchRequest)return;lastBatchSuggestion=null;lastBatchPlan=null;updateBatchTimeWarning();status.className='validation invalid';status.textContent=`Could not suggest a batch size: ${error.message} You can enter a size manually.`;}
 }

function startBatches(){
 $('#close-batch-explanation').addEventListener('click',()=>batchDialog.close());
 $('#explain-batch-suggestion').addEventListener('click',async()=>{batchDialog.showModal();if(!lastBatchPlan)await suggestBatchSize();if(lastBatchPlan)renderBatchExplanation(lastBatchPlan);else text('#batch-explanation-content','The calculation is unavailable. Complete the solver and problem settings, then try again.');});
 batchInput.addEventListener('input',()=>{++batchRequest;clearTimeout(batchTimer);if(Number(batchInput.value)>0)batchTimer=setTimeout(suggestBatchSize,400);updateBatchTimeWarning();$('#use-batch-suggestion').hidden=lastBatchSuggestion===null||Number(batchInput.value)===lastBatchSuggestion;});
 $('#use-batch-suggestion').addEventListener('click',()=>{if(lastBatchSuggestion!==null){batchInput.value=lastBatchSuggestion;$('#use-batch-suggestion').hidden=true;updateBatchTimeWarning();updateStepStates();}});
 form.addEventListener('input',event=>{
  if(event.target===batchInput)return;
  ++batchRequest;lastBatchSuggestion=null;lastBatchPlan=null;updateBatchTimeWarning();clearTimeout(batchTimer);
  if(step===3)batchTimer=setTimeout(suggestBatchSize,400);
 });
 form.addEventListener('change',event=>{if(event.target!==batchInput&&step===3){++batchRequest;clearTimeout(batchTimer);batchTimer=setTimeout(suggestBatchSize,400);}});
}

export {batchInput, fields, fitsSubmissionWindow, payload, startBatches, suggestBatchSize, updateBatchTimeWarning};
