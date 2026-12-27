import { h, api, num, compact, pos, shortDay, dot, link, toast, act, delta, tile, card, empty, seg, severity, table, lineChart, spark, bars, modal } from './ui.js';

const root = document.getElementById('app');
const COUNTRIES = { US: 'United States', GB: 'United Kingdom', CA: 'Canada', AU: 'Australia', IE: 'Ireland', NZ: 'New Zealand', IN: 'India', ZA: 'South Africa', NG: 'Nigeria', KE: 'Kenya', DE: 'Germany', FR: 'France', ES: 'Spain', IT: 'Italy', NL: 'Netherlands', BE: 'Belgium', PT: 'Portugal', SE: 'Sweden', PL: 'Poland', BR: 'Brazil', MX: 'Mexico', AR: 'Argentina', CO: 'Colombia', JP: 'Japan', SG: 'Singapore', PH: 'Philippines', AE: 'United Arab Emirates' };
const LANGUAGES = { en: 'English', es: 'Spanish', fr: 'French', de: 'German', it: 'Italian', nl: 'Dutch', pt: 'Portuguese', sv: 'Swedish', pl: 'Polish', ja: 'Japanese', ar: 'Arabic', hi: 'Hindi' };
const KINDS = { audit: 'Site audit', gsc: 'Search Console', bing: 'Bing volume', vitals: 'Page speed', links: 'Backlink scan' };
const PAGES = [['overview', 'Overview'], ['keywords', 'Keywords'], ['ideas', 'Keyword ideas'], ['topics', 'Topic gap'], ['links', 'Backlinks'], ['competitors', 'Competitors'], ['audit', 'Site audit'], ['speed', 'Page speed'], ['settings', 'Project settings']];
const pick = (map, name, value) => h('select', { name, value }, Object.entries(map).map(([k, v]) => h('option', { value: k }, v)));
const field = (label, input, hint) => h('label.field', null, label, input, hint && h('small', null, hint));

let project, projects = [], turn = 0, timer;
const state = { days: 90, site: {}, strategy: 'mobile', tab: 'tracked' };
const go = path => { if (location.hash === '#' + path) render(); else location.hash = path; };

// ---------- frame

function frame(page, content) {
  root.replaceChildren(h('div.shell', null,
    h('nav', { 'aria-label': 'Main' },
      h('a', { href: '#/', 'aria-current': page === 'home' ? 'page' : null }, 'All sites'),
      projects.length ? h('select', { 'aria-label': 'Choose a site', value: project?.id ?? '', onchange: e => e.target.value && go(`/p/${e.target.value}/${PAGES.some(p => p[0] === page) ? page : 'overview'}`) },
        !project && h('option', { value: '' }, 'Open a site'), projects.map(p => h('option', { value: p.id }, p.name))) : null,
      project && PAGES.map(([id, label]) => h('a', { href: `#/p/${project.id}/${id}`, 'aria-current': page === id ? 'page' : null }, label)),
      h('a.push', { href: '#/connections', 'aria-current': page === 'connections' ? 'page' : null }, 'Connections'),
      h('button.nav', { onclick: act(async () => { await api('/logout', { method: 'POST' }); showLogin(); }) }, 'Sign out')),
    h('main', null, content)));
}

function heading(title, text, ...actions) {
  return [h('div.head', null, h('div', null, h('h1', null, title), text && h('p', null, text)), h('div.row', null, actions)),
    project?.demo ? h('div.note', null, 'This is made-up sample data. Add your own site from “All sites” to track something real.') : null, jobNote()];
}

function jobNote() {
  if (!project) return null;
  const live = project.jobs.filter(j => ['queued', 'running'].includes(j.status));
  const failed = project.jobs.filter(j => j.status === 'failed' && !live.some(l => l.kind === j.kind && l.site_id === j.site_id));
  const line = j => h('div', null, h('b', null, KINDS[j.kind], j.domain ? ` for ${j.domain}` : ''), ' ', h('span.muted', null, j.note || (j.status === 'queued' ? 'Waiting to start' : 'Starting')));
  return [live.length ? h('div.note', { role: 'status', 'data-live': true }, live.slice(0, 6).map(line), live.length > 6 ? h('div.muted', null, `and ${live.length - 6} more`) : null) : null,
    failed.length ? h('div.note.bad', null, failed.slice(0, 5).map(j => h('div', null, h('b', null, `${KINDS[j.kind]}${j.domain ? ` for ${j.domain}` : ''} failed. `), j.note))) : null];
}

const runCheck = (kind, site) => act(async () => { await api(`/projects/${project.id}/run`, { body: { kind, site } }); toast(`${KINDS[kind]} started`); render(); });
const siteTabs = (sites, chosen, key) => sites.length > 1 ? h('div', { style: { marginBottom: '16px' } }, seg(sites.map(s => [s.id, s.domain]), chosen, id => { state.site[key] = id; render(); })) : null;
const rangePicker = () => seg([[28, '28 days'], [90, '90 days'], [180, '6 months'], [480, '16 months']], state.days, d => { state.days = d; render(); });
const connectGsc = () => empty('Connect Google Search Console to see clicks, impressions and your own rankings. It is free and brings up to 16 months of history.', h('a.button', { href: '#/connections' }, 'Connect Search Console'));

// ---------- pages

async function home() {
  project = null;
  const cards = projects.map(p => h('section.card.w4', null,
    h('header', null, h('div', null, h('h2', null, h('a', { href: `#/p/${p.id}/overview` }, p.name)), h('p', null, `${p.domain} · ${p.competitors} competitor${p.competitors === 1 ? '' : 's'}`)),
      p.alerts ? h('span.tag', null, `${p.alerts} new alert${p.alerts === 1 ? '' : 's'}`) : null),
    h('div.row.between', null,
      h('div.tile', null, h('div.label', null, 'Clicks, 28 days'), h('div.value', null, compact(p.clicks?.clicks)), h('div.delta', null, delta(p.clicks?.clicks, p.clicks?.prev_clicks))),
      h('div.tile', null, h('div.label', null, 'Site health'), h('div.value', null, p.health[0] ?? '–'), h('div.delta', null, delta(p.health[0], p.health[1]))),
      h('div.tile', null, h('div.label', null, 'Linking sites'), h('div.value', null, compact(p.ref_domains)), h('div.delta.muted', null, p.authority == null ? '–' : `Authority ${p.authority}`)))));
  return ['home', [
    ...heading('Sites', 'Each site is tracked alongside the competitors you choose.', h('button.primary', { onclick: addSite }, 'Add a site')),
    projects.length ? h('div.grid', null, cards) : h('section.card', null, empty('Add your site and a few competitors to start. The first audit begins straight away, with no accounts needed.',
      h('button.primary', { onclick: addSite }, 'Add a site'), h('button', { onclick: act(async () => { const { id } = await api('/demo', { method: 'POST' }); await loadProjects(); go(`/p/${id}/overview`); }) }, 'Explore with sample data')))]];
}

function addSite() {
  const d = modal('Add a site', h('form.stack', { onsubmit: act(async e => {
    const f = Object.fromEntries(new FormData(e.target));
    const { id } = await api('/projects', { body: { ...f, competitors: f.competitors.split(/[\s,]+/).filter(Boolean) } });
    d.close(); await loadProjects(); go(`/p/${id}/overview`);
  }) },
    field('Your site', h('input', { name: 'domain', required: true, placeholder: 'example.com', autocomplete: 'off' })),
    field('Competitors', h('textarea', { name: 'competitors', rows: 4, placeholder: 'competitor-one.com\ncompetitor-two.com' }), 'One per line, up to five. You can change them later.'),
    h('div.two', null, field('Country', pick(COUNTRIES, 'country', 'US')), field('Language', pick(LANGUAGES, 'language', 'en'))),
    h('div.row', null, h('button.primary', { type: 'submit' }, 'Add site'), h('button', { type: 'button', onclick: () => d.close() }, 'Cancel'))));
}

async function overview() {
  const o = await api(`/projects/${project.id}/overview?days=${state.days}`), t = o.totals, own = o.sites[0];
  const move = (list, none) => list.length ? h('table', null, h('tbody', null, list.map(k => h('tr', null, h('td', null, k.phrase), h('td.num', null, `${pos(k.before)} → ${pos(k.position)}`), h('td.num', null, delta(k.position, k.before, { rank: true, format: pos })))))) : h('p.muted', null, none);
  const unread = o.alerts.some(a => !a.read);
  return [
    ...heading(project.name, own.domain, rangePicker()),
    h('div.grid', null,
      tile('Clicks from Google', compact(t?.clicks), t ? delta(t.clicks, t.prev_clicks, { suffix: ' vs previous 28 days' }) : h('span.muted', null, 'Needs Search Console')),
      tile('Impressions', compact(t?.impressions), t ? delta(t.impressions, t.prev_impressions, { suffix: ' vs previous 28 days' }) : h('span.muted', null, 'Needs Search Console')),
      tile('Site health', own.audit ? own.audit.score : '–', h('span.muted', null, own.audit ? `${num(own.audit.errors)} errors on ${num(own.audit.pages)} pages` : 'Waiting for the first audit')),
      tile('Linking sites', compact(own.links?.ref_domains), h('span.muted', null, own.links ? `Authority ${own.links.score ?? '–'} of 100` : 'Needs a backlink scan')),
      card('Clicks from Google search', null, 'w8', o.daily.length ? lineChart([{ name: 'Clicks', slot: 1, points: o.daily.map(d => [d.day, d.clicks]) }], { min: 0, area: true }) : connectGsc()),
      card('Alerts', null, 'w4', o.alerts.length ? [h('ul.alerts', null, o.alerts.slice(0, 6).map(a => h('li', null, h('b.' + (a.tone === 'good' ? 'up' : 'down'), { 'aria-label': a.tone === 'good' ? 'Good news' : 'Problem' }, a.tone === 'good' ? '▲' : '▼'), h('div', null, a.message, h('div.muted', null, shortDay(a.at)))))),
        unread ? h('button.plain', { onclick: act(async () => { await api(`/projects/${project.id}/alerts/read`, { method: 'POST' }); render(); }) }, 'Mark all as read') : null] : h('p.muted', null, 'Ranking drops, new audit errors and backlink changes will show up here.')),
      card('Where tracked keywords rank', 'Average position over the last 7 days', 'w4', o.buckets.some(Boolean) ? bars([['Top 3', 0], ['4 to 10', 1], ['11 to 20', 2], ['Below 20', 3]].map(([label, i]) => ({ label, value: o.buckets[i] })))
        : empty(o.tracked ? 'No ranking data yet for the keywords you track.' : 'Add the keywords that matter to you to follow them here.', h('a.button', { href: `#/p/${project.id}/keywords` }, 'Open keywords'))),
      card('Biggest gains', 'Last 28 days', 'w4', move(o.up, 'No keywords moved up.')),
      card('Biggest drops', 'Last 28 days', 'w4', move(o.down, 'No keywords moved down.')),
      card('You and your competitors', null, '', compareTable(o.sites)))];
}

const compareTable = sites => table([
  { label: 'Site', className: 'nowrap', show: s => [dot(s.slot), s.domain, s.own ? h('span.muted', null, ' (you)') : null] },
  { label: 'Authority', num: true, get: s => s.links?.score, show: s => s.links?.score ?? '–' },
  { label: 'Linking sites', num: true, get: s => s.links?.ref_domains, show: s => num(s.links?.ref_domains) },
  { label: 'Health', num: true, get: s => s.audit?.score, show: s => s.audit?.score ?? '–' },
  { label: 'Mobile speed', num: true, get: s => s.vital?.performance, show: s => s.vital?.performance ?? '–' },
  { label: 'Words per page', num: true, get: s => s.audit?.stats.words, show: s => num(s.audit?.stats.words) },
  { label: 'Server response', num: true, get: s => s.audit?.stats.ms, show: s => s.audit ? `${num(s.audit.stats.ms)} ms` : '–' },
  { label: 'Structured data', num: true, get: s => s.audit?.stats.schema_share, show: s => s.audit ? `${s.audit.stats.schema_share}%` : '–' },
], sites);

async function competitors() {
  const { sites } = await api(`/projects/${project.id}/overview`);
  const add = h('form.row', { onsubmit: act(async e => { await api(`/projects/${project.id}/competitors`, { body: { domain: new FormData(e.target).get('domain') } }); toast('Competitor added. Its first audit has started.'); render(); }) },
    h('input', { name: 'domain', required: true, placeholder: 'competitor.com', 'aria-label': 'Competitor domain' }), h('button.primary', { type: 'submit' }, 'Add competitor'));
  return [
    ...heading('Competitors', 'How you compare on the things free data can measure: links, content, technical health and speed.', project.demo ? null : add),
    h('div.grid', null,
      card('Authority', '0 to 100, from Common Crawl’s ranking of the whole web', 'w6', bars(sites.map(s => ({ label: s.domain, slot: s.slot, value: s.links?.score })), { max: 100 })),
      card('Linking sites', 'Separate domains with at least one link', 'w6', bars(sites.map(s => ({ label: s.domain, slot: s.slot, value: s.links?.ref_domains })), { format: compact })),
      card('Side by side', 'Content figures are the median page in the latest audit. Competitor audits stop at 50 pages.', '', compareTable(sites)),
      card('Structured data types in use', null, 'w6', table([{ label: 'Site', className: 'nowrap', show: s => [dot(s.slot), s.domain] }, { label: 'Types', show: s => s.audit?.stats.schema.join(', ') || h('span.muted', null, 'None found') }], sites)),
      project.demo ? null : card('Manage competitors', null, 'w6', sites.length > 1 ? table([{ label: 'Site', show: s => [dot(s.slot), s.domain] }, { label: '', num: true, show: s => h('button.plain.danger', { onclick: act(async () => { if (confirm(`Remove ${s.domain} and its history?`)) { await api(`/projects/${project.id}/competitors/${s.id}`, { method: 'DELETE' }); render(); } }) }, 'Remove') }], sites.slice(1)) : h('p.muted', null, 'No competitors yet. Add one above.')))];
}

const demand = r => r.impressions == null ? '–' : num(r.impressions);
const track = phrases => act(async () => { const r = await api(`/projects/${project.id}/keywords`, { body: { phrases } }); toast(r.added ? `Now tracking ${r.added} more keyword${r.added === 1 ? '' : 's'}` : 'Already tracked'); render(); });

async function keywords() {
  const tabs = seg([['tracked', 'Tracked'], ['opportunities', 'Quick wins'], ['query', 'All queries'], ['page', 'Pages']], state.tab, t => { state.tab = t; render(); });
  const top = heading('Keywords', 'Rankings come from Search Console: the average position Google actually showed you in.', state.tab === 'tracked' ? rangePicker() : null,
    project.connected.gsc_json && !project.demo ? h('button', { onclick: runCheck('gsc') }, 'Refresh') : null,
    ['tracked', 'query'].includes(state.tab) ? h('a.button', { href: `/api/projects/${project.id}/export/${state.tab === 'tracked' ? 'keywords' : 'queries'}` }, 'Export CSV') : null);
  const bar = h('div', { style: { marginBottom: '16px' } }, tabs);
  if (state.tab !== 'tracked') {
    const isPage = state.tab === 'page', q = await api(`/projects/${project.id}/queries?dim=${isPage ? 'page' : 'query'}`);
    const list = state.tab === 'opportunities' ? q.opportunities : q.rows;
    const known = new Set(q.rows.filter(r => r.tracked).map(r => r.key));
    const hint = { opportunities: 'Searches where you rank 4th to 20th and people are looking. A small improvement here pays off fastest.', query: 'Last 28 days, top 1,000 by clicks', page: 'Last 28 days, top 1,000 by clicks' }[state.tab];
    return [...top, bar, card({ opportunities: 'Quick wins', query: 'All queries', page: 'Pages' }[state.tab], hint, '', list.length ? table([
      { label: isPage ? 'Page' : 'Query', className: 'name', get: r => r.key, show: r => isPage ? link(r.key) : r.key },
      { label: 'Clicks', num: true, get: r => r.clicks, show: r => num(r.clicks) },
      { label: 'Change', num: true, get: r => r.prev_clicks == null ? null : r.clicks - r.prev_clicks, show: r => delta(r.clicks, r.prev_clicks) },
      { label: 'Impressions', num: true, get: r => r.impressions, show: r => num(r.impressions) },
      { label: 'Click rate', num: true, get: r => r.clicks / (r.impressions || 1), show: r => `${(100 * r.clicks / (r.impressions || 1)).toFixed(1)}%` },
      { label: 'Position', num: true, lowFirst: true, get: r => r.position, show: r => pos(r.position) },
      ...(isPage || project.demo ? [] : [{ label: '', num: true, show: r => known.has(r.key) ? h('span.muted', null, 'Tracked') : h('button.plain', { onclick: track([r.key]) }, 'Track') }]),
    ], list, state.tab === 'opportunities' ? {} : { sort: 1 }) : project.connected.gsc_json || project.demo ? empty('Nothing here yet. Search Console data appears after the first refresh.') : connectGsc())];
  }
  const { rows } = await api(`/projects/${project.id}/keywords?days=${state.days}`);
  const chosen = new Set(), text = h('textarea', { name: 'phrases', rows: 3, required: true, 'aria-label': 'Keywords to track', placeholder: 'One keyword per line' });
  const chart = rows.filter(k => k.trend.length > 1).slice(0, 5);
  return [...top, bar, h('div.grid', null,
    chart.length ? card('Position over time', 'Your five most-seen keywords. Higher is better.', '', lineChart(chart.map((k, i) => ({ name: k.phrase, slot: i + 1, points: k.trend.map(t => [t.day, t.position]) })), { invert: true, format: v => Number.isInteger(v) ? String(v) : pos(v) })) : null,
    card(`${num(rows.length)} tracked keyword${rows.length === 1 ? '' : 's'}`, 'Impressions show how often people searched while you were visible. In the top 10, that is close to true search volume.', '',
      rows.length ? [table([
        ...(project.demo ? [] : [{ label: '', show: k => h('input', { type: 'checkbox', 'aria-label': `Select ${k.phrase}`, onchange: e => { e.target.checked ? chosen.add(k.id) : chosen.delete(k.id); } }) }]),
        { label: 'Keyword', className: 'name', get: k => k.phrase },
        { label: 'Position', num: true, lowFirst: true, get: k => k.position, show: k => pos(k.position) },
        { label: 'Change', num: true, get: k => k.position && k.before ? k.before - k.position : null, show: k => delta(k.position, k.before, { rank: true, format: pos }) },
        { label: 'Trend', show: k => spark(k.trend.map(t => t.position), true) },
        { label: 'Clicks', num: true, get: k => k.clicks, show: k => num(k.clicks) },
        { label: 'Impressions, 28 days', num: true, get: k => k.impressions, show: demand },
        { label: 'Bing, 4 weeks', num: true, get: k => k.bing_monthly, show: k => num(k.bing_monthly) },
      ], rows), project.demo ? null : h('button.danger', { style: { marginTop: '12px' }, onclick: act(async () => {
        if (!chosen.size) return toast('Tick the keywords to remove first');
        if (confirm(`Stop tracking ${chosen.size} keyword${chosen.size === 1 ? '' : 's'}?`)) { await api(`/projects/${project.id}/keywords/delete`, { body: { ids: [...chosen] } }); render(); }
      }) }, 'Stop tracking selected')] : project.connected.gsc_json ? empty('Add keywords below, or pick them from “All queries”.') : connectGsc()),
    project.demo ? null : card('Add keywords', null, '', h('form.stack', { onsubmit: act(e => track(text.value.split('\n'))(e)) }, text, h('div', null, h('button.primary', { type: 'submit' }, 'Track keywords')))))];
}

async function ideas(params) {
  const q = params.get('q') || '';
  const form = h('form.row', { onsubmit: e => { e.preventDefault(); go(`/p/${project.id}/ideas?q=${encodeURIComponent(new FormData(e.target).get('q'))}`); } },
    h('input', { name: 'q', value: q, required: true, size: 34, placeholder: 'Start with a word or phrase', 'aria-label': 'Starting phrase' }), h('button.primary', { type: 'submit' }, 'Find ideas'));
  const top = heading('Keyword ideas', `What people type into Google in ${COUNTRIES[project.country] || project.country}, from autocomplete.`);
  if (!q) return [...top, h('section.card', null, form, empty('Google only suggests phrases that people really search for, so every idea here has some demand.'))];
  let rows;
  try { ({ rows } = await api(`/projects/${project.id}/ideas?q=${encodeURIComponent(q)}`)); } catch (e) { return [...top, h('section.card', null, form, empty(e.message))]; }
  return [...top, h('section.card', null, h('div.row.between', { style: { marginBottom: '12px' } }, form, h('span.muted', null, `${rows.length} ideas`)),
    rows.length ? table([
      { label: 'Keyword', className: 'name', get: r => r.phrase },
      { label: 'Type', get: r => r.group },
      { label: 'Your impressions', num: true, get: r => r.impressions, show: demand },
      { label: 'Your position', num: true, lowFirst: true, get: r => r.position, show: r => pos(r.position) },
      ...(project.demo ? [] : [{ label: '', num: true, show: r => r.tracked ? h('span.muted', null, 'Tracked') : h('button.plain', { onclick: track([r.phrase]) }, 'Track') }]),
    ], rows) : empty('No suggestions for that phrase. Try something shorter.'))];
}

async function topicGap() {
  const g = await api(`/projects/${project.id}/topics`), sites = project.sites;
  return [...heading('Topic gap', 'Phrases competitors use in page titles and headings that never appear in yours.'),
    h('section.card', null, g.rows.length ? table([
      { label: 'Phrase', className: 'name', get: r => r.phrase },
      { label: 'Used by', get: r => r.sites.length, show: r => r.sites.map(d => h('span.nowrap', { style: { marginRight: '12px' } }, dot(sites.find(s => s.domain === d)?.slot || 1), d)) },
      { label: 'Pages', num: true, get: r => r.pages },
      { label: 'Example', show: r => link(r.example) },
    ], g.rows) : empty(sites.length < 2 ? 'Add a competitor to compare topics.' : g.ready ? 'No gaps found in the pages crawled so far.' : 'This fills in once your site and at least one competitor have been audited.'),
      g.ready ? h('p.hint', { style: { marginTop: '12px' } }, `Based on ${g.own_pages} of your pages and ${Object.entries(g.crawled).map(([d, n]) => `${n} from ${d}`).join(', ')}. It compares content, not rankings.`) : null)];
}

async function backlinks() {
  const b = await api(`/projects/${project.id}/links${state.site.links ? `?site=${state.site.links}` : ''}`), r = b.result;
  const chosen = b.sites.find(s => s.id === b.chosen), slots = Object.fromEntries(b.sites.map(s => [s.domain, s.slot]));
  const cols = [{ label: 'Website', className: 'name', get: x => x.source, show: x => link(`https://${x.source}`) }, { label: 'Authority', num: true, get: x => x.score, show: x => x.score ?? '–' }];
  const top = heading('Backlinks', 'Which websites link to you and your competitors, from Common Crawl’s public map of the web.',
    project.demo ? null : h('a.button', { href: '#/connections' }, r ? 'Scan settings' : 'Set up the scan'));
  if (!r) return [...top, h('section.card', null, empty(`${chosen.domain} has not been scanned yet. One scan covers all your sites and competitors.`, h('a.button', { href: '#/connections' }, 'Set up the scan')))];
  if (!r.matched) return [...top, siteTabs(b.sites, b.chosen, 'links'), h('section.card', null, empty(`Common Crawl has no record of ${chosen.domain} in its latest release. That usually means the site is new or has very few links.`))];
  return [...top, siteTabs(b.sites, b.chosen, 'links'), h('div.grid', null,
    tile('Linking sites', compact(r.ref_domains), h('span.muted', null, r.matched === chosen.domain ? 'Separate domains' : `Counted for ${r.matched}`)),
    tile('Authority', r.score ?? '–', h('span.muted', null, r.rank ? `Ranked ${num(r.rank)} on the web` : 'Not ranked')),
    tile('New since last scan', r.gained ? num(r.gained.length) : '–', h('span.muted', null, r.gained ? 'Linking sites gained' : 'Needs two complete scans')),
    tile('Lost since last scan', r.lost ? num(r.lost.length) : '–', h('span.muted', null, r.lost ? 'Linking sites lost' : 'Needs two complete scans')),
    b.sites.length > 1 ? card('Link gap', `Websites that link to competitors but not to you. Start with the ones that link to several.${b.gap_complete === false ? ' Your own list is cut to the strongest 5,000, so check before reaching out.' : ''}`, '', b.gap.length ? [table([...cols,
      { label: 'Links to', get: x => x.n, show: x => x.sites.split(',').map(d => h('span.nowrap', { style: { marginRight: '12px' } }, dot(slots[d] || 1), d)) }], b.gap, { page: 15 }), project.demo ? null : h('a', { href: `/api/projects/${project.id}/export/link-gap` }, 'Export CSV')] : h('p.muted', null, 'No gaps found.')) : null,
    b.history.length > b.sites.length ? card('Linking sites over time', null, 'w6', lineChart(b.sites.map(s => ({ name: s.domain, slot: s.slot, points: b.history.filter(x => x.domain === s.domain).map(x => [x.scanned.slice(0, 10), x.ref_domains]) })), { min: 0, format: compact })) : null,
    card(`Sites linking to ${chosen.domain}`, r.ref_domains > r.listed ? (r.listed ? `The strongest ${num(r.listed)} of ${num(r.ref_domains)}` : 'Too many to list, so only the count is kept') : 'Strongest first', 'w6', b.sources.length ? table(cols, b.sources, { page: 15 }) : null),
    r.lost?.length ? card('Lost links', 'In the previous release but not the latest', 'w6', table(cols, r.lost, { page: 15 })) : null,
    r.gained?.length ? card('New links', 'In the latest release but not the one before', 'w6', table(cols, r.gained, { page: 15 })) : null),
    h('p.hint', { style: { marginTop: '14px' } }, `Release ${r.release}, scanned ${shortDay(r.scanned)}. Common Crawl samples the web, so small sites may be missing. It records which domains link, not the exact page or anchor text.`)];
}

async function audit() {
  const a = await api(`/projects/${project.id}/audit${state.site.audit ? `?site=${state.site.audit}` : ''}`), x = a.audit, site = a.sites.find(s => s.id === a.chosen);
  const top = heading('Site audit', 'Crawls each site the way a search engine would and lists what to fix.',
    x ? h('a.button', { href: `/api/projects/${project.id}/export/issues?site=${a.chosen}` }, 'Export CSV') : null, project.demo ? null : h('button.primary', { onclick: runCheck('audit', a.chosen) }, 'Run audit'));
  if (!x) return [...top, siteTabs(a.sites, a.chosen, 'audit'), h('section.card', null, empty(`${site.domain} has not been audited yet.`))];
  const issue = i => {
    const body = h('div.body', null, h('p', null, i.fix), h('div', null, h('span.muted', null, 'Loading pages')));
    return h('details.issue', { ontoggle: async e => {
      if (!e.target.open || body.dataset.done) return;
      body.dataset.done = 1;
      try { body.lastChild.replaceChildren(table([{ label: 'Page', get: r => r.url, show: r => link(r.url) }, { label: 'Detail', get: r => r.detail, show: r => r.detail || '–' }], await api(`/audits/${x.id}/issues/${i.code}`), { page: 20 })); }
      catch (err) { body.lastChild.replaceChildren(err.message); }
    } }, h('summary', null, severity(i.severity), i.title, h('span', null, h('b', null, num(i.n)), ' ', i.before == null || i.before === i.n ? null : delta(i.n, i.before, { lowerIsBetter: true }))), body);
  };
  return [...top, siteTabs(a.sites, a.chosen, 'audit'), h('div.grid', null,
    h('section.card.tile.w3', null, h('div.label', null, 'Health'), h('div.value', null, x.score, h('span.muted', { style: { fontSize: '15px' } }, ' of 100')), h('div.meter', { role: 'img', 'aria-label': `${x.score} of 100` }, h('span', { style: { width: x.score + '%' } }))),
    tile('Pages crawled', num(x.pages), h('span.muted', null, x.stats.partial ? 'Stopped at the page limit' : 'Whole site')),
    tile('Errors', num(x.errors), h('span.muted', null, 'Fix these first')),
    tile('Warnings', num(x.warnings), h('span.muted', null, `${num(x.notices)} smaller notices`)),
    card('Health over time', null, '', lineChart([{ name: 'Health', slot: 1, points: [...new Map(a.history.map(r => [r.at.slice(0, 10), r.score]))] }], { min: 0, max: 100, height: 180 })),
    card('What to fix', `Checked ${shortDay(x.at)}. Open an issue to see the pages.`, '', a.issues.length ? a.issues.map(issue) : h('p.muted', null, 'No issues found.')),
    card('Pages', 'Most issues first', '', table([
      { label: 'Page', className: 'name', get: p => p.url, show: p => [h('div', null, p.title || h('span.muted', null, 'No title')), link(p.url)] },
      { label: 'Status', num: true, get: p => p.status, show: p => p.status || 'Failed' }, { label: 'Issues', num: true, get: p => p.issues }, { label: 'Words', num: true, get: p => p.words, show: p => num(p.words) },
      { label: 'Response', num: true, get: p => p.ms, show: p => `${num(p.ms)} ms` }, { label: 'Clicks from home', num: true, get: p => p.depth }, { label: 'Internal links in', num: true, get: p => p.inlinks },
    ], a.pages, { page: 25 })))];
}

const LIMITS = { lcp: [2.5, 4], inp: [200, 500], cls: [0.1, 0.25] };
function vital(v, kind, text) {
  if (v == null) return '–';
  const [good, poor] = LIMITS[kind], [icon, word, tone] = v <= good ? ['✓', 'Good', 'good'] : v <= poor ? ['!', 'Needs work', 'warning'] : ['✕', 'Poor', 'critical'];
  return [text, ' ', h('span.tag', null, h('span.dot', { style: { margin: 0, background: `var(--${tone})` } }), h('i', null, icon), word)];
}

async function speed() {
  const { sites } = await api(`/projects/${project.id}/speed?strategy=${state.strategy}`), tested = sites.filter(s => s.vital);
  const top = heading('Page speed', 'Homepage tests from Google PageSpeed Insights, including Core Web Vitals.', seg([['mobile', 'Mobile'], ['desktop', 'Desktop']], state.strategy, s => { state.strategy = s; render(); }),
    project.demo ? null : h('button.primary', { onclick: runCheck('vitals') }, 'Test all sites'));
  if (!tested.length) return [...top, h('section.card', null, empty('No speed tests yet. A free PageSpeed key makes them reliable and turns on scheduled tests.', h('a.button', { href: '#/connections' }, 'Add a key')))];
  const score = k => ({ label: { performance: 'Speed', seo: 'SEO', accessibility: 'Accessibility'}[k], num: true, get: s => s.vital?.[k], show: s => s.vital?.[k] ?? '–' });
  return [...top, h('div.grid', null,
    card('Latest results', 'Scores run from 0 to 100', '', table([{ label: 'Site', className: 'nowrap', show: s => [dot(s.slot), s.domain] }, score('performance'),
      { label: 'Main content shows', num: true, get: s => s.vital?.lcp, show: s => vital(s.vital?.lcp, 'lcp', `${s.vital?.lcp?.toFixed(1)} s`) },
      { label: 'Reacts to input', num: true, get: s => s.vital?.inp, show: s => vital(s.vital?.inp, 'inp', `${s.vital?.inp} ms`) },
      { label: 'Layout shift', num: true, get: s => s.vital?.cls, show: s => vital(s.vital?.cls, 'cls', s.vital?.cls?.toFixed(2)) },
      score('seo'), score('accessibility'),
      { label: 'Measured from', show: s => s.vital ? { visitors: 'Real visitors', lab: 'Lab test' }[s.vital.source] : '–' }], sites)),
    card('Speed score over time', null, '', lineChart(sites.map(s => ({ name: s.domain, slot: s.slot, points: s.history.map(x => [x.day, x.performance]).filter(x => x[1] != null) })), { min: 0, max: 100 })))];
}

async function projectSettings() {
  const own = project.sites[0].domain;
  return [...heading('Project settings', own), h('div.grid', null,
    project.demo ? null : card('Tracking', null, 'w6', h('form.stack', { onsubmit: act(async e => { const f = Object.fromEntries(new FormData(e.target)); await api(`/projects/${project.id}`, { method: 'PATCH', body: { ...f, crawl_limit: +f.crawl_limit } }); await loadProjects(); toast('Saved'); render(); }) },
      field('Name', h('input', { name: 'name', value: project.name, required: true, maxlength: 80 })),
      h('div.two', null, field('Country', pick(COUNTRIES, 'country', project.country)), field('Language', pick(LANGUAGES, 'language', project.language))),
      h('div.two', null, field('Audit schedule', pick({ daily: 'Every day', weekly: 'Every week', monthly: 'Every month', off: 'Only when I ask' }, 'audit_every', project.audit_every)),
        field('Pages per audit', h('input', { name: 'crawl_limit', type: 'number', min: 10, max: 5000, value: project.crawl_limit }), 'Competitor audits stop at 50')),
      field('Search Console property', h('input', { name: 'gsc_property', value: project.gsc_property, placeholder: `sc-domain:${own}` }), 'Leave empty for a domain property. For a URL-prefix property, enter the full address, such as https://www.example.com/'),
      h('div', null, h('button.primary', { type: 'submit' }, 'Save')))),
    card('Remove', 'Deletes this project and all of its history.', 'w6', h('button.danger', { onclick: act(async () => { if (confirm(`Delete ${project.name} and all of its history?`)) { await api(`/projects/${project.id}`, { method: 'DELETE' }); await loadProjects(); go('/'); } }) }, 'Delete project')))];
}

async function connections() {
  project = null;
  const s = await api('/settings');
  const save = done => act(async e => { const f = Object.fromEntries([...new FormData(e.target)].filter(([, v]) => v.trim())); if (!Object.keys(f).length) return toast('Nothing to save yet'); await api('/settings', { method: 'PUT', body: f }); toast(done || 'Saved'); render(); });
  const status = key => h('span.tag', null, h('i', null, s.saved[key] ? '✓' : '–'), s.saved[key] ? 'Connected' : 'Not connected');
  const clear = key => s.saved[key] ? h('button', { type: 'button', onclick: act(async () => { await api('/settings', { method: 'PUT', body: { [key]: '' } }); render(); }) }, 'Disconnect') : null;
  const secret = (key, title, hint, steps, input) => h('section.card.w6', null, h('header', null, h('div', null, h('h2', null, title), h('p', null, hint)), status(key)),
    h('form.stack', { onsubmit: save() }, h('ol.steps', null, steps.map(x => h('li', null, x))), input, h('div.row', null, h('button.primary', { type: 'submit' }, 'Save'), clear(key))));
  const j = s.link_job, busy = j && ['queued', 'running'].includes(j.status), size = h('p.muted');
  const scan = act(async () => { await api('/settings', { method: 'PUT', body: { link_scan: s.link_scan } }); if (!first) throw new Error('Add a site first.'); await api(`/projects/${first.id}/run`, { body: { kind: 'links' } }); toast('Scan queued'); render(); });
  const first = projects.find(p => !p.demo);
  return ['connections', [...heading('Connections', 'Everything here is free. Audits, topic gaps and keyword ideas work without any of it.'), h('div.grid', null,
    secret('gsc_json', 'Google Search Console', 'Your rankings, clicks and impressions, for sites you own', [
      'In Google Cloud, create a project and turn on the “Google Search Console API”.', 'Create a service account, then add a JSON key to it.',
      s.gsc_email ? ['In Search Console, add ', h('b', null, s.gsc_email), ' as a user of each site.'] : 'In Search Console, open Settings, then Users, and add the service account’s email.', 'Paste the whole key file here.'],
      [h('textarea', { name: 'gsc_json', rows: 4, 'aria-label': 'Service account key', autocomplete: 'off', placeholder: s.saved.gsc_json ? 'Saved. Paste a new key to replace it.' : '{ "type": "service_account", … }' }),
        s.saved.gsc_json ? h('button', { type: 'button', style: { justifySelf: 'start' }, onclick: act(async () => { const list = await api('/settings/gsc-properties'); modal('Sites this key can read', list.length ? h('ul', null, list.map(x => h('li', null, x))) : h('p', null, 'None yet. Add the service account as a user in Search Console.'), h('form', { method: 'dialog' }, h('button', null, 'Close'))); }) }, 'Test the connection') : null]),
    h('section.card.w6', null, h('header', null, h('div', null, h('h2', null, 'Backlink scan'), h('p', null, 'Links and authority for every site and competitor, from Common Crawl')), null),
      h('div.stack', { style: { display: 'grid', gap: '14px' } },
        h('p', null, 'The scan streams about 11 GB of public data through this machine and keeps only the links to your sites. It needs no login and saves little to disk.'),
        busy ? h('div', { 'data-live': true, role: 'status' }, h('b', null, 'Scanning. '), j.note || 'Waiting to start') : j ? h('p', null, h('b.' + (j.status === 'done' ? 'up' : 'down'), null, j.status === 'done' ? 'Last scan finished. ' : 'Last scan failed. '), j.note) : h('p.muted', null, 'No scan has run yet.'),
        size,
        h('div.row', null, h('button.primary', { disabled: busy || !first, onclick: scan }, busy ? 'Scanning' : 'Scan now'),
          h('button', { onclick: act(async () => { size.textContent = 'Checking'; try { const x = await api('/settings/link-scan-size'); size.textContent = `The newest release (${x.release}) needs a ${(x.bytes / 1e9).toFixed(1)} GB download.`; } catch (e) { size.textContent = e.message; } }) }, 'Check download size')),
        field('Repeat', h('select', { value: s.link_scan, onchange: act(async e => { await api('/settings', { method: 'PUT', body: { link_scan: e.target.value } }); toast('Saved'); }) }, h('option', { value: 'off' }, 'Only when I ask'), h('option', { value: 'monthly' }, 'Every month'))))),
    secret('psi_key', 'PageSpeed Insights', 'Speed tests on a schedule', ['In Google Cloud, turn on the “PageSpeed Insights API”.', 'Create an API key and paste it here.'],
      h('input', { name: 'psi_key', type: 'password', autocomplete: 'off', 'aria-label': 'PageSpeed key', placeholder: s.saved.psi_key ? 'Saved. Enter a new key to replace it.' : 'API key' })),
    secret('bing_key', 'Bing Webmaster Tools', 'Search volume on Bing, as a guide to demand', ['Sign in to Bing Webmaster Tools and verify a site.', 'Open Settings, then API access, and create a key.'],
      h('input', { name: 'bing_key', type: 'password', autocomplete: 'off', 'aria-label': 'Bing key', placeholder: s.saved.bing_key ? 'Saved. Enter a new key to replace it.' : 'API key' })),
    h('section.card.w6', null, h('header', null, h('div', null, h('h2', null, 'Alerts'), h('p', null, 'Sent to Slack, Discord or any webhook')), status('webhook_url')),
      h('form.stack', { onsubmit: save() }, field('Webhook address', h('input', { name: 'webhook_url', type: 'url', autocomplete: 'off', placeholder: s.saved.webhook_url ? 'Saved. Enter a new address to replace it.' : 'https://hooks.slack.com/…' })),
        field('Alert when a keyword moves by', h('input', { name: 'drop_threshold', type: 'number', min: 1, max: 50, value: s.drop_threshold }), 'Positions, week over week'),
        h('div.row', null, h('button.primary', { type: 'submit' }, 'Save'), clear('webhook_url')))))]];
}

// ---------- routing

const VIEWS = { overview, keywords, ideas, topics: topicGap, links: backlinks, competitors, audit, speed, settings: projectSettings };
const loadProjects = async () => { projects = await api('/projects'); };

async function render() {
  const mine = ++turn;
  clearTimeout(timer);
  const [path, query] = location.hash.slice(1).split('?'), [, kind, id, page = 'overview'] = path.split('/');
  try {
    let name, content;
    if (kind === 'p' && VIEWS[page]) {
      const loaded = await api(`/projects/${+id}`);
      if (mine !== turn) return;
      if (project?.id !== loaded.id) state.site = {};
      project = loaded;
      if (!projects.some(p => p.id === loaded.id)) await loadProjects();
      name = page; content = await VIEWS[page](new URLSearchParams(query));
    } else {
      await loadProjects();
      [name, content] = await (kind === 'connections' ? connections : home)();
    }
    if (mine !== turn) return;
    const y = scrollY;
    frame(name, content);
    document.title = `${kind === 'p' ? `${project.name}: ${PAGES.find(p => p[0] === page)[1]}` : kind === 'connections' ? 'Connections' : 'Sites'} – SEO dashboard`;
    if (render.last === path) scrollTo(0, y); else scrollTo(0, 0);
    render.last = path;
    if (document.querySelector('[data-live]')) timer = setTimeout(poll, 4000);
  } catch (e) {
    if (mine === turn && !document.querySelector('.login')) frame('', [h('div.head', null, h('h1', null, 'This page could not load')), h('div.note.bad', null, e.message), h('button', { onclick: render }, 'Try again')]);
  }
}

// Refresh progress, but never wipe out something the person is typing or has open.
function poll() {
  const busy = document.activeElement?.matches('input, textarea, select') || document.querySelector('dialog, details[open], input:checked') || [...document.querySelectorAll('main textarea, main input:not([type=checkbox])')].some(i => i.value !== i.defaultValue && !i.getAttribute('value') && i.matches('textarea, [type=password]'));
  if (busy || document.hidden) timer = setTimeout(poll, 4000); else render();
}

function showLogin() {
  turn++; clearTimeout(timer); projects = []; project = null;
  root.replaceChildren(h('div.login', null, h('form.stack', { onsubmit: act(async e => { await api('/login', { body: { password: new FormData(e.target).get('password') } }); render(); }) },
    h('h1', null, 'SEO dashboard'), field('Password', h('input', { name: 'password', type: 'password', required: true, autofocus: true, autocomplete: 'current-password' })), h('button.primary', { type: 'submit' }, 'Sign in'))));
  root.querySelector('input').focus();
}

addEventListener('signed-out', showLogin);
addEventListener('hashchange', render);
render();
