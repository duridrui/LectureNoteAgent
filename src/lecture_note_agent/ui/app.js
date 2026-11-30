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
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    if (!$('#ask').hidden) answerAsk(false);
    else if (!$('#drawer').hidden) closeDrawer();
  });
  $$('.step').forEach(b => b.onclick = () => show(b.dataset.go));
  $('#start').onclick = startRun;
  $('#stop').onclick = stopRun;
  $('#ask-yes').onclick = () => answerAsk(true);
  $('#ask-no').onclick = () => answerAsk(false);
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

// ── ② 진행 ────────────────────────────────────────────────
// 도구 이름 → 화면에 보일 말과 그림의 묶음(받아쓰기·PDF·파일·노트 쓰기)
const ICON = {
  stt: '<path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM6 11a6 6 0 0 0 12 0M12 17v4"/>',
  pdf: '<path d="M6 3h8l4 4v14H6zM14 3v4h4M9 13h6M9 17h6"/>',
  file: '<path d="M3 7h6l2 2h10v10H3z"/>',
  note: '<path d="M4 20l1-4L16 5l3 3L8 19zM14 7l3 3"/>',
};
const GROUPS = {stt: '받아쓰기', pdf: 'PDF 읽기', file: '파일', note: '노트 쓰기'};
const TOOLS = {
  list_directory: {g: 'file', chip: '파일 보기', name: () => '강의 폴더를 살펴봄'},
  read_text_file: {g: 'file', chip: '파일 읽기', name: a => `${a.path || '파일'}을 읽음`},
  transcribe_audio: {g: 'stt', chip: '받아쓰기', name: () => '녹음을 글로 옮김'},
  transcript_sections: {g: 'stt', chip: '받아쓰기', name: () => '전사.txt를 구간으로 나눔'},
  read_pdf: {g: 'pdf', chip: 'PDF 읽기', name: a => (a.pages && a.pages.length ? `강의 PDF ${a.pages.map(p => 'p.' + p).join(', ')}를 읽음` : '강의 PDF 쪽 목록을 훑음')},
  note_section: {g: 'note', chip: '노트 쓰기', name: a => `구간 ${a.section ?? ''} 노트를 씀`},
  merge_notes: {g: 'note', chip: '노트 쓰기', name: () => '구간 노트를 합쳐 노트 파일로 저장'},
  save_questions: {g: 'note', chip: '노트 쓰기', name: () => '예상 문제를 파일로 저장'},
};
const STATUS = {done: '다 만들었어요', incomplete: '다 만들지 못했어요', limit: '도구 호출 상한에서 멈췄어요', cancelled: '중지했어요', failed: '멈췄어요'};

let R = null;
const mmss = sec => { const s = Math.max(0, Math.round(sec)); return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`; };
const args = d => { try { return JSON.parse(d); } catch (_) { return {}; } };
const firstLine = t => String(t || '').split('\n').find(l => l.trim()) || '';

async function startRun() {
  const p = params();
  $('#start').disabled = true;
  const r = await api.start(p);
  if (!r.ok) {
    // 입력 검사가 끝난 뒤에 이유를 적는다(검사가 나중에 끝나며 이유를 지우지 않게) — 예: Ollama가 꺼져 있음
    await refresh();
    $('#why').textContent = r.error;
    return;
  }
  R = {title: p.title, model: p.model, label: label(p.model), next: 0, steps: [], tools: [], groups: {},
       progress: null, ask: null, thinking: false, done: null, started: Date.now(), now: 0, end: null};
  UI.running = true; UI.hasRun = true; UI.hasResult = false; UI.fromRun = true;
  $('#stop').hidden = false; $('#stop').disabled = false; $('#stop').textContent = '중지';
  $('#run-hint').hidden = false; $('#run-end').hidden = true;
  show('run');
  R.timer = setInterval(() => { R.now = (Date.now() - R.started) / 1000; renderClock(); }, 1000);
  renderRun();
  pollLoop();
}

async function pollLoop() {
  let r;
  try { r = await api.poll(R.next); } catch (_) { setTimeout(pollLoop, 1000); return; }
  R.next = r.next;
  r.events.forEach(onEvent);
  if (r.progress) R.progress = r.progress;
  showAsk(r.ask);
  renderRun();
  if (R.done) finishRun(); else setTimeout(pollLoop, 300);
}

function lastRunning(tool) {
  for (let i = R.steps.length - 1; i >= 0; i--) if (R.steps[i].tool === tool && R.steps[i].state === 'run') return R.steps[i];
  return null;
}

function onEvent(e) {
  const info = TOOLS[e.tool] || {g: 'file', chip: e.tool, name: () => e.tool};
  if (e.kind === 'job_start') {
    R.groups = {stt: 'wait', file: 'wait', note: 'wait', pdf: e.tools.includes('read_pdf') ? 'wait' : 'off'};
    R.steps.push({kind: 'sep', text: `${e.label} · PDF: ${e.pdf || '없음'}`});
  } else if (e.kind === 'thinking') {
    R.thinking = true;
  } else if (e.kind === 'say') {
    R.thinking = false;
    R.steps.push({kind: 'say', state: 'done', name: '에이전트 판단', detail: e.detail});
  } else if (e.kind === 'tool_start') {
    R.thinking = false;
    R.steps.push({kind: 'tool', tool: e.tool, state: 'run', name: info.name(args(e.detail)), chip: info.chip, g: info.g, args: e.detail, t0: e.t});
    R.groups[info.g] = 'run';
  } else if (e.kind === 'tool_end' || e.kind === 'tool_error') {
    const st = lastRunning(e.tool);
    if (st) { st.state = e.kind === 'tool_end' ? 'done' : 'err'; st.detail = firstLine(e.detail); st.dur = e.t - st.t0; }
    if (!R.steps.some(x => x.state === 'run' && x.g === info.g)) R.groups[info.g] = 'done';
  } else if (e.kind === 'nudge') {
    R.steps.push({kind: 'say', state: 'done', name: '앱이 다시 요청함', detail: e.detail});
  } else if (e.kind === 'ask') {
    R.steps.push({kind: 'say', state: 'done', name: '덮어쓰기 확인', detail: `${e.file} 이(가) 이미 있어 물어봄`, file: e.file});
  } else if (e.kind === 'answer') {
    const st = [...R.steps].reverse().find(x => x.file === e.file);
    if (st) st.detail = `${e.file} — ${e.overwrite ? '덮어씀' : '덮어쓰지 않음'}`;
  } else if (e.kind === 'job_end') {
    R.end = e;
    R.steps.push({kind: 'sep', cls: e.status === 'done' ? 'good' : 'bad', text: `${e.label} — ${STATUS[e.status] || e.status} · ${mmss(e.seconds)}`});
  } else if (e.kind === 'all_done') {
    R.done = e;
  }
}

function stepHtml(st) {
  if (st.kind === 'sep') return `<div class="sp2 sep ${st.cls || ''}">${esc(st.text)}</div>`;
  const chip = st.chip ? `<span class="tool"><svg viewBox="0 0 24 24">${ICON[st.g]}</svg>${esc(st.chip)}</span>` : '';
  if (st.state === 'run') {
    const stt = st.tool === 'transcribe_audio' && R.progress && R.progress.stt != null ? R.progress.stt : null;
    return `<div class="sp2 run"><div class="st r"></div><div style="flex:1;min-width:0">
      <div style="display:flex;gap:10px;align-items:center"><div class="tn">${esc(st.name)}</div>${chip}<div class="tm" data-t0="${st.t0}">${mmss(R.now - st.t0)}</div></div>
      <div class="tr">${esc(R.label)}이(가) 고른 도구</div>
      <div class="log"><b>tool_call</b> ${esc(st.tool)}(${esc(st.args === '{}' ? '' : st.args)})${stt != null ? `<br><b>진행</b> 받아쓰기 ${Math.round(stt * 100)}%` : ''}</div>
      ${stt != null ? `<div class="bar" style="margin-top:8px"><i style="width:${stt * 100}%"></i></div>` : ''}</div></div>`;
  }
  const mark = st.state === 'err' ? '<div class="st e">✗</div>' : '<div class="st d">✓</div>';
  const tm = st.dur != null ? mmss(st.dur) : '';
  return `<div class="sp2 ${st.state === 'err' ? 'err' : 'done'}">${mark}<div style="flex:1;min-width:0">
    <div style="display:flex;gap:10px;align-items:center"><div class="tn">${esc(st.name)}</div>${chip}</div>
    <div class="tr" title="${esc(st.detail)}">${esc(st.detail)}</div></div><div class="tm">${tm}</div></div>`;
}

function renderRun() {
  if (!R) return;
  const list = $('#steps');
  const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
  let html = R.steps.map(stepHtml).join('');
  if (R.thinking && !R.done) html += '<div class="sp2 done"><div class="st r"></div><div class="tn" style="font-weight:500;color:var(--t2)">에이전트가 다음 할 일을 고르는 중…</div></div>';
  if (R.progress && !R.done) {
    html += R.progress.plan.filter(p => !p.done).map(p =>
      `<div class="sp2 wait"><div class="st w"></div><div class="tn">${esc(p.name)}</div><div class="tm">대기</div></div>`).join('');
  }
  list.innerHTML = html;
  if (nearBottom) list.scrollTop = list.scrollHeight;
  $('#run-model').textContent = `${R.title} · ${R.label}`;
  const running = R.steps.filter(x => x.state === 'run').pop();
  $('#now-chip').textContent = R.done ? '끝' : running ? running.chip : (R.thinking ? '도구 고르는 중' : '준비 중');
  $('#diagram').innerHTML = diagram(running ? running.g : null);
  const plan = R.progress ? R.progress.plan : [];
  $('#run-count').textContent = plan.length ? `${plan.filter(p => p.done).length} / ${plan.length} 단계` : '시작하는 중';
  $('#run-bar').style.width = `${Math.round((R.progress ? R.progress.frac : 0) * 100)}%`;
  renderClock();
}

function renderClock() {
  if (!R) return;
  $('#run-time').textContent = `경과 ${mmss(R.now)}`;
  $$('#steps .tm[data-t0]').forEach(el => { el.textContent = mmss(R.now - Number(el.dataset.t0)); });
}

// 에이전트 → 도구 그림: 지금 쓰는 도구의 선만 파랗게 켜지고 흰 점이 도구 쪽으로 움직인다.
function diagram(active) {
  const box = {stt: [16, 40], pdf: [16, 192], file: [248, 40], note: [248, 192]};
  const end = {stt: [84, 64], pdf: [84, 216], file: [316, 64], note: [316, 216]};
  const F = 'font-family="Malgun Gothic,sans-serif"';
  let lines = '', boxes = '';
  for (const g of Object.keys(box)) {
    const [x2, y2] = end[g];
    const st = g === active ? 'run' : (R.groups[g] || 'wait');
    if (st === 'run') {
      lines += `<line x1="200" y1="140" x2="${x2}" y2="${y2}" stroke="#5B8CFF" stroke-width="5" opacity=".35" filter="url(#g)"/>
        <line x1="200" y1="140" x2="${x2}" y2="${y2}" stroke="#5B8CFF" stroke-width="2.5"/>
        <circle r="5" fill="#fff" class="dot"><animateMotion dur="0.9s" repeatCount="indefinite" path="M200 140 L${x2} ${y2}"/></circle>`;
    } else {
      lines += `<line x1="200" y1="140" x2="${x2}" y2="${y2}" stroke="#3A4150" stroke-width="2" opacity="${st === 'off' ? 0.4 : 1}"/>`;
    }
    const [x, y] = box[g];
    const sub = {run: ['쓰는 중', '#6B9BFF'], done: ['✓ 끝남', '#6EE7A0'], wait: ['대기', '#8A93A2'], off: ['안 씀', '#8A93A2']}[st];
    // 켜진 상자는 불투명한 색(#1B2436 = 카드 위 파랑 16%)으로 — 비치면 파란 선이 글자 위로 지나간다
    const frame = st === 'run' ? 'fill="#1B2436" stroke="#5B8CFF" stroke-width="2"' : 'fill="#161A21" stroke="#3A4150"';
    boxes += `<g opacity="${st === 'off' ? 0.45 : 1}"><rect x="${x}" y="${y}" width="136" height="48" rx="12" ${frame}/>
      <text x="${x + 68}" y="${y + 22}" text-anchor="middle" fill="#EDEFF3" font-size="13" font-weight="600" ${F}>${GROUPS[g]}</text>
      <text x="${x + 68}" y="${y + 39}" text-anchor="middle" fill="${sub[1]}" font-size="12" ${F}>${sub[0]}</text></g>`;
  }
  return `<svg viewBox="0 0 400 280" role="img" aria-label="에이전트와 도구"><defs><filter id="g"><feGaussianBlur stdDeviation="4"/></filter></defs>
    ${lines}
    <rect x="132" y="108" width="136" height="64" rx="14" fill="#1E232C" stroke="#5B8CFF" stroke-width="2"/>
    <text x="200" y="136" text-anchor="middle" fill="#EDEFF3" font-size="14" font-weight="700" ${F}>에이전트</text>
    <text x="200" y="156" text-anchor="middle" fill="#A9B1BE" font-size="12" ${F}>${esc(R.label)}</text>
    ${boxes}</svg>`;
}

async function stopRun() {
  $('#stop').disabled = true;
  $('#stop').textContent = '중지하는 중…';
  await api.cancel();
}

function finishRun() {
  clearInterval(R.timer);
  UI.running = false;
  showAsk(null);
  $('#stop').hidden = true;
  $('#run-hint').hidden = true;
  $('#run-end').hidden = false;
  const e = R.end || {status: R.done.status, error: '', files: [], need_key: false};
  let msg;
  if (R.done.cancelled) msg = '중지했어요. 그때까지 만든 파일은 강의 폴더에 남아 있어요.';
  else if (e.status === 'done') msg = `<span class="good">✓ ${STATUS.done}</span> — ${esc(e.files.join(', '))}`;
  else msg = `<span class="bad">✗ ${esc(STATUS[e.status] || e.status)}</span>${e.error ? ' — ' + esc(e.error) : ''}`;
  $('#run-msg').innerHTML = msg;
  const acts = ['<button class="btn sm" data-act="input">넣기로 돌아가기</button>'];
  if (e.need_key) acts.push('<button class="btn sm" data-act="settings">설정 열기</button>');
  $('#run-actions').innerHTML = acts.join('');
  $$('#run-actions button').forEach(b => b.onclick = () => (b.dataset.act === 'settings' ? openDrawer() : show(b.dataset.act)));
  show('run');
  refresh();
}

// ── 덮어쓰기 확인 (브라우저 알림창을 쓰지 않고 화면 안 상자로) ──
function showAsk(ask) {
  if (ask && (!R.ask || R.ask.id !== ask.id)) {
    R.ask = ask;
    $('#ask-text').innerHTML = `<b>${esc(ask.file)}</b> 이(가) 강의 폴더에 이미 있어요. 새로 만든 내용으로 덮어쓸까요?<br>덮어쓰지 않으면 이 파일은 저장하지 않아요.`;
    $('#ask-dim').hidden = false; $('#ask').hidden = false;
    $('#ask-no').focus();
  } else if (!ask && R && R.ask) {
    R.ask = null;
    $('#ask-dim').hidden = true; $('#ask').hidden = true;
  }
}

async function answerAsk(yes) {
  if (!R || !R.ask) return;
  const id = R.ask.id;
  R.ask = null;
  $('#ask-dim').hidden = true; $('#ask').hidden = true;
  await api.answer_overwrite(id, yes);
}
