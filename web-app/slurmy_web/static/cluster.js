'use strict';

// Keep chart accounting independent of the DOM so both views use the same data.
function clusterCoreUsage(data, mode) {
  const users = new Map();
  let unknown = 0;
  for (const job of data.jobs) {
    if (!/^(RUNNING|COMPLETING|SUSPENDED|CONFIGURING)/i.test(job.state)) continue;
    if (!Number.isFinite(job.reserved_cores)) { unknown++; continue; }
    if (job.reserved_cores > 0) users.set(job.user, (users.get(job.user) || 0) + job.reserved_cores);
  }
  const entries = [...users].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([name, cores]) => ({name, cores}));
  const known = entries.reduce((sum, item) => sum + item.cores, 0);
  const allocated = Math.max(known, data.summary.allocated_cores || 0);
  const capacity = data.summary.total_cores;
  if (mode === 'total' && (!Number.isFinite(capacity) || capacity <= 0 || allocated > capacity)) {
    return {entries: [], denominator: 0, allocated, capacity, unknown, users: users.size,
      error: 'Total core capacity is unavailable or inconsistent with allocations. Try Refresh.'};
  }
  if (allocated > known) entries.push({name: 'Allocated · user unavailable', cores: allocated - known, color: '#929eaf'});
  if (mode === 'total' && capacity > allocated) entries.push({name: 'Unallocated cores', cores: capacity - allocated, color: '#d3dcd4'});
  return {entries, denominator: mode === 'total' ? capacity : allocated, allocated, capacity, unknown, users: users.size};
}
function clusterAllocationDescription(job, allocated = job.reserved_cores) {
  if (job.controller) return `submission controller · ${allocated == null ? 'core allocation unavailable' : `${allocated} physical core allocated`} · no solver-problem pairs run here`;
  const cores = job.solver_cores || job.active_call?.cores;
  const isolation = job.solver_isolation || job.active_call?.isolation;
  const details = [];
  if (cores) details.push(`solver limited to ${cores} physical cores`);
  details.push(allocated == null ? 'core allocation unavailable' : `${allocated} physical cores allocated`);
  if (isolation === 'node') details.push('whole node dedicated');
  else if (isolation === 'socket') details.push('whole CPU sockets dedicated');
  else if (isolation === 'shared') details.push('other tasks may share the node and sockets');
  return details.join(' · ');
}

// Placement uses SLURM's zero-based topology IDs, not operating-system CPU IDs.
function clusterPlacementDescription(job, node = null) {
  const placements = Object.entries(job.node_placement || {}).filter(([name]) => !node || name === node);
  if (!placements.length) return /^PENDING/i.test(job.state) ? 'CPU placement pending' : 'CPU placement unavailable';
  const ranges = ids => {
    const parts = [];
    for (let i = 0; i < ids.length; i++) {
      const first = ids[i];
      while (i + 1 < ids.length && ids[i + 1] === ids[i] + 1) i++;
      parts.push(first === ids[i] ? `${first}` : `${first}-${ids[i]}`);
    }
    return parts.join(', ');
  };
  return placements.map(([name, placement]) => {
    const sockets = placement.socket_ids?.length ? `CPU ${ranges(placement.socket_ids)}` : 'CPU unavailable';
    return `${sockets} · Assigned cores ${ranges(placement.core_ids)}`;
  }).join('; ');
}

// Ownership is the SSH account, independent of how a task was submitted.
function clusterTasksForUser(data) {
  return data.jobs.filter(job => job.user === data.user && job.state.toUpperCase().startsWith('RUNNING'));
}

(() => {
  const find = selector => document.querySelector(selector);
  const host = document.body.dataset.host;
  const partitionSelect = find('#cluster-partition');
  const nodeScope = find('#cluster-node-scope');
  const jobChoice = find('#cluster-job-choice');
  if (!partitionSelect) return;
  let status = null;
  let coreUsageData = null;
  const coreUsageMode = find('#cluster-core-mode');
  let busy = false;
  let queued = false;
  const expandedNodes = new Set();
  const sorts = {nodes: {key: 'name', direction: 'asc'}, users: {key: 'jobs', direction: 'desc'},
                 jobs: {key: 'id', direction: 'desc'}};
  function ordered(kind, items) {
    const {key, direction} = sorts[kind], sign = direction === 'asc' ? 1 : -1;
    return [...items].sort((left, right) => {
      const a = left[key], b = right[key];
      if (a == null) return b == null ? 0 : 1;
      if (b == null) return -1;
      if (typeof a === 'number' && typeof b === 'number') return sign * (a - b);
      return sign * String(a).localeCompare(String(b), undefined, {numeric: true});
    });
  }
  document.querySelectorAll('table[data-cluster-sort]').forEach(table => {
    const kind = table.dataset.clusterSort;
    table.querySelectorAll('th[data-key]').forEach(th => {
      const label = th.textContent;
      const control = document.createElement('button');
      control.type = 'button';
      control.className = 'sort-button secondary';
      control.dataset.label = label;
      control.addEventListener('click', () => {
        const sort = sorts[kind];
        sort.direction = sort.key === th.dataset.key && sort.direction === 'asc' ? 'desc' : 'asc';
        sort.key = th.dataset.key;
        updateSortLabels();
        render();
      });
      th.replaceChildren(control);
    });
  });
  function updateSortLabels() {
    document.querySelectorAll('table[data-cluster-sort]').forEach(table => {
      const sort = sorts[table.dataset.clusterSort];
      table.querySelectorAll('th[data-key]').forEach(th => {
        const control = th.querySelector('button');
        const active = th.dataset.key === sort.key;
        control.textContent = `${control.dataset.label} ${active ? (sort.direction === 'asc' ? '↑' : '↓') : '↕'}`;
        if (active) th.setAttribute('aria-sort', sort.direction === 'asc' ? 'ascending' : 'descending');
        else th.removeAttribute('aria-sort');
      });
    });
  }
  updateSortLabels();
  const query = new URLSearchParams(location.search);
  coreUsageMode.value = query.get('cores') === 'total' ? 'total' : 'allocated';
  coreUsageMode.addEventListener('change', () => {
    const url = new URL(location.href);
    if (coreUsageMode.value === 'total') url.searchParams.set('cores', 'total');
    else url.searchParams.delete('cores');
    history.replaceState(null, '', url);
    if (coreUsageData) renderCoreUsage(coreUsageData);
  });
  partitionSelect.value = query.get('partition') || partitionSelect.options[0]?.value || 'all';
  if (!partitionSelect.value) partitionSelect.add(new Option(query.get('partition'), query.get('partition'), true, true));
  nodeScope.value = ['all', 'mine', 'job'].includes(query.get('nodes')) ? query.get('nodes') : 'mine';
  const requestedJob = query.get('job') || '';
  if (requestedJob) jobChoice.add(new Option(requestedJob, requestedJob));
  jobChoice.value = requestedJob;
  function syncNodeScopeUrl() {
    const url = new URL(location.href);
    if (nodeScope.value === 'mine') url.searchParams.delete('nodes');
    else url.searchParams.set('nodes', nodeScope.value);
    if (nodeScope.value === 'job' && jobChoice.value) url.searchParams.set('job', jobChoice.value);
    else url.searchParams.delete('job');
    history.replaceState(null, '', url);
  }
  function updateJobChoices() {
    const previous = jobChoice.value;
    const mine = clusterTasksForUser(status);
    const names = [...new Set(mine.map(job => job.slurmy_id || job.id))].sort((a, b) => a.localeCompare(b, undefined, {numeric: true}));
    jobChoice.replaceChildren(...names.map(name => new Option(name, name)));
    if (names.includes(previous)) jobChoice.value = previous;
    find('#cluster-job-choice-label').hidden = nodeScope.value !== 'job';
    jobChoice.disabled = names.length === 0;
  }

  function cell(value) {
    const td = document.createElement('td');
    td.textContent = value == null || value === '' ? '—' : String(value);
    return td;
  }
  function resourceDetails(job, node = null) {
    const block = document.createElement('div');
    block.className = 'cluster-task-resources';
    const metrics = document.createElement('div');
    metrics.className = 'cluster-task-metrics';
    const fact = (label, value) => {
      const item = document.createElement('span');
      item.className = 'cluster-task-fact';
      const caption = document.createElement('span');caption.className = 'cluster-task-label';caption.textContent = label;
      const detail = document.createElement('strong');detail.textContent = value;
      item.append(caption, detail);metrics.append(item);
    };
    const allocated = node ? job.node_cores[node] : job.reserved_cores;
    const cores = job.solver_cores || job.active_call?.cores;
    if (job.controller) fact('Role', 'Submission controller');
    else if (cores) fact('Solver limit', `${cores} physical ${cores === 1 ? 'core' : 'cores'}`);
    fact('SLURM allocation', allocated == null ? 'Unavailable' : `${allocated} physical ${allocated === 1 ? 'core' : 'cores'}`);
    block.append(metrics);
    const isolation = job.solver_isolation || job.active_call?.isolation;
    const policy = job.controller ? 'No solver-problem pairs run here' :
      isolation === 'node' ? 'Whole node dedicated' : isolation === 'socket' ? 'Whole CPU sockets dedicated' :
      isolation === 'shared' ? 'Other tasks may share the node and sockets' : '';
    if (policy) {const line = document.createElement('div');line.className = 'cluster-task-policy';line.textContent = policy;block.append(line);}
    for (const description of clusterPlacementDescription(job, node).split('; ')) {
      const placement = document.createElement('div');placement.className = 'cluster-task-placement';
      const [socket, cores] = description.split(' · ');
      const badge = document.createElement('span');badge.className = 'cluster-socket-badge';badge.textContent = socket;
      placement.append(badge);
      if (cores) {const ids = document.createElement('span');ids.className = 'cluster-core-ids';ids.textContent = cores;placement.append(ids);}
      block.append(placement);
    }
    return block;
  }
  function row(values) {
    const tr = document.createElement('tr');
    for (const value of values) tr.append(value instanceof Node ? value : cell(value));
    return tr;
  }
  function empty(body, columns, message) {
    const td = cell(message);
    td.colSpan = columns;
    body.append(row([td]));
  }
  function match(values, filter) {
    return values.some(value => String(value ?? '').toLowerCase().includes(filter));
  }
  function taskBatchId(job) { return job.batch_index ?? job.active_call?.batch_id; }
  function taskBatchLink(job) {
    const id = taskBatchId(job), accessible = job.slurmy_id && job.user === status.user;
    const item = document.createElement(accessible && id != null ? 'a' : 'span');
    item.className = 'cluster-job-batch-count';
    item.textContent = id != null ? `Batch #${id}` : job.controller ? 'Submission controller' : 'Batch unavailable';
    if (accessible && id != null) {
      item.href = `/jobs/${encodeURIComponent(job.slurmy_id)}?${new URLSearchParams({host,batch:id})}#job-batches`;
      item.title = 'Inspect the solver-problem pairs in this SLURM task’s batch';
    } else if (id != null) item.title = 'Batch details require an SSH connection as the user who owns this job';
    return item;
  }
  function slurmyCell(job) {
    const result = cell('');
    if (job.slurmy) { result.replaceChildren(taskBatchLink(job)); }
    if(job.active_call){const current=document.createElement('a');current.className='cluster-active-call';current.href=`/jobs/${encodeURIComponent(job.slurmy_id)}?${new URLSearchParams({host,call:job.active_call.id})}`;current.replaceChildren(document.createTextNode(`${job.active_call.solver} — `),Object.assign(document.createElement('span'),{className:'problem-name',textContent:job.active_call.problem.split('/').pop()}));current.title=job.active_call.problem;result.append(current);}
    return result;
  }
  function renderCoreUsage(data) {
    const chart=find('#cluster-core-pie'), legend=find('#cluster-core-legend');
    chart.replaceChildren();legend.replaceChildren();
    const totalView = coreUsageMode.value === 'total';
    const usage = clusterCoreUsage(data, coreUsageMode.value);
    const {entries, denominator, allocated, capacity, unknown} = usage;
    const descriptions=[], segments=[];
    const scope = data.partition === 'all' ? 'All partitions' : data.partition;
    find('#cluster-core-chart-title').textContent = `Allocated Cores by User · ${scope}`;
    find('#cluster-core-chart-explanation').textContent = totalView
      ? `Percentages show each user’s share of all physical cores in ${scope}. Unallocated cores may include offline or otherwise unavailable nodes.`
      : `Percentages show each user’s share of allocated physical cores in ${scope}.`;
    chart.classList.toggle('is-empty',denominator===0);let offset=0;
    const palette=['#278866','#4479b5','#9367ac','#ca842c','#219a98','#bb555b','#628b51','#a66b8b'];
    entries.forEach(({name,cores,color:fixedColor},index)=>{
      const color=fixedColor || (index<palette.length?palette[index]:`hsl(${index*137.508%360} 48% 48%)`);
      const percent=100*cores/denominator,end=offset+percent;
      segments.push(`${color} ${offset}% ${end}%`);offset=end;
      const item=document.createElement('div');item.className='outcome-row';
      const label=document.createElement('span');label.className='outcome-name';
      const swatch=document.createElement('span');swatch.className='outcome-swatch';swatch.style.backgroundColor=color;swatch.setAttribute('aria-hidden','true');
      label.append(swatch,document.createTextNode(name));
      const count=document.createElement('span');count.textContent=`${cores.toLocaleString()} ${cores===1?'core':'cores'}`;count.className='outcome-count';
      const share=document.createElement('strong');share.textContent=`${percent.toFixed(1)}%`;share.className='outcome-percent';
      item.append(label,count,share);legend.append(item);
      descriptions.push(`${name}: ${cores.toLocaleString()} cores (${percent.toFixed(1)}%)`);
    });
    chart.style.background=denominator?`conic-gradient(${segments.join(',')})`:'';
    const description=usage.error || (denominator?descriptions.join('; '):unknown?'Core allocation counts unavailable.':'No cores currently allocated.');
    chart.setAttribute('aria-label',description);
    window.SlurmyPie.setSegments(chart,entries.map((entry,index)=>({fraction:entry.cores/denominator,label:descriptions[index]})));
    if(!denominator)chart.textContent=usage.error || (unknown?'Unavailable':'No allocated cores');
    find('#cluster-core-chart-status').textContent=`${allocated.toLocaleString()} allocated${Number.isFinite(capacity)?` / ${capacity.toLocaleString()} total`:''} cores · ${usage.users} users · ${scope} · refreshed ${new Date(data.updated*1000).toLocaleTimeString()}`+
      (unknown?` · User allocation counts unavailable for ${unknown} active tasks.`:'');
  }
  function resetCoreUsage() {
    coreUsageData = null;
    const chart = find('#cluster-core-pie');
    chart.replaceChildren();
    chart.textContent = 'Loading allocations…';
    chart.style.background = '';
    chart.classList.add('is-empty');
    chart.setAttribute('aria-label', 'Waiting for selected partition allocations');
    window.SlurmyPie.setSegments(chart, []);
    find('#cluster-core-legend').replaceChildren();
    const scope = partitionSelect.value === 'all' ? 'All partitions' : partitionSelect.value;
    find('#cluster-core-chart-title').textContent = `Allocated Cores by User · ${scope}`;
    find('#cluster-core-chart-explanation').textContent = 'Chart percentages follow the selected partition.';
    find('#cluster-core-chart-status').textContent = `Loading allocations for ${scope}…`;
  }
  function render() {
    window.SlurmySelects?.refresh();
    if (!status) return;
    const totals = status.summary;
    find('#cluster-node-user-scope').textContent = `“Running my tasks” includes every running SLURM task owned by ${status.user} in the selected partition, including tasks submitted outside Slurmy.`;
    find('#cluster-free').textContent = `${totals.free_nodes} / ${totals.nodes}`;
    find('#cluster-utilization').textContent = `${totals.utilization}%`;
    find('#cluster-utilization').title = `${totals.allocated_cores.toLocaleString()} of ${totals.total_cores.toLocaleString()} physical cores allocated`;
    find('#cluster-running').textContent = totals.running.toLocaleString();
    find('#cluster-pending').textContent = totals.pending.toLocaleString();
    find('#cluster-user-count').textContent = `· ${status.users.length}`;
    find('#cluster-job-count').textContent = `· ${status.jobs.length}`;

    const nodes = find('#cluster-nodes');
    nodes.replaceChildren();
    const nodeFilter = find('#cluster-node-filter').value.trim().toLowerCase();
    const running = status.jobs.filter(job => job.state.toUpperCase().startsWith('RUNNING'));
    const relevant = nodeScope.value === 'all' ? null : clusterTasksForUser(status).filter(job =>
      nodeScope.value === 'mine' || (job.slurmy_id || job.id) === jobChoice.value);
    const visible = status.nodes.filter(item => match([item.name, item.state], nodeFilter) &&
      (relevant === null || relevant.some(job => job.hostnames.includes(item.name))));
    find('#cluster-node-count').textContent = `· ${visible.length} / ${status.nodes.length} shown`;
    for (const node of ordered('nodes', visible)) {
      const used = cell(`${node.allocated} / ${node.total}`);
      const meter = document.createElement('progress');
      meter.max = node.total || 1;
      meter.value = node.allocated;
      used.append(meter);
      const name = document.createElement('td');
      const toggle = document.createElement('button');
      toggle.type = 'button';toggle.className = 'cluster-node-toggle secondary';toggle.textContent = node.name;
      toggle.setAttribute('aria-expanded', String(expandedNodes.has(node.name)));
      const tasksId = `cluster-node-tasks-${node.name}`;
      toggle.setAttribute('aria-controls', tasksId);
      const details = document.createElement('section');
      details.id = tasksId;details.className = 'cluster-node-task-panel';
      details.classList.toggle('collapsed', !expandedNodes.has(node.name));
      details.setAttribute('aria-label', `Running tasks on ${node.name}`);
      const header = document.createElement('h3');header.className = 'collapse-header';header.hidden = true;
      header.textContent = `Running tasks on ${node.name}`;details.append(header);
      const onNode = running.filter(job => job.hostnames.includes(node.name));
      const list = document.createElement('div');
      list.className = 'cluster-node-job-list';
      for (const job of onNode) {
        const item = document.createElement('div');item.className = 'cluster-node-task';
        const identity = document.createElement('div');identity.className = 'cluster-task-identity';
        const title = job.slurmy && job.user === status.user
          ? document.createElement('a') : document.createElement('span');
        title.textContent = job.name;title.className = 'cluster-task-name';
        if (title.tagName === 'A') title.href = `/jobs/${encodeURIComponent(job.slurmy_id)}?${new URLSearchParams({host})}`;
        const task = document.createElement('span');task.className = 'cluster-task-id';task.textContent = `Task ${job.id}`;
        identity.append(title, task);
        const owner = document.createElement('div');owner.className = 'cluster-task-owner';owner.textContent = `User: ${job.user}`;
        item.append(identity, owner, resourceDetails(job, node.name));
        if (job.active_call) {
          const call = document.createElement('div');
          call.className = 'cluster-active-call';
          const detail = document.createElement('a');
          detail.href = `/jobs/${encodeURIComponent(job.slurmy_id)}?${new URLSearchParams({host, call: job.active_call.id})}`;
          detail.replaceChildren(document.createTextNode(`${job.active_call.solver} — `), Object.assign(document.createElement('span'), {className: 'problem-name', textContent: job.active_call.problem.split('/').pop()}));
          const identifiers = document.createElement('div');identifiers.className = 'cluster-pair-identifiers';
          identifiers.append(document.createTextNode(`Solver-problem pair ${job.active_call.id}`));
          if (taskBatchId(job) != null) identifiers.append(document.createTextNode(' · '), taskBatchLink(job));
          detail.title = job.active_call.problem;
          call.append(detail, identifiers);
          item.append(call);
        } else if (job.slurmy) item.append(taskBatchLink(job));
        list.append(item);
      }
      if (!onNode.length) list.textContent = 'No running tasks on this node.';
      details.append(list);
      toggle.addEventListener('click', () => {
        const collapsed = window.SlurmySections ? !window.SlurmySections.isCollapsed(details) : !details.classList.contains('collapsed');
        if (window.SlurmySections) window.SlurmySections.toggle(details, collapsed);
        else details.classList.toggle('collapsed', collapsed);
        toggle.setAttribute('aria-expanded', String(!collapsed));
        if (collapsed) expandedNodes.delete(node.name);else expandedNodes.add(node.name);
      });
      name.append(toggle);
      const nodeRow = row([name, stateLabel(node.state), used, node.idle, node.other, node.total,
                           `${(node.memory_mib / 1024).toFixed(0)} GiB`]);
      const expansion = document.createElement('td');expansion.colSpan = 7;expansion.className = 'cluster-node-expansion';expansion.append(details);
      const expansionRow = row([expansion]);expansionRow.className = 'cluster-node-expansion-row';
      nodes.append(nodeRow, expansionRow);
    }
    if (!nodes.children.length) empty(nodes, 7, nodeScope.value === 'all' ? 'No matching nodes.' : 'No nodes currently running matching tasks.');

    const users = find('#cluster-users');
    users.replaceChildren();
    const userFilter = find('#cluster-user-filter').value.trim().toLowerCase();
    for (const user of ordered('users', status.users.filter(item => match([item.name], userFilter)))) {
      users.append(row([user.name, user.jobs, user.running, user.pending, user.allocated_cores]));
    }
    if (!users.children.length) empty(users, 5, 'No matching users.');

    const jobs = find('#cluster-jobs');
    jobs.replaceChildren();
    const jobFilter = find('#cluster-job-filter').value.trim().toLowerCase();
    for (const job of ordered('jobs', status.jobs.filter(item => match([item.id, item.name, item.user, item.state, item.nodelist, item.slurmy_id], jobFilter)))) {
      const name = cell(job.name);
      if (job.slurmy) {
        const tag = document.createElement('small');
        tag.className = 'cluster-slurmy-label';
        tag.textContent = `Slurmy job · ${job.slurmy_id}`;
        name.append(tag);
      }
      const state = cell(stateLabel(job.state));
      state.title = job.reason || '';
      const allocation = document.createElement('td');allocation.append(resourceDetails(job));
      jobs.append(row([job.id, name, job.user, state, job.nodelist || job.reason || job.nodes,
                        allocation, `${job.elapsed} / ${job.limit}`, slurmyCell(job)]));
    }
    if (!jobs.children.length) empty(jobs, 8, 'No matching active SLURM tasks.');
  }

  async function refresh(fresh = false) {
    if (busy) { queued = true; return; }
    busy = true;
    const button = find('#cluster-refresh');
    button.disabled = true;
    const message = find('#cluster-connection');
    message.textContent = status ? 'Refreshing cluster status… Previously loaded data remains visible.' : `Connecting to ${host}…`; message.title = message.textContent;
    const selected = partitionSelect.value;
    try {
      const url = `/api/cluster?${new URLSearchParams({host, partition: selected, fresh: fresh ? '1' : '0'})}`;
      const response = await fetch(url);
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
      if (partitionSelect.value !== selected) { queued = true; return; }
      coreUsageData = data;
      renderCoreUsage(data);
      status = data;
      const prior = selected;
      partitionSelect.replaceChildren(new Option('All partitions', 'all'), ...data.partitions.map(name => new Option(name, name)));
      if (![...partitionSelect.options].some(option => option.value === prior)) partitionSelect.add(new Option(prior, prior));
      partitionSelect.value = prior;
          updateJobChoices();
      render();
      message.textContent = `Connected to ${host} · ${selected} · refreshed ${new Date(data.updated * 1000).toLocaleTimeString()} · refreshes every 30 seconds`; message.title = message.textContent;
    } catch (error) {
      if (partitionSelect.value !== selected) { queued = true; return; }
      find('#cluster-core-chart-status').textContent = `Allocations for ${selected} unavailable: ${error.message}.`;
      message.textContent = `Cluster data unavailable: ${error.message}. ${status ? 'Previously loaded data remains visible.' : 'Check SSH access, VPN, and partition name.'}`; message.title = message.textContent;
      if (!status) {
        for (const [selector, count] of [['#cluster-nodes', 7], ['#cluster-users', 5], ['#cluster-jobs', 8]]) {
          const body = find(selector);
          body.replaceChildren();
          empty(body, count, 'Could not load cluster data. Try Refresh.');
        }
      }
    } finally {
      button.disabled = false;
      busy = false;
      if (queued) { queued = false; queueMicrotask(() => refresh(true)); }
    }
  }
  partitionSelect.addEventListener('change', () => {
    const url = new URL(location.href);
    url.searchParams.set('partition', partitionSelect.value);
    history.replaceState(null, '', url);
    status = null;
    resetCoreUsage();
    refresh(true);
  });
  find('#cluster-refresh').addEventListener('click', () => refresh(true));
  nodeScope.addEventListener('change', () => { updateJobChoices(); syncNodeScopeUrl(); render(); });
  jobChoice.addEventListener('change', () => { syncNodeScopeUrl(); render(); });
  for (const selector of ['#cluster-node-filter', '#cluster-user-filter', '#cluster-job-filter']) {
    find(selector).addEventListener('input', render);
  }
  window.SlurmySelects?.refresh();
  resetCoreUsage();
  refresh();
  setInterval(() => refresh(true), 30000);
})();
