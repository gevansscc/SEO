// Small DOM helpers. Everything goes in as text nodes, so crawled content can never run as HTML.
export function h(tag, props, ...kids) {
  const [name, ...classes] = tag.split('.');
  const el = document.createElement(name || 'div');
  if (classes.length) el.className = classes.join(' ');
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'style') Object.assign(el.style, v);
    else if (k === 'value') el.value = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat(9).filter(k => k != null && k !== false));
  if (name === 'select' && props?.value != null) el.value = props.value;
  return el;
}

export async function api(path, options = {}) {
  const { body, method = body ? 'POST' : 'GET' } = options;
  let r;
  try {
    r = await fetch('/api' + path, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body && JSON.stringify(body) });
  } catch { throw new Error('The dashboard is not answering. Check that the container is running.'); }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== '/login') { dispatchEvent(new Event('signed-out')); throw new Error('Sign in to continue.'); }
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'That did not work. Check what you entered and try again.');
  return data;
}

export const num = v => v == null ? '–' : Math.round(v).toLocaleString();
export const compact = v => v == null ? '–' : Math.abs(v) < 10000 ? num(v) : Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 }).format(v);
export const pos = v => v == null ? '–' : (+v).toFixed(1);
export const shortDay = d => new Date(d.slice(0, 10) + 'T12:00').toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
export const color = slot => `var(--s${slot})`;
export const dot = slot => h('span.dot', { style: { background: color(slot) } });
export const link = url => /^https?:\/\//i.test(url) ? h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, url.replace(/^https?:\/\/(www\.)?/i, '')) : url;

export function toast(text) {
  document.querySelector('.toast')?.remove();
  const t = h('div.toast', { role: 'status' }, text);
  document.body.append(t);
  setTimeout(() => t.remove(), 4500);
}

// Runs an action from a button, blocks double clicks and shows any error.
export const act = fn => async e => {
  e.preventDefault();
  const b = e.submitter || (e.currentTarget.tagName === 'BUTTON' ? e.currentTarget : null);
  if (b) b.disabled = true;
  try { await fn(e); } catch (err) { toast(err.message); } finally { if (b) b.disabled = false; }
};

export function delta(now, before, { lowerIsBetter = false, rank = false, format = num, suffix = '' } = {}) {
  if (now == null || before == null) return h('span.muted', null, '–');
  const d = now - before;
  if (format(Math.abs(d)) === format(0)) return h('span.muted', null, 'No change', suffix);
  const good = lowerIsBetter || rank ? d < 0 : d > 0;  // rank: moving to a lower number is moving up
  return h('span.' + (good ? 'up' : 'down'), null, `${(rank ? d < 0 : d > 0) ? '▲' : '▼'} ${format(Math.abs(d))}`, suffix && h('span.muted', null, suffix));
}

export const tile = (label, value, extra, width = 'w3') => h('section.card.tile.' + width, null, h('div.label', null, label), h('div.value', null, value), h('div.delta', null, extra));
export const card = (title, hint, width, ...kids) => h('section.card' + (width ? '.' + width : ''), null, h('header', null, h('div', null, h('h2', null, title), hint && h('p', null, hint))), ...kids);
export const empty = (text, ...actions) => h('div.empty', null, h('p', null, text), actions.length ? h('div.row', null, actions) : null);
export const seg = (options, value, pick) => h('div.seg', null, options.map(([v, label]) => h('button', { type: 'button', 'aria-pressed': String(v === value), onclick: () => pick(v) }, label)));

const TONE = { error: ['✕', 'critical', 'Error'], warning: ['!', 'warning', 'Warning'], notice: ['i', null, 'Notice'] };
export const severity = s => h('span.tag', null, h('span.dot', { style: { margin: 0, background: TONE[s][1] ? `var(--${TONE[s][1]})` : 'var(--axis)' } }), h('i', null, TONE[s][0]), TONE[s][2]);

// columns: {label, get (sort value), show (cell), num, className}
export function table(columns, data, { sort, desc = true, page = 50 } = {}) {
  let key = sort, down = desc, shown = page;
  const box = h('div');
  const draw = () => {
    const c = columns[key], list = [...data];
    if (c) list.sort((a, b) => {
      const x = c.get(a), y = c.get(b);
      if (x == null || y == null) return (x == null) - (y == null);
      return (typeof x === 'string' ? x.localeCompare(y) : x - y) * (down ? -1 : 1);
    });
    box.replaceChildren(h('div.scroll', null, h('table', null,
      h('thead', null, h('tr', null, columns.map((col, i) => h('th' + (col.num ? '.num' : ''), { 'aria-sort': i === key ? (down ? 'descending' : 'ascending') : null },
        col.get ? h('button', { onclick: () => { down = i === key ? !down : !!col.num && !col.lowFirst; key = i; draw(); } }, col.label, i === key ? (down ? ' ↓' : ' ↑') : '') : col.label)))),
      h('tbody', null, list.slice(0, shown).map(r => h('tr', null, columns.map(col => h('td' + (col.num ? '.num' : '') + (col.className ? '.' + col.className : ''), null, col.show ? col.show(r) : col.get(r) ?? '–'))))))),
      list.length > shown ? h('button.plain', { onclick: () => { shown += 200; draw(); } }, `Show more (${num(list.length - shown)} left)`) : '');
  };
  draw();
  return box;
}

const NS = 'http://www.w3.org/2000/svg';
function svg(tag, attrs, text) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) k === 'color' ? (el.style.color = v) : el.setAttribute(k, v);
  if (text != null) el.textContent = text;
  return el;
}

function ticks(lo, hi, n = 4) {
  const raw = (hi - lo) / n || 1, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].find(m => m * p >= raw) * p;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step / 1e6; v += step) out.push(+v.toFixed(6));
  return out;
}

// series: [{name, slot, points: [[day, value]]}]. invert puts 1 at the top, for search positions.
export function lineChart(series, { format = num, invert = false, min, max, height = 230, area = false } = {}) {
  series = series.filter(s => s.points.length);
  if (!series.length) return empty('No history yet. The line starts after the second reading.');
  const box = h('div.chart'), plot = h('div'), tip = h('div.tip', { hidden: true });
  let asTable = false;
  const days = [...new Set(series.flatMap(s => s.points.map(p => p[0])))].sort();
  const toggle = h('button.plain', { onclick: () => { asTable = !asTable; draw(); } });
  const legend = h('div.legend', null, series.length > 1 && series.map(s => h('span', null, dot(s.slot), s.name)), h('span', { style: { marginLeft: 'auto' } }, toggle));
  box.append(legend, plot, tip);
  const lookup = series.map(s => new Map(s.points));

  function draw() {
    toggle.textContent = asTable ? 'Show chart' : 'Show table';
    tip.hidden = true;
    if (asTable) return plot.replaceChildren(table([{ label: 'Date', get: d => d, show: d => shortDay(d) }, ...series.map((s, i) => ({ label: s.name, num: true, get: d => lookup[i].get(d), show: d => lookup[i].has(d) ? format(lookup[i].get(d)) : '–' }))], days, { sort: 0, page: 12 }));
    const W = Math.max(260, box.clientWidth || 600), H = height, L = 46, R = 14, T = 8, B = 24;
    const values = series.flatMap(s => s.points.map(p => p[1]));
    let lo = min ?? Math.min(...values), hi = max ?? Math.max(...values);
    if (hi === lo) hi = lo + 1;
    let marks = ticks(lo, hi);
    if (invert) { lo = 1; marks = [1, ...ticks(1, hi).filter(t => t > 1)]; hi = Math.max(hi, ...marks); }
    else { if (max == null && marks.at(-1) < hi) marks.push(+(marks.at(-1) + (marks[1] - marks[0] || 1)).toFixed(6)); hi = Math.max(hi, marks.at(-1)); lo = Math.min(lo, marks[0]); }
    const t0 = Date.parse(days[0]), t1 = Date.parse(days.at(-1));
    const X = d => t1 === t0 ? (L + W - R) / 2 : L + (Date.parse(d) - t0) / (t1 - t0) * (W - L - R);
    const Y = v => { const f = (v - lo) / (hi - lo); return T + (invert ? f : 1 - f) * (H - T - B); };
    const g = svg('svg', { viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': `${series.map(s => s.name).join(', ')}, ${shortDay(days[0])} to ${shortDay(days.at(-1))}` });
    for (const t of marks) g.append(svg('line', { x1: L, x2: W - R, y1: Y(t), y2: Y(t), stroke: 'var(--grid)' }), svg('text', { x: L - 8, y: Y(t) + 4, 'text-anchor': 'end' }, format(t)));
    const n = Math.min(days.length, Math.max(2, Math.floor((W - L) / 110)));
    const shown = new Set();
    for (let i = 0; i < n; i++) {
      const d = days[Math.round(i * (days.length - 1) / Math.max(1, n - 1))];
      if (shown.has(d)) continue;
      shown.add(d);
      g.append(svg('text', { x: X(d), y: H - 5, 'text-anchor': days.length === 1 ? 'middle' : d === days[0] ? 'start' : d === days.at(-1) ? 'end' : 'middle' }, shortDay(d)));
    }
    for (const s of series) {
      const path = s.points.map((p, i) => `${i ? 'L' : 'M'}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join('');
      const last = s.points.at(-1);
      if (area && s.points.length > 1) g.append(svg('path', { d: `${path}L${X(last[0])},${H - B}L${X(s.points[0][0])},${H - B}Z`, fill: color(s.slot), opacity: .1 }));
      g.append(svg('path', { d: path, fill: 'none', stroke: color(s.slot), 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
      g.append(svg('circle', { cx: X(last[0]), cy: Y(last[1]), r: 4, fill: color(s.slot), stroke: 'var(--surface)', 'stroke-width': 2 }));
    }
    const cross = svg('line', { y1: T, y2: H - B, stroke: 'var(--axis)', visibility: 'hidden' });
    g.append(cross);
    g.addEventListener('pointermove', e => {
      const r = g.getBoundingClientRect(), x = (e.clientX - r.left) * W / r.width;
      const d = days.reduce((a, b) => Math.abs(X(b) - x) < Math.abs(X(a) - x) ? b : a);
      cross.setAttribute('x1', X(d)); cross.setAttribute('x2', X(d)); cross.setAttribute('visibility', 'visible');
      tip.replaceChildren(h('div.muted', null, shortDay(d)), ...series.map((s, i) => lookup[i].has(d) && h('div', null, h('span', null, dot(s.slot), s.name), h('b', null, format(lookup[i].get(d))))).filter(Boolean));
      tip.hidden = false;
      const left = X(d) / W * r.width;
      tip.style.top = legend.offsetHeight + 12 + 'px';
      tip.style.left = Math.max(0, left > r.width / 2 ? left - tip.offsetWidth - 12 : left + 12) + 'px';
    });
    g.addEventListener('pointerleave', () => { tip.hidden = true; cross.setAttribute('visibility', 'hidden'); });
    plot.replaceChildren(g);
  }
  let width = 0;
  new ResizeObserver(() => { if (box.clientWidth && box.clientWidth !== width) { width = box.clientWidth; draw(); } }).observe(box);
  return box;
}

export function spark(values, invert = false) {
  if (values.length < 2) return h('span.muted', null, '–');
  const W = 96, H = 26, lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1;
  const pt = (v, i) => { const f = (v - lo) / span; return [3 + i * (W - 8) / (values.length - 1), 3 + (invert ? f : 1 - f) * (H - 6)]; };
  const pts = values.map(pt), end = pts.at(-1);
  const g = svg('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, 'aria-hidden': 'true' });
  g.append(svg('path', { d: pts.map((p, i) => (i ? 'L' : 'M') + p.map(n => n.toFixed(1))).join(''), fill: 'none', stroke: 'var(--axis)', 'stroke-width': 1.5 }),
    svg('circle', { cx: end[0], cy: end[1], r: 2.5, fill: 'var(--s1)' }));
  return g;
}

// Horizontal bars for comparing a handful of items on one measure.
export function bars(items, { format = num, max } = {}) {
  const top = max ?? Math.max(1, ...items.map(i => i.value || 0));
  return h('div', { style: { display: 'grid', gridTemplateColumns: 'minmax(90px, auto) 1fr', gap: '10px 12px', alignItems: 'center' } }, items.map(i => [
    h('span', null, i.slot && dot(i.slot), i.label),
    h('div.row', { title: `${i.label}: ${i.value == null ? 'no data' : format(i.value)}`, style: { flexWrap: 'nowrap' } },
      i.value ? h('span', { style: { height: '16px', width: `calc((100% - 60px) * ${i.value / top})`, minWidth: '3px', background: color(i.slot || 1), borderRadius: '0 4px 4px 0' } }) : null,
      h('span', null, i.value == null ? h('span.muted', null, 'No data') : format(i.value)))]));
}

export function modal(title, ...kids) {
  const d = h('dialog', { onclose: () => d.remove() }, h('h2', null, title), ...kids);
  document.body.append(d);
  d.showModal();
  return d;
}
