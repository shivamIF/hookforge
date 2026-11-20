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
/* ================================================================ v2 screens: Home · Discover · Story World */
const SPOIL_LEVEL = {none: 0, premise: 1, escalation: 2, twist: 3, 'series-defining': 4};
let LASTPROMO = null, DISC = {tab: 'slate', f: {q: '', epMin: '', epMax: '', mode: '', spoil: '', clar: '', judge: '', angle: '', len: '', sort: 'rank'}, brief: null};
const engineName = e => !e ? 'rules' : e.startsWith('rules') ? e : e.replace(/^openai_compat:|^anthropic:/, '');

function chip(cls, txt, title = '') { return `<span class="badge ${cls}" ${title ? `title="${esc(title)}"` : ''}>${esc(txt)}</span>`; }
function posterCard(c, opts = {}) {
  const v = VERDICT[c.zero_context?.verdict] || ['', c.zero_context?.verdict || '—'];
  const eps = c.episodes || [...new Set(c.segments.map(s => s.episode))];
  const risks = (c.risks || []).filter(r => ['high', 'medium'].includes(r.severity) && r.code !== 'judge_notes');
  return `<article class="pc" onclick="location.hash='#/promo/${c.candidate_id}'">
    ${opts.slot ? `<span class="slot">Post #${opts.slot}</span>` : ''}
    <div class="top"><span class="rk ${c.rank <= 3 ? 'podium' : ''}">#${c.rank ?? '–'}</span>
      <span>Ep ${eps.join(' + ')}</span><span class="dim">·</span><span>${esc(MODE_LABEL[c.mode] || c.mode)}</span>
      <span class="len">${(+c.runtime).toFixed(1)}s</span></div>
    <div class="ttl">${esc(c.title)}</div>
    <div class="hook">“${esc(c.hook_text || '—')}”</div>
    <div class="cliff"><b>ends on</b>${esc(c.cliff_text || '—')}</div>
    ${storyboard(c, true)}
    ${opts.extra || ''}
    <div class="foot">
      ${chip(SPOIL[c.spoiler.label] || '', 'spoiler: ' + c.spoiler.label)}
      ${chip(v[0], v[1])}
      ${c.judged_by === 'rules' ? chip('warn', 'rule-only', 'Not judged by the model; ranked in a separate tier') : chip('ok', 'model-judged')}
      ${risks.length ? chip('warn', `⚠ ${risks.length}`) : ''}${c.near_duplicates?.length ? chip('', '≈ similar') : ''}
      ${cmpBtn(c.candidate_id)}<span class="score" title="Final score = quality − risk penalties">${(c.final_score ?? 0).toFixed(3)}</span>
    </div>
    <details onclick="event.stopPropagation()"><summary>Scores &amp; reasoning</summary>${bars(c.scores)}<p>${esc(c.why_it_works)}</p>
      ${risks.map(r => `<div class="risk ${r.severity}">${esc(r.message)}</div>`).join('')}</details>
  </article>`;
}

/* ---------------------------------------------------------------- Home & onboarding */
const STEPS = [[0.02, 'Reading screenplays'], [0.08, 'Mapping dramatic beats'], [0.12, 'Analysing episodes'], [0.45, 'Building the story bible'],
  [0.5, 'Constructing promo cuts'], [0.58, 'Checking cuts against timestamps'], [0.62, 'Judging promos'], [0.9, 'Ranking & planning'], [0.97, 'Writing outputs']];
let PICKED = [];
async function vHome() {
  STATUS = await api('/api/status');
  let ov = null; try { ov = await api('/api/overview'); } catch (e) {}
  const s = STATUS, m = s.model, pub = s.public_demo;
  const projects = s.runs.map(r => `<div class="proj"><div><div class="nm">${esc(r.title || r.run_id)}</div>
      <div class="sm">${r.episodes ?? '?'} episodes · ${r.valid ?? '?'} promos · ${esc(engineName(r.engine))} · ${esc((r.finished || '').replace('T', ' ').slice(0, 16))}</div></div>
      ${s.loaded === r.run_id ? '<span class="badge ok">open</span>' : `<button onclick="openRun('${r.run_id}')">Open</button>`}</div>`).join('');
  $('#view').innerHTML = `
    <section class="hero"><div class="eyebrow">Promo intelligence for vertical microdramas</div>
      <h1>Find the promos hidden in your screenplays.</h1>
      <p>Upload an episode pack. HookForge reads every timestamped line, builds 20–60 second cuts that hook within 3 seconds and stop on an open question, checks each against the script, and plans what to post first — with the evidence for every pick.</p>
      <div class="steps"><span><b>1</b>Read the pack</span><span><b>2</b>Understand the story</span><span><b>3</b>Cut &amp; check promos</span><span><b>4</b>Rank &amp; plan the campaign</span></div></section>
    ${ov ? `<section class="panel current"><div><div class="eyebrow">Open project</div><div class="t">${esc(ov.title)}</div>
      <div class="kpi" style="margin-top:10px"><div><b>${ov.episodes.length}</b><span>episodes</span></div><div><b>${ov.manifest.input?.events ?? '–'}</b><span>timestamped events</span></div>
      <div><b>${ov.manifest.counts?.valid ?? '–'}</b><span>validated promos</span></div><div><b class="mono" style="font-size:15px">${esc(engineName(ov.manifest.engine))}</b><span>analysis engine</span></div></div></div>
      ${coverageNote(ov.manifest)}
      <div class="btn-row"><button class="primary" onclick="location.hash='#/discover'">Discover promos →</button><button onclick="location.hash='#/world'">Story World</button></div></section>` : ''}
    ${pub ? `<section class="panel ro"><div class="eyebrow">Public demo · read-only</div><h3 style="margin:6px 0 8px">Explore “The Night Nurse”, an original 3-episode sample</h3>
      <p class="small muted">This public site only shows the bundled fictional sample. Uploading a screenplay, creating projects, recording decisions and choosing a model are switched off here so no visitor can see or change anyone else's work. The full workspace runs privately — see <span class="mono">README → Running modes</span>.</p>
      <div class="btn-row"><button class="primary" onclick="location.hash='#/discover'">Discover promos →</button><button onclick="location.hash='#/world'">Story World</button><button onclick="location.hash='#/studio'">Promo Studio</button></div></section>` : `
    <div class="eyebrow" style="margin:6px 0 10px">Start a project</div>
    <div class="start">
      <section class="panel"><h3>Upload a screenplay pack</h3>
        <div class="drop" id="drop"><div class="big">⇪</div><div>Drop a <b>.zip</b> of episodes or <b>.txt</b> files here</div><div class="hint">or click to choose · same format as the sample (EPISODE header, SCENE blocks, Start/End timestamps)</div></div>
        <input type="file" id="files" multiple accept=".zip,.txt" style="display:none">
        <div class="files" id="fileList"></div>
        <div class="field"><label>Project name (optional)</label><input id="ptitle" placeholder="e.g. My series — season 1"></div>
        <button class="primary" id="goUp" disabled>Analyse this pack</button></section>
      <section class="panel"><h3>Try the sample</h3>
        <p class="small muted">“The Night Nurse” — an original 3-episode series bundled with HookForge, in the same screenplay format. Runs in seconds.</p>
        <button class="primary" id="goSample">Run the sample</button>
        ${pub ? '' : `<details class="more" style="margin-top:16px"><summary>Local folder or .zip path</summary><div class="in">
          <div class="field"><input id="path" placeholder="/path/to/episodes.zip"></div><button id="goPath">Analyse path</button></div></details>`}</section>
      <section class="panel"><h3>Projects</h3>${pub ? '<p class="small muted">The public demo does not keep projects. Upload a pack or run the sample.</p>' :
        projects ? `<div class="projlist">${projects}</div>` : '<p class="small muted">No saved projects yet.</p>'}</section>
    </div>`}
    <section class="panel" id="jobPanel" style="margin-top:14px;display:none"></section>
    ${pub ? '' : `<details class="more" id="advDetails"><summary>Advanced settings</summary><div class="in"><div id="modelApi" class="mapi"><span class="small dim">Loading model settings…</span></div></div></details>`}`;
  if (pub) return;                                  // read-only demo: no upload / run controls exist
  const drop = $('#drop'), inp = $('#files');
  const show = () => { $('#fileList').innerHTML = PICKED.map(f => `${esc(f.name)} · ${(f.size / 1024).toFixed(0)} KB`).join('<br>'); $('#goUp').disabled = !PICKED.length; };
  drop.onclick = () => inp.click();
  inp.onchange = () => { PICKED = [...inp.files]; show(); };
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); PICKED = [...e.dataTransfer.files].filter(f => /\.(zip|txt)$/i.test(f.name)); show(); if (!PICKED.length) toast('Only .zip or .txt files are accepted.'); };
  show();
  const common = () => ({spoiler_mode: $('#spoilerMode').value});   // the model comes from Advanced settings → Model & API
  const launch = async fn => { try { await fn(); jobView(); } catch (e) { toast(e.message); } };
  $('#goUp').onclick = () => launch(async () => {
    const fd = new FormData(); PICKED.forEach(f => fd.append('files', f)); Object.entries(common()).forEach(([k, x]) => fd.append(k, x)); fd.append('title', $('#ptitle').value);
    const r = await fetch('/api/upload', {method: 'POST', body: fd}); if (!r.ok) throw new Error((await r.json()).detail);
  });
  $('#goSample').onclick = () => launch(() => api('/api/run', {method: 'POST', body: JSON.stringify({source: 'sample', ...common()})}));
  if ($('#goPath')) $('#goPath').onclick = () => launch(() => api('/api/run', {method: 'POST', body: JSON.stringify({source: 'path', path: $('#path').value, title: $('#ptitle').value, ...common()})}));
  if (s.job && (s.job.status === 'running' || s.job.status === 'failed')) jobView();
  if (!pub) modelSection();
}
async function jobView() {
  const el = $('#jobPanel'); if (!el) return;
  const s = await api('/api/status'), j = s.job || {};
  el.style.display = '';
  const p = +j.progress || 0;
  const steps = STEPS.map(([t, name], i) => { const next = (STEPS[i + 1] || [1.01])[0]; const st = p >= next || j.status === 'done' ? 'done' : p >= t ? 'now' : '';
    return `<div class="${st}"><i>${st === 'done' ? '✓' : ''}</i>${name}</div>`; }).join('');
  if (j.status === 'failed') { el.innerHTML = `<h3>Analysis failed</h3><div class="risk high">${esc(j.message)}</div><p class="small muted">Check the files follow the screenplay format (EPISODE header, SCENE blocks, Start/End timestamps).</p>`; return; }
  if (j.status === 'done') {
    await boot();
    const pl = document.querySelector('.projlist');
    if (pl) pl.innerHTML = STATUS.runs.map(r => `<div class="proj"><div><div class="nm">${esc(r.title || r.run_id)}</div><div class="sm">${r.episodes ?? '?'} episodes · ${r.valid ?? '?'} promos · ${esc(engineName(r.engine))} · ${esc((r.finished || '').replace('T', ' ').slice(0, 16))}</div></div>${STATUS.loaded === r.run_id ? '<span class="badge ok">open</span>' : `<button onclick="openRun('${r.run_id}')">Open</button>`}</div>`).join('');
    const [ov, q] = await Promise.all([api('/api/overview'), api('/api/quality')]);
    const r = q.report;
    el.innerHTML = `<div class="eyebrow">Analysis complete</div><div class="display" style="font-size:26px;margin:4px 0 10px">${esc(ov.title)}</div>
      <div class="kpi"><div><b>${r.parsing.episodes_parsed}</b><span>episodes read</span></div><div><b>${ov.manifest.input?.events ?? '–'}</b><span>timestamped events</span></div>
        <div><b>${r.candidates.valid}</b><span>promos passed every check</span></div><div><b>${q.issues.length}</b><span>parse warnings / errors</span></div></div>
      ${q.issues.length ? `<p class="small" style="color:var(--warn)">Some lines could not be read cleanly — see Review &amp; Plan → run report.</p>` : ''}
      ${coverageNote(ov.manifest, true)}
      <div class="btn-row" style="margin-top:14px"><button class="primary" onclick="location.hash='#/discover'">Discover promos →</button><button onclick="location.hash='#/world'">Story World</button></div>`;
    return;
  }
  el.innerHTML = `<h3>Analysing — ${esc(j.message || '')}</h3><div class="prog"><i style="width:${pct(p)}%"></i></div><div class="stepper">${steps}</div>`;
  if (j.status === 'running') setTimeout(jobView, 900);
}

/* ---------------------------------------------------------------- model coverage (never imply a partial run was fully AI-analysed) */
function coverageNote(man, actions = false) {
  const ms = man?.model_status, cov = man?.model_coverage || {}, by = man?.counts?.by_judge;
  if (!ms || !['partial', 'quota_exhausted', 'all_failed'].includes(ms.state)) return '';
  const ep = cov.episodes, rulesEps = (cov.episode_analysis?.rules_only_items || []).map(x => x.replace(/^ep0*/, 'Ep '));
  const notSent = ms.not_sent_after_quota || 0, failed = ms.failed_steps || 0;
  const title = {quota_exhausted: 'Model quota ran out during this run', partial: 'Some steps were not analysed by the model', all_failed: 'No step was analysed by the model'}[ms.state];
  return `<div class="cov"><div class="cov-h">⚠ ${title}</div>
    <div class="cov-g">
      <div><b>${ms.model_steps ?? 0}</b><span>AI-analysed steps</span></div>
      <div><b>${failed}</b><span>failed → rules-only fallback</span></div>
      <div><b>${notSent}</b><span>not sent after quota → rules only</span></div>
      ${by ? `<div><b>${by.model} / ${by.rules}</b><span>promos model-judged / rule-only</span></div>` : ''}</div>
    ${ep ? `<p class="small">Episodes analysed by the model: <b>${ep.model_analysed} of ${ep.total}</b>${rulesEps.length ? ` · rules only: ${esc(rulesEps.slice(0, 12).join(', '))}${rulesEps.length > 12 ? ` and ${rulesEps.length - 12} more` : ''}` : ''}.</p>` : ''}
    <p class="small muted">${esc(ms.message || '')} Analysis is incomplete for the rules-only steps; each promo is labelled “model-judged” or “rule-only”.</p>
    ${actions && ms.state === 'quota_exhausted' ? `<div class="btn-row"><button class="primary" onclick="openModelSettings()">Change model and rerun…</button><button onclick="this.closest('.cov').querySelector('.btn-row').remove()">Keep these results</button></div>` : ''}</div>`;
}
function openModelSettings() { const d = $('#advDetails'); if (d) { d.open = true; d.scrollIntoView({behavior: 'smooth', block: 'start'}); } }

/* ---------------------------------------------------------------- Model & API (Home → Advanced settings) */
const TIER = {free: ['ok', 'free tier'], paid: ['warn', 'paid'], local: ['info', 'on this computer'], plan: ['', 'depends on plan']};
const KEYSRC = {session: 'held in server memory until the server restarts', remembered: 'remembered on this computer (owner-only file)', environment: 'from an environment variable'};
let MODEL = null;
const provLabel = id => { const P = MODEL.providers[id]; return id === 'custom' && P?.saved?.label ? `${P.saved.label} (custom endpoint)` : (P?.label || id); };
async function modelSection() {
  const el = $('#modelApi'); if (!el) return;
  try { MODEL = await api('/api/model'); } catch (e) { el.innerHTML = `<p class="small muted">Model settings unavailable: ${esc(e.message)}</p>`; return; }
  renderModel(MODEL.active || MODEL.next_run.profile || 'none');
}
function nextRunText(M) {
  const n = M.next_run, P = M.providers[n.profile];
  if (!n.provider || n.provider === 'none') return 'Rules only — no model calls';
  const key = n.key_configured ? `key ✓ ${KEYSRC[n.key_source] || ''}` : n.key_other_host ? '<span class="warnt">saved key is for another endpoint — not sent</span>'
    : (P && !P.key.needed ? 'no key needed' : 'no key configured');
  return `${esc(P ? provLabel(n.profile) : n.provider)} · <span class="mono">${esc(n.model)}</span>${n.endpoint_host ? ` · ${esc(n.endpoint_host)}` : ''} · ${key}`;
}
function renderModel(pid) {
  const M = MODEL, P = M.providers[pid], el = $('#modelApi'), lock = !!M.locked, sv = P.saved, ed = new Set(P.editable);
  const listed = P.models.some(m => m.id === sv.model);
  const opts = P.models.map(m => `<option value="${esc(m.id)}" ${m.id === sv.model ? 'selected' : ''}>${esc(m.id)} — ${(TIER[m.tier] || ['', m.tier])[1]}</option>`).join('')
    + (pid === 'none' ? '' : `<option value="__custom" ${!listed ? 'selected' : ''}>Custom model ID…</option>`);
  const k = P.key, keyRow = !k.needed && pid !== 'custom' ? '' : `
    <div class="field"><label>API key</label><div class="row" style="gap:8px;align-items:center">
      <input id="mKey" type="password" autocomplete="new-password" spellcheck="false" placeholder="${k.configured ? '•••••••• configured — type to replace' : 'Paste the key for this provider'}" ${lock ? 'disabled' : ''} style="flex:1">
      ${k.configured && k.source !== 'environment' ? `<button type="button" id="mKeyClear" ${lock ? 'disabled' : ''}>Clear key</button>` : ''}</div>
      <label class="chk"><input type="checkbox" id="mRemember" ${k.source === 'remembered' ? 'checked' : ''} ${lock ? 'disabled' : ''}> Remember on this computer <span class="dim">(saved to an owner-only file in private/; otherwise the key is held in the server's memory until the server restarts — never in the browser)</span></label>
      <div class="small ${k.configured && !k.host_ok ? 'warnt' : 'muted'}">${k.configured ? (k.host_ok ? `Key ✓ ${KEYSRC[k.source]} · only ever sent to <span class="mono">${esc(k.host)}</span>` : `The saved key belongs to a different endpoint, so it will not be sent to <span class="mono">${esc(k.host)}</span>. Enter the key for this endpoint.`) : (k.host ? `No key configured. It will only be sent to <span class="mono">${esc(k.host)}</span>.` : 'Set the endpoint first; the key is bound to its host.')}</div></div>`;
  const mNote = P.models.find(m => m.id === sv.model)?.note || '';
  el.innerHTML = `
    <div class="mapi-h"><h3>Model &amp; API</h3><div class="small">Next run: <b>${nextRunText(M)}</b></div></div>
    ${lock ? `<div class="risk medium small">${esc(M.locked)}</div>` : ''}
    <div class="row" style="gap:12px;flex-wrap:wrap">
      <div class="field" style="flex:1;min-width:min(200px,100%)"><label>Provider</label><select id="mProv" ${lock ? 'disabled' : ''}>${M.order.map(id => `<option value="${id}" ${id === pid ? 'selected' : ''}>${esc(provLabel(id))}${M.providers[id].key.configured ? ' · key ✓' : ''}</option>`).join('')}</select></div>
      ${pid === 'none' ? '' : `<div class="field" style="flex:1;min-width:min(220px,100%)"><label>Model</label><select id="mModel" ${lock ? 'disabled' : ''}>${opts}</select>
        <input id="mModelCustom" placeholder="Exact model ID from the provider" value="${listed ? '' : esc(sv.model)}" style="margin-top:6px;${listed ? 'display:none' : ''}" ${lock ? 'disabled' : ''}></div>`}</div>
    ${pid === 'none' ? '' : ed.has('base_url') ? `<div class="field"><label>Endpoint URL</label><input id="mBase" value="${esc(sv.base_url)}" placeholder="https://…/v1 (OpenAI-compatible /chat/completions)" ${lock ? 'disabled' : ''}></div>`
      : `<div class="small muted">Endpoint: <span class="mono">${esc(k.host || 'provider default')}</span></div>`}
    ${ed.has('auth_header') ? `<details class="more"><summary>Endpoint options</summary><div class="in"><div class="row" style="gap:10px;flex-wrap:wrap">
      <div class="field" style="flex:1"><label>Name</label><input id="mLabel" value="${esc(sv.label)}" placeholder="e.g. Kuku API"></div>
      <div class="field" style="flex:1"><label>Auth header</label><input id="mAuthH" value="${esc(sv.auth_header || 'Authorization')}"></div>
      <div class="field" style="flex:1"><label>Auth scheme</label><input id="mAuthS" value="${esc(sv.auth_scheme ?? 'Bearer')}" placeholder="Bearer, or empty"></div>
      <div class="field" style="flex:1"><label>Token-limit field</label><input id="mTok" value="${esc(sv.token_param || 'max_tokens')}"></div>
      <div class="field" style="flex:1"><label>Structured output</label><select id="mStruct">${['json_schema', 'json_object', 'prompt'].map(x => `<option ${x === (sv.structured || 'json_schema') ? 'selected' : ''}>${x}</option>`).join('')}</select></div></div></div></details>` : ''}
    ${keyRow}
    <p class="small muted">${esc(P.note)}${mNote ? ' ' + esc(mNote) : ''}</p>
    <p class="small dim">${esc(M.disclaimer)} Presets checked ${esc(M.verified)}.</p>
    <div class="btn-row"><button class="primary" id="mSave" ${lock ? 'disabled' : ''}>Save for next run</button><span class="small dim">Applies to the next analysis. Saved projects open without any model calls.</span></div>`;
  if (lock) return;
  $('#mProv').onchange = e => renderModel(e.target.value);
  if ($('#mModel')) $('#mModel').onchange = e => { $('#mModelCustom').style.display = e.target.value === '__custom' ? '' : 'none'; };
  if ($('#mKeyClear')) $('#mKeyClear').onclick = async () => { MODEL = await api(`/api/model/key/${pid}`, {method: 'DELETE'}); renderModel(pid); toast('Key cleared.'); };
  $('#mSave').onclick = async () => {
    const v = id => $(id) ? $(id).value.trim() : '';
    const body = {profile: pid, model: v('#mModel') === '__custom' ? v('#mModelCustom') : v('#mModel'), base_url: v('#mBase'), label: v('#mLabel'),
      auth_header: v('#mAuthH'), structured: v('#mStruct'), remember: !!($('#mRemember') && $('#mRemember').checked), activate: true};
    if ($('#mAuthS')) body.auth_scheme = $('#mAuthS').value.trim();
    if ($('#mTok')) body.token_param = $('#mTok').value.trim();
    const key = $('#mKey') ? $('#mKey').value : '';
    if (key.trim()) body.api_key = key;
    if ($('#mKey')) $('#mKey').value = '';                     // the key never stays in the page
    try { MODEL = await api('/api/model', {method: 'POST', body: JSON.stringify(body)}); renderModel(pid); toast('Saved. Next run: ' + nextRunText(MODEL).replace(/<[^>]+>/g, '')); }
    catch (e) { toast(e.message); }
  };
}

/* ---------------------------------------------------------------- Discover */
async function vDiscover(tab, q = '') {
  if (tab) DISC.tab = tab;
  const [ranked, slate] = await Promise.all([api('/api/promos?view=ranked&limit=100000'), api('/api/promos?view=slate')]);
  const all = ranked.items, slotOf = Object.fromEntries(slate.plan.map(p => [p.candidate_id, p.slot]));
  const angles = [...new Set(all.map(c => c.angle).filter(Boolean))].sort();
  const eps = [...new Set(all.flatMap(c => c.episodes))].sort((a, b) => a - b);
  const F = DISC.f;
  $('#view').innerHTML = `<div class="eyebrow">Discover</div><h1>Promos worth posting</h1>
    <p class="lede">${all.length} promos passed every check — 20–60 s, a hook inside the first 3 s, cuts on line boundaries, footage that exists in the script. Open one to see the evidence.</p>
    ${STATUS?.public_demo ? `<p class="small dim">Brief search is available in the private workspace (it adds new clips to the project).</p>` : `<div class="ask"><input id="briefIn" placeholder="Describe the promo you need — e.g. “a betrayal from the early episodes that doesn't spoil the twist”" value="${esc(q || DISC.brief?.brief || '')}"><button class="primary" id="briefGo">Find</button></div>`}
    <div class="tabs"><button data-t="slate" class="${DISC.tab === 'slate' ? 'on' : ''}">${slate.decisions ? 'Slate after your decisions' : 'Recommended slate'} · ${slate.items.length}</button>
      <button data-t="all" class="${DISC.tab === 'all' ? 'on' : ''}">All promos · ${all.length}</button>
      ${DISC.brief ? `<button data-t="brief" class="${DISC.tab === 'brief' ? 'on' : ''}">Brief results · ${DISC.brief.items.length}</button>` : ''}</div>
    <div id="dbody"></div>`;
  document.querySelectorAll('.tabs button').forEach(b => b.onclick = () => { DISC.tab = b.dataset.t; vDiscover(); });
  const runBrief = async () => {
    const b = $('#briefIn').value.trim(); if (!b) return;
    $('#dbody').innerHTML = '<div class="loading">Searching the validated pool and building targeted cuts…</div>';
    try { DISC.brief = await api('/api/brief', {method: 'POST', body: JSON.stringify({brief: b})}); DISC.tab = 'brief'; vDiscover(); }
    catch (e) { $('#dbody').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };
  if ($('#briefGo')) $('#briefGo').onclick = runBrief; if ($('#briefIn')) $('#briefIn').onkeydown = e => { if (e.key === 'Enter') runBrief(); };
  if (q && (!DISC.brief || DISC.brief.brief !== q)) return runBrief();
  const body = $('#dbody');
  if (DISC.tab === 'slate') {
    body.innerHTML = `<p class="small muted" style="margin-top:-6px">The best promo first, then each pick adds a new situation or stretch of the show. Numbered in posting order — premise before twists.</p>
      <div class="plan-strip">${slate.plan.map(p => `<a href="#/promo/${p.candidate_id}" title="${esc(p.why)}"><b>POST #${p.slot} · ${esc(p.spoiler)}</b><span>${esc(p.title)}</span></a>`).join('')}</div>
      <div class="pgrid">${slate.items.slice().sort((a, b) => (slotOf[a.candidate_id] || 99) - (slotOf[b.candidate_id] || 99))
        .map(c => posterCard(c, {slot: slotOf[c.candidate_id], extra: `<div class="small" style="color:var(--accent)">${esc(c.slate.reason)}</div>`})).join('')}</div>`;
    return;
  }
  if (DISC.tab === 'brief' && DISC.brief) {
    const c = DISC.brief.constraints;
    body.innerHTML = `<details class="more" style="margin:0 0 14px"><summary>Interpreted as: ${esc(c.characters.join(', ') || 'any character')} · ${esc(c.beat_types.join(', ') || 'any beat')} · spoiler ≤ ${c.max_spoiler_level} · ${DISC.brief.new_candidates} new cut(s)</summary>
      <div class="in small muted">arcs: ${esc(c.arcs.join(', ') || 'any')} · episodes ${c.episode_min || 1}–${c.episode_max || 'end'} · formats: ${esc(c.modes.join(', ') || 'any')} · engine: ${esc(c.engine || '')}<br>${esc(c.rationale || '')}</div></details>
      <div class="pgrid">${DISC.brief.items.map(x => posterCard(x, {extra: `<div class="small" style="color:var(--accent)">brief match ${pct(x.relevance)}%</div>`})).join('') || '<div class="empty">Nothing matches. Try fewer constraints or allow more spoilers.</div>'}</div>`;
    return;
  }
  const opt = (v, cur, label) => `<option value="${v}" ${String(cur) === String(v) ? 'selected' : ''}>${label}</option>`;
  body.innerHTML = `<div class="filters">
      <input id="fq" placeholder="Search title, line, character" value="${esc(F.q)}" style="min-width:200px">
      <label class="small muted">Episodes</label><input id="fmin" type="number" min="1" placeholder="${eps[0] ?? 1}" value="${esc(F.epMin)}"><span class="dim">–</span><input id="fmax" type="number" min="1" placeholder="${eps.slice(-1)[0] ?? ''}" value="${esc(F.epMax)}">
      <select id="fmode">${opt('', F.mode, 'Any format')}${Object.entries(MODE_LABEL).map(([k, v]) => opt(k, F.mode, v)).join('')}</select>
      <select id="fspoil">${opt('', F.spoil, 'Any spoiler level')}${opt(1, F.spoil, 'Premise only')}${opt(2, F.spoil, 'Up to escalation')}${opt(3, F.spoil, 'Up to twist')}</select>
      <select id="fclar">${opt('', F.clar, 'Any clarity')}${opt('clear', F.clar, 'Clear to a new viewer')}${opt('partly_clear', F.clar, 'Partly clear')}${opt('confusing', F.clar, 'Confusing cold')}</select>
      <select id="fjudge">${opt('', F.judge, 'Any engine')}${opt('model', F.judge, 'Model-judged')}${opt('rules', F.judge, 'Rule-only')}</select>
      <select id="fangle">${opt('', F.angle, 'Any angle')}${angles.map(a => opt(a, F.angle, a.replaceAll('_', ' '))).join('')}</select>
      <select id="flen">${opt('', F.len, 'Any length')}${opt('s', F.len, '20–30 s')}${opt('m', F.len, '30–45 s')}${opt('l', F.len, '45–60 s')}</select>
      <select id="fsort">${opt('rank', F.sort, 'Sort: rank')}${opt('hook', F.sort, 'Strongest hook')}${opt('cliffhanger', F.sort, 'Strongest cliffhanger')}${opt('clarity', F.sort, 'Clearest')}${opt('short', F.sort, 'Shortest')}${opt('ep', F.sort, 'Episode order')}</select>
      <button class="ghost" id="freset">Reset</button><span class="count" id="fcount"></span></div><div class="pgrid" id="plist"></div>`;
  const apply = () => {
    Object.assign(F, {q: $('#fq').value.trim(), epMin: $('#fmin').value, epMax: $('#fmax').value, mode: $('#fmode').value, spoil: $('#fspoil').value,
      clar: $('#fclar').value, judge: $('#fjudge').value, angle: $('#fangle').value, len: $('#flen').value, sort: $('#fsort').value});
    const q = F.q.toLowerCase();
    let L = all.filter(c => (!q || [c.title, c.hook_text, c.cliff_text, (c.characters || []).join(' ')].join(' ').toLowerCase().includes(q))
      && (!F.epMin || Math.min(...c.episodes) >= +F.epMin) && (!F.epMax || Math.max(...c.episodes) <= +F.epMax)
      && (!F.mode || c.mode === F.mode) && (!F.spoil || c.spoiler.level <= +F.spoil) && (!F.clar || c.zero_context?.verdict === F.clar)
      && (!F.judge || (F.judge === 'rules') === (c.judged_by === 'rules')) && (!F.angle || c.angle === F.angle)
      && (!F.len || (F.len === 's' ? c.runtime < 30 : F.len === 'm' ? c.runtime >= 30 && c.runtime < 45 : c.runtime >= 45)));
    const key = {hook: c => -c.scores.hook, cliffhanger: c => -c.scores.cliffhanger, clarity: c => -c.scores.clarity, short: c => c.runtime,
      ep: c => Math.min(...c.episodes) * 1e4 + c.segments[0].start, rank: c => c.rank}[F.sort];
    L = L.slice().sort((a, b) => key(a) - key(b));
    $('#fcount').textContent = `Showing ${Math.min(L.length, 120)} of ${L.length} matching · ${all.length} total`;
    $('#plist').innerHTML = L.slice(0, 120).map(c => posterCard(c, {slot: slotOf[c.candidate_id]})).join('') || '<div class="empty">No promos match these filters.</div>';
  };
  body.querySelectorAll('.filters input, .filters select').forEach(el => el.oninput = apply);
  $('#freset').onclick = () => { DISC.f = {q: '', epMin: '', epMax: '', mode: '', spoil: '', clar: '', judge: '', angle: '', len: '', sort: 'rank'}; vDiscover(); };
  apply();
}

/* ---------------------------------------------------------------- Story World */
let OVCACHE = null;
async function overviewData() {
  const st = await api('/api/status');
  if (!OVCACHE || OVCACHE.run_id !== st.loaded || OVCACHE._mode !== $('#spoilerMode').value) { OVCACHE = await api('/api/overview'); OVCACHE._mode = $('#spoilerMode').value; }
  return OVCACHE;
}
async function vWorld(n) {
  const o = await overviewData(), b = o.bible;
  n = +n || (o.episodes[0] || {}).number;
  const e = await api(`/api/episode/${n}`);
  const D = e.duration || 1, X = t => (t / D * 100).toFixed(3) + '%', W = (a, z) => (Math.max(0.15, (z - a) / D * 100)).toFixed(3) + '%';
  const step = D <= 90 ? 10 : D <= 200 ? 20 : 30;
  const ticks = []; for (let t = 0; t <= D; t += step) ticks.push(`<span class="tick" style="left:${X(t)}">${tc(t).slice(0, 5)}</span>`);
  const col = {camera: 'var(--cam)', action: 'var(--act)', dialogue: '#d7dbe4', sfx: 'var(--sfx)'};
  const lanes = ['dialogue', 'camera', 'action', 'sfx'].map(k => `<div class="row"><div class="lab">${k}</div><div class="track">${e.events.filter(v => v.kind === k).map(v =>
    `<div class="ev" data-id="${v.event_id}" title="${esc(v.tc + ' · ' + (v.speaker ? v.speaker + ': ' : '') + v.text)}" style="left:${X(v.start)};width:${W(v.start, v.end)};background:${col[k]};opacity:${(0.25 + v.beat.intensity * 0.75).toFixed(2)}"></div>`).join('')}</div></div>`).join('');
  // pack promo spans into rows so they do not overlap
  const rows = [];
  e.promo_spans.slice(0, 24).forEach(p => p.spans.forEach(([a, z]) => {
    let r = rows.find(r => r.end <= a + 0.01); if (!r) { if (rows.length >= 4) return; r = {end: 0, items: []}; rows.push(r); }
    r.end = z; r.items.push({p, a, z});
  }));
  const promoRows = rows.map((r, i) => `<div class="row"><div class="lab">${i ? '' : 'promos'}</div><div class="track">${r.items.map(({p, a, z}) =>
    `<div class="pspan" data-a="${a}" data-z="${z}" onclick="location.hash='#/promo/${p.candidate_id}'" title="#${p.rank} ${esc(p.title)} · ${tc(a)}–${tc(z)}" style="left:${X(a)};width:${W(a, z)}">#${p.rank} ${esc(p.title)}</div>`).join('')}</div></div>`).join('')
    || `<div class="row"><div class="lab">promos</div><div class="small dim">No ranked promo uses this episode.</div></div>`;
  const arcsHtml = (() => {
    const maxEp = Math.max(...o.episodes.map(x => x.number)), x = q => ((q - 1) / Math.max(1, maxEp)) * 100, w = 100 / Math.max(1, maxEp);
    const arcs = b.arcs.map(a => `<div class="arcrow"><div><b>${esc(a.name)}</b><div class="small dim">${esc((a.summary || '').slice(0, 90))}</div></div><div class="arctrack">${
      (Object.entries(a.stages || {}).flatMap(([k, es]) => es.map(q => `<i class="${k}" style="left:${x(q)}%;width:${w}%"></i>`)).join('') || a.episodes.map(q => `<i style="left:${x(q)}%;width:${w}%"></i>`).join(''))}</div></div>`).join('');
    return arcs + `<div class="arcrow"><div><b>Reveals</b><div class="small dim">when the audience learns it</div></div><div class="arctrack">${b.reveals.map(r => `<span class="rvl lvl-${r.level}" style="left:${x(r.episode) + w / 2}%" title="Ep ${r.episode} · ${esc(r.level)}: ${esc(r.description)}"></span>`).join('')}</div></div>`;
  })();
  $('#view').innerHTML = `<div class="eyebrow">Story World</div><h1>${esc(o.title)}</h1><p class="lede">${esc(b.premise)}</p>
    <div class="kpi" style="margin-bottom:18px"><div><b>${o.episodes.length}</b><span>episodes</span></div><div><b>${o.manifest.input?.events ?? '–'}</b><span>timestamped events</span></div>
      <div><b>${b.characters.length}</b><span>characters · lead ${esc(b.protagonist)}</span></div><div><b>${b.reveals.length}</b><span>reveals tracked</span></div></div>
    <div class="epstrip">${o.episodes.map(x => `<div class="ep ${x.number === n ? 'on' : ''}" onclick="location.hash='#/world/${x.number}'" title="${esc(x.logline)}"><div class="no"><span>E${x.number}</span><span>${x.candidates}</span></div><div class="spark">${x.curve.map(v => `<i style="height:${Math.max(4, v * 100)}%;opacity:${0.35 + v * 0.65}"></i>`).join('')}</div></div>`).join('')}</div>
    <div class="world"><section class="panel"><div class="row" style="justify-content:space-between"><div><h3>Episode ${n} · ${tc(D)} · ${e.scenes.length} scenes · ${e.events.length} events</h3>
        <div class="small muted" style="max-width:820px">${esc(e.logline)}</div></div></div>
      <div class="tlx" id="tlx" style="margin-top:14px">
        <div class="row ruler"><div class="lab"></div><div class="track">${ticks.join('')}</div></div>
        <div class="row"><div class="lab">scenes</div><div class="track">${e.scenes.map(s => `<div class="scene" style="left:${X(s.start)};width:${W(s.start, s.end)}" title="${esc(s.heading)}">S${s.number} ${esc(s.heading)}</div>`).join('')}</div></div>
        ${lanes}${promoRows}<div class="playhead" id="ph" style="display:none"></div></div>
      <div class="small dim">Positions use the screenplay's own Start/End timestamps. Brightness = dramatic intensity. Click an event to inspect it; click a promo span to open it.</div></section>
      <aside class="panel evd" id="evd"></aside></div>
    <details class="more"><summary>All ${e.events.length} events in episode ${n}</summary><div class="in"><table class="evlist"><tr><th>Time</th><th>Type</th><th>Text</th><th>Hook</th><th>Cliff</th></tr>
      ${e.events.map(v => `<tr data-id="${v.event_id}"><td class="mono">${v.tc}</td><td><span class="k ${v.kind}">${v.kind}</span></td><td>${v.kind === 'dialogue' ? `<b>${esc(v.speaker)}</b>: ` : ''}${esc(v.text)}</td><td class="mono" style="color:var(--hook)">${pct(v.beat.hook_value)}</td><td class="mono" style="color:var(--cliff)">${pct(v.beat.cliff_value)}</td></tr>`).join('')}</table></div></details>
    <details class="more"><summary>Story arcs &amp; reveal timeline</summary><div class="in"><div class="legend" style="margin:6px 0 8px"><span style="--c:#3a5a8a">set-up</span><span style="--c:#8a6a2a">escalation</span><span style="--c:#8a3a4a">turn</span><span style="--c:var(--ok)">premise reveal</span><span style="--c:var(--info)">escalation</span><span style="--c:var(--warn)">twist</span><span style="--c:var(--bad)">series-defining</span></div><div class="arcs">${arcsHtml}</div></div></details>
    <details class="more"><summary>Characters &amp; relationships</summary><div class="in grid g2">
      <div>${b.characters.slice(0, 16).map(c => `<div class="char"><div><div class="nm">${esc(c.name)} <span class="badge">${esc(c.role)}</span></div><div class="al">${esc(c.description || '')}${c.aliases?.length ? ` · aka ${esc(c.aliases.join(', '))}` : ''}</div></div><div class="mono small dim" style="text-align:right">${c.line_count} lines<br>eps ${c.episodes[0] ?? '?'}–${c.episodes.slice(-1)[0] ?? '?'}</div></div>`).join('')}</div>
      <div>${b.relationships.slice(0, 16).map(r => `<div class="char"><div><b>${esc(r.a)}</b> ↔ <b>${esc(r.b)}</b><div class="al">${esc(r.kind)}${r.note ? ' — ' + esc(r.note) : ''}</div></div><span class="badge ${r.status === 'explicit' ? 'ok' : r.status === 'inferred' ? 'info' : 'warn'}">${r.status}</span></div>`).join('') || '<div class="dim small">No relationships recorded.</div>'}</div></div></details>
    <details class="more"><summary>Reveal registry (spoiler control)</summary><div class="in"><table><tr><th>Ep</th><th>Level</th><th>What the audience learns</th></tr>${b.reveals.map(r => `<tr><td class="mono">${r.episode}</td><td>${esc(r.level)}</td><td>${esc(r.description)}</td></tr>`).join('')}</table></div></details>`;
  const byId = Object.fromEntries(e.events.map((v, i) => [v.event_id, {...v, i}]));
  const select = id => {
    const v = byId[id]; if (!v) return;
    document.querySelectorAll('#tlx .ev.sel, .evlist tr.sel').forEach(x => x.classList.remove('sel'));
    document.querySelectorAll(`[data-id="${id}"]`).forEach(x => x.classList.add('sel'));
    const ph = $('#ph'); ph.style.display = ''; ph.style.left = `calc(78px + 8px + (100% - 86px) * ${v.start / D})`;
    const hits = e.promo_spans.filter(p => p.spans.some(([a, z]) => v.start >= a - 0.01 && v.start < z));
    document.querySelectorAll('#tlx .pspan').forEach(x => x.classList.toggle('hit', v.start >= +x.dataset.a - 0.01 && v.start < +x.dataset.z));
    $('#evd').innerHTML = `<h3>Selected moment</h3><div><span class="k ${v.kind}">${v.kind}</span><span class="mono small dim">${v.event_id}</span></div>
      <div class="txt ${v.kind === 'dialogue' ? 'dlg' : ''}">${v.kind === 'dialogue' ? `<b style="font-family:Inter;font-size:13px;color:var(--accent)">${esc(v.speaker)}${v.delivery ? ` <span class="dim">(${esc(v.delivery)})</span>` : ''}</b><br>“${esc(v.text)}”` : esc(v.text)}</div>
      <table><tr><td class="muted">Time</td><td class="mono">${tc(v.start)} – ${tc(v.end)} (${(v.end - v.start).toFixed(1)} s)</td></tr><tr><td class="muted">Scene</td><td>${v.scene}</td></tr>
        <tr><td class="muted">Intensity</td><td class="mono">${pct(v.beat.intensity)}</td></tr><tr><td class="muted">Hook value</td><td class="mono" style="color:var(--hook)">${pct(v.beat.hook_value)}</td></tr>
        <tr><td class="muted">Cliff value</td><td class="mono" style="color:var(--cliff)">${pct(v.beat.cliff_value)}</td></tr><tr><td class="muted">Beat types</td><td class="small">${esc(v.beat.types.join(', ') || '—')}</td></tr></table>
      <h3 style="margin-top:12px">In ${hits.length} promo${hits.length === 1 ? '' : 's'}</h3>${hits.slice(0, 6).map(p => `<div class="small"><a href="#/promo/${p.candidate_id}" style="color:var(--accent2)">#${p.rank} ${esc(p.title)}</a></div>`).join('') || '<div class="small dim">Not used by any ranked promo.</div>'}
      <div class="nav"><button id="evPrev">← Previous</button><button id="evNext">Next →</button></div>`;
    $('#evPrev').onclick = () => select((e.events[v.i - 1] || v).event_id); $('#evNext').onclick = () => select((e.events[v.i + 1] || v).event_id);
  };
  document.querySelectorAll('#tlx .ev, .evlist tr[data-id]').forEach(x => x.onclick = () => select(x.dataset.id));
  const best = e.events.reduce((a, v) => (v.beat.hook_value > (a?.beat.hook_value ?? -1) ? v : a), null);
  if (best) select(best.event_id);
}

/* ================================================================ Promo Studio · Compare · Review & Plan */
let PLAY = null, CMP = [];
try { CMP = JSON.parse(sessionStorage.getItem('hf_cmp') || '[]'); } catch (e) { CMP = []; }
function saveCmp() { try { sessionStorage.setItem('hf_cmp', JSON.stringify(CMP)); } catch (e) {} renderTray(); }
function toggleCmp(id, btn) {
  if (CMP.includes(id)) CMP = CMP.filter(x => x !== id);
  else { if (CMP.length >= 3) { toast('Compare up to 3 promos at a time.'); return; } CMP.push(id); }
  saveCmp();
  document.querySelectorAll(`[data-cmp="${id}"]`).forEach(b => { b.classList.toggle('on', CMP.includes(id)); b.textContent = CMP.includes(id) ? '✓ Comparing' : '+ Compare'; });
}
function cmpBtn(id) { const on = CMP.includes(id); return `<button class="cmpbtn ${on ? 'on' : ''}" data-cmp="${id}" onclick="event.stopPropagation();toggleCmp('${id}')">${on ? '✓ Comparing' : '+ Compare'}</button>`; }
function renderTray() {
  let t = $('#cmpTray'); if (!t) { t = document.createElement('div'); t.id = 'cmpTray'; document.body.appendChild(t); }
  t.style.display = CMP.length ? '' : 'none';
  t.innerHTML = `<span>${CMP.length} promo${CMP.length === 1 ? '' : 's'} selected</span>
    <button class="primary" ${CMP.length < 2 ? 'disabled title="Select at least 2"' : ''} onclick="location.hash='#/compare'">Compare →</button>
    <button class="ghost" onclick="CMP=[];saveCmp();route()">Clear</button>`;
}
async function sendFb(id, decision, reasons = null, note = null) {
  if (STATUS?.public_demo) { toast('The public demo is read-only.'); return; }
  reasons = reasons ?? [...document.querySelectorAll('#fbReasons .chip.on')].map(c => c.dataset.k);
  note = note ?? ($('#fbNote') ? $('#fbNote').value : '');
  const res = await api('/api/feedback', {method: 'POST', body: JSON.stringify({candidate_id: id, decision, reasons, note})});
  toast(`Saved (${decision}). ${res.preferences.notes.slice(-1)[0] || 'Ranking updated.'}`);
  OVCACHE = null; route();
}

/* ---------------------------------------------------------------- Promo Studio */
const ED_STATUS = {approve: ['ok', '✓ Approved'], reject: ['bad', '✗ Rejected']};
async function vPromo(id) {
  const c = await api(`/api/promo/${id}`);
  const ed = c.editor || {decision: 'none', reasons: [], note: '', ts: null};   // saved decision for this promo, this project
  LASTPROMO = id;
  const zc = c.zero_context || {}, reasons = STATUS?.reasons || {};
  const risks = (c.risks || []).filter(r => r.code !== 'judge_notes'), notes = (c.risks || []).filter(r => r.code === 'judge_notes');
  const lines = c.transcript.map((e, i) => {
    const who = e.kind === 'dialogue' ? `<b>${esc(e.speaker)}</b>${e.delivery ? ` <span class="dim">(${esc(e.delivery)})</span>` : ''}<div class="say">“${esc(e.text)}”</div>` : `<span class="k ${e.kind}">${e.kind}</span> ${esc(e.text)}`;
    return `<div class="pl ${e.kind} ${e.is_hook ? 'is-hook' : ''} ${e.is_cliff ? 'is-cliff' : ''}" data-i="${i}" data-t="${e.offset}"><span class="t">${e.offset.toFixed(1)}s</span><div>${e.is_hook ? '<span class="tag h">HOOK</span>' : ''}${e.is_cliff ? '<span class="tag c">CLIFF</span>' : ''}${who}</div></div>`;
  }).join('');
  const explain = ['opening', 'context', 'escalation', 'ending', 'first_time_viewer', 'main_weakness'].filter(k => c.explanation?.[k]);
  const tabs = {
    why: `<div class="why">${esc(c.why_it_works)}</div>
      <div class="quote"><b class="h">Hook @${(+c.hook_offset).toFixed(1)}s</b>${esc(c.hook_text)}</div><div class="quote"><b class="c">Ends on</b>${esc(c.cliff_text)}</div>
      ${explain.length ? `<table style="margin-top:12px">${explain.map(k => `<tr><td style="width:140px" class="muted">${k.replaceAll('_', ' ')}</td><td>${esc(c.explanation[k])}</td></tr>`).join('')}</table>` : ''}
      ${c.situation?.summary ? `<p class="small muted"><b>Situation:</b> ${esc(c.situation.summary)} · ${esc(c.situation.conflict_type || '')} · ${esc(c.situation.emotional_situation || '')}</p>` : ''}
      <h3 style="margin-top:14px">Scores</h3>${bars(c.scores)}${notes.map(n => `<p class="small muted">${esc(n.message)}</p>`).join('')}
      <p class="small dim">Editorial estimates from screenplay text, not audience predictions. Quality = 0.25 hook + 0.25 cliff + 0.20 clarity + 0.15 emotion + 0.08 escalation + 0.07 visual.</p>`,
    cuts: Object.keys(c.cut_variants || {}).length ? `<p class="small muted">Same material, different in and out points. Every variant is measured by the same rules.</p>${Object.entries(c.cut_variants).map(([k, v]) => `<div class="variant">
        <div class="row" style="justify-content:space-between"><b>${esc(k.replace('_', ' '))}</b>${v.viable ? chip('ok', 'viable') : chip('bad', 'breaks a rule')}</div>
        <div class="small dim">${esc(v.note)}</div>${storyboard({segments: v.segments, runtime: v.runtime, hook_offset: v.hook_offset}, true)}
        <div class="mono small">${v.segments.map(s => `Ep${s.episode} ${tc(s.start)}–${tc(s.end)}`).join(' + ')} · ${v.runtime.toFixed(1)}s · hook at ${(+v.hook_offset).toFixed(1)}s · quality ${v.scores.overall.toFixed(3)}</div></div>`).join('')}` : '<div class="dim">No alternative cuts for this promo.</div>',
    checks: `<h3>First-time viewer test <span class="dim">(${esc(zc.engine)})</span></h3>${chip((VERDICT[zc.verdict] || [''])[0], (VERDICT[zc.verdict] || ['', zc.verdict])[1])}
      ${Object.entries(zc.checks || {}).map(([k, v]) => `<div class="check"><span class="${v ? 'y' : 'n'}">${v ? '✓' : '✗'}</span>${esc(k.replaceAll('_', ' '))}</div>`).join('')}
      ${(zc.missing || []).map(m => `<div class="risk low">${esc(m)}</div>`).join('')}${zc.fix ? `<p class="small"><b>Suggested fix:</b> ${esc(zc.fix)}</p>` : ''}
      <h3 style="margin-top:16px">Spoiler exposure <span class="dim">(${esc(c.spoiler.engine)})</span></h3>${chip(SPOIL[c.spoiler.label] || '', `level ${c.spoiler.level}: ${c.spoiler.label}`)}
      <p class="small">${esc(c.spoiler.note)}</p>${c.spoiler.model_level != null && c.spoiler.model_level !== c.spoiler.level ? `<p class="small" style="color:var(--warn)">Model said level ${c.spoiler.model_level}; raised by reveal-registry evidence.</p>` : ''}
      ${(c.spoiler.evidence || []).map(x => `<div class="risk medium">${esc(x)}</div>`).join('')}${c.spoiler.earlier_alternative ? `<p class="small muted"><b>Earlier alternative:</b> ${esc(c.spoiler.earlier_alternative)}</p>` : ''}
      <h3 style="margin-top:16px">Validation &amp; integrity</h3>${risks.length ? risks.map(r => `<div class="risk ${r.severity}"><b>${r.severity}</b> · ${esc(r.code)} — ${esc(r.message)}</div>`).join('') : '<div class="check"><span class="y">✓</span>All hard checks passed: 20–60 s, hook ≤ 3 s, cuts on line boundaries, IDs resolve, no double-counted footage.</div>'}
      ${c.near_duplicates?.length ? `<div class="risk info">Similar to higher-ranked ${c.near_duplicates.map(d => `<a class="mono" href="#/promo/${d}">${d}</a>`).join(', ')}</div>` : ''}`,
    evidence: `${storyboard(c)}<table><tr><th>#</th><th>Episode</th><th>In</th><th>Out</th><th>Duration</th><th>Role</th><th>Boundary events</th></tr>
      ${c.segments.map((s, i) => `<tr><td>${i + 1}</td><td>${s.episode}</td><td class="mono">${s.start_tc}</td><td class="mono">${s.end_tc}</td><td class="mono">${s.duration.toFixed(2)}s</td><td>${s.role}</td><td class="mono dim">${s.first_event_id} → ${s.last_event_id}</td></tr>`).join('')}</table>
      <h3 style="margin-top:14px">Every source event in playback order</h3><table><tr><th>Promo t</th><th>Source</th><th>Text</th><th>Signal</th></tr>${c.transcript.map(e => `<tr class="${e.is_hook ? 'hl-h' : e.is_cliff ? 'hl-c' : ''}"><td class="mono">${e.offset.toFixed(1)}s</td><td class="mono dim">${e.event_id}<br>${e.tc}</td><td>${e.kind === 'dialogue' ? `<b>${esc(e.speaker)}</b>: ` : `<span class="k ${e.kind}">${e.kind}</span> `}${esc(e.text)}</td><td class="small dim">${e.beat.intensity >= .3 ? `int ${pct(e.beat.intensity)} · hook ${pct(e.beat.hook_value)} · cliff ${pct(e.beat.cliff_value)}` : ''}</td></tr>`).join('')}</table>`,
  };
  const T = {why: 'Why it works', cuts: 'Cut variants', checks: 'Checks', evidence: 'Evidence'};
  const ctx = (c.context || []).filter(x => x.summary);
  $('#view').innerHTML = `<a class="back" href="#/discover">← Discover</a>
    <div class="row" style="justify-content:space-between;align-items:flex-start;gap:16px">
      <div style="flex:1;min-width:280px"><div class="eyebrow">Promo Studio · #${c.rank ?? '–'} of the ranking</div><h1>${esc(c.title)}</h1>
        <div class="meta row" style="margin:8px 0">${badges(c)}<span class="badge mono" title="origin: ${esc(c.origin)}">${c.candidate_id}</span></div></div>
      <div class="btn-row">${cmpBtn(c.candidate_id)}<div class="final">${(c.final_score ?? 0).toFixed(3)}<small>${esc((c.score_notes || []).join(' · ') || 'final score · no adjustments')}</small></div></div></div>
    <div class="studio">
      <section><div class="phone"><div class="pbar"><i id="pfill"></i><span class="rule" style="left:${Math.min(100, 3 / c.runtime * 100)}%" title="3-second hook rule"></span></div>
        <div class="screen" id="screen">${lines}</div>
        <div class="pctl"><button id="pplay" class="primary">▶ Play</button><button id="prestart">↺</button><span class="mono small" id="pclock">0.0 / ${c.runtime.toFixed(1)}s</span></div></div>
        <p class="small dim" style="text-align:center;margin-top:8px">Script playback at real timing — text only, no video.</p>
        ${ctx.length ? `<details class="more"><summary>Story context (for the editor, not shown to viewers)</summary><div class="in small muted">${ctx.map(x => `<p><b>Ep ${x.episode}:</b> ${esc(x.summary)}</p>`).join('')}</div></details>` : ''}</section>
      <section><div class="tabs" id="stabs">${Object.entries(T).map(([k, v], i) => `<button data-k="${k}" class="${i ? '' : 'on'}">${v}</button>`).join('')}</div>
        <div class="panel" id="spanel">${tabs.why}</div>
        <div class="panel" style="margin-top:14px"><div class="row" style="justify-content:space-between"><h3>Editor decision</h3><span id="fbStatus">${ED_STATUS[ed.decision] ? chip(...ED_STATUS[ed.decision]) : chip('', 'No decision')}${ed.ts ? ` <span class="small dim mono">saved ${esc(ed.ts.replace('T', ' '))}</span>` : ''}</span></div>
          <div class="chips" id="fbReasons">${Object.entries(reasons).map(([k, v]) => `<span class="chip${ed.reasons.includes(k) ? ' on' : ''}" data-k="${k}">${esc(v)}</span>`).join('')}</div>
          <textarea id="fbNote" placeholder="Optional note" style="margin:10px 0">${esc(ed.note)}</textarea>
          <div class="btn-row"><button class="ok" onclick="sendFb('${c.candidate_id}','approve')">✓ Approve</button><button class="bad" onclick="sendFb('${c.candidate_id}','reject')">✗ Reject</button><button onclick="sendFb('${c.candidate_id}','neutral')">Save note</button>
          <span class="small dim">Decisions change the ranking by fixed, visible rules (Review &amp; Plan).</span></div></div></section></div>`;
  document.querySelectorAll('#fbReasons .chip').forEach(ch => ch.onclick = () => ch.classList.toggle('on'));
  document.querySelectorAll('#stabs button').forEach(b => b.onclick = () => {
    document.querySelectorAll('#stabs button').forEach(x => x.classList.toggle('on', x === b)); $('#spanel').innerHTML = tabs[b.dataset.k]; });
  // script playback: steps through the clip's own offsets in real time
  const els = [...document.querySelectorAll('#screen .pl')], R = c.runtime;
  let t = 0;
  const paint = () => {
    let cur = -1; els.forEach((el, i) => { if (+el.dataset.t <= t + 1e-6) cur = i; });
    els.forEach((el, i) => { el.classList.toggle('now', i === cur); el.classList.toggle('past', i < cur); });
    if (cur >= 0) { const sc = $('#screen'), el = els[cur]; sc.scrollTop = Math.max(0, el.offsetTop - sc.clientHeight / 2); }
    $('#pfill').style.width = `${Math.min(100, t / R * 100)}%`; $('#pclock').textContent = `${t.toFixed(1)} / ${R.toFixed(1)}s`;
  };
  const stop = () => { clearInterval(PLAY); PLAY = null; if ($('#pplay')) $('#pplay').textContent = '▶ Play'; };
  $('#pplay').onclick = () => {
    if (PLAY) return stop();
    if (t >= R) t = 0;
    $('#pplay').textContent = '❚❚ Pause';
    PLAY = setInterval(() => { t = Math.min(R, t + 0.1); paint(); if (t >= R) stop(); }, 100);
  };
  $('#prestart').onclick = () => { stop(); t = 0; paint(); };
  els.forEach(el => el.onclick = () => { t = +el.dataset.t; paint(); });
  paint();
}

/* ---------------------------------------------------------------- Compare */
async function vCompare() {
  if (CMP.length < 2) { $('#view').innerHTML = `<div class="eyebrow">Promo Studio</div><h1>Compare promos</h1><div class="empty">Pick 2–3 promos with “+ Compare” in Discover or the Studio.<br><br><a href="#/discover" style="color:var(--accent)">Go to Discover →</a></div>`; return; }
  const cs = await Promise.all(CMP.map(id => api(`/api/promo/${id}`).catch(() => null)));
  const L = cs.filter(Boolean);
  if (L.length !== CMP.length) { CMP = L.map(c => c.candidate_id); saveCmp(); }
  const best = k => Math.max(...L.map(c => k(c)));
  const row = (label, f, hi) => `<tr><td class="muted">${label}</td>${L.map(c => `<td class="${hi && hi(c) ? 'best' : ''}">${f(c)}</td>`).join('')}</tr>`;
  const sc = k => c => `<div class="bar ${k}"><i style="width:${pct(c.scores[k])}%"></i></div><span class="mono small">${pct(c.scores[k])}</span>`;
  $('#view').innerHTML = `<div class="eyebrow">Promo Studio</div><h1>Compare promos</h1><p class="lede">Side by side, measured by the same checks. The strongest value in each row is highlighted.</p>
    <div class="panel" style="overflow-x:auto"><table class="cmp"><tr><th></th>${L.map(c => `<th><div class="display" style="font-size:20px;color:var(--text)">${esc(c.title)}</div><div class="small dim">#${c.rank ?? '–'} · ${c.candidate_id}</div></th>`).join('')}</tr>
      ${row('Storyboard', c => storyboard(c, true))}
      ${row('Source', c => c.segments.map(s => `Ep ${s.episode} ${s.start_tc}–${s.end_tc}`).join('<br>'))}
      ${row('Format · length', c => `${esc(MODE_LABEL[c.mode])} · <span class="mono">${c.runtime.toFixed(1)}s</span>`)}
      ${row('Opening line', c => `<span class="display" style="font-size:17px">“${esc(c.hook_text)}”</span><div class="small dim">at ${(+c.hook_offset).toFixed(1)}s</div>`)}
      ${row('Ends on', c => esc(c.cliff_text))}
      ${row('Hook', sc('hook'), c => c.scores.hook === best(x => x.scores.hook))}
      ${row('Cliffhanger', sc('cliffhanger'), c => c.scores.cliffhanger === best(x => x.scores.cliffhanger))}
      ${row('Clarity', sc('clarity'), c => c.scores.clarity === best(x => x.scores.clarity))}
      ${row('Emotion', sc('emotion'), c => c.scores.emotion === best(x => x.scores.emotion))}
      ${row('First-time viewer', c => chip((VERDICT[c.zero_context?.verdict] || [''])[0], (VERDICT[c.zero_context?.verdict] || ['', c.zero_context?.verdict])[1]))}
      ${row('Spoiler', c => chip(SPOIL[c.spoiler.label] || '', c.spoiler.label), c => c.spoiler.level === Math.min(...L.map(x => x.spoiler.level)))}
      ${row('Main weakness', c => `<span class="small">${esc(c.explanation?.main_weakness || '—')}</span>`)}
      ${row('Final score', c => `<span class="mono" style="font-size:18px">${(c.final_score ?? 0).toFixed(3)}</span>`, c => (c.final_score ?? 0) === best(x => x.final_score ?? 0))}
      ${row('', c => `<div class="btn-row"><button class="primary" onclick="location.hash='#/promo/${c.candidate_id}'">Open in Studio</button><button class="ghost" onclick="toggleCmp('${c.candidate_id}');route()">Remove</button></div>`)}
    </table></div>`;
}

/* ---------------------------------------------------------------- Review Room & Campaign Plan */
async function vReview() {
  const [slate, fb, q] = await Promise.all([api('/api/promos?view=slate'), api('/api/feedback'), api('/api/quality')]);
  const last = {}; fb.entries.forEach(e => { last[e.candidate_id] = e; });
  const byId = Object.fromEntries(slate.items.map(c => [c.candidate_id, c]));
  const plan = slate.plan, st = id => (last[id]?.decision === 'approve' ? 'approved' : last[id]?.decision === 'reject' ? 'rejected' : 'pending');
  const counts = {approved: 0, rejected: 0, pending: 0}; plan.forEach(p => counts[st(p.candidate_id)]++);
  const viol = Object.values(q.report.hard_constraint_violations_in_final_list || {}).reduce((a, b) => a + b, 0);
  const reasons = STATUS?.reasons || {};
  const queue = plan.map(p => { const c = byId[p.candidate_id] || {}, s = st(p.candidate_id);
    return `<div class="rq ${s}"><div class="slotn">${p.slot}</div><div style="min-width:0">
      <a class="ttl" href="#/promo/${p.candidate_id}">${esc(p.title)}</a>
      <div class="hookline">“${esc(c.hook_text || '')}”</div>
      <div class="foot">${chip(SPOIL[p.spoiler] || '', 'spoiler: ' + p.spoiler)}${chip((VERDICT[c.zero_context?.verdict] || [''])[0], (VERDICT[c.zero_context?.verdict] || ['', c.zero_context?.verdict || '—'])[1])}<span class="mono small dim">${(+c.runtime || 0).toFixed(1)}s</span></div></div>
      <div class="act"><span class="badge ${s === 'approved' ? 'ok' : s === 'rejected' ? 'bad' : ''}">${s}</span>
        <button class="ok" onclick="sendFb('${p.candidate_id}','approve',[],'')">✓</button>
        <select onchange="if(this.value){sendFb('${p.candidate_id}','reject',[this.value],'')}" title="Reject with a reason"><option value="">✗ Reject…</option>${Object.entries(reasons).filter(([k]) => !k.startsWith('great') && k !== 'love_angle').map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select></div></div>`; }).join('');
  const maxL = 4;
  const timeline = plan.map(p => { const lv = SPOIL_LEVEL[p.spoiler] ?? 0;
    return `<div class="ps"><div class="dot ${SPOIL[p.spoiler] || ''}"></div><div><div class="small" style="color:var(--accent)">POST ${p.slot}</div><a href="#/promo/${p.candidate_id}" class="ttl">${esc(p.title)}</a>
      <div class="lvl"><i style="width:${Math.max(6, lv / maxL * 100)}%" class="${SPOIL[p.spoiler] || ''}"></i></div><div class="small dim">${esc(p.why)}</div></div></div>`; }).join('');
  $('#view').innerHTML = `<div class="eyebrow">Review &amp; Plan</div><h1>Review room &amp; campaign plan</h1>
    <p class="lede">Approve or reject the recommended slate, then post in this order: what the show is about first, twists later. Decisions apply to this project only and change its ranking by fixed, visible rules — the original recommendation stays visible for comparison.</p>
    <div class="kpi" style="margin-bottom:18px"><div><b>${plan.length}</b><span>promos in the slate</span></div><div><b style="color:var(--ok)">${counts.approved}</b><span>approved</span></div>
      <div><b style="color:var(--bad)">${counts.rejected}</b><span>rejected</span></div><div><b>${counts.pending}</b><span>awaiting review</span></div>
      <div><b style="color:${viol ? 'var(--bad)' : 'var(--ok)'}">${viol}</b><span>rule violations in final list</span></div></div>
    <div class="review"><section class="panel"><h3>Review queue · in posting order</h3>${queue || '<div class="dim">No slate yet.</div>'}</section>
      <section class="panel"><h3>Campaign plan${slate.decisions ? ' · after your decisions' : ''}</h3><div class="plan">${timeline}</div>
        ${slate.decisions ? `<div class="orig"><h3 style="margin-top:16px">Original recommendation · before decisions</h3>
          ${slate.original_plan.map(p => { const d = (slate.dropped || []).find(x => x.candidate_id === p.candidate_id);
            return `<div class="oi ${d ? 'gone' : ''}"><span class="mono">${p.slot}</span><div><a href="#/promo/${p.candidate_id}">${esc(p.title)}</a>
              <div class="small ${d ? '' : 'dim'}">${d ? 'Not in the slate now — ' + esc(d.why) : 'still in the slate'}</div></div></div>`; }).join('')}
          <p class="small dim">Same ranking rules; the only difference is your ${slate.decisions} decision${slate.decisions === 1 ? '' : 's'} for this project.</p></div>` : ''}
        <div class="btn-row" style="margin-top:14px"><a href="/api/export/csv"><button>⇩ CSV edit list</button></a><a href="/api/export/md"><button>⇩ Report</button></a><a href="/api/export/json"><button class="ghost">JSON</button></a></div></section></div>
    <details class="more"><summary>Decision history (${fb.entries.length})</summary><div class="in">${fb.entries.length ? `<table><tr><th>When</th><th>Promo</th><th>Decision</th><th>Reasons</th><th>Note</th></tr>${fb.entries.slice().reverse().map(e => `<tr><td class="mono small">${e.ts}</td><td><a class="mono" href="#/promo/${e.candidate_id}">${e.candidate_id}</a></td><td>${e.decision}</td><td class="small">${esc(e.reasons.join(', '))}</td><td class="small">${esc(e.note)}</td></tr>`).join('')}</table>
      <button class="bad" style="margin-top:10px" onclick="if(confirm('Clear this project\'s decisions? Its ranking returns to the original recommendation. Other projects are not affected.'))api('/api/feedback',{method:'DELETE'}).then(()=>route())">Clear this project's decisions</button>` : '<div class="dim small">No decisions yet.</div>'}</div></details>
    <details class="more"><summary>How decisions change the ranking</summary><div class="in">${fb.preferences.notes.map(n => `<div class="risk info">${esc(n)}</div>`).join('') || '<div class="dim small">No adjustments active.</div>'}
      <ul class="small muted"><li>A rejection tagged weak hook / no cliffhanger / confusing raises that score's weight by 0.03 (max 3 votes), then weights renormalise.</li>
      <li>Angle affinity = (approvals − rejections) / (votes + 2); ±0.08 × affinity for promos with that angle.</li><li>Two “spoils too much” flags switch to conservative spoiler mode.</li>
      <li>A rejected promo drops by 0.5; an approved one gains 0.05.</li></ul><table>${Object.entries(fb.preferences.weights).map(([k, v]) => `<tr><td>${k}</td><td class="mono">${v}</td></tr>`).join('')}</table></div></details>
    <details class="more"><summary>Run report — checks, rejected cuts, parse issues</summary><div class="in"><p class="small muted">${q.report.candidates.valid} of ${q.report.candidates.total} cuts passed validation · ${q.issues.length} parse warnings/errors · engine ${esc(engineName(q.manifest.engine))}.</p>
      ${(q.report.auto_warnings || []).map(w => `<div class="risk medium">${esc(w)}</div>`).join('')}<a href="#/quality" style="color:var(--accent)">Open the full run report →</a></div></details>`;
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

/* ---------------------------------------------------------------- boot + router */
async function openRun(id) { await api(`/api/open/${id}`, {method: 'POST'}); OVCACHE = null; DISC.brief = null; await boot(); location.hash = '#/discover'; }
async function boot() {
  STATUS = await api('/api/status');
  try {
    const o = await api('/api/overview');
    $('#seriesTitle').textContent = `${o.title} · ${o.episodes.length} episodes`;
    $('#seriesTitle').title = `run ${o.run_id}`;
    const eng = o.manifest.engine || 'rules';
    $('#engineBadge').textContent = engineName(eng); $('#engineBadge').className = 'engine' + (eng.startsWith('rules') ? '' : ' llm');
    $('#spoilerMode').value = o.spoiler_mode || 'balanced';
  } catch (e) { $('#seriesTitle').textContent = 'No project open'; }
  $('#sideFoot').innerHTML = STATUS.public_demo ? 'Public demo · read-only sample' : 'Private workspace';
  if (STATUS.public_demo) { $('#spoilerMode').disabled = true; $('#spoilerMode').title = 'Read-only in the public demo'; }
}
const NAV_OF = {promo: 'studio', compare: 'studio', overview: 'world', episode: 'world', brief: 'discover', quality: 'review', feedback: 'review', run: 'home'};
/* Public demo: every control that records a decision is disabled (the server refuses them too). */
function lockReadOnly() {
  if (!STATUS?.public_demo) return;
  document.querySelectorAll('#view [onclick*="sendFb"], #view [onchange*="sendFb"], #view [onclick*="/api/feedback"]').forEach(e => {
    e.disabled = true; e.title = 'Read-only public demo'; });
  const fb = $('#fbReasons');
  if (fb) {
    fb.style.pointerEvents = 'none'; fb.style.opacity = .5;
    if ($('#fbNote')) $('#fbNote').disabled = true;
    fb.closest('.panel').insertAdjacentHTML('beforeend', '<p class="small dim" style="margin-top:8px">Read-only public demo: editor decisions are switched off here.</p>');
  }
}
async function route() {
  const h = location.hash.replace(/^#\/?/, '') || 'home';
  const [r, a] = h.split('/');
  const nav = NAV_OF[r] || r;
  document.querySelectorAll('.side a').forEach(x => x.classList.toggle('on', x.dataset.r === nav));
  if (PLAY) { clearInterval(PLAY); PLAY = null; }
  $('#view').innerHTML = '<div class="loading">Loading…</div>';
  try {
    if (r === 'home' || r === 'run') await vHome();
    else if (r === 'discover') await vDiscover(a);
    else if (r === 'brief') await vDiscover('brief', decodeURIComponent(a || ''));
    else if (r === 'world' || r === 'episode') await vWorld(a);
    else if (r === 'overview') await vWorld();
    else if (r === 'promo') await vPromo(a);
    else if (r === 'studio') {
      const id = LASTPROMO || (await api('/api/promos?view=ranked&limit=1')).items[0]?.candidate_id;
      if (!id) throw new Error('No promos yet.'); location.replace('#/promo/' + id); return;
    }
    else if (r === 'review') await vReview();
    else if (r === 'compare') await vCompare();
    else if (r === 'quality') await vQuality();
    else if (r === 'feedback') await vFeedback();
    else await vHome();
    lockReadOnly();
    window.scrollTo(0, 0);
    renderTray();
  } catch (e) { $('#view').innerHTML = `<div class="empty">${esc(e.message)}<br><br><a href="#/home" style="color:var(--accent)">Go to Home to open or start a project →</a></div>`; }
}
$('#spoilerMode').onchange = async e => { await api('/api/spoiler_mode', {method: 'POST', body: JSON.stringify({spoiler_mode: e.target.value})}); OVCACHE = null; toast(`Re-ranked in ${e.target.value} spoiler mode`); route(); };
$('#exportBtn').onclick = () => $('.export').classList.toggle('open');
document.addEventListener('click', e => { if (!e.target.closest('.export')) $('.export').classList.remove('open'); });
window.addEventListener('hashchange', route);
boot().then(route);
