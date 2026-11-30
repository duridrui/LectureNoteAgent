'use strict';
// 화면은 보여 주기만 한다. 입력 검사·파일 읽기·키 저장은 모두 파이썬(gui_api.Api)이 한다.
// 저장된 API 키는 파이썬이 돌려보내지 않으므로 여기서는 '설정됨' 여부와 가린 값만 다룬다.

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const TIER = {paid: '유료', free: '무료', loc: '로컬'};
const MODEL_NOTE = {
  claude: '키 필요 · 쓴 만큼 비용이 나가요',
  groq: '키 필요 · 무료 한도 안에서',
  ollama: '키 없음 · 내 PC에서만 돌아가요 (인터넷 불필요)',
};
const NEEDS_KEY = {claude: 'claude', groq: 'groq', ollama: null};

let api = null;
// ① 넣기 상태
const S = {audio: null, pdf: null, titleTouched: false, stt: 'local', model: '', meta: [], keys: {}, check: null, root: ''};
// 화면 상태
// fromRun: 지금 보는 노트가 방금 돌린 진행에서 왔는가(넣기에서 예전 노트를 열면 ② 진행에 ✓를 붙이지 않는다)
const UI = {screen: 'input', running: false, hasRun: false, hasResult: false, fromRun: false};
const DESIGN = {w: 1200, h: 675}; // 화면 시안의 창 크기

window.addEventListener('pywebviewready', init);
window.addEventListener('resize', fitScale);
fitScale();

// 큰 창에서는 화면 전체를 키운다(배율 100%인 2560×1440 모니터에서도 글자가 작지 않게).
// 시안 크기(1200×675)를 기준으로 창이 큰 만큼 1~1.75배. 키운 뒤 남는 폭은 노트·PDF 칸이 나눠 쓴다.
function fitScale() {
  const z = Math.max(1, Math.min(1.75, innerWidth / DESIGN.w, innerHeight / DESIGN.h));
  const win = document.getElementById('app');
  if (!win) return;
  win.style.zoom = z;
  win.style.width = `${innerWidth / z}px`;
  win.style.height = `${innerHeight / z}px`;
}

async function init() {
  api = window.pywebview.api;
  const st = await api.state();
  S.keys = st.keys; S.stt = st.stt; S.meta = st.models; S.root = st.root;
  if (hasKey(st.default_model)) S.model = st.default_model;
  $('#ollama-url').textContent = st.ollama_url;
  $('#settings-file').textContent = st.settings_file;
  bind();
  renderModels(); renderStt(); refresh();
}

const label = id => (S.meta.find(m => m.id === id) || {label: id}).label;

function hasKey(model) {
  const k = NEEDS_KEY[model];
  return k === null || (k !== undefined && S.keys[k] && S.keys[k].set);
}

function bind() {
  $('#audio-pick').onclick = () => pick('audio');
  $('#pdf-pick').onclick = () => pick('pdf');
  $('#audio-clear').onclick = () => { S.audio = null; renderFile('audio'); refresh(); };
  $('#pdf-clear').onclick = () => { S.pdf = null; renderFile('pdf'); refresh(); };
  $('#title').addEventListener('input', () => { S.titleTouched = true; refresh(); });
  $$('#stt-seg button').forEach(b => b.onclick = () => { S.stt = b.dataset.stt; renderStt(); refresh(); });
  $('#open-settings').onclick = openDrawer;
  $('#close-settings').onclick = closeDrawer;
  $('#dim').onclick = closeDrawer;
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#drawer').hidden) closeDrawer(); });
  $$('.step').forEach(b => b.onclick = () => show(b.dataset.go));
  $$('.key-row').forEach(row => {
    $('.key-change', row).onclick = () => editKey(row, true);
    $('.key-save', row).onclick = () => saveKey(row);
    $('.key-input', row).addEventListener('keydown', e => { if (e.key === 'Enter') saveKey(row); });
  });
}

// ── 화면 전환 ──────────────────────────────────────────────
const ORDER = ['input', 'run', 'result'];
function show(screen) {
  UI.screen = screen;
  ORDER.forEach((name, i) => {
    const el = $('#s-' + name);
    if (el) el.hidden = name !== screen;
    const step = $('#step-' + (i + 1));
    const cur = ORDER.indexOf(screen);
    const done = i < cur && (i !== 1 || UI.fromRun);
    step.classList.toggle('on', i === cur);
    step.classList.toggle('done', done);
    $('i', step).textContent = done ? '✓' : String(i + 1);
  });
  $('#step-1').disabled = UI.running;
  $('#step-2').disabled = !UI.hasRun;
  $('#step-3').disabled = !UI.hasResult || UI.running;
  renderStatus();
}

// ── ① 넣기 ────────────────────────────────────────────────
async function pick(kind) {
  const r = await api.pick_file(kind);
  if (r.cancelled) return;
  S[kind] = r;
  if (kind === 'audio' && r.ok && !S.titleTouched) {
    $('#title').value = r.name.replace(/\.[^.]+$/, '').slice(0, 80);
  }
  renderFile(kind);
  refresh();
}

function renderFile(kind) {
  const f = S[kind];
  const card = $(`#${kind}-card`);
  card.classList.toggle('empty', !f);
  card.classList.toggle('bad', !!f && !f.ok);
  $(`#${kind}-pick`).textContent = f ? '바꾸기' : '고르기';
  $(`#${kind}-clear`).hidden = !f;
  const name = $(`#${kind}-name`), info = $(`#${kind}-info`);
  info.className = 'fm';
  if (!f) {
    name.textContent = kind === 'audio' ? '녹음 파일을 고르세요' : '강의 PDF를 고르세요';
    info.textContent = kind === 'audio' ? '이미 있는 파일 (앱에서 녹음하지 않아요)' : 'PDF가 없으면 쪽수 대조 없이 노트를 만들어요';
    return;
  }
  name.textContent = f.name;
  if (!f.ok) { info.textContent = f.error; info.classList.add('err'); return; }
  if (kind === 'audio') info.textContent = `${f.info} · 이미 있는 파일 (앱에서 녹음하지 않아요)`;
  else if (f.warn) { info.textContent = `${f.info} · ${f.warn}`; info.classList.add('warn'); }
  else info.textContent = f.info;
}

function renderStt() {
  $$('#stt-seg button').forEach(b => b.classList.toggle('sel', b.dataset.stt === S.stt));
}

function renderModels() {
  $('#model-list').innerHTML = S.meta.map(m => {
    const sel = S.model === m.id, ok = hasKey(m.id);
    return `<button class="mc${sel ? ' sel' : ''}${ok ? '' : ' nokey'}" data-model="${m.id}" role="radio" aria-checked="${sel}">
      <div class="rb"></div><div style="flex:1"><div style="display:flex;gap:8px;align-items:center"><b>${esc(m.label)}</b><span class="chip ${m.tier}">${TIER[m.tier]}</span></div>
      <p>${MODEL_NOTE[m.id] || ''}${ok ? '' : ' · <span class="need">설정에서 키 넣기</span>'}</p></div></button>`;
  }).join('');
  $$('#model-list .mc').forEach(b => b.onclick = () => {
    const id = b.dataset.model;
    if (!hasKey(id)) { openDrawer(); return; }
    S.model = id;
    renderModels(); refresh();
  });
}

function params() {
  return {
    title: $('#title').value,
    audio: S.audio && S.audio.ok ? S.audio.path : '',
    pdf: S.pdf && S.pdf.ok ? S.pdf.path : '',
    stt: S.stt,
    model: S.model,
  };
}

let checkSeq = 0;
async function refresh() {
  const seq = ++checkSeq;
  const c = await api.check(params());
  if (seq !== checkSeq) return; // 더 새로운 검사가 있으면 버린다
  S.check = c;
  $('#start').disabled = !c.ok || UI.running;
  $('#why').textContent = c.problems[0] || '';
  const meta = S.meta.find(m => m.id === S.model);
  const parts = [meta ? `모델 ${meta.label}` : '모델을 고르세요', `받아쓰기 ${S.stt === 'groq' ? '인터넷(Groq)' : '내 PC'}`];
  if (c.has_transcript) parts.push('전사.txt 있음 — 받아쓰기 건너뜀');
  $('#go-summary').textContent = parts.join(' · ');
  const notes = [];
  if (c.has_transcript) notes.push('강의 폴더에 전사.txt가 있어 녹음 없이도 만들 수 있어요.');
  if (c.has_note) notes.push('이 모델로 만든 노트가 이미 있어요(다시 만들면 덮어쓸지 물어봐요).');
  else if (c.existing.length) notes.push(`이 강의는 ${c.existing.map(label).join(', ')}(으)로 만든 노트가 있어요.`);
  $('#title-note').textContent = notes.join(' ');
  renderStatus();
}

// ── 상태줄 ────────────────────────────────────────────────
function renderStatus() {
  $('#sb-folder').textContent = (S.check && S.check.folder) || S.root;
  const right = $('#sb-right');
  const anyKey = Object.values(S.keys).some(k => k.set);
  right.className = '';
  if (S.model && !hasKey(S.model)) { right.textContent = '키 없음 — 설정에서 넣기'; right.className = 'warn'; }
  else if (NEEDS_KEY[S.model] || anyKey) right.textContent = '키 설정됨 ✓';
  else right.textContent = '';
}

// ── 설정 서랍 ──────────────────────────────────────────────
async function openDrawer() {
  $('#dim').hidden = false; $('#drawer').hidden = false;
  $('#drawer-folder').textContent = (S.check && S.check.folder) || S.root;
  $$('.key-row').forEach(row => { $('.msg', row).textContent = ''; renderKey(row); });
  const chip = $('#ollama-chip');
  chip.className = 'chip'; chip.textContent = '확인 중';
  const o = await api.ollama_status();
  chip.className = 'chip ' + (o.ok ? 'ok' : 'warn');
  chip.textContent = o.ok ? '연결됨' : '꺼져 있음';
}

function closeDrawer() {
  $('#dim').hidden = true; $('#drawer').hidden = true;
  $$('.key-input').forEach(i => { i.value = ''; });
}

function renderKey(row) {
  const k = S.keys[row.dataset.provider] || {set: false};
  $('.key-masked', row).textContent = k.masked || '';
  const chip = $('.key-chip', row);
  chip.textContent = k.from_env ? '환경 변수' : '저장됨';
  editKey(row, !k.set);
}

function editKey(row, editing) {
  $('.key-show', row).hidden = editing;
  $('.key-edit', row).hidden = !editing;
  if (editing && !$('#drawer').hidden) $('.key-input', row).focus();
}

async function saveKey(row) {
  const input = $('.key-input', row);
  const value = input.value;
  input.value = ''; // 입력한 키를 화면에 남기지 않는다
  const msg = $('.msg', row);
  const r = await api.save_key(row.dataset.provider, value);
  if (!r.ok) { msg.className = 'msg err'; msg.textContent = r.error; return; }
  S.keys = r.keys;
  msg.className = 'msg ok'; msg.textContent = '저장했어요.';
  renderKey(row); renderModels(); refresh();
}
