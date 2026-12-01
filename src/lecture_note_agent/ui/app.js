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

// 받아쓰기 카드의 이름과 2시간 녹음 기준 걸리는 시간(실측)
const STT_NAME = {gpu: '내 PC — GPU로 (Whisper)', cpu: '내 PC — CPU로 (Whisper)', groq: '인터넷으로 (Groq)'};
const STT_TIME = {gpu: '2시간 녹음 약 2분', cpu: '2시간 녹음 약 30분', groq: '2시간 녹음 약 4분'};
// 빈 파일 칸과 끌어 오는 중의 안내 글
const EMPTY_TEXT = {
  audio: ['녹음 파일을 여기로 끌어다 놓으세요', 'm4a · mp3 · wav · 이미 있는 파일 (앱에서 녹음하지 않아요)'],
  pdf: ['강의 PDF를 여기로 끌어다 놓으세요', '없어도 만들 수 있어요 · 쪽수 표시만 빠져요'],
};
const DRAG_TEXT = ['여기에 놓으세요', '녹음(m4a · mp3 · wav)이면 ①로, PDF면 ②로 들어가요'];

let api = null;
// ① 넣기 상태 — save: 저장 위치 · gpu: gpu_status() · oll: ollama_status()
const S = {audio: null, pdf: null, titleTouched: false, stt: 'cpu', model: '', meta: [], keys: {}, check: null, root: '',
           save: null, gpu: null, oll: null, ollModel: 'qwen3:8b', ollKey: ''};
// 화면 상태
// fromRun: 지금 보는 노트가 방금 돌린 진행에서 왔는가(넣기에서 예전 노트를 열면 ② 진행에 ✓를 붙이지 않는다)
// drag: 파일을 창 위로 끌어 오는 중
const UI = {screen: 'input', running: false, hasRun: false, hasResult: false, fromRun: false, drag: false};
// 화면 시안의 앱 창 1280×688 에서 제목줄 32 를 뺀 안쪽 크기(창 제목줄은 Windows 가 그려 앱 높이에 들지 않는다)
const DESIGN = {w: 1200, h: 656};

window.addEventListener('pywebviewready', init);
window.addEventListener('resize', fitScale);
fitScale();

// 창 높이가 시안보다 크면 화면 전체를 그 비율(1~1.5배)로 키워 어느 화면에서도 칸 비율이 같게 한다.
// 폭이 유난히 좁은 창에서는 옆으로 넘치지 않게 폭 비율도 넘지 않는다.
function fitScale() {
  const z = Math.max(1, Math.min(1.5, innerHeight / DESIGN.h, innerWidth / DESIGN.w));
  const win = document.getElementById('app');
  if (!win) return;
  win.style.zoom = z;
  win.style.width = `${innerWidth / z}px`;
  win.style.height = `${innerHeight / z}px`;
  fitPath($('#save-path'));
}

async function init() {
  api = window.pywebview.api;
  const st = await api.state();
  S.keys = st.keys; S.stt = st.stt; S.meta = st.models; S.root = st.root;
  S.save = st.save || null; S.gpu = st.gpu || null; S.ollModel = st.ollama_model || S.ollModel;
  if (hasKey(st.default_model)) S.model = st.default_model;
  $('#settings-file').textContent = st.settings_file;
  bind();
  renderFile('audio'); renderFile('pdf'); renderSave(); renderModels(); renderStt(); renderGpuCard(); refresh();
  if (S.gpu && S.gpu.state === 'downloading') gpuPoll();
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
  $('#save-change').onclick = pickFolder;
  $('#save-reset').onclick = resetFolder;
  $('#stt-list').addEventListener('click', onSttClick);
  $('#stt-list').addEventListener('keydown', e => {
    const c = e.target.closest('.ar');
    if (c && e.target === c && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onSttClick(e); }
  });
  // '설정에서 …' 링크(모델 카드·받아쓰기 카드·[노트 만들기] 줄·진행 한 줄)는 설정 서랍의 그 카드를 연다
  document.addEventListener('click', e => {
    const l = e.target.closest('[data-link]');
    if (l) { e.preventDefault(); openDrawer(l.dataset.link); }
  });
  $('#drawer').addEventListener('click', e => {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    if (b.dataset.act.startsWith('oll-')) ollAction(b.dataset.act, b);
    else if (b.dataset.act.startsWith('gpu-')) gpuAction(b.dataset.act);
  });
  $('#oll-adv .adv-h').onclick = () => {
    const adv = $('#oll-adv'), open = !adv.classList.contains('open');
    adv.classList.toggle('open', open);
    $('#oll-adv .adv-h').setAttribute('aria-expanded', open);
    $('#oll-adv .adv-h i').textContent = open ? '▾' : '▸';
  };
  $('#oll-url').addEventListener('change', () => saveOllamaUrl($('#oll-url').value));
  $('#oll-url-reset').onclick = () => saveOllamaUrl('');
  bindDrop();
  $('#open-settings').onclick = () => openDrawer();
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
  $$('.tabs [role=tab]').forEach(b => b.onclick = () => setTab(b.dataset.tab));
  $('#s-result').addEventListener('click', onResultClick);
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
  if (kind === 'audio') autoTitle(r);
  renderFile(kind);
  refresh();
}

// 강의 이름 칸이 비었거나 사용자가 적은 이름이 아니면 녹음 파일 이름(확장자 뺌)으로 채운다
function autoTitle(f) {
  const box = $('#title');
  if (!f || !f.ok || (S.titleTouched && box.value.trim())) return;
  box.value = f.name.replace(/\.[^.]+$/, '').slice(0, 80);
  S.titleTouched = false;
}

function renderFile(kind) {
  const f = S[kind];
  const card = $(`#${kind}-card`);
  card.classList.toggle('empty', !f);
  card.classList.toggle('bad', !!f && !f.ok);
  card.classList.toggle('drag', UI.drag);
  $(`#${kind}-pick`).textContent = f ? '바꾸기' : '고르기';
  $(`#${kind}-clear`).hidden = !f;
  const name = $(`#${kind}-name`), info = $(`#${kind}-info`);
  info.className = 'fm';
  if (UI.drag) { [name.textContent, info.textContent] = DRAG_TEXT; return; }
  if (!f) { [name.textContent, info.textContent] = EMPTY_TEXT[kind]; return; }
  name.textContent = f.name;
  if (!f.ok) { info.textContent = f.error; info.classList.add('err'); return; }
  if (kind === 'audio') info.textContent = `${f.info} · 이미 있는 파일`;
  else if (f.warn) { info.textContent = `${f.info} · ${f.warn}`; info.classList.add('warn'); }
  else info.textContent = f.info;
}

// ── 끌어다 놓기: 화면은 '끌어 오는 중' 모양만 맡고, 파일은 파이썬이 읽어 window.onDropped 로 알려 준다 ──
let dragDepth = 0;
function bindDrop() {
  const hasFiles = e => !!e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  document.addEventListener('dragenter', e => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    if (dragDepth++ === 0) setDrag(true);
  });
  document.addEventListener('dragover', e => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
  });
  // 칸 사이를 지날 때마다 들어옴·나감이 오므로 깊이를 세어 창 밖으로 나갔을 때만 끈다
  document.addEventListener('dragleave', e => {
    if (!hasFiles(e)) return;
    if (--dragDepth <= 0) { dragDepth = 0; setDrag(false); }
  });
  document.addEventListener('drop', e => { e.preventDefault(); dragDepth = 0; setDrag(false); });
}

function setDrag(on) {
  on = on && UI.screen === 'input';
  if (UI.drag === on) return;
  UI.drag = on;
  $('#name-card').classList.toggle('faded', on);
  $('#in-right').classList.toggle('faded', on);
  renderFile('audio'); renderFile('pdf');
}

// 파이썬이 놓은 파일을 가려 낸 결과 — {audio, pdf, notices}
window.onDropped = result => {
  const r = result || {};
  dragDepth = 0; setDrag(false);
  ['audio', 'pdf'].forEach(kind => {
    if (!r[kind]) return;
    S[kind] = r[kind];
    if (kind === 'audio') autoTitle(r.audio);
    renderFile(kind);
  });
  (r.notices || []).forEach(toast);
  if (r.audio || r.pdf) refresh();
};

// 창 왼쪽 아래([노트 만들기] 줄 왼쪽)에 겹쳐 뜨는 알림. 6초 뒤 사라지거나 [닫기]. 포커스는 가져가지 않는다.
function toast(n) {
  const el = document.createElement('div');
  el.className = 'toast' + (n.kind === 'info' ? ' info' : '');
  // 첫 줄의 파일 이름만 굵게(이름은 파이썬이 따로 준다)
  const title = n.name ? esc(n.title).replace(esc(n.name), `<b>${esc(n.name)}</b>`) : esc(n.title);
  el.innerHTML = `<div style="flex:1;min-width:0">${title}${n.detail ? `<br><span class="fm">${esc(n.detail)}</span>` : ''}</div><button class="btn sm" type="button">닫기</button>`;
  let timer = 0;
  const close = () => { clearTimeout(timer); el.remove(); };
  timer = setTimeout(close, 6000);
  $('button', el).onclick = close;
  $('#toasts').appendChild(el);
}

// ── 저장 위치 ──
async function pickFolder() {
  const r = await api.pick_folder();
  if (!r || r.cancelled) return;
  if (r.save) { S.save = r.save; renderSave(); refresh(); }
  else if (r.error) setGoError(r.error);
}

async function resetFolder() {
  const r = await api.reset_folder();
  if (r && r.save) { S.save = r.save; renderSave(); refresh(); }
}

function renderSave() {
  if (!S.save) return;
  $('#save-reset').hidden = !!S.save.is_default;
  $('#save-path').dataset.full = S.save.display || '';
  fitPath($('#save-path'));
  renderTarget();
}

// 긴 폴더 경로는 가운데를 …으로 줄이고 맨 앞과 끝 두 폴더는 남긴다
function fitPath(el) {
  if (!el || el.dataset.full == null) return;
  const full = el.dataset.full;
  el.textContent = full; el.title = full;
  if (el.scrollWidth <= el.clientWidth) return;
  const sep = full.includes('\\') ? '\\' : '/';
  const parts = full.split(sep);
  if (parts.length < 4) return; // 줄일 가운데 폴더가 없으면 끝을 …으로(CSS)
  const tail = parts.slice(-2).join(sep);
  let head = parts.slice(0, -2);
  while (head.length > 1) {
    head = head.slice(0, -1);
    el.textContent = `${head.join(sep)}${sep}…${sep}${tail}`;
    if (el.scrollWidth <= el.clientWidth) return;
  }
}

// 저장되는 폴더 줄: 이름 없음 안내 / 최종 폴더 / 같은 이름이 있어 번호를 붙인 폴더 / 쓸 수 없는 위치
function renderTarget() {
  const t = S.check && S.check.target, el = $('#save-target');
  const bad = Boolean((t && t.error) || (S.save && S.save.writable === false));
  $('#save-fld').classList.toggle('err', bad);
  if (bad) el.innerHTML = '<span class="e">이 위치에는 쓸 수 없어요 — 다른 폴더를 골라요</span>';
  else if (!t) el.textContent = '저장되는 폴더: 강의 이름을 적으면 여기에 보여요';
  else if (t.renamed) el.innerHTML = `같은 이름 폴더가 있어요 → <span class="p">${esc(t.display)}</span> 에 저장해요`;
  else el.innerHTML = `저장되는 폴더: <span class="p">${esc(t.display)}</span>`;
  el.title = el.textContent;
}

// 에이전트가 열 폴더 = 저장되는 폴더(강의 이름이 없으면 저장 위치)
function agentFolder() {
  const t = S.check && S.check.target;
  return (t && !t.error && t.display) || (S.save && S.save.display) || S.root;
}

// ── 받아쓰기 고르기: GPU · CPU · 인터넷(Groq). GPU 는 라이브러리 상태에 따라 고를 수 없거나 받는 단추가 붙는다 ──
function sttCard(id, cls, speed, n2, extra = '') {
  const can = !cls, sel = can && S.stt === id;
  return `<div class="ar${cls ? ' ' + cls : ''}${sel ? ' sel' : ''}" data-stt="${id}" role="radio" aria-checked="${sel}" aria-disabled="${!can}" tabindex="${can ? 0 : -1}">
    <i class="rb"></i><div class="tx"><div class="n1">${STT_NAME[id]}${speed ? `<span>${speed}</span>` : ''}</div><div class="n2">${n2}</div></div>${extra}</div>`;
}

function renderStt() {
  const g = S.gpu || {state: 'none'};
  const getBtn = `<button class="btn sm" type="button" data-act="gpu-download">라이브러리 받기${g.size_text ? ` · ${esc(about(g.size_text))}` : ''}</button>`;
  let gpu;
  if (g.state === 'ready') gpu = sttCard('gpu', '', '빠름', esc(`${STT_TIME.gpu}${g.name ? ` · ${g.name} ✓` : ''}`));
  else if (g.state === 'missing') gpu = sttCard('gpu', 'wait', '', '가속 라이브러리가 없어요 · 받으면 빨라져요', getBtn);
  else if (g.state === 'downloading') {
    gpu = sttCard('gpu', 'wait', '', esc(`받는 중 · ${progText(g)}`),
      `<button class="btn sm" type="button" data-act="gpu-cancel">중지</button><div class="pb"><i style="width:${pctOf(g)}%"></i></div>`);
  } else if (g.state === 'failed') gpu = sttCard('gpu', 'wait', '', `<span class="e">받지 못했어요${g.error ? ` · ${esc(g.error)}` : ''}</span>`, getBtn);
  else gpu = sttCard('gpu', 'off', '', '이 PC에서 NVIDIA GPU를 찾지 못했어요');
  const keyLink = hasKey('groq') ? '' : ' · <span class="link" data-link="key-groq">설정에서 키 넣기</span>';
  const focused = document.activeElement && document.activeElement.closest && document.activeElement.closest('#stt-list .ar');
  $('#stt-list').innerHTML = gpu
    + sttCard('cpu', '', '느림', `${STT_TIME.cpu} · 언제나 쓸 수 있어요`)
    + sttCard('groq', '', '빠름', `${STT_TIME.groq} · 키 필요 · 무료 한도 안에서${keyLink}`);
  // 다시 그려도 키보드로 고르던 칸의 포커스를 잃지 않게
  if (focused) { const again = $(`#stt-list .ar[data-stt="${focused.dataset.stt}"]`); if (again && again.tabIndex >= 0) again.focus(); }
}

function onSttClick(e) {
  if (e.target.closest('[data-link]')) return;
  const act = e.target.closest('[data-act]');
  if (act) { gpuAction(act.dataset.act); return; }
  const c = e.target.closest('.ar');
  if (c && c.getAttribute('aria-disabled') !== 'true') pickStt(c.dataset.stt);
}

function pickStt(v) {
  if (S.stt === v) return;
  S.stt = v;
  renderStt();
  api.set_stt(v);
  refresh();
}

function renderModels() {
  const o = S.check && S.check.ollama;
  const ollNeed = Boolean(o && !o.ready && !o.has_model);
  $('#model-list').innerHTML = S.meta.map(m => {
    const sel = S.model === m.id, ok = hasKey(m.id);
    let note = (MODEL_NOTE[m.id] || '') + (ok ? '' : ` · <span class="need" data-link="key-${m.id}">설정에서 키 넣기</span>`);
    if (ok && m.id === 'ollama' && ollNeed) {
      note = '키 없음 · <span class="warn">모델이 아직 없어요</span> · <span class="need" data-link="ollama">설정에서 모델 받기</span>';
    }
    return `<button class="mc${sel ? ' sel' : ''}${ok ? '' : ' nokey'}" data-model="${m.id}" role="radio" aria-checked="${sel}">
      <div class="rb"></div><div style="flex:1;min-width:0"><div class="nm"><b>${esc(m.label)}</b><span class="tier">${TIER[m.tier]}</span></div>
      <p>${note}</p></div></button>`;
  }).join('');
  $$('#model-list .mc').forEach(b => b.onclick = e => {
    if (e.target.closest('[data-link]')) return; // 링크는 설정 서랍을 연다(문서 전체 클릭 처리)
    const id = b.dataset.model;
    if (!hasKey(id)) { openDrawer(`key-${id}`); return; }
    S.model = id;
    renderModels(); refresh();
  });
}

// ── 받는 양·남은 시간 글 ──
const pctOf = p => Math.max(0, Math.min(100, Math.round(Number(p.pct) || 0)));
const bareSize = t => String(t || '').replace(/^약\s*/, '');
const about = t => (t ? `약 ${bareSize(t)}` : '');
function amount(got, total) {
  if (typeof got === 'string' || typeof total === 'string') return `${got} / ${total}`;
  const [div, unit] = total >= 2 ** 30 ? [2 ** 30, 'GB'] : [2 ** 20, 'MB'];
  return `${(got / div).toFixed(1)} / ${(total / div).toFixed(1)} ${unit}`;
}
function etaText(s) {
  s = Number(s);
  if (!(s > 0)) return '';
  return s >= 3600 ? `${Math.floor(s / 3600)}시간 ${Math.round((s % 3600) / 60)}분` : `${Math.max(1, Math.round(s / 60))}분`;
}
// 예: 0.4 / 1.1 GB · 36% · 남은 약 2분
function progText(p) {
  const parts = [];
  if (p.total) parts.push(amount(p.got || 0, p.total));
  parts.push(`${pctOf(p)}%`);
  const eta = etaText(p.eta_s);
  if (eta) parts.push(`남은 약 ${eta}`);
  return parts.join(' · ');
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
  renderGo();
  renderTarget();
  const renamed = Boolean(c.target && c.target.renamed);
  const notes = [];
  if (c.has_transcript) notes.push('강의 폴더에 전사.txt가 있어 녹음 없이도 만들 수 있어요.');
  // 같은 이름 폴더가 있어 새 폴더에 저장할 때는 덮어쓸 일이 없으므로 그 말은 뺀다
  if (c.has_note) notes.push(renamed ? '이 모델로 만든 노트가 이미 있어요.' : '이 모델로 만든 노트가 이미 있어요(다시 만들면 덮어쓸지 물어봐요).');
  else if (c.existing.length) notes.push(`이 강의는 ${c.existing.map(label).join(', ')}(으)로 만든 노트가 있어요.`);
  $('#title-note').innerHTML = esc(notes.join(' ')) + (c.has_note ? ' <button class="link" id="view-existing">이 노트 보기</button>' : '');
  $('#title-note').hidden = !notes.length;
  if (c.has_note) $('#view-existing').onclick = () => { UI.fromRun = false; openResult($('#title').value, S.model); };
  // Ollama 준비 상태가 바뀌었을 때만 모델 카드를 다시 그린다(글자를 칠 때마다 포커스를 잃지 않게)
  const ollKey = JSON.stringify(c.ollama || null);
  if (ollKey !== S.ollKey) { S.ollKey = ollKey; renderModels(); }
  renderStatus();
}

// [노트 만들기] 왼쪽 한 줄: 만들 수 있으면 요약, 아니면 이유(끝 ' · ' 뒤는 설정 서랍을 여는 링크)
function renderGo() {
  const el = $('#go-msg'), c = S.check;
  el.className = 'fm';
  if (!c) { el.textContent = ''; return; }
  if (c.ok) { el.textContent = c.summary || ''; return; }
  const r = c.reason || (c.problems && c.problems[0] ? {text: c.problems[0], link: null} : null);
  if (!r) { el.textContent = ''; return; }
  const text = String(r.text || ''), i = text.lastIndexOf(' · ');
  el.innerHTML = r.link && i >= 0
    ? `${esc(text.slice(0, i))} · <button class="link" type="button" data-link="${esc(r.link)}">${esc(text.slice(i + 3))}</button>`
    : esc(text);
}

// 시작하지 못한 이유·노트를 열지 못한 이유는 오류색으로
function setGoError(msg) {
  const el = $('#go-msg');
  el.className = 'fm err';
  el.textContent = msg;
}

// ── 상태줄 ────────────────────────────────────────────────
function renderStatus() {
  // 상태 줄의 폴더는 넣기 화면과 같은 꼴(문서\…)로 — 파이썬이 display 를 주지 않으면 전체 경로
  $('#sb-folder').textContent = UI.screen === 'run' && R && R.folder ? (R.display || R.folder) : agentFolder();
  const right = $('#sb-right');
  if (UI.screen === 'result' && RES.data) {
    $('#sb-folder').textContent = RES.data.display || RES.data.folder;
    right.className = '';
    const f = RES.tab === 'note' ? RES.data.note_file : RES.data.questions_file;
    right.textContent = f ? `저장됨 · ${f}` : '';
    return;
  }
  if (UI.screen === 'run' && R) {
    right.className = '';
    right.textContent = `모델 ${R.label}${NEEDS_KEY[R.model] ? ' · 키 설정됨 ✓' : ''}`;
    return;
  }
  const anyKey = Object.values(S.keys).some(k => k.set);
  right.className = '';
  if (S.model && !hasKey(S.model)) { right.textContent = '키 없음 — 설정에서 넣기'; right.className = 'warn'; }
  else if (NEEDS_KEY[S.model] || anyKey) right.textContent = '키 설정됨 ✓';
  else right.textContent = '';
}

// ── 설정 서랍 ──────────────────────────────────────────────
// target: 'ollama' | 'gpu' | 'key-claude' | 'key-groq' — 그 카드가 보이게 연다
const DRAWER_CARD = {ollama: '#oll-card', gpu: '#gpu-card', 'key-claude': '#key-card', 'key-groq': '#key-card'};
async function openDrawer(target) {
  target = typeof target === 'string' ? target : '';
  $('#dim').hidden = false; $('#drawer').hidden = false;
  $('#drawer-folder').textContent = agentFolder();
  $$('.key-row').forEach(row => { $('.msg', row).textContent = ''; renderKey(row); });
  $('#oll-msg').textContent = ''; $('#gpu-msg').textContent = '';
  renderOllama(); renderGpuCard();
  scrollDrawerTo(target);
  gpuPoll();
  const o = await ollamaPoll();
  // 따로 고른 카드가 없고 로컬 모델이 준비 안 됐으면 「로컬 모델」이 보이게 내린다
  if (!target && o && !o.ready && !$('#drawer').hidden) scrollDrawerTo('ollama');
}

function scrollDrawerTo(target) {
  const d = $('#drawer'), card = DRAWER_CARD[target] && $(DRAWER_CARD[target]);
  d.scrollTop = card ? Math.max(0, card.offsetTop - 60) : 0;
}

function closeDrawer() {
  $('#dim').hidden = true; $('#drawer').hidden = true;
  $$('.key-input').forEach(i => { i.value = ''; });
  ollSeq++; clearTimeout(ollTimer); // 서랍이 닫히면 Ollama 다시 확인을 멈춘다
  refresh(); // 서랍에서 바꾼 것(모델 받기·켜기·GPU 라이브러리)을 넣기 화면에 반영
}

// ── 설정: 로컬 모델(Ollama) ──
// 서랍이 열려 있고 준비가 안 됐으면 3초마다, 모델을 받는 중이면 1초마다 다시 확인한다
let ollTimer = 0, ollSeq = 0;
async function ollamaPoll() {
  clearTimeout(ollTimer);
  const seq = ++ollSeq;
  let o;
  try { o = await api.ollama_status(); } catch (_) { o = null; }
  if (seq !== ollSeq) return S.oll; // 그 사이 더 새로운 확인이 있었거나 서랍이 닫힘
  if (o) { S.oll = o; renderOllama(); }
  if (!$('#drawer').hidden) {
    const pulling = o && o.pull && o.pull.state === 'pulling';
    if (pulling) ollTimer = setTimeout(ollamaPoll, 1000);
    else if (!o || !o.ready) ollTimer = setTimeout(ollamaPoll, 3000);
  }
  return o;
}

const stepRow = (cls, mark, name, sub, btn = '') =>
  `<div class="stp ${cls}"><div class="mk2">${mark}</div><div class="tx"><div class="nm">${name}</div><div class="sb3">${sub}</div></div>${btn}</div>`;
const actBtn = (act, text) => `<button class="btn" type="button" data-act="${act}">${text}</button>`;

function renderOllama() {
  const o = S.oll;
  const model = (o && o.model) || S.ollModel;
  $('#oll-title').textContent = `로컬 모델 (Ollama · ${model})`;
  if (!o) { $('#oll-state').textContent = ''; return; }
  const m = esc(model), p = o.pull || {state: 'idle'};
  const pulling = p.state === 'pulling', failed = p.state === 'failed';
  const size = bareSize(o.model_size_text);
  const hs = $('#oll-state');
  if (o.ready) { hs.className = 'hs ok'; hs.textContent = '준비됐어요 ✓'; }
  else if (pulling) { hs.className = 'hs run'; hs.textContent = `받는 중 ${pctOf(p)}%`; }
  else if (failed) { hs.className = 'hs e'; hs.textContent = '받지 못했어요'; }
  else { hs.className = 'hs'; hs.textContent = '준비 안 됨'; }
  const rows = [];
  rows.push(o.installed
    ? stepRow('ok', '✓', 'Ollama 프로그램', `깔려 있어요${o.version ? ` · ${esc(o.version)}` : ''}`)
    : stepRow('go', '', 'Ollama 프로그램', '안 깔려 있어요', actBtn('oll-download', 'Ollama 받는 곳 열기')));
  rows.push(!o.installed ? stepRow('wt', '', 'Ollama 켜기', '먼저 Ollama를 깔아요')
    : o.running ? stepRow('ok', '✓', 'Ollama 켜기', '켜져 있어요')
    : stepRow('go', '', 'Ollama 켜기', '꺼져 있어요', actBtn('oll-start', '켜기')));
  if (!o.installed) rows.push(stepRow('wt', '', `모델 ${m} 받기`, '먼저 Ollama를 켜요'));
  else if (!o.running) rows.push(stepRow('wt', '', `모델 ${m} 받기`, 'Ollama가 켜져야 확인할 수 있어요'));
  else if (o.has_model) rows.push(stepRow('ok', '✓', `모델 ${m}`, `받아 두었어요${size ? ` · ${esc(size)}` : ''}`));
  else if (pulling) {
    rows.push(stepRow('go', '', `모델 ${m} 받기`, esc(`받는 중 · ${progText(p)}`), actBtn('oll-cancel', '중지')));
    rows.push(`<div class="bar" style="margin:0 0 8px 32px"><i style="width:${pctOf(p)}%"></i></div>`);
  } else if (failed) rows.push(stepRow('er', '!', `모델 ${m} 받기`, `받지 못했어요${p.error ? ` · ${esc(p.error)}` : ''}`, actBtn('oll-pull', '다시 받기')));
  else rows.push(stepRow('go', '', `모델 ${m} 받기`, `아직 없어요${size ? ` · 약 ${esc(size)}` : ''}`, actBtn('oll-pull', '모델 받기')));
  $('#oll-steps').innerHTML = rows.join('');
  let note;
  if (o.ready) note = `<span class="ok-t">준비됐어요</span> — 「1 넣기」에서 ${esc(label('ollama'))}을 고를 수 있어요.`;
  else if (!o.installed) note = '받는 곳(ollama.com)이 브라우저로 열려요. 깔고 나면 이 화면이 알아서 다시 확인해요. <button class="link" type="button" data-act="oll-check">지금 다시 확인</button>';
  else if (!o.running) note = '[켜기]는 이 PC의 Ollama를 켜요. 켜는 데 몇 초 걸려요.';
  else if (pulling) note = '다른 화면을 써도 돼요. 앱을 닫으면 멈추고, 다시 열어 [모델 받기]를 누르면 이어서 받아요.';
  else if (failed) note = '다시 받으면 받아 둔 곳부터 이어요.';
  else note = size ? `받으려면 디스크에 ${esc(size)}가 필요해요${o.free_text ? ` · 남은 공간 ${esc(o.free_text)}` : ''}` : '';
  $('#oll-note').innerHTML = note;
  $('#oll-url-v').textContent = o.url || '';
  if (document.activeElement !== $('#oll-url')) $('#oll-url').value = o.url || '';
}

async function ollAction(act, btn) {
  const msg = $('#oll-msg');
  msg.className = 'msg'; msg.textContent = '';
  let r = null;
  if (act === 'oll-download') r = await api.ollama_open_download();
  else if (act === 'oll-start') { btn.disabled = true; r = await api.ollama_start(); }
  else if (act === 'oll-pull') r = await api.ollama_pull();
  else if (act === 'oll-cancel') r = await api.ollama_pull_cancel();
  if (r && r.ok === false && r.error) { msg.className = 'msg err'; msg.textContent = r.error; }
  ollamaPoll();
}

async function saveOllamaUrl(url) {
  const r = await api.save_ollama_url(url);
  const msg = $('#oll-msg');
  msg.className = r.ok ? 'msg' : 'msg err';
  msg.textContent = r.ok ? '' : (r.error || '');
  if (r.status) { S.oll = r.status; if (!url || r.ok) $('#oll-url').value = r.status.url || ''; renderOllama(); }
  ollamaPoll();
}

// ── 설정: 받아쓰기 GPU 가속 라이브러리 ──
// 받는 동안 1초마다 다시 확인해 넣기 화면 ⑤ 칸과 설정 칸을 함께 갱신한다
let gpuTimer = 0, gpuSeq = 0;
async function gpuPoll() {
  clearTimeout(gpuTimer);
  const seq = ++gpuSeq;
  let g;
  try { g = await api.gpu_status(); } catch (_) { return; }
  if (seq !== gpuSeq) return;
  const before = S.gpu && S.gpu.state;
  S.gpu = g;
  renderStt(); renderGpuCard();
  if (g.state === 'downloading') gpuTimer = setTimeout(gpuPoll, 1000);
  if (before !== g.state) refresh();
}

async function gpuAction(act) {
  const msg = $('#gpu-msg');
  msg.className = 'msg'; msg.textContent = '';
  if (act === 'gpu-download') await api.gpu_download();
  else if (act === 'gpu-cancel') await api.gpu_cancel();
  else if (act === 'gpu-remove') {
    const r = await api.gpu_remove();
    if (!r.ok) { msg.className = 'msg err'; msg.textContent = r.error || ''; }
    else if (S.stt === 'gpu') pickStt('cpu'); // 지운 GPU 를 고른 채로 두지 않는다
  }
  gpuPoll();
}

// GPU 이름 뒤 조사(은/는) — 끝 글자의 받침으로 고른다(숫자·영문은 읽는 소리 기준)
function topicJosa(word) {
  const ch = String(word).trim().slice(-1);
  if (!ch) return '는';
  const code = ch.charCodeAt(0);
  if (code >= 0xAC00 && code <= 0xD7A3) return (code - 0xAC00) % 28 ? '은' : '는';
  if (/\d/.test(ch)) return '013678'.includes(ch) ? '은' : '는';
  return /[lmnrLMNR]/.test(ch) ? '은' : '는';
}

function renderGpuCard() {
  const g = S.gpu || {state: 'none'};
  const name = g.name || '';
  const hs = $('#gpu-state');
  let row, note;
  if (g.state === 'ready') {
    hs.className = 'hs ok'; hs.textContent = '설치됨 ✓';
    row = stepRow('ok', '✓', 'GPU 가속 라이브러리', esc(['설치됨', g.size_text && bareSize(g.size_text), name].filter(Boolean).join(' · ')), actBtn('gpu-remove', '지우기'));
    note = '받아쓰기를 GPU로 할지 CPU로 할지는 「1 넣기」의 ⑤에서 골라요.';
  } else if (g.state === 'missing') {
    hs.className = 'hs'; hs.textContent = '없음';
    row = stepRow('go', '', 'GPU 가속 라이브러리', esc(`없어요${name ? ` · ${name}${topicJosa(name)} 찾았어요` : ''}`),
      actBtn('gpu-download', `받기${g.size_text ? ` · ${esc(about(g.size_text))}` : ''}`));
    note = '받으면 「1 넣기」의 ⑤에서 GPU를 고를 수 있어요. 받는 동안은 CPU로 받아써요.';
  } else if (g.state === 'downloading') {
    hs.className = 'hs run'; hs.textContent = `받는 중 ${pctOf(g)}%`;
    row = stepRow('go', '', 'GPU 가속 라이브러리 받는 중', esc(progText(g)), actBtn('gpu-cancel', '중지'))
      + `<div class="bar" style="margin:0 0 8px 32px"><i style="width:${pctOf(g)}%"></i></div>`;
    note = '다 받으면 이 칸이 「설치됨」으로 바뀌어요.';
  } else if (g.state === 'failed') {
    hs.className = 'hs e'; hs.textContent = '받지 못했어요';
    row = stepRow('er', '!', 'GPU 가속 라이브러리', `받지 못했어요${g.error ? ` · ${esc(g.error)}` : ''}`, actBtn('gpu-download', '다시 받기'));
    note = '받으면 「1 넣기」의 ⑤에서 GPU를 고를 수 있어요. 받는 동안은 CPU로 받아써요.';
  } else {
    hs.className = 'hs'; hs.textContent = 'GPU 없음';
    row = stepRow('wt', '', 'GPU 가속 라이브러리', '필요 없어요 · 이 PC에서 NVIDIA GPU를 찾지 못했어요');
    note = '이 PC는 CPU로 받아써요. 빨리 하려면 「1 넣기」의 ⑤에서 인터넷(Groq)을 골라요.';
  }
  $('#gpu-steps').innerHTML = row;
  $('#gpu-note').textContent = note;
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
  renderKey(row); renderModels(); renderStt(); refresh();
}

// ── ② 진행 ────────────────────────────────────────────────
// 도구 이름 → 화면에 보일 말과 아이콘 묶음(받아쓰기·PDF·파일·노트 쓰기)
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
    setGoError(r.error);
    return;
  }
  // 같은 이름 폴더가 있으면 파이썬이 번호를 붙인 새 폴더(「강의_01 (2)」)에 만든다 — 노트·문제는 그 이름으로 연다
  R = {title: r.name || p.title, folder: r.folder || '', display: r.display || '', model: p.model, label: label(p.model), next: 0, steps: [], tools: [], sttLine: null,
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
    R.steps.push({kind: 'sep', text: `${e.label} · PDF: ${e.pdf || '없음'}`});
  } else if (e.kind === 'thinking') {
    R.thinking = true;
  } else if (e.kind === 'say') {
    R.thinking = false;
    R.steps.push({kind: 'say', state: 'done', name: '에이전트 판단', detail: e.detail});
  } else if (e.kind === 'tool_start') {
    R.thinking = false;
    R.steps.push({kind: 'tool', tool: e.tool, state: 'run', name: info.name(args(e.detail)), chip: info.chip, g: info.g, args: e.detail, t0: e.t});
  } else if (e.kind === 'tool_end' || e.kind === 'tool_error') {
    const st = lastRunning(e.tool);
    if (st) { st.state = e.kind === 'tool_end' ? 'done' : 'err'; st.detail = firstLine(e.detail); st.dur = e.t - st.t0; }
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

// 쓴 순서 한 줄: 시간 · 점(완료 회색 / 지금 세이지 / 대기 빈 테두리) · 이름과 쓴 도구 · 상태 글자
function stepHtml(st) {
  if (st.kind === 'sep') return `<div class="sp2 sep ${st.cls || ''}">${esc(st.text)}</div>`;
  const tool = st.chip ? esc(st.chip) : '';
  if (st.state === 'run') {
    return `<div class="sp2 run"><div class="tm" data-t0="${st.t0}">${mmss(R.now - st.t0)}</div><div class="st r"></div><div style="flex:1;min-width:0">
      <div class="tn">${esc(st.name)}</div><div class="tr">${tool} · ${esc(st.tool)}</div></div><div class="ss">지금</div></div>`;
  }
  const err = st.state === 'err';
  const sub = [tool, esc(st.detail || '')].filter(Boolean).join(' → ');
  return `<div class="sp2 ${err ? 'err' : 'done'}"><div class="tm">${st.dur != null ? mmss(st.dur) : ''}</div><div class="st ${err ? 'e' : 'd'}"></div><div style="flex:1;min-width:0">
    <div class="tn">${esc(st.name)}</div>${sub ? `<div class="tr" title="${esc(st.detail)}">${sub}</div>` : ''}</div><div class="ss">${err ? '실패' : '완료'}</div></div>`;
}

// 지금 쓰는 도구 카드: 도구가 바뀌면 이름·설명·기록만 바뀐다(움직임 없음)
function nowHtml(st) {
  if (!st) {
    const msg = R.done ? '끝났어요' : R.thinking ? '에이전트가 다음 도구를 고르는 중' : '준비 중';
    return `<div class="now-h"><span class="lbl">지금 쓰는 도구</span></div><div class="now-n" style="margin-top:12px;color:var(--t2)">${msg}</div>`;
  }
  const isStt = st.tool === 'transcribe_audio';
  const stt = isStt && R.progress && R.progress.stt != null ? R.progress.stt : null;
  // 받아쓰기 도구는 이름 줄에 장치를 짧게(whisper · GPU), 기록 칸에 device 줄을 더한다
  const line = isStt && R.progress ? R.progress.stt_line : null;
  const toolName = line && line.short ? line.short : st.tool;
  return `<div class="now-h"><span class="lbl">지금 쓰는 도구</span><span class="tm" data-t0="${st.t0}">${mmss(R.now - st.t0)}</span></div>
    <div class="now-b"><div class="ico"><svg viewBox="0 0 24 24">${ICON[st.g] || ICON.file}</svg></div><div style="min-width:0">
      <div class="now-n">${esc(st.name)}</div><div class="fm">${esc(GROUPS[st.g] || st.chip)} · <span style="font-family:var(--mono)">${esc(toolName)}</span></div></div></div>
    <div class="now-d">${esc(R.label)}이(가) 고른 도구예요</div>
    <div class="log"><b>tool_call</b>&nbsp; ${esc(st.tool)}(${esc(st.args === '{}' ? '' : st.args)})${line && line.device ? `<br><b>device</b>&nbsp;&nbsp;&nbsp; ${esc(line.device)}` : ''}${stt != null ? `<br><b>진행</b>&nbsp;&nbsp;&nbsp;&nbsp; 받아쓰기 ${Math.round(stt * 100)}%` : ''}</div>
    ${stt != null ? `<div class="bar" style="margin-top:8px"><i style="width:${stt * 100}%"></i></div>` : ''}`;
}

// 쓴 도구를 쓴 순서대로 한 줄로(같은 도구가 이어지면 한 번만)
function usedHtml() {
  const seq = [];
  R.steps.forEach(x => { if (x.kind === 'tool' && seq[seq.length - 1] !== x.chip) seq.push(x.chip); });
  return seq.length ? `쓴 도구 순서: <b>${seq.map(esc).join(' → ')}</b>` : '';
}

function renderRun() {
  if (!R) return;
  const list = $('#steps');
  const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
  let html = R.steps.map(stepHtml).join('');
  if (R.thinking && !R.done) html += '<div class="sp2"><div class="tm"></div><div class="st"></div><div class="tn">에이전트가 다음 할 일을 고르는 중…</div></div>';
  if (R.progress && !R.done) {
    html += R.progress.plan.filter(p => !p.done).map(p =>
      `<div class="sp2 wait"><div class="tm"></div><div class="st"></div><div style="flex:1;min-width:0"><div class="tn">${esc(p.name)}</div></div><div class="ss">대기</div></div>`).join('');
  }
  list.innerHTML = html;
  if (nearBottom) list.scrollTop = list.scrollHeight;
  $('#run-model').textContent = `${R.title} · ${R.label}`;
  renderSttLine();
  const running = R.steps.filter(x => x.state === 'run').pop();
  $('#run-title').textContent = R.done ? (STATUS[(R.end || R.done).status] || '끝났어요') : '노트를 만드는 중';
  $('#now-tool').innerHTML = nowHtml(running);
  $('#used-tools').innerHTML = usedHtml();
  const plan = R.progress ? R.progress.plan : [];
  $('#run-count').textContent = plan.length ? `${plan.filter(p => p.done).length} / ${plan.length} 단계` : '시작하는 중';
  $('#run-bar').style.width = `${Math.round((R.progress ? R.progress.frac : 0) * 100)}%`;
  renderClock();
}

// 제목 아래 받아쓰기 장치 한 줄(GPU·CPU·인터넷). 받아쓰기가 끝나도 남는다.
// 바뀔 때만 다시 그려 0.3초마다의 갱신 사이에 링크를 누르는 일이 끊기지 않게 한다.
function renderSttLine() {
  const l = R.progress && R.progress.stt_line;
  let html = '';
  if (l) {
    html = esc(l.text);
    const strong = l.strong ? esc(l.strong) : '';
    const i = strong ? html.indexOf(strong) : -1;
    if (i >= 0) html = `${html.slice(0, i)}<b>${strong}</b>${html.slice(i + strong.length)}`;
    if (l.link) html += ` · <button class="link" type="button" data-link="gpu">${esc(l.link)}</button>`;
  }
  if (html === R.sttLine) return;
  R.sttLine = html;
  const el = $('#run-stt');
  el.innerHTML = html;
  el.hidden = !html;
}

function renderClock() {
  if (!R) return;
  $('#run-time').textContent = `경과 ${mmss(R.now)}`;
  $$('#steps .tm[data-t0], #now-tool .tm[data-t0]').forEach(el => { el.textContent = mmss(R.now - Number(el.dataset.t0)); });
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
  const e = R.end || {status: R.done.status, error: '', files: [], kept: [], old_note: '', need_key: false};
  // files 는 '있는 파일'이 아니라 이번 실행에서 실제로 저장한 파일이다(gui_api._one)
  const files = e.files || [], kept = e.kept || [];
  const st = esc(STATUS[e.status] || e.status);
  const lines = [];
  if (R.done.cancelled) {
    lines.push(files.length ? `중지했어요. 그때까지 저장한 파일: ${esc(files.join(', '))}` : '중지했어요. 이번에 저장한 파일은 없어요.');
  } else {
    // 초록 ✓ 는 노트와 예상 문제를 이번에 모두 저장했을 때(status done)만. 아니면 진짜 이유(e.error)를 그대로 보인다.
    lines.push(e.status === 'done' ? `<span class="good">✓ ${st}</span>`
      : `<span class="bad">✗ ${st}</span>${e.error ? ' — ' + esc(e.error) : ''}`);
    lines.push(files.length ? `이번에 저장한 파일: ${esc(files.join(', '))}` : '이번에 저장한 파일은 없어요.');
    // 문제 수는 모델의 끝맺는 말이 아니라 앱이 저장한 문제에서 센 것(gui_api._one)
    const q = e.questions;
    if (q) lines.push(`예상 문제 ${q.total}개 (객관식 ${q['객관식']} · 단답형 ${q['단답형']} · 서술형 ${q['서술형']})`);
    // '덮어쓰지 않아…'는 사용자가 덮어쓰기 질문에 '아니요'라고 했을 때만
    // 파일 이름은 위 ✗ 줄(e.error)에 이미 있으므로 여기서는 다시 적지 않는다
    if (e.old_note) lines.push('예전 노트는 그대로 있어요.');
  }
  const others = kept.filter(f => f !== e.old_note);
  if (others.length) lines.push(`덮어쓰지 않기로 해 그대로 둔 파일: ${esc(others.join(', '))}`);
  $('#run-msg').innerHTML = lines.join('<br>');
  const acts = ['<button class="btn sm" data-act="input">넣기로 돌아가기</button>'];
  if (R.done.made) acts.unshift('<button class="btn sm p" data-act="result">노트·문제 보기</button>');
  else if (e.old_note) acts.unshift('<button class="btn sm" data-act="result">예전 노트 보기</button>');
  if (e.need_key) acts.push('<button class="btn sm" data-act="settings">설정 열기</button>');
  $('#run-actions').innerHTML = acts.join('');
  $$('#run-actions button').forEach(b => b.onclick = () => {
    if (b.dataset.act === 'settings') openDrawer();
    else if (b.dataset.act === 'result') openResult(R.title, R.model);
    else show(b.dataset.act);
  });
  show('run');
  refresh();
  // 이번에 새 노트를 저장했을 때만 잠깐 결과를 보여 준 뒤 ③ 노트·문제로 넘어간다
  if (R.done.made && !R.done.cancelled) {
    setTimeout(() => { if (UI.screen === 'run' && !UI.running) openResult(R.title, R.model); }, 900);
  }
}

// ── 덮어쓰기 확인 (브라우저 알림창을 쓰지 않고 화면 안 상자로) ──
function showAsk(ask) {
  if (ask && (!R.ask || R.ask.id !== ask.id)) {
    R.ask = ask;
    // 노트 md 와 html 은 한 번만 묻는다(store.write_texts) — 같은 이름의 html 도 함께라고 적는다
    const pair = /^노트_.+\.md$/.test(ask.file) ? ` (같은 노트의 <b>${esc(ask.file.replace(/\.md$/, '.html'))}</b> 도 함께)` : '';
    $('#ask-text').innerHTML = `<b>${esc(ask.file)}</b> 이(가) 강의 폴더에 이미 있어요. 새로 만든 내용으로 덮어쓸까요?${pair}<br>덮어쓰지 않으면 이 파일은 저장하지 않아요.`;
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

// ── ③ 노트·문제 ───────────────────────────────────────────
const RES = {data: null, tab: 'note', page: null, q: 0, showAns: {}, cache: {}, answers: {}, grades: {}, gradeErr: {}, htmlMsg: ''};
// 노트의 쪽수 표시: (p.12) · (p.3, p.5) · (p.3~5) — gui_api.PAGE_REF 와 같은 규칙
const PAGE_RE = /\(\s*p\.\s*\d+(?:\s*[,~\-–·]\s*(?:p\.\s*)?\d+)*\s*\)/g;
const pagesOf = ref => ref.match(/\d+/g);

async function openResult(title, model) {
  const r = await api.results(title, model);
  if (!r.ok) { notice(r.error); return; }
  RES.data = r; RES.page = null; RES.q = 0; RES.showAns = {}; RES.cache = {}; RES.answers = {}; RES.grades = {}; RES.gradeErr = {}; RES.htmlMsg = '';
  UI.hasResult = true;
  $('#note').innerHTML = renderNote(r.note, r.stats.has_pdf);
  $('#note').scrollTop = 0;
  renderPdfPanel();
  renderQuiz();
  renderGradeTab();
  show('result');
  setTab('note');
  if (r.pdf && r.pdf.ok && r.stats.pages.length) selectPage(r.stats.pages[0]);
}

// 노트를 열지 못한 이유를 사용자가 지금 보고 있는 화면에 적는다(숨은 화면에 적으면 아무 일도 없는 것처럼 보임)
function notice(msg) {
  if (UI.screen === 'run') {
    $('#run-end').hidden = false;
    $('#run-msg').insertAdjacentHTML('beforeend', `<br><span class="bad">${esc(msg)}</span>`);
  } else {
    if (UI.screen !== 'input') show('input');
    setGoError(msg);
  }
}

function setTab(tab) {
  RES.tab = tab;
  $$('.tabs [role=tab]').forEach(b => { const on = b.dataset.tab === tab; b.classList.toggle('on', on); b.setAttribute('aria-selected', on); });
  $('#tab-note').hidden = tab !== 'note';
  $('#tab-quiz').hidden = tab !== 'quiz';
  $('#tab-grade').hidden = tab !== 'grade';
  renderTabsRight();
  renderStatus();
}

function renderTabsRight() {
  const d = RES.data;
  if (!d) return;
  const model = `<span>모델: <b>${esc(d.label)}</b> (${TIER[d.tier]})</span>`;
  const g = Object.values(RES.grades);
  const sum = {score: g.reduce((a, x) => a + x.score, 0), max: g.reduce((a, x) => a + x.max, 0)};
  // 합계 글자도 점수에 따라 색을 바꾼다(0점인데 초록이면 맞았다고 읽힌다)
  const total = g.length ? `<span class="chip ${scoreCls(sum)}">채점 ${sum.score} / ${sum.max}점</span>` : '';
  // [html로 열기]: 보조 단추(회색) — 세이지 면은 주 단추에만
  const html = `${RES.htmlMsg ? `<span class="html-msg" title="${esc(RES.htmlMsg)}">${esc(RES.htmlMsg)}</span>` : ''}<button class="btn sm" id="open-html" title="${esc(d.html_file)}">html로 열기</button>`;
  $('#tabs-right').innerHTML = RES.tab === 'note' ? `${model}${html}` : `${total}<span class="cap2">문제 ${d.questions.length}개</span>${model}`;
  const btn = $('#open-html');
  if (btn) btn.onclick = openHtml;
}

// 강의 폴더의 노트_<모델>.html 을 기본 브라우저로(경로 검사는 파이썬 gui_api.open_html)
async function openHtml() {
  const r = await api.open_html(RES.data.title, RES.data.model);
  RES.htmlMsg = r.ok ? `${r.file}을(를) 브라우저로 열었어요` : r.error;
  renderTabsRight();
}

function inline(t) {
  // 쪽수 자리의 빈 표시 '(p.-)'·'(p.? 없음)'은 쪽수가 아니므로 지운다(note_html.NO_PAGE 와 같은 규칙)
  let h = esc(t.replace(/\s*\(\s*p\.\s*[-–—?]*\s*(?:없음)?\s*\)/g, '')).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>');
  h = h.replace(/\[(\d{1,2}:\d{2}(?::\d{2})?)\]/g, '<span class="tsr">$1</span>'); // 받아쓰기 시각 [mm:ss]
  return h.replace(PAGE_RE, m => pagesOf(m).map(n => `<button class="chip pg" data-page="${n}" title="PDF ${n}쪽 보기">p.${n}</button>`).join(' '));
}
// '강의에서 한 말:'·'예시:' 줄은 설명 문장이 아니므로 녹음만 근거로 세지 않는다(gui_api.note_stats · html 노트와 같은 규칙)
const SAID_RE = /^(강의에서 한 말|예시)\s*[:：]/;

// 노트 양식(docs/design.md 5.4)에 맞춘 작은 마크다운 그리기: 제목·목록·굵게·인용(출처 줄).
// 양식의 강조 절과 '**강조**' 줄은 흰 줄 상자(★ 강조)로, PDF를 넣고 만든 노트의 '개념 정리'에서 쪽수가 없는 설명 문장은
// 보통 문장 그대로 두고 끝에 작은 호박색 「! 녹음만 근거」 이름표만 붙인다(html 노트도 같다).
function renderNote(md, hasPdf) {
  const out = [];
  let list = null, section = '';
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const raw of md.split('\n')) {
    const line = raw.replace(/\s+$/, '');
    let m;
    if (!line.trim()) { close(); continue; }
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) {
      close();
      if (m[1].length === 2) section = m[2].trim();
      const tag = ['h3', 'h4', 'h5', 'h5'][m[1].length - 1];
      out.push(`<${tag}>${inline(m[2])}</${tag}>`);
    } else if ((m = line.match(/^>\s?(.*)$/))) {
      close();
      out.push(`<p class="meta">${inline(m[1])}</p>`);
    } else if ((m = line.match(/^(\s*)([-*]|\d+[.)])\s+(.*)$/))) {
      let text = m[3];
      const emph = (section === '교수님 강조' && !/강조한 부분 없음/.test(text)) || /^\*\*강조\*\*/.test(text);
      if (emph) {
        close();
        text = text.replace(/^\*\*강조\*\*\s*[:：]?\s*/, '');
        out.push(`<div class="hl"><em>★ 강조</em>${inline(text)}</div>`);
        continue;
      }
      const kind = /\d/.test(m[2]) ? 'ol' : 'ul';
      if (list !== kind) { close(); out.push(`<${kind}>`); list = kind; }
      const said = SAID_RE.exec(text);
      const warn = hasPdf && section === '개념 정리' && !said && !text.match(PAGE_RE) ? '<span class="mt w">! 녹음만 근거</span>' : '';
      const indent = Math.min(3, Math.floor(m[1].length / 2));
      const body = said ? `<span class="said">${esc(said[1])}</span>${inline(text.slice(said[0].length).trim())}` : inline(text);
      out.push(`<li${indent ? ` style="margin-left:${indent * 16}px"` : ''}>${body}${warn}</li>`);
    } else {
      close();
      out.push(`<p>${inline(line)}</p>`);
    }
  }
  close();
  return out.join('');
}

function pageExcerpt(md, n) {
  for (const line of md.split('\n')) {
    const refs = line.match(PAGE_RE);
    if (refs && refs.some(r => pagesOf(r).includes(String(n)))) {
      return line.replace(PAGE_RE, '').replace(/\*\*/g, '').replace(/^[\s>#*\-\d.)]+/, '').trim();
    }
  }
  return '';
}

function renderPdfPanel() {
  const d = RES.data;
  $('#pdf-label').textContent = d.pdf ? `${d.pdf.name} (${d.pdf.pages}쪽)` : '';
  const pages = d.stats.pages;
  $('#prows').innerHTML = pages.map(n => `<button class="prow" data-page="${n}"><span class="chip pg">p.${n}</span><p>${esc(pageExcerpt(d.note, n))}</p></button>`).join('');
  let msg = '';
  if (!pages.length) msg = d.stats.has_pdf ? '노트에 쪽수 표시가 없어요.' : 'PDF 없이 만든 노트라 쪽수 대조가 없어요.';
  else if (!d.pdf) msg = '쪽 그림을 보려면 ① 넣기에서 이 강의의 PDF를 고르세요.';
  // 노트를 만든 PDF 와 지금 고른 PDF 가 다르면 쪽 그림을 그리지 않는다(gui_api._note_pdf)
  else if (!d.pdf.ok) msg = d.pdf.hint;
  else msg = '쪽수 표시를 누르면 그 쪽이 여기에 보여요.';
  // 파일 이름은 한 덩어리로(이름 속 '-'에서 줄이 갈리지 않게), 칸보다 길 때만 나눈다
  const html = d.pdf && !d.pdf.ok ? esc(msg).replace(esc(d.pdf.name), `<span class="fname">${esc(d.pdf.name)}</span>`) : esc(msg);
  $('#pview').innerHTML = `<div class="cap2">${html}</div>`;
}

async function selectPage(n) {
  n = Number(n);
  RES.page = n;
  // 쪽 그림을 그릴 수 없으면(노트를 만든 PDF 가 아님) 줄을 '고름'으로 칠하지 않는다 — 그 쪽을 보여 주는 것처럼 보이지 않게
  const can = Boolean(RES.data.pdf && RES.data.pdf.ok);
  $$('#prows .prow').forEach(r => r.classList.toggle('on', can && Number(r.dataset.page) === n));
  const row = $(`#prows .prow[data-page="${n}"]`);
  if (row) row.scrollIntoView({block: 'nearest'});
  if (!can) return;
  const view = $('#pview');
  if (!RES.cache[n]) {
    view.innerHTML = `<div class="cap2">p.${n} 불러오는 중…</div>`;
    const r = await api.pdf_page(n);
    if (!r.ok) { if (RES.page === n) view.innerHTML = `<div class="cap2">${esc(r.error)}</div>`; return; }
    RES.cache[n] = r.png;
  }
  if (RES.page === n) view.innerHTML = `<img alt="PDF ${n}쪽" src="data:image/png;base64,${RES.cache[n]}">`;
}

function onResultClick(e) {
  const pg = e.target.closest('[data-page]');
  if (pg) { if (RES.tab !== 'note') setTab('note'); selectPage(pg.dataset.page); return; }
  const q = e.target.closest('[data-q]');
  if (q) { RES.q = Number(q.dataset.q); if (RES.tab !== 'quiz') setTab('quiz'); renderQuiz(); }
}

function renderQuiz() {
  const d = RES.data;
  const qs = d.questions;
  if (!qs.length) {
    $('#qlist').innerHTML = '';
    $('#qbody').innerHTML = `<div class="empty-note">${esc(d.questions_error || '예상 문제 파일이 아직 없어요.')}</div>`;
    return;
  }
  $('#qlist').innerHTML = qs.map((q, i) => `<button class="q${i === RES.q ? ' on' : ''}" data-q="${i}"><em>Q${i + 1}</em><span>${esc(q.question)}</span>${qScore(i)}</button>`).join('');
  const q = qs[RES.q], show = !!RES.showAns[RES.q];
  const pages = (q.pages || []).map(n => `<button class="chip pg" data-page="${n}" title="노트의 PDF 대조로">p.${n}</button>`).join('');
  const byChoice = isChoice(q);
  const choices = (q.choices || []).length
    ? `<div class="choices"${byChoice ? ' role="radiogroup" aria-label="보기"' : ''}>${q.choices.map((c, i) => byChoice
      ? `<button class="choice${String(RES.answers[RES.q]) === String(i) ? ' sel' : ''}" data-choice="${i}" role="radio"><i>${i + 1}</i><span>${esc(c)}</span></button>`
      : `<div class="choice"><i>${i + 1}</i><span>${esc(c)}</span></div>`).join('')}</div>` : '';
  $('#qbody').innerHTML = `
    <div class="qhead"><span>Q${RES.q + 1} · ${esc(q.type)}</span>${pages ? `<span>·</span>${pages}<span>· 근거 쪽을 누르면 노트의 PDF 대조로 가요</span>` : ''}</div>
    <div class="qtext">${esc(q.question)}</div>
    ${choices}
    ${byChoice ? '' : `<textarea id="q-answer" class="answer-box" rows="3" placeholder="내 답을 적어 보세요">${esc(RES.answers[RES.q] || '')}</textarea>`}
    ${gradeResult(RES.q)}
    ${show ? `<div class="ans"><h6>모범 답안</h6>${esc(q.answer)}</div><div class="ans"><h6>채점 기준</h6>${esc(q.rubric)}</div>` : ''}
    <div style="display:flex;gap:10px"><button class="btn p" id="q-grade">채점하기</button><button class="btn" id="q-ans">${show ? '모범 답안 숨기기' : '모범 답안 보기'}</button><button class="btn" id="q-next"${RES.q >= qs.length - 1 ? ' disabled' : ''}>다음 문제 ▸</button></div>`;
  $('#q-ans').onclick = () => { RES.showAns[RES.q] = !show; renderQuiz(); };
  $('#q-next').onclick = () => { RES.q = Math.min(qs.length - 1, RES.q + 1); renderQuiz(); };
  bindGrade(q);
  renderTabsRight();
}

// ── 채점 ──────────────────────────────────────────────────
// 객관식은 파이썬이 정답 보기와 맞춰 보고(LLM 안 부름), 단답형·서술형은 노트를 만든 모델에게 한 번 묻는다.
// 채점 결과는 화면에만 두고 파일로 저장하지 않는다.
const isChoice = q => q.type === '객관식' && (q.choices || []).length > 0;
const scoreCls = g => (g.score >= g.max * 0.6 ? 'ok' : g.score > 0 ? 'warn' : 'err');

function qScore(i) {
  const g = RES.grades[i];
  return g ? `<span class="chip ${scoreCls(g)} sc">${g.score}/${g.max}</span>` : '';
}

function gradeResult(i) {
  if (RES.gradeErr[i]) return `<div class="gerr">${esc(RES.gradeErr[i])}</div>`;
  const g = RES.grades[i];
  if (!g) return '';
  const who = g.by === 'app' ? '앱이 정답 보기와 맞춰 봤어요' : `채점 기준에 맞춰 ${esc(RES.data.label)}이(가) 매겼어요`;
  return `<div class="card gcard">
    <div style="display:flex;align-items:baseline;gap:12px;margin-bottom:6px"><span class="score">${g.score} / ${g.max}점</span><span class="cap2">${who}</span></div>
    ${g.criteria.map(c => `<div class="rub"><i style="color:var(--${c.ok ? 'sg' : 'err'})">${c.ok ? '✓' : '✗'}</i><span><b>${esc(c.text)}</b>${c.reason ? ' — ' + esc(c.reason) : ''}</span></div>`).join('')}
    ${g.feedback ? `<div class="cap2" style="margin-top:6px">${esc(g.feedback)}</div>` : ''}</div>`;
}

function bindGrade(q) {
  const i = RES.q;
  $$('#qbody [data-choice]').forEach(b => b.onclick = () => { RES.answers[i] = b.dataset.choice; renderQuiz(); });
  const box = $('#q-answer');
  if (box) box.addEventListener('input', () => { RES.answers[i] = box.value; });
  $('#q-grade').onclick = async () => {
    const btn = $('#q-grade');
    btn.disabled = true;
    btn.textContent = isChoice(q) ? '맞춰 보는 중…' : '채점하는 중…';
    const answer = isChoice(q) ? String(RES.answers[i] ?? '') : (box ? box.value : '');
    const r = await api.grade(RES.data.title, RES.data.model, i, answer);
    if (r.ok) { RES.grades[i] = r; delete RES.gradeErr[i]; } else RES.gradeErr[i] = r.error;
    if (RES.q === i && RES.tab === 'quiz') renderQuiz();
    renderGradeTab();
  };
}

function renderGradeTab() {
  const qs = RES.data.questions;
  const done = Object.keys(RES.grades).map(Number);
  const got = done.reduce((a, i) => a + RES.grades[i].score, 0), max = done.reduce((a, i) => a + RES.grades[i].max, 0);
  $('#gsum').innerHTML = `
    <div style="margin-bottom:4px"><div class="ttl">채점 결과</div><div class="cap2">채점한 문제 ${done.length} / ${qs.length}개${done.length ? ` · 합계 ${got} / ${max}점` : ''} · 결과는 화면에만 보이고 파일로 저장하지 않아요</div></div>
    ${qs.map((q, i) => `<button class="q" data-q="${i}"><em>Q${i + 1}</em><span>${esc(q.question)}</span>${qScore(i) || '<span class="chip sc">채점 전</span>'}</button>`).join('')}
    ${qs.length ? '' : `<div class="empty-note">${esc(RES.data.questions_error || '예상 문제 파일이 아직 없어요.')}</div>`}`;
  renderTabsRight();
}
