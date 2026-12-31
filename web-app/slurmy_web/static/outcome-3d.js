import * as THREE from './vendor/three/three.module.js';
import { OrbitControls } from './vendor/three/OrbitControls.js';

const canvas = document.querySelector('#outcome-cube');
const panel = document.querySelector('#outcome-cube-panel');
const viewport = document.querySelector('#outcome-cube-viewport');
const tooltip = document.querySelector('#outcome-cube-tooltip');
const legend = document.querySelector('#outcome-cube-legend');
const table = document.querySelector('#outcome-cube-table');
const toggle = document.querySelector('#toggle-outcome-cube');
const scene = new THREE.Scene();
const chart = new THREE.Group();
scene.add(chart);
const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 1000);
let renderer;
try { renderer = new THREE.WebGLRenderer({canvas, antialias: true, alpha: true}); }
catch (error) {
  viewport.insertAdjacentText('beforeend', '3D graphics are unavailable in this browser. Use the table button to view exact counts.');
  canvas.hidden = true;
}
const controls = renderer && new OrbitControls(camera, canvas);
if (controls) {
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.screenSpacePanning = true;
  controls.minPolarAngle = 0.08;
  controls.maxPolarAngle = Math.PI / 2 - 0.03;
  controls.minDistance = 2;
  controls.maxDistance = 120;
  controls.addEventListener('change', render);
}
scene.add(new THREE.AmbientLight(0xffffff, 2));
const lamp = new THREE.DirectionalLight(0xffffff, 2.5);
lamp.position.set(-3, 8, 5); scene.add(lamp);
const raycaster = new THREE.Raycaster(), pointer = new THREE.Vector2(), bars = [];
let statuses = [], solvers = [], counts = [], times = [];
const axisLabels = [];
let themeDirty = false, themeFrame = null;
let latestItems = [], preferredStatusOrder = [];
try { const saved = JSON.parse(localStorage.getItem('slurmy-cube-status-order') || '[]'); if (Array.isArray(saved)) preferredStatusOrder = saved.filter(key => typeof key === 'string'); } catch {}
const countSort = {key: 'solver', direction: 'asc'};
// The chosen sort is remembered across visits and jobs. A status column is remembered by
// its status (not its position), since jobs list different statuses.
let storedSort = null;
try { const saved = JSON.parse(localStorage.getItem('slurmy-results-sort') || 'null'); if (saved && ['asc', 'desc'].includes(saved.direction)) storedSort = saved; } catch {}
function applyStoredSort() {
  if (!storedSort) return;
  if (storedSort.status) {
    const index = statuses.findIndex(status => cubeStatusKey(status) === storedSort.status);
    if (index >= 0) Object.assign(countSort, {key: `status-${index}`, direction: storedSort.direction});
  } else if (typeof storedSort.key === 'string') Object.assign(countSort, {key: storedSort.key, direction: storedSort.direction});
}
function rememberSort() {
  const index = countSort.key.startsWith('status-') ? Number(countSort.key.slice(7)) : -1;
  storedSort = index >= 0 && statuses[index] ? {status: cubeStatusKey(statuses[index]), direction: countSort.direction} : {key: countSort.key, direction: countSort.direction};
  try { localStorage.setItem('slurmy-results-sort', JSON.stringify(storedSort)); } catch {}
  window.saveJobView?.({summarySort: storedSort});
}
// The workflow's last sort order, applied when a job opens (see applyJobView in app.js).
window.applyOutcomeView = view => {
  if (view.summarySort && ['asc', 'desc'].includes(view.summarySort.direction)) { storedSort = view.summarySort; applyStoredSort(); }
  if (tieBreak && ['cpu', 'wall'].includes(view.summaryTie)) tieBreak.value = view.summaryTie;
  if (statuses.length) renderTable();
};
// Solver indexes in the tables' sort order; the 3D plot lays out its solver axis the same way.
let solverOrder = [];

function make(tag, label) { const node = document.createElement(tag); if (label !== undefined) node.textContent = label; return node; }
function labelFor(item) { const name = item.source === 'resource limiter' ? ({'Time limit':'Timeout','Memory limit':'MemoryOut'}[item.label] || item.label) : item.label;
  return (item.label === 'Not finished' ? 'InProgress (INP)' : (window.szsLabel?window.szsLabel(name):name)) + (item.source ? ` (${item.source === 'resource limiter' ? 'limiter' : item.source})` : ''); }
function tableLabel(item) {
  const code = item.source === 'resource limiter' ? ({'Time limit':'TMO','Memory limit':'MMO'}[item.label]) : undefined;
  const name = code || (window.szsCode ? window.szsCode(item.label) : item.label);
  const source = item.source === 'resource limiter' ? 'limiter' : item.source;
  return name + (source ? ` (${source})` : '');
}
let restTable = null;
// Success statuses come from the solver (not the limiter) and sit under Success in the SZS ontology.
function isSuccess(item) {
  if (item.source && item.source !== 'solver') return false;
  const catalog = typeof szsCatalog !== 'undefined' ? szsCatalog : {};
  return catalog[item.label]?.ontology === 'Success';
}
// Average CPU and WC times over the pairs with the given statuses, as "(CPU/WCms)" or "(CPU/WCs)".
function averageTimes(x, indexes) {
  let cpu = 0, cpuCount = 0, wall = 0, wallCount = 0;
  for (const z of indexes) { const entry = times[x]?.[z] || {}; cpu += entry.cpu_sum || 0; cpuCount += entry.cpu_count || 0; wall += entry.wall_sum || 0; wallCount += entry.wall_count || 0; }
  if (!cpuCount && !wallCount) return '';
  const values = [cpuCount ? cpu / cpuCount : null, wallCount ? wall / wallCount : null];
  const largest = Math.max(...values.filter(value => value != null));
  const format = largest < 1 ? value => String(Math.round(value * 1000)) : largest < 100 ? value => value.toFixed(2) : value => String(Math.round(value));
  const [cpuText, wallText] = values.map(value => value == null ? '—' : format(value));
  return {cpu: cpuText, wall: wallText + (largest < 1 ? 'ms' : 's') + ')'};
}
// Average CPU or WC seconds over the pairs with the given statuses (0 when none reported a time).
function averageSeconds(x, indexes, which) {
  let total = 0, count = 0;
  for (const z of indexes) { const entry = times[x]?.[z] || {}; total += entry[`${which}_sum`] || 0; count += entry[`${which}_count`] || 0; }
  return count ? total / count : 0;
}
// Equal counts in columns with times are ordered by average CPU or WC time, as chosen below the pane title.
const tieBreak = document.querySelector('#outcome-tiebreak');
try { const saved = localStorage.getItem('slurmy-outcome-tiebreak'); if (tieBreak && ['cpu', 'wall'].includes(saved)) tieBreak.value = saved; } catch {}
tieBreak?.addEventListener('change', () => { try { localStorage.setItem('slurmy-outcome-tiebreak', tieBreak.value); } catch {} window.saveJobView?.({summaryTie: tieBreak.value}); renderTable(); });
function sumOf(x, indexes) { return indexes.reduce((sum, z) => sum + counts[x][z], 0); }
function fillCountTable(target, columns, rows, caption, selectable = false) {
  target.replaceChildren();
  if (caption) target.append(make('caption', caption));
  const head = make('thead'), header = make('tr');
  for (const column of [{key: 'solver', title: 'Solver', sortTitle: 'Solver'}, ...columns]) {
    const cell = make('th'), control = make('button', `${column.title} ${countSort.key === column.key ? countSort.direction === 'asc' ? '↑' : '↓' : '↕'}`);
    cell.scope = 'col';
    if (countSort.key === column.key) cell.setAttribute('aria-sort', countSort.direction === 'asc' ? 'ascending' : 'descending');
    control.type = 'button'; control.className = 'sort-button secondary';
    control.title = `Sort by ${column.sortTitle}`; control.setAttribute('aria-label', `Sort by ${column.title}`);
    control.addEventListener('click', () => {
      countSort.direction = countSort.key === column.key && countSort.direction === 'asc' ? 'desc' : 'asc';
      countSort.key = column.key; rememberSort(); renderTable();
    });
    cell.append(control); header.append(cell);
  }
  head.append(header); target.append(head);
  const body = make('tbody');
  const widths = new Map(columns.filter(column => column.detail).map(column => [column, Math.max(1, ...rows.map(x => column.value(x).toLocaleString().length))]));
  const timeWidths = new Map(columns.filter(column => column.detail).map(column => {
    const parts = rows.map(x => column.detail(x)).filter(Boolean);
    return [column, {cpu: Math.max(0, ...parts.map(part => part.cpu.length)), wall: Math.max(0, ...parts.map(part => part.wall.length))}];
  }));
  rows.forEach(x => {
    const row = make('tr'), name = make('th'); name.scope = 'row';
    if (selectable && window.chooseSolver) {
      // Choosing solvers here limits the Solver-Problem Pairs table to their columns.
      const pick = make('button', solvers[x]), chosen = window.isSolverSelected?.(solvers[x]) || false;
      pick.type = 'button'; pick.className = 'solver-pick' + (chosen ? ' selected' : '');
      pick.setAttribute('aria-pressed', String(chosen)); pick.title = 'Show this solver in the Solver-Problem Pairs table (select again to remove)';
      pick.addEventListener('click', () => window.chooseSolver(solvers[x]));
      name.append(pick);
    } else name.textContent = solvers[x];
    row.append(name);
    for (const column of columns) {
      const cell = make('td', column.detail ? undefined : column.value(x).toLocaleString());
      if (column.summary) cell.className = 'outcome-count-summary';
      if (column.detail) {
        // Counts get a fixed width (the column's widest count), so they line up and the times start at one place.
        cell.classList.add('outcome-count-with-times');
        const count = make('span', column.value(x).toLocaleString()); count.className = 'outcome-count-value';
        count.style.minWidth = `${widths.get(column)}ch`; cell.append(count);
        const detail = column.detail(x), slots = timeWidths.get(column);
        if (detail) {
          // "(CPU/WC)": "(" in a fixed place, CPU right-aligned and WC left-aligned in fixed slots, so "(" and "/" line up.
          const extra = make('span'); extra.className = 'outcome-count-times'; extra.title = column.detailTitle || '';
          const cpu = make('span', detail.cpu), wall = make('span', detail.wall);
          cpu.className = 'outcome-time-cpu'; cpu.style.minWidth = `${slots.cpu}ch`;
          wall.className = 'outcome-time-wall'; wall.style.minWidth = `${slots.wall}ch`;
          extra.append('(', cpu, '/', wall); cell.append(extra);
        }
      }
      row.append(cell);
    }
    body.append(row);
  });
  target.append(body);
}
let summaryTable = null, followingTable = null;
// The solvers whose results others use: how many problems each solved, and what the following solvers say of those.
function fillFollowingTable(rows) {
  const following = window.followingSolvers, wrap = followingTable.closest('.table-scroll');
  wrap.hidden = !following?.rows?.length;
  if (wrap.hidden) return;
  followingTable.replaceChildren(make('caption', 'Solutions and following solvers'));
  const head = make('thead'), header = make('tr'), body = make('tbody');
  for (const title of ['Solver', 'Solutions', ...following.columns]) { const cell = make('th', title); cell.scope = 'col'; header.append(cell); }
  head.append(header);
  const count = (text, title, item) => {
    const pick = make('button', text), chosen = window.sameFollowing?.(item) || false;
    pick.type = 'button'; pick.className = 'solver-pick following-pick' + (chosen ? ' selected' : '');
    pick.setAttribute('aria-pressed', String(chosen)); pick.title = title + '\nShow these problems in the Solver-Problem Pairs table (select again to remove)';
    pick.addEventListener('click', () => window.chooseFollowing(item));
    return pick;
  };
  const byName = new Map(following.rows.map(row => [row.solver, row]));
  for (const item of rows.map(x => byName.get(solvers[x])).filter(Boolean)) {
    const row = make('tr'), name = make('th', item.solver), solutions = make('td'); name.scope = 'row';
    const problems = number => `${number.toLocaleString()} problem${number === 1 ? '' : 's'}`;
    solutions.append(item.solutions ? count(item.solutions.toLocaleString(), `${problems(item.solutions)} solved by ${item.solver}`, {solver: item.solver, text: `solved by ${item.solver}`}) : '0');
    row.append(name, solutions);
    for (const cell of item.cells) {
      const entry = make('td'); entry.className = 'following-statuses';
      (cell?.counts || []).forEach((status, index) => {
        if (index) entry.append(', ');
        const text = `solved by ${item.solver}, with ${status.name} from ${cell.solver}`;
        entry.append(count(`${status.count.toLocaleString()} ${status.short}`, `${problems(status.count)} ${text}`, {solver: item.solver, by: cell.solver, outcome: {label: status.label, source: status.source}, text}));
      });
      if (!cell?.counts?.length) entry.textContent = '—';
      row.append(entry);
    }
    body.append(row);
  }
  followingTable.append(head, body);
}
window.renderFollowingSolvers = following => {
  const changed = JSON.stringify(following ?? null) !== JSON.stringify(window.followingSolvers ?? null);
  window.followingSolvers = following;
  if (changed && statuses.length) renderTable();
};
function renderTable() {
  legend.replaceChildren();
  if (!restTable) {
    const wrap = make('div'); wrap.className = 'table-scroll';
    restTable = make('table'); restTable.id = 'outcome-cube-table-rest'; restTable.className = 'outcome-count-table';
    wrap.append(restTable); table.closest('.table-scroll').after(wrap);
    // The per-solver Summary table comes first, on its own line above the two status tables.
    const first = make('div'); first.className = 'table-scroll outcome-summary-scroll';
    summaryTable = make('table'); summaryTable.id = 'outcome-cube-table-summary'; summaryTable.className = 'outcome-count-table';
    first.append(summaryTable); table.closest('.table-scroll').before(first);
    const after = make('div'); after.className = 'table-scroll outcome-summary-scroll';
    followingTable = make('table'); followingTable.id = 'outcome-following-table'; followingTable.className = 'outcome-count-table';
    after.append(followingTable); first.after(after);
  }
  table.classList.add('outcome-count-table');
  const all = statuses.map((_, z) => z);
  // Unfinished pairs appear only in the Summary, never as a status column.
  const unfinished = all.filter(z => statuses[z].label === 'Not finished');
  const finished = all.filter(z => statuses[z].label !== 'Not finished');
  const successes = finished.filter(z => isSuccess(statuses[z]));
  const noSuccesses = finished.filter(z => !isSuccess(statuses[z]));
  const lastSuccess = successes.length ? successes[successes.length - 1] : -1;
  const statusColumn = z => ({key: `status-${z}`, title: tableLabel(statuses[z]), sortTitle: labelFor(statuses[z]), value: x => counts[x][z]});
  const codes = indexes => indexes.map(z => tableLabel(statuses[z])).join(', ');
  const successTotal = {key: 'success', title: 'Success', sortTitle: `Total of Success statuses (${codes(successes)})`, value: x => sumOf(x, successes), summary: true,
    detail: x => averageTimes(x, successes), detailTitle: 'Average CPU/WC time of the successful solver-problem pairs',
    tie: x => averageSeconds(x, successes, tieBreak?.value || 'cpu')};
  const noSuccessTotal = {key: 'nosuccess', title: 'NoSuccess', sortTitle: `Total of NoSuccess statuses (${codes(noSuccesses)})`, value: x => sumOf(x, noSuccesses), summary: true};
  const summary = [successTotal, noSuccessTotal,
    {key: 'unfinished', title: 'InProgress', sortTitle: 'InProgress (unfinished) solver-problem pairs', value: x => sumOf(x, unfinished)},
    {key: 'total', title: 'Total', sortTitle: 'All solver-problem pairs', value: x => sumOf(x, all), summary: true}];
  // Split the finished statuses after the last Success column. Their totals are in the Summary table.
  const firstStatuses = finished.filter(z => z <= lastSuccess), restStatuses = finished.filter(z => z > lastSuccess);
  // Both status tables are always shown; one with no statuses keeps its header but has no rows.
  // Success status columns also show the average CPU/WC time of their pairs.
  const first = firstStatuses.map(z => ({...statusColumn(z), ...(isSuccess(statuses[z]) ? {detail: x => averageTimes(x, [z]), detailTitle: `Average CPU/WC time of the ${labelFor(statuses[z])} solver-problem pairs`, tie: x => averageSeconds(x, [z], tieBreak?.value || 'cpu')} : {})})), second = restStatuses.map(statusColumn);
  const firstEmpty = !firstStatuses.length, secondEmpty = !restStatuses.length;
  applyStoredSort();
  const sortColumn = [...summary, ...first, ...second].find(column => column.key === countSort.key);
  if (countSort.key !== 'solver' && !sortColumn) { countSort.key = 'solver'; countSort.direction = 'asc'; }
  const rows = solvers.map((_, x) => x);
  rows.sort((a, b) => {
    if (countSort.key === 'solver') return (countSort.direction === 'asc' ? 1 : -1) * solvers[a].localeCompare(solvers[b]);
    // Decreasing counts break ties by increasing average time (faster first), increasing counts by decreasing time.
    const direction = countSort.direction === 'asc' ? 1 : -1;
    return direction * (sortColumn.value(a) - sortColumn.value(b)) || (sortColumn.tie ? -direction * (sortColumn.tie(a) - sortColumn.tie(b)) : 0) || solvers[a].localeCompare(solvers[b]);
  });
  const reordered = JSON.stringify(rows) !== JSON.stringify(solverOrder);
  solverOrder = rows;
  if (reordered) rebuild();
  summaryTable.closest('.table-scroll').hidden = !statuses.length;
  if (statuses.length) fillCountTable(summaryTable, summary, rows, 'Summary', true);
  fillFollowingTable(statuses.length ? rows : []);
  table.closest('.table-scroll').hidden = false;
  fillCountTable(table, first, firstEmpty ? [] : rows, 'Success statuses');
  restTable.closest('.table-scroll').hidden = false;
  fillCountTable(restTable, second, secondEmpty ? [] : rows, 'NoSuccess statuses');
  statuses.forEach((status, z) => {
    const item = make('span'), swatch = make('i'), grip = make('span', '⠿');
    swatch.style.background = status.color;
    grip.className = 'legend-grip'; grip.setAttribute('aria-hidden', 'true');
    item.className = 'outcome-legend-item'; item.tabIndex = 0;
    item.dataset.statusKey = cubeStatusKey(status);
    item.setAttribute('role', 'listitem');
    item.setAttribute('aria-label', `${labelFor(status)}, position ${z + 1} of ${statuses.length}. Drag to reorder.`);
    item.title = 'Drag to reorder';
    item.append(grip, swatch, document.createTextNode(`${z + 1}. ${labelFor(status)}`));
    let drag = null;
    const clearDrag = () => {
      if (drag?.placeholder) drag.placeholder.remove();
      if (drag?.active) {
        item.hidePopover();
        item.removeAttribute('popover');
        item.style.cssText = drag.originalStyle;
      }
      drag = null; item.classList.remove('dragging');
    };
    item.addEventListener('pointerdown', event => {
      if (event.button !== 0 || !event.isPrimary) return;
      const bounds = item.getBoundingClientRect();
      drag = {pointer: event.pointerId, x: event.clientX, y: event.clientY,
        offsetX: event.clientX - bounds.left, offsetY: event.clientY - bounds.top,
        width: bounds.width, height: bounds.height, originalStyle: item.style.cssText,
        active: false, to: z};
      item.setPointerCapture(event.pointerId);
    });
    item.addEventListener('pointermove', event => {
      if (!drag || event.pointerId !== drag.pointer) return;
      if (!drag.active && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 5) return;
      if (!drag.active) {
        drag.active = true;
        const placeholder = make('span');
        placeholder.className = 'legend-placeholder';
        placeholder.setAttribute('aria-hidden', 'true');
        placeholder.style.width = `${drag.width}px`; placeholder.style.height = `${drag.height}px`;
        item.before(placeholder); drag.placeholder = placeholder;
        item.classList.add('dragging');
        // Glass/filtered panels establish a containing block for fixed children.
        // The browser's top layer uses viewport coordinates regardless of those
        // ancestors, while keeping the real item and pointer capture intact.
        item.setAttribute('popover', 'manual');
        item.showPopover();
        item.style.width = `${drag.width}px`; item.style.height = `${drag.height}px`;
      }
      // Move the actual item with the pointer, preserving the initial grab offset.
      item.style.left = `${event.clientX - drag.offsetX}px`;
      item.style.top = `${event.clientY - drag.offsetY}px`;
      const bounds = legend.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) {
        drag.to = -1; return;
      }
      const hit = document.elementFromPoint(event.clientX, event.clientY);
      if (hit === drag.placeholder) {
        drag.to = [...legend.children].filter(node => node !== item).indexOf(drag.placeholder);
        return;
      }
      const candidates = [...legend.querySelectorAll('.outcome-legend-item')].filter(node => node !== item);
      // Nearest rectangle also handles gaps between chips and wrapped rows.
      const distance = node => {
        const box = node.getBoundingClientRect();
        return Math.max(box.left - event.clientX, 0, event.clientX - box.right) ** 2 +
          Math.max(box.top - event.clientY, 0, event.clientY - box.bottom) ** 2;
      };
      const target = candidates.sort((a, b) => distance(a) - distance(b))[0];
      if (target) {
        const box = target.getBoundingClientRect();
        if (event.clientX >= box.left + box.width / 2) target.after(drag.placeholder);
        else target.before(drag.placeholder);
      }
      drag.to = [...legend.children].filter(node => node !== item).indexOf(drag.placeholder);
    });
    item.addEventListener('pointerup', event => {
      if (!drag || event.pointerId !== drag.pointer) return;
      const dropped = drag;
      clearDrag();
      if (item.hasPointerCapture(event.pointerId)) item.releasePointerCapture(event.pointerId);
      if (dropped.active && dropped.to >= 0) moveLegendStatus(item.dataset.statusKey, dropped.to);
    });
    item.addEventListener('pointercancel', clearDrag);
    item.addEventListener('lostpointercapture', clearDrag);
    legend.append(item);
  });
}
function moveLegendStatus(key, to) {
  const keys = statuses.map(cubeStatusKey), from = keys.indexOf(key);
  if (from < 0 || to < 0 || to >= keys.length || from === to) return;
  keys.splice(from, 1); keys.splice(to, 0, key);
  preferredStatusOrder = [...keys, ...preferredStatusOrder.filter(saved => !keys.includes(saved))];
  try { localStorage.setItem('slurmy-cube-status-order', JSON.stringify(preferredStatusOrder)); } catch {}
  update(latestItems, false);
  window.refreshOutcomeList?.();
  [...legend.children].find(item => item.dataset.statusKey === key)?.focus();
  const message = document.querySelector('#outcome-cube-reorder-status');
  if (message) message.textContent = `${labelFor(statuses[to])} moved to position ${to + 1}.`;
}
function clearChart() {
  while (chart.children.length) {
    const item = chart.children[0]; chart.remove(item);
    item.geometry?.dispose(); item.material?.map?.dispose(); item.material?.dispose();
  }
  bars.length = 0; axisLabels.length = 0;
}
function addLabel(text, x, y, z, width = 2.2) {
  const surface = document.createElement('canvas'); surface.width = 512; surface.height = 80;
  const ctx = surface.getContext('2d');
  ctx.font = '600 32px ' + (getComputedStyle(document.documentElement).getPropertyValue('--theme-font').trim() || 'system-ui');
  ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--ink').trim() || '#20332e';
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText(text, 256, 40, 480);
  const texture = new THREE.CanvasTexture(surface);
  const sprite = new THREE.Sprite(new THREE.SpriteMaterial({map: texture, transparent: true, depthTest: false}));
  sprite.scale.set(width, width * 80 / 512, 1); sprite.position.set(x, y, z); chart.add(sprite); return sprite;
}
function addLine(x1, y1, z1, x2, y2, z2, color) {
  const geometry = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(x1, y1, z1), new THREE.Vector3(x2, y2, z2)]);
  const line = new THREE.Line(geometry, new THREE.LineBasicMaterial({color, transparent: true, opacity: 0.45}));
  chart.add(line); return line;
}
function resetCamera() {
  if (!controls) return;
  const extent = Math.max(solvers.length + 1, statuses.length + 1, 4);
  controls.target.set((solvers.length - 1) / 2, 1.1, (statuses.length - 1) / 2);
  camera.position.copy(controls.target).add(new THREE.Vector3(extent * 0.95, extent * 0.8, extent * 1.05));
  controls.update(); controls.saveState(); render();
}
function rebuild(resetView = false) {
  clearChart();
  if (!statuses.length || !solvers.length) { render(); return; }
  const maximum = Math.max(1, ...counts.flat());
  const placeOf = new Map((solverOrder.length === solvers.length ? solverOrder : solvers.map((_, x) => x)).map((x, place) => [x, place]));
  const gridColor = getComputedStyle(document.documentElement).getPropertyValue('--muted').trim() || '#66766f';
  for (let x = 0; x <= solvers.length; x++) addLine(x - 0.5, 0, -0.5, x - 0.5, 0, statuses.length - 0.5, gridColor);
  for (let z = 0; z <= statuses.length; z++) addLine(-0.5, 0, z - 0.5, solvers.length - 0.5, 0, z - 0.5, gridColor);
  counts.forEach((row, x) => row.forEach((count, z) => {
    if (!count) return;
    const height = 3.2 * count / maximum;
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(0.72, height, 0.72),
      new THREE.MeshStandardMaterial({color: statuses[z].color, roughness: 0.82}));
    mesh.position.set(placeOf.get(x), height / 2, z);
    mesh.userData = {solver: solvers[x], status: labelFor(statuses[z]), count};
    chart.add(mesh); bars.push(mesh);
  }));
  solvers.forEach((solver, x) => axisLabels.push({kind: 'solver', item: addLabel(solver, placeOf.get(x), 0, 0), offset: 0.6}));
  statuses.forEach((_, z) => axisLabels.push({kind: 'status', item: addLabel(String(z + 1), 0, 0, z, 0.65), offset: 0.65}));
  axisLabels.push({kind: 'solver', item: addLabel('Solvers', (solvers.length - 1) / 2, 0, 0), offset: 1.3});
  axisLabels.push({kind: 'status', item: addLabel('Statuses → legend', 0, 0, (statuses.length - 1) / 2, 2.7), offset: 1.7});
  axisLabels.push({kind: 'count', item: addLine(0, 0, 0, 0, 3.3, 0, gridColor), offset: 0});
  for (const fraction of [0, 0.5, 1]) {
    const y = 3.2 * fraction;
    axisLabels.push({kind: 'tick', item: addLine(0, y, 0, 0.12, y, 0, gridColor), offset: 0});
    axisLabels.push({kind: 'count', item: addLabel(Math.round(maximum * fraction).toLocaleString(), 0, y, 0, 0.9), offset: 0.5});
  }
  axisLabels.push({kind: 'count', item: addLabel('Count', 0, 3.55, 0, 1.3), offset: 0.6});
  if (resetView) resetCamera();
  else render();
}
function resize() {
  if (!renderer || panel.hidden) return;
  const width = viewport.clientWidth, height = viewport.clientHeight;
  if (!width || !height) return;
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(width, height, false);
  camera.aspect = width / height; camera.updateProjectionMatrix(); render();
}
function nearestAxisEdges(position, solverCount, statusCount) {
  const xSign = position.x >= (solverCount - 1) / 2 ? 1 : -1;
  const zSign = position.z >= (statusCount - 1) / 2 ? 1 : -1;
  return {xSign, zSign, x: xSign > 0 ? solverCount - 0.5 : -0.5,
    z: zSign > 0 ? statusCount - 0.5 : -0.5};
}
function updateAxisLabels() {
  const edge = nearestAxisEdges(chart.worldToLocal(camera.position.clone()), solvers.length, statuses.length);
  for (const {kind, item, offset} of axisLabels) {
    if (kind === 'solver') item.position.z = edge.z + edge.zSign * offset;
    else if (kind === 'status') item.position.x = edge.x + edge.xSign * offset;
    else {
      item.position.x = edge.x + edge.xSign * offset;
      item.position.z = edge.z;
      if (kind === 'tick') item.scale.x = edge.xSign;
    }
  }
}
function render() { if (renderer && !panel.hidden) { updateAxisLabels(); renderer.render(scene, camera); } }
function cubeStatusKey(item) { return JSON.stringify([item.label, item.source || '']); }
function orderCubeStatuses(items, preferred = []) {
  const ordered = [...items];
  // Stable ordering preserves the supplied order for all other default statuses.
  ordered.sort((a, b) => {
    if (!preferred.length) return Number(b.label === 'Not finished') - Number(a.label === 'Not finished');
    const rank = item => { const index = preferred.indexOf(cubeStatusKey(item)); return index < 0 ? preferred.length : index; };
    return rank(a) - rank(b);
  });
  return ordered;
}
function update(items, resetView = true) {
  latestItems = items || [];
  items = orderCubeStatuses(latestItems, preferredStatusOrder);
  const sortedStatus = countSort.key.startsWith('status-') ? statuses[Number(countSort.key.slice(7))] : null;
  if (sortedStatus) {
    const index = items.findIndex(item => cubeStatusKey(item) === cubeStatusKey(sortedStatus));
    countSort.key = index < 0 ? 'solver' : `status-${index}`;
  }
  const previousAxes = JSON.stringify([solvers, statuses.map(labelFor)]);
  const previousCounts = JSON.stringify(counts);
  statuses = (items || []).map(item => ({label: item.label, source: item.source, color: item.color}));
  solvers = [...new Set(statuses.flatMap((_, z) => (items[z].solvers || []).map(solver => solver.name)))].sort((a, b) => a.localeCompare(b));
  counts = solvers.map(solver => items.map(item => (item.solvers || []).find(entry => entry.name === solver)?.count || 0));
  times = solvers.map(solver => items.map(item => (item.solvers || []).find(entry => entry.name === solver) || {}));
  const axesChanged = previousAxes !== JSON.stringify([solvers, statuses.map(labelFor)]);
  if (!axesChanged && previousCounts === JSON.stringify(counts)) return;
  renderTable(); rebuild(axesChanged && resetView); resize();
}
window.renderOutcomeCube = update;
window.rerenderOutcomeTables = () => { if (statuses.length) renderTable(); };
update(window.outcomeCubeData || []);
// Solver Results shows the tables; the button switches between them and the 3D plot.
const tablePanel = document.querySelector('#outcome-table-panel');
toggle.addEventListener('click', () => {
  panel.hidden = !panel.hidden; tablePanel.hidden = !panel.hidden;
  toggle.setAttribute('aria-expanded', String(!panel.hidden));
  toggle.textContent = panel.hidden ? 'Show 3D plot' : 'Show tables';
  if (!panel.hidden) { if(themeDirty){themeDirty=false;rebuild();} resize(); }
});
canvas.addEventListener('pointermove', event => {
  if (!renderer || event.buttons) { tooltip.hidden = true; return; }
  const bounds = canvas.getBoundingClientRect();
  pointer.set((event.clientX - bounds.left) / bounds.width * 2 - 1,
    -(event.clientY - bounds.top) / bounds.height * 2 + 1);
  raycaster.setFromCamera(pointer, camera);
  const hit = raycaster.intersectObjects(bars, false)[0];
  tooltip.hidden = !hit;
  if (hit) {
    const {solver, status, count} = hit.object.userData;
    tooltip.textContent = `${solver} · ${status}: ${count.toLocaleString()}`;
    tooltip.style.left = `${Math.min(bounds.width - tooltip.offsetWidth - 5, event.clientX - bounds.left + 14)}px`;
    tooltip.style.top = `${Math.min(bounds.height - tooltip.offsetHeight - 5, event.clientY - bounds.top + 14)}px`;
  }
});
canvas.addEventListener('pointerleave', () => { tooltip.hidden = true; });
new ResizeObserver(resize).observe(viewport);
new MutationObserver(() => {
  themeDirty = true;
  if(panel.hidden || themeFrame !== null)return;
  themeFrame = requestAnimationFrame(() => {
    themeFrame = null;
    if(!panel.hidden && themeDirty){themeDirty=false;rebuild();resize();}
  });
}).observe(document.documentElement,
  {attributes: true, attributeFilter: ['data-theme', 'data-color-theme', 'data-theme-revision']});
function animate() { requestAnimationFrame(animate); if (controls && !panel.hidden) controls.update(); }
animate();
