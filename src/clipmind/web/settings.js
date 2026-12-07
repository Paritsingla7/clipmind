// Settings page: generated entirely from GET /api/config (the annotated settings model in config.py).
// Nothing here knows about individual settings; new settings appear automatically.
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const REASON_LABEL = {'': 'no reason given', boring: 'boring', needs_context: 'needs context', bad_cut: 'bad cut',
                      bad_captions: 'bad captions', duplicate: 'duplicate'};

let S = null, byPath = {};          // schema from the server
let draft = {};                     // path -> edited value (not saved yet)
let resets = new Set();             // saved paths the user wants back on the env/default value
let errors = {};                    // path -> message from the last save
let showAdv = localStorage.getItem('clipmind.adv') === '1';

async function api(path, opt) {
  const r = await fetch(path, opt);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(typeof body.detail === 'string' ? body.detail : r.statusText); e.body = body; throw e; }
  return body;
}
const post = (path, data) => api(path, {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(data)});

async function load(keepDraft = false) {
  S = await api('/api/config');
  byPath = Object.fromEntries(S.fields.map(f => [f.path, f]));
  if (!keepDraft) { draft = {}; resets = new Set(); errors = {}; }
  $('#file').textContent = S.file;
  $('#notice').innerHTML = S.problem ? `<div class="notice">${esc(S.problem)}</div>` : '';
  render();
}

// ---------------------------------------------------------------- values
const baseOf = f => resets.has(f.path) ? f.env : f.value;          // what the field holds without the draft
const valueOf = f => f.path in draft ? draft[f.path] : baseOf(f);
const changed = f => f.path in draft || resets.has(f.path);

function setValue(path, v, partner = true) {
  const f = byPath[path];
  if (same(v, baseOf(f))) delete draft[path]; else draft[path] = v;
  delete errors[path];
  if (partner && f.complement && typeof v === 'number' && !Number.isNaN(v)) {
    setValue(f.complement, Math.round((1 - v) * 1000) / 1000, false);
    redrawField(f.complement);
  }
  markField(path);
  updateBar();
}

function parse(f, raw) {
  if (f.type === 'int' || f.type === 'float') {
    if (raw === '' || raw === null) return raw;
    const n = Number(raw);
    return Number.isNaN(n) ? raw : n;              // left as text, the server says what's wrong
  }
  return raw;
}

// ---------------------------------------------------------------- rendering
function visible(f, q) {
  if (errors[f.path] || changed(f)) return true;
  if (q) return (f.label + ' ' + f.help + ' ' + f.path).toLowerCase().includes(q);
  return showAdv || !f.advanced;
}

function render() {
  const q = $('#q').value.trim().toLowerCase();
  $('#adv').checked = showAdv;
  let html = '', nav = '';
  for (const [g, title] of Object.entries(S.groups)) {
    const fields = S.fields.filter(f => f.group === g && visible(f, q));
    if (!fields.length) continue;
    const n = S.fields.filter(f => f.group === g && changed(f)).length;
    const hidden = showAdv || q ? 0 : S.fields.filter(f => f.group === g && f.advanced && !visible(f, q)).length;
    nav += `<a href="#g-${g}" data-g="${g}">${esc(title)}${n ? `<i>${n} changed</i>` : ''}</a>`;
    html += `<div class="group" id="g-${g}"><h2>${esc(title)}</h2><div class="gdesc">${esc(S.group_help[g] || '')}
      ${hidden ? ` · <a href="#" data-showadv>${hidden} advanced hidden</a>` : ''}</div>
      ${fields.map(fieldHtml).join('')}</div>`;
  }
  $('#groups').innerHTML = nav;
  $('#form').innerHTML = html || '<div class="empty">No setting matches your search.</div>';
  for (const [g, draw] of Object.entries(EXTRAS)) { const el = document.querySelector(`#g-${g} .gdesc`); if (el) draw(el); }
  updateBar();
  spy();
}

function fieldHtml(f) {
  const wide = ['text', 'map'].includes(f.type);
  const cls = ['field', wide ? 'wide' : '', changed(f) ? 'changed' : '', errors[f.path] ? 'bad' : ''].join(' ');
  return `<div class="${cls}" data-path="${esc(f.path)}">${fieldInner(f)}</div>`;
}

function fieldInner(f) {
  const badges = [
    f.secret ? '' : f.path in draft ? '<span class="src saved">edited</span>' :
      resets.has(f.path) ? '<span class="src">will reset</span>' :
      f.source === 'saved' ? '<span class="src saved">saved</span>' : f.source === 'env' ? '<span class="src env">env</span>' : '',
    f.restart ? '<span class="src restart">restart needed</span>' : '',
    f.advanced ? '<span class="src adv">advanced</span>' : '',
  ].join('');
  let meta = '';
  if (!f.secret && !f.readonly) {
    const bits = [];
    if (!['text', 'map'].includes(f.type) && !same(valueOf(f), f.default)) bits.push(`default: <code>${esc(show(f, f.default))}</code>`);
    if (f.source === 'env' && !same(f.env, f.default)) bits.push('set in your environment / .env');
    if (f.path in draft) bits.push('<button data-undo>undo</button>');
    if (f.source === 'saved' && !resets.has(f.path)) bits.push(`<button data-reset title="Remove the saved value">reset to ${f.env === f.default ? 'default' : 'env value'}</button>`);
    if (resets.has(f.path)) bits.push('<button data-unreset>keep saved value</button>');
    if (['text', 'map'].includes(f.type) && !same(valueOf(f), f.default)) bits.push('<button data-default>restore built-in default</button>');
    meta = bits.length ? `<div class="meta">${bits.join(' · ')}</div>` : '';
  }
  return `<div class="name">${esc(f.label)} ${badges}</div>
    <div class="help">${esc(f.help)}</div>${f.note ? `<div class="fnote">${esc(f.note)}</div>` : ''}${meta}
    <div class="ctl">${control(f)}</div>
    ${errors[f.path] ? `<div class="ferr">${esc(errors[f.path])}</div>` : ''}`;
}

function show(f, v) {
  if (f.type === 'bool') return v ? 'on' : 'off';
  if (Array.isArray(v)) return v.map(x => REASON_LABEL[x] ?? x).join(', ');
  return `${v}${f.unit ? ' ' + f.unit : ''}`;
}

function control(f) {
  const v = valueOf(f), dis = f.readonly ? 'disabled' : '';
  if (f.secret) return secretControl(f);
  switch (f.type) {
    case 'bool':
      return `<label class="switch"><input type="checkbox" data-in ${v ? 'checked' : ''} ${dis}> ${v ? 'On' : 'Off'}</label>`;
    case 'choice':
      return `<select data-in ${dis}>${f.choices.map((c, i) => `<option value="${i}" ${same(c, v) ? 'selected' : ''}>${esc(c === '' ? '(none)' : c)}${f.unit && c !== '' ? ' ' + esc(f.unit) : ''}</option>`).join('')}</select>`;
    case 'int': case 'float': {
      const step = f.step ?? (f.type === 'int' ? 1 : 'any');
      return `<div class="unit"><input type="number" data-in value="${esc(v)}" step="${step}"
        ${f.min !== undefined ? `min="${f.min}"` : ''} ${f.max !== undefined ? `max="${f.max}"` : ''} ${dis}>
        ${f.unit || f.min !== undefined ? `<span>${esc(f.unit)}${f.min !== undefined && f.max !== undefined ? ` (${f.min}–${f.max})` : ''}</span>` : ''}</div>`;
    }
    case 'color':
      return `<div class="color"><input type="color" data-in value="${esc(v)}" ${dis}><input type="text" data-in value="${esc(v)}" maxlength="7" ${dis}></div>`;
    case 'text':
      return `<textarea data-in spellcheck="false" ${dis}>${esc(v)}</textarea>`;
    case 'map':
      return `<div class="map">${Object.entries(v || {}).map(([k, x]) => kvRow(k, x)).join('')}${kvRow('', '')}
        <div class="help">Left: channel name as YouTube shows it. Right: the name to use in titles. Clear a row to remove it.</div></div>`;
    case 'list':
      return `<div class="checks">${(f.choices || []).map(c => `<label><input type="checkbox" data-in value="${esc(c)}" ${v.includes(c) ? 'checked' : ''} ${dis}> ${esc(REASON_LABEL[c] ?? c)}</label>`).join('')}</div>`;
    default:
      return `<input type="text" data-in value="${esc(v)}" ${dis}>`;
  }
}

const kvRow = (k, v) => `<div class="kv"><input type="text" data-k value="${esc(k)}" placeholder="channel name"><span>→</span>
  <input type="text" data-v value="${esc(v)}" placeholder="name in titles"><button data-rm title="remove">✕</button></div>`;

function secretControl(f) {
  const state = f.set ? '<b class="ok">✓ set</b>' : '<b class="no">✗ not set</b>';
  if (f.locked) return `<div class="secret"><div class="state">${state} · from an environment variable, which wins over
    any file. Change it where that variable is set.</div><div class="row"><button data-test>Test key</button></div><div class="res"></div></div>`;
  return `<div class="secret"><div class="state">${state} · stored in <code>${esc(f.where)}</code></div>
    <div class="row"><input type="password" data-secret placeholder="${f.set ? 'paste a new key to replace it' : 'paste your key'}" autocomplete="off">
    <button data-savekey class="primary">Save key</button></div>
    <div class="row"><button data-test>Test ${f.set ? 'key' : ''}</button>${f.set ? '<button data-clearkey>Remove key</button>' : ''}</div>
    <div class="res"></div></div>`;
}

function rowOf(path) { return document.querySelector(`.field[data-path="${CSS.escape(path)}"]`); }

function redrawField(path) {
  const el = rowOf(path);
  if (el) { el.outerHTML = fieldHtml(byPath[path]); }
}

function markField(path) {
  const el = rowOf(path), f = byPath[path];
  if (!el) return;
  el.classList.toggle('changed', changed(f));
  el.classList.toggle('bad', !!errors[path]);
  const fe = el.querySelector('.ferr'); if (fe && !errors[path]) fe.remove();
}

function updateBar() {
  const n = Object.keys(draft).length + resets.size;
  $('#bar').hidden = n === 0 && !Object.keys(errors).length;
  $('#dirty').textContent = n ? `${n} unsaved change${n > 1 ? 's' : ''}` : '';
  $('#save').disabled = n === 0;
  for (const a of document.querySelectorAll('#groups a')) {
    const g = a.dataset.g, c = S.fields.filter(f => f.group === g && changed(f)).length;
    const i = a.querySelector('i');
    if (c) { if (i) i.textContent = `${c} changed`; else a.insertAdjacentHTML('beforeend', `<i>${c} changed</i>`); }
    else if (i) i.remove();
  }
}

// ---------------------------------------------------------------- events
function readControl(f, el, target) {
  switch (f.type) {
    case 'bool': return target.checked;
    case 'choice': return f.choices[Number(target.value)];
    case 'list': return f.choices.filter(c => el.querySelector(`input[value="${CSS.escape(c)}"]`).checked);
    case 'map': {
      const out = {};
      for (const kv of el.querySelectorAll('.kv')) {
        const k = kv.querySelector('[data-k]').value.trim(), v = kv.querySelector('[data-v]').value.trim();
        if (k) out[k] = v || k;
      }
      return out;
    }
    case 'color': {
      for (const inp of el.querySelectorAll('[data-in]')) if (inp !== target) inp.value = target.value;
      return target.value.toUpperCase();
    }
    default: return parse(f, target.value);
  }
}

$('#form').addEventListener('input', e => {
  const el = e.target.closest('.field'); if (!el) return;
  const f = byPath[el.dataset.path];
  if (e.target.matches('[data-in],[data-k],[data-v]')) {
    setValue(f.path, readControl(f, el, e.target));
    if (f.type === 'bool') el.querySelector('.switch').lastChild.textContent = e.target.checked ? ' On' : ' Off';
    if (f.type === 'map' && e.target.matches('[data-k]') && !e.target.closest('.kv').nextElementSibling?.matches('.kv'))
      e.target.closest('.kv').insertAdjacentHTML('afterend', kvRow('', ''));   // always one empty row to add to
  }
});

$('#form').addEventListener('click', async e => {
  if (e.target.matches('[data-showadv]')) { e.preventDefault(); showAdv = true; localStorage.setItem('clipmind.adv', '1'); render(); return; }
  const el = e.target.closest('.field'); if (!el) return;
  const f = byPath[el.dataset.path];
  const b = e.target.closest('button'); if (!b) return;
  if (b.matches('[data-undo]')) { delete draft[f.path]; delete errors[f.path]; redrawField(f.path); updateBar(); }
  else if (b.matches('[data-reset]')) { delete draft[f.path]; resets.add(f.path); redrawField(f.path); updateBar(); }
  else if (b.matches('[data-unreset]')) { resets.delete(f.path); redrawField(f.path); updateBar(); }
  else if (b.matches('[data-default]')) { setValue(f.path, structuredClone(f.default)); redrawField(f.path); }
  else if (b.matches('[data-rm]')) { b.closest('.kv').remove(); setValue(f.path, readControl(f, el, null)); }
  else if (b.matches('[data-savekey],[data-clearkey]')) {
    const res = el.querySelector('.res'), clear = b.matches('[data-clearkey]');
    const value = clear ? '' : el.querySelector('[data-secret]').value.trim();
    if (!clear && !value) { res.className = 'res no'; res.textContent = 'paste a key first'; return; }
    if (clear && !confirmClear(f)) return;
    try { const r = await post(`/api/config/secret/${f.path}`, {value}); await load(true); toast(`${f.label}: ${r.message}`); }
    catch (err) { res.className = 'res no'; res.textContent = err.message; }
  } else if (b.matches('[data-test]')) {
    const res = el.querySelector('.res'), inp = el.querySelector('[data-secret]');
    res.className = 'res'; res.textContent = 'testing…'; b.disabled = true;
    try { const r = await post(`/api/config/secret/${f.path}/test`, {value: inp ? inp.value.trim() : ''});
          res.className = 'res ' + (r.ok ? 'ok' : 'no'); res.textContent = (inp && inp.value.trim() ? 'pasted key: ' : '') + r.message; }
    catch (err) { res.className = 'res no'; res.textContent = err.message; }
    b.disabled = false;
  }
});

// a page-level confirm is a blocking dialog; ask inline instead: first click arms, second click removes
function confirmClear(f) {
  const b = rowOf(f.path).querySelector('[data-clearkey]');
  if (b.dataset.armed) return true;
  b.dataset.armed = '1'; b.textContent = 'Click again to remove'; setTimeout(() => { if (b.isConnected) { delete b.dataset.armed; b.textContent = 'Remove key'; } }, 4000);
  return false;
}

$('#save').onclick = async () => {
  $('#save').disabled = true; $('#barerr').textContent = '';
  try {
    const r = await post('/api/config', {changes: draft, reset: [...resets]});
    await load();
    const restart = r.restart.map(p => byPath[p]?.label || p);
    toast(r.changed.length ? `Saved ${r.changed.length} setting${r.changed.length > 1 ? 's' : ''}. New jobs will use them.` +
          (restart.length ? ` Restart the app to apply: ${restart.join(', ')}.` : '') : 'Saved. Nothing changed.', restart.length > 0);
  } catch (err) {
    errors = err.body?.detail?.errors || {};
    const n = Object.keys(errors).length;
    $('#barerr').textContent = n ? `Not saved: fix ${n} setting${n > 1 ? 's' : ''} marked in red.` : `Not saved: ${err.message}`;
    render();
    const first = document.querySelector('.field.bad'); if (first) first.scrollIntoView({behavior: 'smooth', block: 'center'});
  }
  $('#save').disabled = false;
};
$('#discard').onclick = () => { draft = {}; resets = new Set(); errors = {}; $('#barerr').textContent = ''; render(); };
$('#q').addEventListener('input', render);
$('#adv').onchange = e => { showAdv = e.target.checked; localStorage.setItem('clipmind.adv', showAdv ? '1' : '0'); render(); };
window.addEventListener('beforeunload', e => { if (Object.keys(draft).length || resets.size) { e.preventDefault(); e.returnValue = ''; } });

// ---------------------------------------------------------------- live panels under a group's description
// (things that are not settings: connecting an account)
const EXTRAS = {posting: drawPosting};

async function drawPosting(after) {
  const box = document.createElement('div');
  box.className = 'connect';
  after.after(box);
  let st;
  try { st = await api('/api/posting'); } catch (e) { box.textContent = `Could not read the posting status: ${e.message}`; return; }
  const yt = st.platforms.youtube;
  if (yt.connected) {
    box.innerHTML = `<b>YouTube:</b> connected to <b>${esc(yt.account)}</b>
      · ${yt.queued} queued, ${yt.posted_24h}/${st.per_day} posted in the last 24 h${yt.failed ? `, ${yt.failed} failed` : ''}
      ${yt.enabled ? '' : ' · <span class="err">posting is off (turn on "Post to YouTube")</span>'}
      ${yt.last_error ? `<div class="err">${esc(yt.last_error)}</div>` : ''}
      <button type="button" id="yt-stats">Check stats now</button> <button type="button" id="yt-off">Disconnect</button>`;
    box.querySelector('#yt-stats').onclick = async () => {
      try { const r = await post('/api/posting/refresh', {}); toast(`Stats read for ${r.updated} posted clip${r.updated === 1 ? '' : 's'}`); }
      catch (e) { toast(e.message, true); }
    };
    box.querySelector('#yt-off').onclick = async () => {
      await post('/api/youtube/disconnect', {}); toast('YouTube disconnected'); box.remove(); drawPosting(after);
    };
  } else if (yt.client_set) {
    box.innerHTML = `<b>YouTube:</b> not connected. <a class="btn" href="/api/youtube/connect">Connect YouTube</a>
      <span class="hint">Google asks you to pick the channel and allow uploads, then sends you back here.</span>`;
  } else {
    box.innerHTML = `<b>YouTube:</b> add your Google client ID and secret below, save, then connect.
      <a href="https://github.com/Paritsingla7/clipmind#posting-to-youtube" target="_blank" rel="noopener">How to get them (5 minutes, free)</a>`;
  }
  const ig = st.platforms.instagram, line = document.createElement('div');
  line.innerHTML = ig.connected
    ? `<b>Instagram:</b> ${esc(ig.account)} · ${ig.queued} queued, ${ig.posted_24h}/${st.per_day} posted in the last 24 h${ig.failed ? `, ${ig.failed} failed` : ''}
       ${ig.enabled ? '' : ' · <span class="err">posting is off (turn on "Post to Instagram")</span>'}
       ${ig.last_error ? `<div class="err">${esc(ig.last_error)}</div>` : ''}`
    : `<b>Instagram:</b> add your account ID and access token below (<b>Test key</b> checks them).
       <a href="https://github.com/Paritsingla7/clipmind#posting-to-instagram" target="_blank" rel="noopener">How to get them</a>`;
  box.append(line);
}

// the Google sign-in comes back here with its result
{
  const q = new URLSearchParams(location.search);
  if (q.get('posting_ok') || q.get('posting_error')) {
    setTimeout(() => toast(q.get('posting_ok') || q.get('posting_error'), !q.get('posting_ok')), 300);
    history.replaceState(null, '', location.pathname + location.hash);
  }
}

function toast(msg, warn = false) {
  const t = $('#toast'); t.textContent = msg; t.className = warn ? 'warn' : ''; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => { t.hidden = true; }, warn ? 9000 : 4000);
}

// highlight the group in view
let observer;
function spy() {
  observer?.disconnect();
  observer = new IntersectionObserver(es => {
    for (const e of es) if (e.isIntersecting) {
      const g = e.target.id.slice(2);
      document.querySelectorAll('#groups a').forEach(a => a.classList.toggle('on', a.dataset.g === g));
    }
  }, {rootMargin: '-10% 0px -80% 0px'});
  document.querySelectorAll('.group').forEach(g => observer.observe(g));
}

// a link like /settings#g-ai opens that section (the page is drawn after loading, so scroll once it is)
load().then(() => { const el = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1))); if (el) el.scrollIntoView(); }).catch(err => { $('#form').innerHTML = `<div class="empty err">Could not load settings: ${esc(err.message)}</div>`; });
