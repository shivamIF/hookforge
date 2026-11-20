/* HookForge editor workspace — vanilla JS, hash router. */
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const tc = s => { s = Math.max(0, +s || 0); const m = Math.floor(s / 60); return `${String(m).padStart(2,'0')}:${(s - m*60).toFixed(2).padStart(5,'0')}`; };
const pct = x => Math.round((+x || 0) * 100);
let STATUS = null, CACHE = {};

async function api(path, opts = {}) {
  const r = await fetch(path, {headers: {'Content-Type': 'application/json'}, ...opts});
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
  return r.json();
}
function toast(msg, ms = 3200) { const t = $('#toast'); t.textContent = msg; t.style.display = 'block'; clearTimeout(t._h); t._h = setTimeout(() => t.style.display = 'none', ms); }

/* ---------------------------------------------------------------- shared components */
const MODE_LABEL = {single: 'Single stretch', multi_beat: 'Cold open (multi-beat)', cross_episode: 'Cross-episode trailer'};
const VERDICT = {clear: ['ok', 'Clear to a new viewer'], partly_clear: ['warn', 'Partly clear'], confusing: ['bad', 'Confusing cold']};
const SPOIL = {none: 'ok', premise: 'ok', escalation: 'info', twist: 'warn', 'series-defining': 'bad'};

function storyboard(c, mini = false) {
  const total = c.runtime || c.segments.reduce((a, s) => a + (s.end - s.start), 0);
  let html = `<div class="sb ${mini ? 'mini' : ''}">`;
  c.segments.forEach((s, i) => {
    const d = s.end - s.start;
    html += `<div class="seg ${s.role}" style="flex:${d}" title="Ep ${s.episode} ${tc(s.start)}–${tc(s.end)} (${d.toFixed(1)}s, ${s.role})">Ep${s.episode} ${tc(s.start)}→${tc(s.end)} · ${d.toFixed(1)}s</div>`;
  });
  if (c.hook_offset != null) html += `<div class="mk h" style="left:${(c.hook_offset / total) * 100}%"><span>hook @${(+c.hook_offset).toFixed(1)}s</span></div>`;
  html += `<div class="mk c"><span>cliff @${total.toFixed(1)}s</span></div>`;
  if (!mini) html += `<div class="axis"><span>0s</span><span>3s rule ▸ ${(3 / total * 100).toFixed(0)}%</span><span>${total.toFixed(1)}s</span></div>`;
  return html + '</div>';
}
function bars(sc) {
  const keys = ['hook', 'cliffhanger', 'clarity', 'emotion', 'escalation', 'visual'];
  return `<div class="bars">${keys.map(k => `<span class="muted">${k === 'cliffhanger' ? 'cliff' : k}</span><div class="bar ${k}"><i style="width:${pct(sc[k])}%"></i></div><span class="mono dim">${pct(sc[k])}</span>`).join('')}</div>`;
}
function badges(c) {
  const v = VERDICT[c.zero_context?.verdict] || ['', c.zero_context?.verdict];
  const risks = (c.risks || []).filter(r => ['high', 'medium'].includes(r.severity) && r.code !== 'judge_notes');
  return `<span class="badge acc">${esc(MODE_LABEL[c.mode])}</span>
    <span class="badge mono">${c.runtime.toFixed(1)}s</span>
    <span class="badge ${v[0]}">${esc(v[1])}</span>
    <span class="badge ${SPOIL[c.spoiler.label] || ''}">spoiler: ${esc(c.spoiler.label)}</span>
    ${risks.length ? `<span class="badge warn">⚠ ${risks.length} risk${risks.length > 1 ? 's' : ''}</span>` : ''}
    ${c.near_duplicates?.length ? `<span class="badge">≈ near-duplicate</span>` : ''}
    <span class="badge ${c.judged_by === 'rules' ? 'warn' : 'ok'}">${c.judged_by === 'rules' ? 'rule-only (not model-judged)' : 'model-judged'}</span>`;
}
function promoCard(c, extra = '') {
  return `<div class="card" onclick="location.hash='#/promo/${c.candidate_id}'">
    <div class="rank ${c.rank <= 3 ? 'podium' : ''}">#${c.rank ?? '–'}</div>
    <div>
      <div class="t">${esc(c.title)}</div>
      <div class="meta">${badges(c)}</div>
      ${storyboard(c, true)}
      <div class="quote"><b class="h">Hook</b>${esc(c.hook_text)}</div>
      <div class="quote"><b class="c">Cliff</b>${esc(c.cliff_text)}</div>
      <div class="quote dim">${esc(c.why_it_works)}</div>
      ${extra}
    </div>
    <div class="side3"><div class="final">${(c.final_score ?? 0).toFixed(3)}<small>final · quality ${c.scores.overall.toFixed(3)}</small></div>${bars(c.scores)}</div>
  </div>`;
}

/* ---------------------------------------------------------------- views */
async function vDiscover(tab = 'slate') {
  const data = await api(`/api/promos?view=${tab === 'slate' ? 'slate' : 'ranked'}&limit=80`);
  let body = '';
  if (tab === 'slate') {
    body = `<div class="panel" style="margin-bottom:14px"><h3>Posting plan</h3>
      <table><tr><th>Slot</th><th>Promo</th><th>Spoiler</th><th>Why this position</th></tr>
      ${data.plan.map(p => `<tr><td class="mono">${p.slot}</td><td><a href="#/promo/${p.candidate_id}">${esc(p.title)}</a></td><td><span class="badge ${SPOIL[p.spoiler] || ''}">${esc(p.spoiler)}</span></td><td class="muted">${esc(p.why)}</td></tr>`).join('')}</table></div>
      <div class="cards">${data.items.map(c => promoCard(c, `<div class="quote small" style="margin-top:6px;color:var(--accent)">Slate: ${esc(c.slate.reason)}</div>`)).join('')}</div>`;
  } else {
    body = `<div class="cards">${data.items.map(c => promoCard(c)).join('') || '<div class="empty">No valid promos.</div>'}</div>`;
  }
  $('#view').innerHTML = `<h1>Promos</h1>
    <p class="lede">${tab === 'slate' ? 'A diversified slate: the best promo first, then each pick must add a new angle, arc or stretch of the show without falling below the quality floor. Ordered for posting: premise before twists.' : `All ${data.total ?? ''} validated promos ranked by quality minus explicit risk penalties. Near-duplicates are marked rather than hidden.`}</p>
    <div class="tabs"><button class="${tab === 'slate' ? 'on' : ''}" onclick="location.hash='#/discover/slate'">Recommended slate</button><button class="${tab === 'ranked' ? 'on' : ''}" onclick="location.hash='#/discover/ranked'">Individual ranking</button></div>${body}`;
}

async function vPromo(id) {
  const c = await api(`/api/promo/${id}`);
  const zc = c.zero_context || {};
  const risks = (c.risks || []).filter(r => r.code !== 'judge_notes');
  const notes = (c.risks || []).filter(r => r.code === 'judge_notes');
  let lastSeg = -1;
  const rows = c.transcript.map(e => {
    let pre = '';
    if (e.segment !== lastSeg) { pre = `<tr class="segbreak"><td colspan="5">— segment ${e.segment + 1} · Ep ${c.segments[e.segment].episode} ${tc(c.segments[e.segment].start)}–${tc(c.segments[e.segment].end)} —</td></tr>`; lastSeg = e.segment; }
    const who = e.kind === 'dialogue' ? `<b>${esc(e.speaker)}</b>${e.delivery ? ` <span class="dim">(${esc(e.delivery)})</span>` : ''}: “${esc(e.text)}”` : esc(e.text);
    const tag = e.is_hook ? '<span class="badge" style="color:var(--hook)">HOOK</span> ' : e.is_cliff ? '<span class="badge" style="color:var(--cliff)">CLIFF</span> ' : '';
    return pre + `<tr class="${e.is_hook ? 'hl-h' : e.is_cliff ? 'hl-c' : ''}"><td class="mono">${e.offset.toFixed(1)}s</td><td class="mono dim">${e.event_id}<br>${e.tc}</td><td><span class="k ${e.kind}">${e.kind}</span></td><td>${tag}${who}</td>
      <td class="small dim" style="width:220px">${e.beat.intensity >= .3 ? `int ${pct(e.beat.intensity)} · hook ${pct(e.beat.hook_value)} · cliff ${pct(e.beat.cliff_value)}<br>${esc((e.beat.reasons || []).slice(0, 2).join('; '))}` : ''}</td></tr>`;
  }).join('');
  const variants = Object.entries(c.cut_variants || {}).map(([k, v]) => `<tr><td><b>${esc(k.replace('_', ' '))}</b><br><span class="small dim">${esc(v.note)}</span></td>
      <td style="min-width:260px">${storyboard({segments: v.segments, runtime: v.runtime, hook_offset: v.hook_offset}, true)}<span class="mono small">${v.segments.map(s => `Ep${s.episode} ${tc(s.start)}–${tc(s.end)}`).join(' + ')}</span></td>
      <td class="mono">${v.runtime.toFixed(1)}s</td><td class="mono">${(+v.hook_offset).toFixed(1)}s</td><td class="mono">${pct(v.scores.hook)}/${pct(v.scores.cliffhanger)}/${pct(v.scores.clarity)}</td><td class="mono">${v.scores.overall.toFixed(3)}</td>
      <td>${v.viable ? '<span class="badge ok">viable</span>' : '<span class="badge bad">breaks a rule</span>'}</td></tr>`).join('');
  const reasons = STATUS?.reasons || {};
  $('#view').innerHTML = `<a class="back" href="#/discover">← back to promos</a>
    <div class="row" style="justify-content:space-between;align-items:flex-start">
      <div><h1>${esc(c.title)}</h1><div class="meta row" style="margin:6px 0">${badges(c)} <span class="badge mono">${c.candidate_id}</span> <span class="badge">origin: ${esc(c.origin)}</span></div></div>
      <div class="final">#${c.rank ?? '–'} · ${(c.final_score ?? 0).toFixed(3)}<small>${esc((c.score_notes || []).join(' · ') || 'no adjustments')}</small></div>
    </div>
    <div class="why">${esc(c.why_it_works)}</div>
    ${c.explanation && Object.keys(c.explanation).length ? `<div class="panel" style="margin-bottom:14px"><h3>Why this promo — with screenplay evidence</h3>
      <table>${['opening', 'context', 'escalation', 'ending', 'first_time_viewer', 'main_weakness'].filter(k => c.explanation[k]).map(k => `<tr><td style="width:150px" class="muted">${k.replaceAll('_', ' ')}</td><td>${esc(c.explanation[k])}</td></tr>`).join('')}</table>
      ${c.situation?.summary ? `<p class="small muted" style="margin-top:8px"><b>Situation:</b> ${esc(c.situation.summary)} · ${esc(c.situation.conflict_type || '')} · ${esc(c.situation.emotional_situation || '')} · ${esc(c.situation.outcome || '')}</p>` : ''}</div>` : ''}
    <div class="panel"><h3>Storyboard — assembled promo (${c.runtime.toFixed(2)}s of unique footage)</h3>${storyboard(c)}
      <table><tr><th>#</th><th>Episode</th><th>Source in</th><th>Source out</th><th>Duration</th><th>Role</th><th>Boundary events</th></tr>
      ${c.segments.map((s, i) => `<tr><td>${i + 1}</td><td>${s.episode}</td><td class="mono">${s.start_tc}</td><td class="mono">${s.end_tc}</td><td class="mono">${s.duration.toFixed(2)}s</td><td>${s.role}</td><td class="mono dim">${s.first_event_id} → ${s.last_event_id}</td></tr>`).join('')}</table></div>
    <div class="grid g2" style="margin-top:14px">
      <div class="panel"><h3>Hook → cliffhanger</h3>
        <div class="quote"><b class="h">Hook @${(+c.hook_offset).toFixed(1)}s</b>${esc(c.hook_text)}</div>
        <div class="quote"><b class="c">Cliffhanger</b>${esc(c.cliff_text)}</div>
        ${notes.map(n => `<p class="small muted">${esc(n.message)}</p>`).join('')}
        <h3 style="margin-top:14px">Scores</h3>${bars(c.scores)}
        <p class="small dim">Editorial estimates from screenplay text (not audience predictions). Quality = 0.25 hook + 0.25 cliff + 0.20 clarity + 0.15 emotion + 0.08 escalation + 0.07 visual.</p></div>
      <div class="panel"><h3>Zero-context viewer test <span class="dim">(${esc(zc.engine)})</span></h3>
        <div class="badge ${(VERDICT[zc.verdict] || [''])[0]}" style="margin-bottom:8px">${esc((VERDICT[zc.verdict] || ['', zc.verdict])[1])}</div>
        ${Object.entries(zc.checks || {}).map(([k, v]) => `<div class="check"><span class="${v ? 'y' : 'n'}">${v ? '✓' : '✗'}</span>${esc(k.replaceAll('_', ' '))}</div>`).join('')}
        ${(zc.missing || []).map(m => `<div class="risk low">${esc(m)}</div>`).join('')}
        ${zc.fix ? `<p class="small"><b>Suggested fix:</b> ${esc(zc.fix)}</p>` : ''}</div>
    </div>
    <div class="grid g2" style="margin-top:14px">
      <div class="panel"><h3>Spoiler exposure <span class="dim">(${esc(c.spoiler.engine)})</span></h3>
        <span class="badge ${SPOIL[c.spoiler.label] || ''}">level ${c.spoiler.level}: ${esc(c.spoiler.label)}</span>
        <p class="small">${esc(c.spoiler.note)}</p>${c.spoiler.model_level != null && c.spoiler.model_level !== c.spoiler.level ? `<p class="small" style="color:var(--warn)">Model said level ${c.spoiler.model_level}; raised by reveal-registry evidence.</p>` : ''}${(c.spoiler.evidence || []).map(x => `<div class="risk medium">${esc(x)}</div>`).join('')}${c.spoiler.earlier_alternative ? `<p class="small muted"><b>Earlier alternative:</b> ${esc(c.spoiler.earlier_alternative)}</p>` : ''}</div>
      <div class="panel"><h3>Validation &amp; narrative integrity</h3>
        ${risks.length ? risks.map(r => `<div class="risk ${r.severity}"><b>${r.severity}</b> · ${esc(r.code)} — ${esc(r.message)} ${r.evidence?.length ? `<span class="mono dim">${r.evidence.join(', ')}</span>` : ''}</div>`).join('') : '<div class="check"><span class="y">✓</span>All hard checks passed: 20–60 s, hook ≤ 3 s, cuts on line boundaries, IDs resolve, no double-counted footage.</div>'}
        ${c.near_duplicates?.length ? `<div class="risk info">Near-duplicate of higher-ranked ${c.near_duplicates.map(d => `<a class="mono" href="#/promo/${d}">${d}</a>`).join(', ')}</div>` : ''}</div>
    </div>
    <div class="panel" style="margin-top:14px"><h3>Cut-point lab — same material, different in/out points</h3>
      ${variants ? `<table><tr><th>Strategy</th><th>Cut</th><th>Runtime</th><th>Hook at</th><th>Hook/Cliff/Clarity</th><th>Quality</th><th></th></tr>${variants}</table>` : '<div class="dim">No alternative cuts for this candidate.</div>'}</div>
    <div class="panel" style="margin-top:14px"><h3>Screenplay evidence in playback order</h3>
      <table><tr><th>Promo t</th><th>Source</th><th>Type</th><th>Text</th><th>Beat signal</th></tr>${rows}</table></div>
    <div class="panel" style="margin-top:14px"><h3>Editor decision</h3>
      <div class="chips" id="fbReasons">${Object.entries(reasons).map(([k, v]) => `<span class="chip" data-k="${k}">${esc(v)}</span>`).join('')}</div>
      <textarea id="fbNote" placeholder="Optional note" style="margin:10px 0"></textarea>
      <div class="row"><button class="ok" onclick="sendFb('${c.candidate_id}','approve')">✓ Approve</button><button class="bad" onclick="sendFb('${c.candidate_id}','reject')">✗ Reject</button><button onclick="sendFb('${c.candidate_id}','neutral')">Save note only</button>
      <span class="small dim">Feedback adjusts ranking by fixed, visible rules — see Editor feedback.</span></div></div>`;
  document.querySelectorAll('#fbReasons .chip').forEach(ch => ch.onclick = () => ch.classList.toggle('on'));
}
async function sendFb(id, decision) {
  const reasons = [...document.querySelectorAll('#fbReasons .chip.on')].map(c => c.dataset.k);
  const res = await api('/api/feedback', {method: 'POST', body: JSON.stringify({candidate_id: id, decision, reasons, note: $('#fbNote').value})});
  toast(`Saved (${decision}). ${res.preferences.notes.slice(-1)[0] || 'Ranking updated.'}`);
  route();
}

async function vOverview() {
  const o = await api('/api/overview');
  const b = o.bible, n = o.episodes.length, m = o.manifest;
  const maxEp = Math.max(...o.episodes.map(e => e.number));
  const x = e => ((e - 1) / Math.max(1, maxEp)) * 100, w = 100 / Math.max(1, maxEp);
  const arcs = b.arcs.map(a => {
    const segs = Object.entries(a.stages || {}).flatMap(([k, eps]) => eps.map(e => `<i class="${k}" style="left:${x(e)}%;width:${w}%"></i>`)).join('') ||
      a.episodes.map(e => `<i style="left:${x(e)}%;width:${w}%"></i>`).join('');
    return `<div class="arcrow"><div><b>${esc(a.name)}</b><div class="small dim">${esc((a.summary || '').slice(0, 90))}</div></div><div class="arctrack">${segs}</div></div>`;
  }).join('');
  const reveals = `<div class="arcrow"><div><b>Reveal registry</b><div class="small dim">when the audience learns it</div></div><div class="arctrack">${b.reveals.map(r => `<span class="rvl lvl-${r.level}" style="left:${x(r.episode) + w / 2}%" title="Ep ${r.episode} · ${esc(r.level)}: ${esc(r.description)}"></span>`).join('')}</div></div>`;
  $('#view').innerHTML = `<h1>${esc(o.title)}</h1>
    <p class="lede">${esc(b.premise)}</p>
    <div class="grid g4">
      <div class="panel stat"><div class="n">${n}</div><div class="l">episodes parsed (${m.input?.events} timestamped events)</div></div>
      <div class="panel stat"><div class="n">${m.counts?.valid ?? '–'}</div><div class="l">valid promo candidates of ${m.counts?.candidates ?? '–'}</div></div>
      <div class="panel stat"><div class="n">${b.characters.length}</div><div class="l">characters (protagonist: ${esc(b.protagonist)})</div></div>
      <div class="panel stat"><div class="n mono" style="font-size:16px;padding-top:8px">${esc(m.engine)}</div><div class="l">analysis engine · story bible: ${esc(b.engine)}</div></div>
    </div>
    <h2>Dramatic intensity by episode</h2><p class="small muted">Each tile is one episode; bars show peak beat intensity across 20 slices of its runtime. Click to open the episode beat map.</p>
    <div class="heat">${o.episodes.map(e => `<div class="ep" onclick="location.hash='#/episode/${e.number}'" title="${esc(e.logline)}"><div class="no"><span>E${e.number}</span><span>${e.candidates}</span></div><div class="spark">${e.curve.map(v => `<i style="height:${Math.max(4, v * 100)}%;opacity:${0.35 + v * 0.65}"></i>`).join('')}</div></div>`).join('')}</div>
    <h2>Story arcs &amp; reveals across the series</h2>
    <div class="legend" style="margin-bottom:8px"><span style="--c:#3a5a8a">set-up</span><span style="--c:#8a6a2a">escalation</span><span style="--c:#8a3a4a">turn</span><span style="--c:var(--ok)">premise reveal</span><span style="--c:var(--info)">escalation</span><span style="--c:var(--warn)">twist</span><span style="--c:var(--bad)">series-defining</span></div>
    <div class="panel arcs">${arcs}${reveals}</div>
    <div class="grid g2" style="margin-top:14px">
      <div class="panel"><h3>Characters</h3>${b.characters.slice(0, 14).map(c => `<div class="char"><div><div class="nm">${esc(c.name)} <span class="badge">${esc(c.role)}</span></div><div class="al">${esc(c.description || '')}${c.aliases?.length ? ` · aka ${esc(c.aliases.join(', '))}` : ''}</div></div><div class="mono small dim" style="text-align:right">${c.line_count} lines<br>eps ${c.episodes[0] ?? '?'}–${c.episodes.slice(-1)[0] ?? '?'}</div></div>`).join('')}</div>
      <div class="panel"><h3>Relationships <span class="dim">(status shown: explicit / inferred / uncertain)</span></h3>${b.relationships.slice(0, 14).map(r => `<div class="char"><div><b>${esc(r.a)}</b> ↔ <b>${esc(r.b)}</b><div class="al">${esc(r.kind)}${r.note ? ' — ' + esc(r.note) : ''}</div></div><span class="badge ${r.status === 'explicit' ? 'ok' : r.status === 'inferred' ? 'info' : 'warn'}">${r.status}</span></div>`).join('')}</div>
    </div>
    <h2>Reveals (spoiler control reference)</h2>
    <div class="panel"><table><tr><th>Ep</th><th>Level</th><th>What the audience learns</th><th>Status</th></tr>${b.reveals.map(r => `<tr><td class="mono">${r.episode}</td><td><span class="rvl lvl-${r.level}" style="position:static;display:inline-block;height:10px;margin-right:6px"></span>${esc(r.level)}</td><td>${esc(r.description)}</td><td class="dim">${r.status}</td></tr>`).join('')}</table></div>`;
}

async function vEpisode(n) {
  const e = await api(`/api/episode/${n}`);
  const D = e.duration || 1;
  const lanes = ['camera', 'action', 'dialogue', 'sfx'];
  const col = {camera: 'var(--cam)', action: 'var(--act)', dialogue: '#cfd4dd', sfx: 'var(--sfx)'};
  const tl = lanes.map((k, i) => `<div class="lab" style="top:${8 + i * 27}px">${k}</div><div class="lane" style="top:${6 + i * 27}px">${e.events.filter(v => v.kind === k).map(v => `<div class="ev" title="${esc(v.event_id + ' ' + v.tc + ' ' + v.text)}" style="left:${v.start / D * 100}%;width:${(v.end - v.start) / D * 100}%;background:${col[k]};opacity:${0.25 + v.beat.intensity * 0.75}"></div>`).join('')}</div>`).join('');
  $('#view').innerHTML = `<a class="back" href="#/overview">← series</a><h1>Episode ${n}</h1><p class="lede">${esc(e.logline)}</p>
    <div class="panel"><h3>Beat map (opacity = dramatic intensity) · ${tc(D)}</h3><div class="tl">${tl}</div>
    <div class="small muted">Promos using this episode: ${e.promos.map(p => `<a class="mono" href="#/promo/${p}">${p}</a>`).join(', ') || 'none'}</div></div>
    <div class="panel" style="margin-top:14px"><table><tr><th>Time</th><th>Event</th><th>Type</th><th>Text</th><th>Int</th><th>Hook</th><th>Cliff</th><th>Beat types</th></tr>
    ${e.events.map(v => `<tr><td class="mono">${v.tc}</td><td class="mono dim">${v.event_id}</td><td><span class="k ${v.kind}">${v.kind}</span></td><td>${v.kind === 'dialogue' ? `<b>${esc(v.speaker)}</b>${v.delivery ? ` <span class="dim">(${esc(v.delivery)})</span>` : ''}: ` : ''}${esc(v.text)}</td>
    <td class="mono">${pct(v.beat.intensity)}</td><td class="mono" style="color:var(--hook)">${pct(v.beat.hook_value)}</td><td class="mono" style="color:var(--cliff)">${pct(v.beat.cliff_value)}</td><td class="small dim">${esc(v.beat.types.join(', '))}</td></tr>`).join('')}</table></div>`;
}

async function vBrief(q = '') {
  const examples = ['Find Ana\'s most powerful moments of defiance', 'A romance promo that keeps Owen\'s secret identity hidden',
    'The strongest betrayal storyline', 'Promos built around an unexpected rescue', 'A trailer of Ana\'s transformation across episodes'];
  $('#view').innerHTML = `<h1>Creative brief</h1><p class="lede">Describe what you need. The brief is turned into structured constraints (characters, beat types, arcs, spoiler limit, episode range), then HookForge filters the validated pool <i>and</i> generates new targeted candidates — every result passes the same timing and grounding checks.</p>
    <div class="panel"><div class="row"><input id="briefIn" style="flex:1" placeholder="e.g. ${esc(examples[0])}" value="${esc(q)}"><button class="primary" id="briefGo">Search</button></div>
    <div class="chips" style="margin-top:10px">${examples.map(x => `<span class="chip" onclick="document.getElementById('briefIn').value=this.textContent">${esc(x)}</span>`).join('')}</div>
    <p class="small dim">Example briefs reference the bundled series; adapt the names to your own input.</p></div><div id="briefOut"></div>`;
  const go = async () => {
    const b = $('#briefIn').value.trim(); if (!b) return;
    $('#briefOut').innerHTML = '<div class="loading">Searching…</div>';
    try {
      const r = await api('/api/brief', {method: 'POST', body: JSON.stringify({brief: b})});
      const c = r.constraints;
      $('#briefOut').innerHTML = `<div class="panel" style="margin:14px 0"><h3>Interpreted as (${esc(c.engine || 'model')})</h3>
        <div class="row small">characters: <b>${esc(c.characters.join(', ') || 'any')}</b> · beats: <b>${esc(c.beat_types.join(', ') || 'any')}</b> · arcs: <b>${esc(c.arcs.join(', ') || 'any')}</b> · max spoiler: <b>${c.max_spoiler_level}</b> · episodes: <b>${c.episode_min || 1}–${c.episode_max || 'end'}</b> · modes: <b>${esc(c.modes.join(', ') || 'any')}</b></div>
        <p class="small muted">${esc(c.rationale || '')} · ${r.new_candidates} new targeted candidate(s) generated.</p></div>
        <div class="cards">${r.items.map(x => promoCard(x, `<div class="small" style="color:var(--accent);margin-top:4px">brief relevance ${pct(x.relevance)}%</div>`)).join('') || '<div class="empty">Nothing in the validated pool matches. Loosen the brief (fewer constraints or a higher spoiler limit).</div>'}</div>`;
    } catch (e) { $('#briefOut').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };
  $('#briefGo').onclick = go; $('#briefIn').onkeydown = e => { if (e.key === 'Enter') go(); };
  if (q) go();
}

async function vQuality() {
  const q = await api('/api/quality'), r = q.report;
  const kv = o => Object.entries(o || {}).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="mono">${esc(typeof v === 'object' ? JSON.stringify(v) : v)}</td></tr>`).join('');
  const viol = r.hard_constraint_violations_in_final_list, nviol = Object.values(viol).reduce((a, b) => a + b, 0);
  $('#view').innerHTML = `<h1>Quality &amp; failures</h1><p class="lede">Measured on this run. Hard constraints are re-checked independently on the final list; soft quality signals and known weak spots are listed so an editor knows where not to trust the tool.</p>
    <div class="grid g4">
      <div class="panel stat"><div class="n">${r.parsing.episodes_parsed}</div><div class="l">episodes parsed · ${r.parsing.files_with_errors} files with errors</div></div>
      <div class="panel stat"><div class="n">${r.candidates.valid}/${r.candidates.total}</div><div class="l">candidates passing validation</div></div>
      <div class="panel stat"><div class="n" style="color:${nviol ? 'var(--bad)' : 'var(--ok)'}">${nviol}</div><div class="l">hard-constraint violations in final list</div></div>
      <div class="panel stat"><div class="n">${r.diversity.slate_mean_pairwise_similarity} <span class="small dim">vs ${r.diversity.top8_mean_pairwise_similarity}</span></div><div class="l">slate vs top-8 mean similarity (lower = more varied)</div></div>
    </div>
    <h2>Where this run is weak</h2>${(r.auto_warnings || []).map(w => `<div class="risk medium">${esc(w)}</div>`).join('') || '<div class="dim">No automatic warnings.</div>'}
    <div class="grid g2" style="margin-top:14px">
      <div class="panel"><h3>Hard constraints (final list)</h3><table>${kv(viol)}</table><h3 style="margin-top:12px">Runtime / hook timing</h3><table>${kv({runtime_s: r.runtime_s, hook_offset_s: r.hook_offset_s, segments_per_promo: r.segments_per_promo})}</table></div>
      <div class="panel"><h3>Candidates</h3><table>${kv(r.candidates)}</table><h3 style="margin-top:12px">Diversity</h3><table>${kv(r.diversity)}</table></div>
      <div class="panel"><h3>Top-25 profile</h3><table>${kv({zero_context: r.zero_context_top25, spoilers: r.spoiler_top25})}</table><h3 style="margin-top:12px">Model usage</h3><table>${kv(r.llm)}</table></div>
      <div class="panel"><h3>Run manifest</h3><table>${kv({run: q.manifest.run_id, status: q.manifest.status, engine: q.manifest.engine, prompt_set: q.manifest.prompt_set, seconds: q.manifest.seconds, stages: q.manifest.stages, errors: q.manifest.errors})}</table></div>
    </div>
    <h2>Rejected candidates (${q.rejected.length})</h2>
    <div class="panel">${q.rejected.length ? `<table><tr><th>ID</th><th>Mode</th><th>Origin</th><th>Runtime</th><th>Why rejected</th></tr>${q.rejected.map(x => `<tr><td class="mono">${x.candidate_id}</td><td>${x.mode}</td><td class="small">${esc(x.origin)}</td><td class="mono">${x.runtime}s</td><td class="small">${esc(x.reasons.join(' · '))}</td></tr>`).join('')}</table>` : '<div class="dim">None — every generated cut passed validation.</div>'}</div>
    ${q.proposals.length ? `<h2>Model proposals → grounding</h2><div class="panel"><table><tr><th>Ep</th><th>Proposal</th><th>Resolved</th><th>Problems</th></tr>${q.proposals.map(p => `<tr><td>${p.episode || 'series'}</td><td>${esc(p.title)}</td><td>${p.accepted ? `<a class="mono" href="#/promo/${p.candidate_id}">${p.candidate_id}</a>` : '<span class="badge bad">rejected</span>'}</td><td class="small">${esc(p.problems.join('; '))}</td></tr>`).join('')}</table></div>` : ''}
    <h2>Parse issues (${q.issues.length} warnings/errors · ${q.info_issues} info)</h2>
    <div class="panel">${q.issues.length ? `<table><tr><th>Ep</th><th>File</th><th>Line</th><th>Severity</th><th>Issue</th></tr>${q.issues.map(i => `<tr><td>${i.episode ?? ''}</td><td class="small">${esc(i.file)}</td><td class="mono">${i.line_no}</td><td><span class="badge ${i.severity === 'error' ? 'bad' : 'warn'}">${i.severity}</span></td><td class="small">${esc(i.code)} — ${esc(i.message)}</td></tr>`).join('')}</table>` : '<div class="dim">No warnings or errors.</div>'}</div>`;
}

async function vFeedback() {
  const f = await api('/api/feedback'), p = f.preferences;
  $('#view').innerHTML = `<h1>Editor feedback</h1><p class="lede">Approvals and rejections are stored as structured records. They change ranking through fixed rules you can read below — nothing is retrained.</p>
    <div class="grid g2"><div class="panel"><h3>Active adjustments</h3>${p.notes.map(n => `<div class="risk info">${esc(n)}</div>`).join('') || '<div class="dim">No adjustments yet — approve or reject promos from their dossier.</div>'}
      <h3 style="margin-top:12px">Current score weights</h3><table>${Object.entries(p.weights).map(([k, v]) => `<tr><td>${k}</td><td class="mono">${v}</td></tr>`).join('')}</table></div>
    <div class="panel"><h3>Rules</h3><ul class="small muted">
      <li>Each rejection tagged "weak hook" / "no cliffhanger" / "confusing" raises that score's weight by 0.03 (max 3 votes), then weights renormalise.</li>
      <li>Angle affinity = (approvals − rejections) / (votes + 2); ±0.08 × affinity added to promos with that angle.</li>
      <li>Two "spoils too much" flags switch ranking to conservative spoiler mode.</li>
      <li>A rejected promo drops by 0.5; an approved one gains 0.05.</li></ul>
      <button class="bad" onclick="if(confirm('Clear all feedback?'))api('/api/feedback',{method:'DELETE'}).then(()=>route())">Clear feedback</button></div></div>
    <h2>History (${f.entries.length})</h2><div class="panel">${f.entries.length ? `<table><tr><th>When</th><th>Promo</th><th>Decision</th><th>Reasons</th><th>Note</th></tr>${f.entries.slice().reverse().map(e => `<tr><td class="mono small">${e.ts}</td><td><a class="mono" href="#/promo/${e.candidate_id}">${e.candidate_id}</a></td><td>${e.decision}</td><td class="small">${esc(e.reasons.join(', '))}</td><td class="small">${esc(e.note)}</td></tr>`).join('')}</table>` : '<div class="dim">No feedback recorded.</div>'}</div>`;
}

async function vRun() {
  STATUS = await api('/api/status');
  const s = STATUS, pub = s.public_demo, m = s.model;
  $('#view').innerHTML = `<h1>New run</h1><p class="lede">Run HookForge on a screenplay pack: a .zip or a set of episode .txt files in the same format. ${pub ? 'This public demo processes only the bundled original sample series or files you upload; nothing is stored beyond the session.' : ''}</p>
    <div class="grid g2"><div class="panel">
      <div class="field"><label>Input</label><select id="src"><option value="sample">Bundled sample: “The Night Nurse” (original, 3 episodes)</option><option value="upload">Upload .zip / .txt files</option>${pub ? '' : '<option value="path">Local folder or .zip path</option>'}</select></div>
      <div class="field" id="fUp" style="display:none"><label>Files</label><input type="file" id="files" multiple accept=".zip,.txt"></div>
      <div class="field" id="fPath" style="display:none"><label>Path</label><input id="path" placeholder="/path/to/scripts.zip"></div>
      <div class="field"><label>Model provider</label><select id="prov"><option value="">configured default (${esc(m.provider)}${m.model ? ': ' + esc(m.model) : ''})</option><option value="none">none — rule engine only</option><option value="anthropic">anthropic</option><option value="openai_compat">openai_compat (OpenAI, Groq, Gemini, OpenRouter, Ollama…)</option></select></div>
      <div class="row"><div class="field" style="flex:1"><label>Model id</label><input id="model" placeholder="${esc(m.model || 'e.g. claude-opus-5-5')}"></div><div class="field" style="flex:1"><label>Base URL (openai_compat)</label><input id="base" placeholder="${esc(m.base_url || 'https://…/v1')}"></div></div>
      <p class="small dim">API keys are read from server environment variables only (never typed here). Key present for configured provider: <b>${m.api_key_present ? 'yes' : 'no'}</b>.</p>
      <button class="primary" id="go">Run discovery</button>
      <div id="job"></div></div>
      <div class="panel"><h3>Previous runs</h3>${s.runs.length ? `<table><tr><th>Run</th><th>Series</th><th>Engine</th><th></th></tr>${s.runs.map(r => `<tr><td class="mono small">${r.run_id}</td><td class="small">${esc(r.title)} · ${r.episodes} eps · ${r.candidates} cands</td><td class="mono small">${esc(r.engine)}</td><td><button onclick="openRun('${r.run_id}')">${s.loaded === r.run_id ? 'Loaded' : 'Open'}</button></td></tr>`).join('')}</table>` : '<div class="dim">No stored runs available here.</div>'}</div></div>`;
  $('#src').onchange = () => { $('#fUp').style.display = $('#src').value === 'upload' ? '' : 'none'; $('#fPath').style.display = $('#src').value === 'path' ? '' : 'none'; };
  $('#go').onclick = async () => {
    try {
      const v = $('#src').value, common = {provider: $('#prov').value, model: $('#model').value, base_url: $('#base').value, spoiler_mode: $('#spoilerMode').value};
      if (v === 'upload') {
        const fd = new FormData(); [...$('#files').files].forEach(f => fd.append('files', f)); Object.entries(common).forEach(([k, x]) => fd.append(k, x));
        const r = await fetch('/api/upload', {method: 'POST', body: fd}); if (!r.ok) throw new Error((await r.json()).detail);
      } else await api('/api/run', {method: 'POST', body: JSON.stringify({source: v === 'path' ? 'path' : 'sample', path: $('#path').value, ...common})});
      poll();
    } catch (e) { toast(e.message); }
  };
  if (s.job?.status === 'running') poll();
}
async function openRun(id) { await api(`/api/open/${id}`, {method: 'POST'}); await boot(); location.hash = '#/discover'; }
async function poll() {
  const s = await api('/api/status'), j = s.job || {};
  const el = $('#job'); if (el) el.innerHTML = `<div class="prog"><i style="width:${pct(j.progress)}%"></i></div><div class="small ${j.status === 'failed' ? '' : 'muted'}" style="color:${j.status === 'failed' ? 'var(--bad)' : ''}">${esc(j.message || '')}</div>`;
  if (j.status === 'running') setTimeout(poll, 1000);
  else if (j.status === 'done') { toast('Run complete'); await boot(); location.hash = '#/discover'; }
}

/* ---------------------------------------------------------------- boot + router */
async function boot() {
  STATUS = await api('/api/status');
  try {
    const o = await api('/api/overview');
    $('#seriesTitle').textContent = `${o.title} · ${o.episodes.length} episodes · run ${o.run_id}`;
    const eng = o.manifest.engine || 'rules';
    $('#engineBadge').textContent = eng; $('#engineBadge').className = 'engine' + (eng === 'rules' ? '' : ' llm');
    $('#spoilerMode').value = o.spoiler_mode || 'balanced';
  } catch (e) { $('#seriesTitle').textContent = 'No run loaded'; }
  $('#sideFoot').innerHTML = STATUS.public_demo ? 'Public demo · sample data only' : 'Local workspace';
}
async function route() {
  const h = location.hash.replace(/^#\/?/, '') || 'discover';
  const [r, a] = h.split('/');
  document.querySelectorAll('.side a').forEach(x => x.classList.toggle('on', x.dataset.r === r || (r === 'promo' && x.dataset.r === 'discover') || (r === 'episode' && x.dataset.r === 'overview')));
  $('#view').innerHTML = '<div class="loading">Loading…</div>';
  try {
    if (r === 'discover') await vDiscover(a || 'slate');
    else if (r === 'promo') await vPromo(a);
    else if (r === 'overview') await vOverview();
    else if (r === 'episode') await vEpisode(a);
    else if (r === 'brief') await vBrief(decodeURIComponent(a || ''));
    else if (r === 'quality') await vQuality();
    else if (r === 'feedback') await vFeedback();
    else if (r === 'run') await vRun();
    window.scrollTo(0, 0);
  } catch (e) { $('#view').innerHTML = `<div class="empty">${esc(e.message)}<br><br><a href="#/run" style="color:var(--accent)">Start a run →</a></div>`; }
}
$('#spoilerMode').onchange = async e => { await api('/api/spoiler_mode', {method: 'POST', body: JSON.stringify({spoiler_mode: e.target.value})}); toast(`Re-ranked in ${e.target.value} spoiler mode`); route(); };
$('#exportBtn').onclick = () => $('.export').classList.toggle('open');
document.addEventListener('click', e => { if (!e.target.closest('.export')) $('.export').classList.remove('open'); });
window.addEventListener('hashchange', route);
boot().then(route);
