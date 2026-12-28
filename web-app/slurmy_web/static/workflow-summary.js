'use strict';
// Overview panes: hovering over a name for a moment shows an overview of it.
// Workflows page: of the workflow. Jobs page: of the job, or of the workflow it came from.
// A workflow's own page (1 · Jobs): of its jobs. A job's page: of the workflow it came from.
// The pane stays until a click outside it (or Escape, or Dismiss); Enter opens the workflow or job.
(() => {
  const NAMES = '.experiment-card h2 a, body[data-page="jobs"] #jobs-body :is(a.job-link, a.job-history-workflow), body[data-page="workflow"] #jobs-body a.job-link, #job-workflow-origin a';
  const HOVER_MS = 700, FRESH_MS = 30000;
  const node = (tag, text, cls) => { const item = document.createElement(tag); if (text !== undefined) item.textContent = text; if (cls) item.className = cls; return item; };
  const pane = node('div', undefined, 'workflow-summary panel');
  pane.setAttribute('role', 'dialog'); pane.hidden = true;
  document.body.append(pane);
  let timer = null, waitingFor = null, shownFor = null, request = 0;
  const cache = new Map();
  const outcomeChart = node('div', undefined, 'outcome-pie'); outcomeChart.setAttribute('role', 'img');

  function close() { pane.hidden = true; shownFor = null; ++request; }
  // Below the name, or above it when only that fits in the window; never outside the window.
  function place(link, wide) {
    const box = link.getBoundingClientRect(), width = Math.min(wide ? 1080 : 820, window.innerWidth - 24);
    pane.style.width = width + 'px';
    pane.style.left = Math.max(12, Math.min(box.left, window.innerWidth - width - 12)) + window.scrollX + 'px';
    const height = pane.offsetHeight, below = box.bottom + 8, above = box.top - 8 - height;
    const top = below + height <= window.innerHeight - 8 ? below : above >= 8 ? above : Math.max(8, window.innerHeight - 8 - height);
    pane.style.top = top + window.scrollY + 'px';
  }
  function row(table, label, value) {
    if (value === '' || value === null || value === undefined) return;
    const tr = node('tr'); tr.append(node('th', label), node('td', String(value))); table.append(tr);
  }
  function render(data, link) {
    pane.replaceChildren();
    const counts = [data.solver_count != null ? `${data.solver_count} solver${data.solver_count === 1 ? '' : 's'}` : '',
                    data.problem_count != null ? `${data.problem_count.toLocaleString()} problem${data.problem_count === 1 ? '' : 's'}` : ''].filter(Boolean).join(' · ');
    const head = node('div', undefined, 'workflow-summary-head');
    head.append(node('h3', data.name + (counts ? ' · ' + counts : '')), node('small', (data.example ? 'Example workflow · ' : '') + 'Created ' + data.created, 'muted'));
    pane.append(head);

    if (data.solvers.length) {
      const table = node('table', undefined, 'workflow-summary-solvers');
      const header = node('tr'); for (const title of ['Solver', 'WC', 'CPU', 'Memory', 'Cores']) header.append(node('th', title));
      table.append(header);
      for (const solver of data.solvers) {
        const tr = node('tr');
        for (const value of [solver.name, solver.wc + ' s', solver.cpu + ' s', solver.memory, solver.cores]) tr.append(node('td', String(value ?? '')));
        table.append(tr);
      }
      pane.append(table);
      if (data.more_solvers) pane.append(node('p', `… and ${data.more_solvers} more`, 'muted'));
    } else pane.append(node('h4', 'Solvers'), node('p', 'No solvers yet.', 'muted'));

    // Problem and axiom sources: one row each, labelled like the settings below.
    const sources = node('table', undefined, 'workflow-summary-settings workflow-summary-sources');
    const sourceRows = (label, rows) => rows.forEach((cells, index) => {
      const tr = node('tr');
      if (!index) { const th = node('th', label); th.rowSpan = rows.length; tr.append(th); }
      const td = node('td'); for (const [text, cls] of cells) td.append(node(cls ? 'small' : 'span', text, cls)); tr.append(td); sources.append(tr);
    });
    // As in the editor: absolute paths show whether they are on this computer or on the cluster.
    const located = source => document.body.dataset.host !== 'local' && /^[/~]/.test(source) ? 'local:' + source : source;
    const plural = (count, word) => `${count.toLocaleString()} ${word}${count === 1 ? '' : 's'}`;
    if (data.explicit_pairs) sourceRows('Problems', [[['From an explicit solver-problem pairs file.']]]);
    else if (data.problems.length) sourceRows('Problems', [
      ...data.problems.map(problem => [[located(problem.source)], ...(problem.selected ? [[`${plural(problem.selected, 'problem')} selected, in the order given` + (problem.name_files.length ? ` (names from ${problem.name_files.join(', ')})` : '') + '.', 'workflow-summary-selection']] : [])]),
      ...(data.more_problems ? [[[`… and ${plural(data.more_problems, 'more source')}`]]] : [])]);
    else sourceRows('Problems', [[['No problem sources yet.']]]);
    sourceRows('Axioms', data.axioms.length ? data.axioms.map(source => [[located(source)]]) : [[['None']]]);
    pane.append(sources);
    const settings = node('table', undefined, 'workflow-summary-settings workflow-summary-group');
    row(settings, 'Limiter', data.limiter);
    row(settings, 'SLURM', `${data.partition || 'No partition'}. Max tasks: ${data.max_tasks || 'None'}. Account: ${data.account || 'None'}. Reservation: ${data.reservation || 'None'}.`);
    row(settings, 'Batches', data.batch_size ? `${plural(Number(data.batch_size), 'pair')} per batch, ${String(data.pair_order).replace('-', ' ')} order` : '');
    pane.append(settings);
    const jobs = node('table', undefined, 'workflow-summary-settings workflow-summary-group');
    const latest = data.latest_job;
    row(jobs, 'Jobs', !data.jobs_known ? 'Open the Jobs page to load the job list.' : !data.job_count ? 'No jobs yet.'
      : `${plural(data.job_count, 'job')}; latest: ${latest.name} (${latest.created}), ${latest.state.toLowerCase()}, ${latest.percent}% complete.`);
    pane.append(jobs);

    pane.append(actions(link.href));
  }
  function actions(href) {
    const box = node('div', undefined, 'workflow-summary-actions');
    const dismiss = node('button', 'Dismiss', 'secondary'); dismiss.type = 'button'; dismiss.addEventListener('click', close);
    const enter = node('a', 'Enter', 'button'); enter.href = href;
    box.append(dismiss, enter); return box;
  }
  // The job page's Results Overview, from the list of jobs already on the page.
  function renderJob(job, link) {
    const href = link.href;
    const head = node('div', undefined, 'workflow-summary-head');
    head.append(node('h3', job.name), node('small', (job.workflow_name ? `From workflow ${job.workflow_name} · ` : '') + 'Created ' + new Date(job.created * 1000).toLocaleString(), 'muted'));
    const title = node('div', undefined, 'job-summary-title'), completion = node('p', undefined, 'job-completion');
    title.append(node('h4', 'Results Overview'), completion);
    renderJobCompletion({...job, refresh: {stale: job.snapshot_stale}}, completion);
    const help = node('p', 'Percentages are of all solver-problem pairs in this job. “solver” means a status supplied by the solver or postprocessing; “limiter” means a limit detected by the limiter. Select a status to open the job with its solver-problem pairs shown.', 'muted');
    const layout = node('div', undefined, 'outcome-layout'), breakdown = node('div', undefined, 'outcome-breakdown');
    layout.append(outcomeChart, breakdown);
    const outcomes = job.outcomes || [];
    renderOutcomes(job.outcome_order ? job.outcome_order.map(index => outcomes[index]) : outcomes, {chart: outcomeChart, breakdown, open: statuses => {
      const url = new URL(href);
      for (const item of statuses) { url.searchParams.append('outcome', item.label); url.searchParams.append('origin', item.source || ''); }
      location.href = url;
    }});
    pane.replaceChildren(head, title, help, layout, actions(href));
  }
  async function show(link) {
    if (link.matches('.job-link')) {
      const job = jobs.find(item => new URL(link.href).pathname === '/jobs/' + encodeURIComponent(item.id));
      if (!job) return;
      ++request; shownFor = link.href; pane.setAttribute('aria-label', 'Job overview'); pane.hidden = false;
      renderJob(job, link); place(link, true); return;
    }
    const directory = new URL(link.href, location.href).searchParams.get('directory');
    if (!directory) return;
    const mine = ++request; shownFor = link.href; pane.setAttribute('aria-label', 'Workflow overview');
    pane.replaceChildren(node('p', 'Loading the overview…', 'muted')); pane.hidden = false; place(link);
    try {
      let saved = cache.get(directory);
      if (!saved || Date.now() - saved.time > FRESH_MS) {
        const response = await fetch('/api/workflows/summary?' + new URLSearchParams({directory, host: document.body.dataset.host || ''}));
        const data = await response.json();
        if (!response.ok) throw Error(data.error || 'Could not load the overview.');
        saved = {data, time: Date.now()}; cache.set(directory, saved);
      }
      if (mine !== request) return;
      render(saved.data, link); place(connected(link));
    } catch (error) { if (mine === request) pane.replaceChildren(node('p', error.message, 'error')); }
  }
  // The Jobs page redraws its rows as it refreshes: find the same name again.
  const identity = link => { const text = link.dataset.overview || link.className + ' ' + link.href + ' ' + (link.closest('tr')?.querySelector('.job-link')?.href || ''); link.dataset.overview = text; return text; };
  function connected(link) { return link.isConnected ? link : [...document.querySelectorAll(NAMES)].find(item => identity(item) === identity(link)) || link; }
  document.addEventListener('mouseover', event => {
    const link = event.target.closest?.(NAMES);
    if (link && waitingFor && identity(link) === identity(waitingFor)) return;
    clearTimeout(timer); waitingFor = link || null;
    if (link) timer = setTimeout(() => { const current = connected(link); if (current.isConnected && !document.querySelector('dialog[open]')) show(current); }, HOVER_MS);
  });
  document.addEventListener('mouseleave', () => { clearTimeout(timer); waitingFor = null; });
  document.addEventListener('click', event => {
    clearTimeout(timer);
    if (!pane.hidden && !pane.contains(event.target) && event.target.closest?.('a')?.href !== shownFor) close();
  });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && !pane.hidden) close(); });
})();
