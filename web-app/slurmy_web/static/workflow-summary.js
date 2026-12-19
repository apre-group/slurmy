'use strict';
// Workflows page: hovering over a workflow's name for a moment shows an overview of it.
// The overview stays until a click outside it (or Escape, or Dismiss); Enter opens the workflow.
(() => {
  const links = [...document.querySelectorAll('.experiment-card h2 a')];
  if (!links.length) return;
  const HOVER_MS = 700;
  const node = (tag, text, cls) => { const item = document.createElement(tag); if (text !== undefined) item.textContent = text; if (cls) item.className = cls; return item; };
  const pane = node('div', undefined, 'workflow-summary panel');
  pane.setAttribute('role', 'dialog'); pane.setAttribute('aria-label', 'Workflow overview'); pane.hidden = true;
  document.body.append(pane);
  let timer = null, shownFor = null, request = 0;
  const cache = new Map();

  function close() { pane.hidden = true; shownFor = null; ++request; }
  function place(link) {
    const box = link.getBoundingClientRect(), width = Math.min(820, window.innerWidth - 24);
    pane.style.width = width + 'px';
    pane.style.left = Math.max(12, Math.min(box.left + window.scrollX, window.scrollX + window.innerWidth - width - 12)) + 'px';
    pane.style.top = (box.bottom + window.scrollY + 8) + 'px';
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
    const plural = (count, word) => `${count.toLocaleString()} ${word}${count === 1 ? '' : 's'}`;
    if (data.explicit_pairs) sourceRows('Problems', [[['From an explicit solver-problem pairs file.']]]);
    else if (data.problems.length) sourceRows('Problems', [
      ...data.problems.map(problem => [[problem.source], ...(problem.selected ? [[`${plural(problem.selected, 'problem')} selected, in the order given` + (problem.name_files.length ? ` (names from ${problem.name_files.join(', ')})` : '') + '.', 'workflow-summary-selection']] : [])]),
      ...(data.more_problems ? [[[`… and ${plural(data.more_problems, 'more source')}`]]] : [])]);
    else sourceRows('Problems', [[['No problem sources yet.']]]);
    sourceRows('Axioms', data.axioms.length ? data.axioms.map(source => [[source]]) : [[['None']]]);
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

    const actions = node('div', undefined, 'workflow-summary-actions');
    const dismiss = node('button', 'Dismiss', 'secondary'); dismiss.type = 'button'; dismiss.addEventListener('click', close);
    const enter = node('a', 'Enter', 'button'); enter.href = link.href;
    actions.append(dismiss, enter); pane.append(actions);
  }
  async function show(link) {
    const directory = new URL(link.href, location.href).searchParams.get('directory');
    if (!directory) return;
    const mine = ++request; shownFor = link;
    place(link); pane.replaceChildren(node('p', 'Loading the overview…', 'muted')); pane.hidden = false;
    try {
      let data = cache.get(directory);
      if (!data) {
        const response = await fetch('/api/workflows/summary?' + new URLSearchParams({directory, host: document.body.dataset.host || ''}));
        data = await response.json();
        if (!response.ok) throw Error(data.error || 'Could not load the overview.');
        cache.set(directory, data);
      }
      if (mine !== request) return;
      render(data, link); place(link);
    } catch (error) { if (mine === request) pane.replaceChildren(node('p', error.message, 'error')); }
  }
  for (const link of links) {
    link.addEventListener('mouseenter', () => { clearTimeout(timer); timer = setTimeout(() => show(link), HOVER_MS); });
    link.addEventListener('mouseleave', () => clearTimeout(timer));
  }
  document.addEventListener('click', event => { if (!pane.hidden && !pane.contains(event.target) && event.target !== shownFor) close(); });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && !pane.hidden) close(); });
})();
