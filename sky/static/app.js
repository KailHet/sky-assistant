/* Sky — web UI (vanilla JS, no dependencies) */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const ACTIVE_STATUSES = ['running', 'paused', 'waiting', 'stopping'];
  const I18N = { lang: 'en', defaultLang: 'en', strings: {}, fallback: {}, languages: [] };

  function i18nGet(dict, key) {
    if (!dict || !key) return undefined;
    let cur = dict;
    const parts = String(key).split('.');
    for (let i = 0; i < parts.length; i++) {
      if (cur == null || typeof cur !== 'object') return undefined;
      cur = cur[parts[i]];
    }
    return typeof cur === 'string' ? cur : undefined;
  }

  function t(key, vars, fallback) {
    let s = i18nGet(I18N.strings, key);
    if (s === undefined) s = i18nGet(I18N.fallback, key);
    if (s === undefined) s = fallback != null ? String(fallback) : key;
    if (vars) {
      s = s.replace(/\{(\w+)\}/g, (m, name) => (vars[name] != null ? String(vars[name]) : m));
    }
    return s;
  }

  async function loadI18n() {
    try {
      const res = await fetch('/api/i18n', { headers: { 'Accept': 'application/json' } });
      const data = await res.json();
      if (data && data.ok !== false) {
        I18N.lang = data.lang || data.default || 'en';
        I18N.defaultLang = data.default || 'en';
        I18N.strings = data.strings || {};
        I18N.fallback = data.fallback || {};
        I18N.languages = data.languages || [];
      }
    } catch (e) { /* остаёмся на английском */ }
  }

  function applyI18n() {
    const vars = { path: '%USERPROFILE%\\.sky\\config.json' };
    document.querySelectorAll('[data-i18n]').forEach(el => {
      el.textContent = t(el.dataset.i18n, vars);
    });
    document.querySelectorAll('[data-i18n-html]').forEach(el => {
      el.innerHTML = t(el.dataset.i18nHtml, vars);
    });
    document.querySelectorAll('[data-i18n-title]').forEach(el => {
      el.title = t(el.dataset.i18nTitle, vars);
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
      el.placeholder = t(el.dataset.i18nPlaceholder, vars);
    });
    document.querySelectorAll('[data-i18n-alt]').forEach(el => {
      el.alt = t(el.dataset.i18nAlt, vars);
    });
    document.title = t('ui.title', vars);
    document.documentElement.lang = I18N.lang || 'en';
  }

  function fillUiLanguageSelect() {
    const sel = $('cfgUiLanguage');
    if (!sel) return;
    let html = '<option value="auto">' + esc(t('ui.settings.lang_auto', null, 'Auto (system language)')) + '</option>';
    (I18N.languages || []).forEach(l => {
      if (!l || !l.code) return;
      html += '<option value="' + esc(l.code) + '">' + esc(l.native_name || l.name || l.code) + '</option>';
    });
    sel.innerHTML = html;
  }

  function statusLabel(s) { return t('ui.status.' + s, null, s); }
  function actionStatusLabel(s) { return t('ui.action_status.' + s, null, s); }
  function catLabel(c) { return t('ui.cat.' + c, null, c); }

  function i18nDictEngines(dict, id) {
    const ve = dict && dict.voice_engines;
    return (ve && typeof ve[id] === 'string') ? ve[id] : undefined;
  }
  function engineName(id) {
    let s = i18nDictEngines(I18N.strings, id);
    if (s === undefined) s = i18nDictEngines(I18N.fallback, id);
    return s;
  }
  function engineLabel(e) { return engineName(e.id) || e.label || e.id; }
  function uiEngine(id) { return engineName(id) || id || ''; }

  function i18nDictModels(dict, engineId, modelId) {
    const vm = dict && dict.voice_models;
    const eng = vm && vm[engineId];
    return (eng && typeof eng[modelId] === 'string') ? eng[modelId] : undefined;
  }
  function modelName(engineId, modelId) {
    let s = i18nDictModels(I18N.strings, engineId, modelId);
    if (s === undefined) s = i18nDictModels(I18N.fallback, engineId, modelId);
    return s;
  }
  function modelLabel(engineId, m) {
    const tr = modelName(engineId, m.id);
    return tr !== undefined ? tr : (m.label || m.id);
  }
  function uiModel(engineId, modelId) {
    const tr = modelName(engineId, modelId);
    return tr !== undefined ? tr : (modelId || '');
  }

  const ACTION_GROUP_SLUGS = {
    'Мышь': 'mouse', 'Клавиатура и текст': 'keyboard', 'Окна и программы': 'apps',
    'Прочее': 'misc', 'Служебные (для нейросети)': 'internal',
  };
  function actionGroupLabel(g) {
    const slug = ACTION_GROUP_SLUGS[g] || g;
    const tr = i18nGet(I18N.strings, 'actions.groups.' + slug);
    if (tr !== undefined) return tr;
    const fb = i18nGet(I18N.fallback, 'actions.groups.' + slug);
    return fb !== undefined ? fb : g;
  }
  function actionTitle(a) {
    const tr = i18nGet(I18N.strings, 'actions.items.' + a.cmd + '.title');
    if (tr !== undefined) return tr;
    const fb = i18nGet(I18N.fallback, 'actions.items.' + a.cmd + '.title');
    return fb !== undefined ? fb : (a.title || a.cmd);
  }
  function actionHint(a) {
    const tr = i18nGet(I18N.strings, 'actions.items.' + a.cmd + '.hint');
    if (tr !== undefined) return tr;
    const fb = i18nGet(I18N.fallback, 'actions.items.' + a.cmd + '.hint');
    return fb !== undefined ? fb : (a.hint || '');
  }
  const ICONS = {
    mouse: '🖱️', keyboard: '⌨️', wait: '⏳', zoom: '🔍', say: '💬', note: '📝',
    done: '✅', ask: '❓', clip: '📋', open: '📂', shell: '⚙️', error: '⛔', unknown: '❔',
  };

  const S = {
    state: null,
    logs: [],
    config: null,
    hotkeys: { stop: false, pause: false, stop_combo: 'F12', pause_combo: 'Ctrl+Alt+P' },
    voice: null,
    voiceDevices: [],
    voiceDevicesLoaded: false,
    lastVoiceCommand: '',
    models: [],
    modelsTotal: 0,
    modelsFetched: 0,
    modelsLoading: false,
    modelsError: '',
    modelSearch: '',
    selectedModel: '',
    filter: 'all',
    search: '',
    viewingRun: 'current',
    runLogs: null,
    tlNodes: new Map(),
    pendingKey: null,
    updateInfo: null,
    updateChecked: false,
    updateBusy: false,
    thoughtsCollapsed: localStorage.getItem('sky.thoughts') === '1',
    tts: localStorage.getItem('sky.tts') === '1',
    spoken: new Set(),
    logRenderCount: 0,
    runs: [],
    presets: [],
    lastActions: [],
    lastMeta: {},
    monitors: [],
    actions: [],
    presetShotSize: null,
    presetEditing: null,
  };

  // ---------- утилиты ----------
  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function fmtInt(n) { return Number(n || 0).toLocaleString(I18N.lang === 'ru' ? 'ru-RU' : 'en-US'); }
  function fmtTokens(n) {
    n = Number(n || 0);
    if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
    if (n >= 1e4) return (n / 1e3).toFixed(1) + 'k';
    return fmtInt(n);
  }
  function fmtCost(v) {
    if (v == null || isNaN(v)) return '—';
    v = Number(v);
    if (v === 0) return '0';
    if (v < 0.01) return v.toFixed(5).replace(/0+$/, '').replace(/\.$/, '');
    if (v < 1) return v.toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
    return v.toFixed(2);
  }
  function fmtPrice(p) {
    if (p == null) return '—';
    p = Number(p);
    if (p >= 100) return p.toFixed(0);
    if (p >= 1) return p.toFixed(2);
    if (p >= 0.01) return p.toFixed(3);
    return p.toPrecision(2);
  }
  function fmtCtx(n) {
    n = Number(n || 0);
    if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
    if (n >= 1000) return Math.round(n / 1000) + 'K';
    return String(n);
  }
  function fmtTime(ts) {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    const p = (x) => String(x).padStart(2, '0');
    return `${p(d.getDate())}.${p(d.getMonth() + 1)} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }
  function fmtDur(sec) {
    sec = Math.max(0, Math.floor(sec));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return (h ? h + ':' + String(m).padStart(2, '0') : String(m)) + ':' + String(s).padStart(2, '0');
  }
  function stickBottom(el, slack) {
    if (!el) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < (slack || 70)) el.scrollTop = el.scrollHeight;
  }
  function toast(text, kind) {
    const box = $('toasts');
    const el = document.createElement('div');
    el.className = 'toast' + (kind ? ' ' + kind : '');
    el.textContent = text;
    box.appendChild(el);
    setTimeout(() => { el.style.transition = 'opacity .3s'; el.style.opacity = '0'; setTimeout(() => el.remove(), 320); }, kind === 'error' ? 6000 : 3500);
  }
  async function api(path, opts) {
    const res = await fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts || {}));
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok || (data && data.ok === false)) {
      const msg = (data && (data.error || data.message)) || t('ui.toasts.network_error', { status: res.status });
      const err = new Error(msg);
      err.data = data;
      throw err;
    }
    return data;
  }
  function post(path, body) {
    return api(path, { method: 'POST', body: JSON.stringify(body || {}) });
  }

  // ---------- статус и шапка ----------
  function isActive(status) { return ACTIVE_STATUSES.indexOf(status) >= 0; }

  function renderHeader() {
    const st = S.state || {};
    const status = st.status || 'idle';
    $('statusPill').dataset.status = status;
    const label = statusLabel(status);
    $('statusText').textContent = label;
    const hk = S.hotkeys || {};
    const stopCombo = hk.stop_combo || 'F12';
    const pauseCombo = hk.pause_combo || 'Ctrl+Alt+P';
    let hkTitle;
    if (hk.stop || hk.pause) {
      const parts = [];
      if (hk.stop) parts.push(t('ui.hotkeys.stop_desc', { combo: stopCombo }));
      if (hk.pause) parts.push(t('ui.hotkeys.pause_desc', { combo: pauseCombo }));
      hkTitle = parts.join(', ');
    } else {
      hkTitle = t('ui.hotkeys.unavailable');
    }
    $('statusPill').title = hkTitle;
    const hint = $('hotkeyHint');
    if (hint) {
      const parts = [];
      if (hk.stop) parts.push(t('ui.hotkeys.stop_short', { combo: stopCombo }));
      if (hk.pause) parts.push(t('ui.hotkeys.pause_short', { combo: pauseCombo }));
      hint.textContent = parts.length ? parts.join(' · ') : t('ui.hotkeys.unavailable_short');
      hint.title = hkTitle;
    }

    const active = isActive(status);
    $('btnStart').disabled = active;
    $('btnStop').disabled = !active;
    const canPause = active && (status === 'running' || status === 'paused');
    $('btnPause').disabled = !canPause;
    $('btnPause').textContent = status === 'paused' ? t('ui.composer.resume') : t('ui.composer.pause');

    const cfg = S.config;
    if (cfg) {
      $('modelChipText').textContent = cfg.model || '—';
      $('modelChip').title = t('ui.header.model_chip_value', { model: cfg.model || '—' });
      $('keyBanner').classList.toggle('hidden', !!cfg.has_key);
    }
    $('turnBadge').textContent = t('ui.right.turn', { n: st.turn || 0 }) + (st.max_turns ? ' / ' + st.max_turns : '');
    $('dryRun').checked = !!st.dry_run && active;
    renderStats();
    renderCaption();
  }

  function renderStats() {
    const st = S.state || {};
    const stats = st.stats || {};
    const parts = [];
    if (st.turn || isActive(st.status)) {
      parts.push(`<span class="st">${esc(t('ui.stats.turns'))} <b>${st.turn || 0}${st.max_turns ? ' / ' + st.max_turns : ''}</b></span>`);
    }
    if ((stats.actions || 0) > 0 || isActive(st.status)) {
      parts.push(`<span class="st">${esc(t('ui.stats.actions'))} <b>${stats.actions || 0}</b></span>`);
    }
    if ((stats.prompt_tokens || 0) + (stats.completion_tokens || 0) > 0) {
      parts.push(`<span class="st" title="${esc(t('ui.stats.tokens_title'))}">${esc(t('ui.stats.tokens'))} <b>${fmtTokens(stats.prompt_tokens)} → ${fmtTokens(stats.completion_tokens)}</b></span>`);
    }
    if (stats.cost_known) {
      parts.push(`<span class="st" title="${esc(t('ui.stats.cost_title'))}">${esc(t('ui.stats.cost'))} <b>~${fmtCost(stats.cost)}</b></span>`);
    }
    if (st.started_at) {
      const end = st.finished_at || (Date.now() / 1000);
      const sec = Math.max(0, end - st.started_at);
      parts.push(`<span class="st">${esc(t('ui.stats.time'))} <b>${fmtDur(sec)}</b></span>`);
    }
    $('statsBar').innerHTML = parts.join('');
  }

  function renderCaption() {
    const st = S.state || {};
    const win = st.active_window;
    if (win && (win.title || win.exe)) {
      $('capWindow').textContent = '🪟 ' + (win.title || t('ui.shot.unnamed')) + (win.exe ? ' — ' + win.exe : '');
      $('capWindow').title = (win.title || '') + (win.exe ? ' (' + win.exe + ')' : '');
    } else {
      $('capWindow').textContent = t('ui.shot.cap_window_none');
    }
    $('capCursor').textContent = st.cursor ? t('ui.shot.cursor', { x: st.cursor[0], y: st.cursor[1] }) : '';
    $('capSize').textContent = (st.shot_size && st.shot_size[0]) ? t('ui.shot.size', { w: st.shot_size[0], h: st.shot_size[1] }) : '';
    const held = st.held || {};
    const parts = [];
    if (held.keys && held.keys.length) parts.push(t('ui.shot.keys', { list: held.keys.join(', ') }));
    if (held.mouse && held.mouse.length) parts.push(t('ui.shot.mouse', { list: held.mouse.join(', ') }));
    $('capHeld').textContent = parts.length ? t('ui.shot.held', { text: parts.join('; ') }) : '';
  }

  // ---------- голосовое управление ----------
  function renderVoice() {
    const v = S.voice;
    const btn = $('btnVoice');
    const bar = $('voiceBar');
    if (!btn || !bar) return;
    const state = (v && v.state) || 'off';
    const running = !!(v && v.running);
    const active = !!(S.state && isActive(S.state.status));
    btn.dataset.state = state;
    btn.classList.toggle('on', running);
    btn.title = running ? t('ui.voice.btn_title_on') : t('ui.voice.btn_title_off');
    if (!v) { bar.classList.add('hidden'); return; }
    if (state === 'off') { bar.classList.add('hidden'); return; }
    bar.classList.remove('hidden');
    bar.dataset.state = state;
    const title = $('voiceTitle');
    const sub = $('voiceSub');
    const heard = $('voiceHeard');
    const prog = $('voiceProgress');
    const fill = $('voiceProgressFill');
    const mic = $('voiceMic');
    let vTitle = '', s = '', h = '';
    prog.classList.add('hidden');
    if (state === 'loading') {
      vTitle = t('ui.voice.state_loading_title');
      s = t('ui.voice.state_loading_sub', { engine: uiEngine(v.engine || 'tinyasr'), model: uiModel(v.engine || 'tinyasr', v.model || '') });
    } else if (state === 'downloading') {
      const dl = v.download || {};
      const pct = dl.total ? Math.min(100, Math.round(dl.done * 100 / dl.total)) : 0;
      vTitle = t('ui.voice.state_downloading_title', { pct: dl.total ? pct + '%' : '' });
      s = t('ui.voice.state_downloading_sub', { engine: uiEngine(v.engine || 'tinyasr'), model: uiModel(v.engine || 'tinyasr', v.model || ''), mb: v.model_size_mb || 32 });
      prog.classList.remove('hidden');
      fill.style.width = (dl.total ? pct : 5) + '%';
    } else if (state === 'listening') {
      const words = (v.wake_words && v.wake_words.length ? v.wake_words : [t('ui.voice.wake_default')]).map(x => '«' + x.trim() + '»').join(', ');
      vTitle = t('ui.voice.state_listening_title') + (v.device_name ? ' · ' + v.device_name : '');
      s = t('ui.voice.state_listening_sub', { words: words });
      if (active) s += t('ui.voice.state_listening_active');
      if (!v.deps) s = t('ui.voice.deps_hint', null, v.deps_hint || '');
    } else if (state === 'awake') {
      vTitle = t('ui.voice.state_awake_title');
      s = t('ui.voice.state_awake_sub', { timeout: v.timeout || 8 });
    } else if (state === 'error') {
      vTitle = t('ui.voice.state_error_title');
      s = v.error || t('ui.voice.state_error_sub');
    }
    if (v.partial) h = '«' + v.partial + '»';
    else if (v.last_text && state === 'listening') h = t('ui.voice.heard', { text: v.last_text });
    if (v.wake_hits || v.commands) {
      s += (s ? ' · ' : '') + t('ui.voice.stats_suffix', { wake: v.wake_hits || 0, cmd: v.commands || 0 });
    }
    title.textContent = vTitle;
    sub.textContent = s;
    sub.style.color = state === 'error' ? 'var(--red)' : '';
    heard.textContent = h;
    heard.title = h;
    mic.textContent = state === 'awake' ? '🔔' : (state === 'error' ? '⚠️' : '🎤');
    renderVoiceModelStatus();
  }

  function renderVoiceModelStatus() {
    const el = $('voiceModelStatus');
    if (!el) return;
    const v = S.voice;
    const engine = (v && v.engine) || 'tinyasr';
    const model = (v && v.model) || 'en-ru-uk';
    const mb = (v && v.model_size_mb) || 32;
    let msg = t('ui.voice.model_status', { engine: uiEngine(engine), model: uiModel(engine, model), mb: mb });
    if (v && v.deps === false) msg = '⚠️ ' + t('ui.voice.deps_hint', null, v.deps_hint || '');
    else if (v && v.model_ready) msg += t('ui.voice.model_ready');
    else msg += t('ui.voice.model_download');
    el.textContent = msg;
  }

  // ---------- выбор движка и модели распознавания ----------
  function voiceEngineList() {
    return (S.voice && Array.isArray(S.voice.engines)) ? S.voice.engines : [];
  }

  function voiceEngineInfo(id) {
    return voiceEngineList().find(e => e.id === id) || null;
  }

  function fillVoiceModels(engineId, modelId) {
    const sel = $('cfgVoiceModel');
    if (!sel) return;
    const info = voiceEngineInfo(engineId);
    const models = (info && info.models) || [];
    if (!models.length) {
      sel.innerHTML = '<option value="">' + esc(t('ui.voice.default_option')) + '</option>';
      sel.value = '';
      return;
    }
    sel.innerHTML = models.map(m => {
      const label = (m.ready ? '✅ ' : '') + modelLabel(engineId, m) + (m.ready ? '' : t('ui.voice.download_suffix', { mb: m.size_mb })) + (m.default ? t('ui.voice.default_suffix') : '');
      return '<option value="' + esc(m.id) + '">' + esc(label) + '</option>';
    }).join('');
    const ids = models.map(m => m.id);
    if (modelId && ids.includes(modelId)) {
      sel.value = modelId;
    } else {
      const def = models.find(m => m.default) || models[0];
      sel.value = def ? def.id : '';
    }
  }

  function fillVoiceEngines(engineId, modelId) {
    const sel = $('cfgVoiceEngine');
    if (!sel) return;
    const list = voiceEngineList();
    if (!list.length) {
      sel.innerHTML = '<option value="tinyasr">TinyASR</option>';
      sel.value = 'tinyasr';
    } else {
      sel.innerHTML = list.map(e => {
        const label = engineLabel(e) + (e.deps === false ? t('ui.voice.no_deps_suffix') : '');
        return '<option value="' + esc(e.id) + '">' + esc(label) + '</option>';
      }).join('');
      const ids = list.map(e => e.id);
      sel.value = (engineId && ids.includes(engineId)) ? engineId : ids[0];
    }
    fillVoiceModels(sel.value, modelId || '');
  }

  function refreshVoiceStatusForSettings() {
    api('/api/voice/status').then(data => {
      if (data && data.voice) {
        S.voice = data.voice;
        const cfg = S.config || {};
        fillVoiceEngines(cfg.voice_engine || 'tinyasr', cfg.voice_model || '');
        renderVoiceModelStatus();
      }
    }).catch(() => {});
  }

  function toggleVoice() {
    const v = S.voice || {};
    const running = !!v.running;
    const path = running ? '/api/voice/stop' : '/api/voice/start';
    $('btnVoice').disabled = true;
    post(path, {}).then(data => {
      if (data.voice) S.voice = data.voice;
      if (data.config) S.config = data.config;
      $('btnVoice').disabled = false;
      renderVoice();
      if (!running) toast(t('ui.voice.toast_on'), 'ok');
      else toast(t('ui.voice.toast_off'), '');
    }).catch(e => {
      $('btnVoice').disabled = false;
      toast(t('ui.voice.toast_toggle_fail', { error: e.message }), 'error');
    });
  }

  function fetchVoiceDevices() {
    const sel = $('cfgVoiceDevice');
    if (!sel) return;
    api('/api/voice/devices').then(data => {
      S.voiceDevices = data.devices || [];
      S.voiceDevicesLoaded = true;
      const cur = sel.value || (S.config && S.config.voice_device) || '';
      let html = '<option value="">' + esc(t('ui.voice.system_default')) + '</option>';
      let found = cur === '';
      S.voiceDevices.forEach(d => {
        const label = d.name + (d.hostapi ? ' — ' + d.hostapi : '') + ' (#' + d.index + ')';
        if (String(d.index) === String(cur)) found = true;
        html += `<option value="${esc(String(d.index))}">${esc(label)}</option>`;
      });
      if (cur && !found) html += `<option value="${esc(cur)}">${esc(cur)}</option>`;
      sel.innerHTML = html;
      sel.value = cur;
    }).catch(() => { /* список недоступен — останется системный */ });
  }

  // ---------- скриншот и оверлей ----------
  function setShot(url, w, h) {
    if (!url) return;
    const img = $('shotImg');
    $('shotInner').classList.add('visible');
    $('shotEmpty').classList.add('hidden');
    img.onload = () => {
      $('overlay').setAttribute('viewBox', `0 0 ${img.naturalWidth} ${img.naturalHeight}`);
      renderOverlay();
      const flash = $('shotFlash');
      flash.classList.remove('go');
      void flash.offsetWidth;
      flash.classList.add('go');
    };
    img.src = url;
  }

  function renderOverlay() {
    const svg = $('overlay');
    const st = S.state;
    if (!st || !st.shot_size || !st.shot_size[0]) { svg.innerHTML = ''; return; }
    const sw = st.shot_size[0], sh = st.shot_size[1];
    svg.setAttribute('viewBox', `0 0 ${sw} ${sh}`);
    const r = Math.max(10, Math.round(Math.min(sw, sh) / 45));
    const fs = Math.max(13, Math.round(r * 1.1));
    const entries = (st.timeline || []).filter(e => e.kind === 'action' && e.marker && e.turn === st.turn);
    let out = '';
    entries.forEach((e, i) => {
      const m = e.marker || {};
      const dim = (e.status === 'fail' || e.status === 'blocked');
      const op = dim ? 0.4 : (0.65 + 0.35 * (i + 1) / entries.length);
      const num = i + 1;
      const badge = (x, y, color) => {
        out += `<g opacity="${op}"><circle cx="${x}" cy="${y}" r="${fs * 0.78}" fill="#0b1320" stroke="${color}" stroke-width="${Math.max(1.5, r * 0.12)}"/>` +
          `<text x="${x}" y="${y}" text-anchor="middle" dominant-baseline="central" fill="${color}" font-size="${fs}" font-weight="700" font-family="Segoe UI, Arial, sans-serif">${num}</text></g>`;
      };
      const stroke = Math.max(2, r * 0.16);
      if (m.kind === 'click') {
        const color = m.button === 'right' ? '#fbbf24' : (m.button === 'middle' ? '#a78bfa' : '#f87171');
        out += `<g opacity="${op}"><circle cx="${m.x}" cy="${m.y}" r="${r}" fill="${color}" fill-opacity="0.16" stroke="${color}" stroke-width="${stroke}"/>` +
          `<circle cx="${m.x}" cy="${m.y}" r="${Math.max(2, r * 0.14)}" fill="${color}"/>` +
          `<line x1="${m.x - r * 1.45}" y1="${m.y}" x2="${m.x - r * 1.05}" y2="${m.y}" stroke="${color}" stroke-width="${stroke}"/>` +
          `<line x1="${m.x + r * 1.05}" y1="${m.y}" x2="${m.x + r * 1.45}" y2="${m.y}" stroke="${color}" stroke-width="${stroke}"/>` +
          `<line x1="${m.x}" y1="${m.y - r * 1.45}" x2="${m.x}" y2="${m.y - r * 1.05}" stroke="${color}" stroke-width="${stroke}"/>` +
          `<line x1="${m.x}" y1="${m.y + r * 1.05}" x2="${m.x}" y2="${m.y + r * 1.45}" stroke="${color}" stroke-width="${stroke}"/>`;
        if (m.count > 1) out += `<text x="${m.x + r * 1.25}" y="${m.y - r * 1.15}" fill="${color}" font-size="${fs}" font-weight="700" font-family="Segoe UI, Arial, sans-serif">×${m.count}</text>`;
        out += `</g>`;
        badge(m.x - r * 1.1 - fs, m.y - r * 1.1 - fs, color);
      } else if (m.kind === 'move') {
        const color = '#38bdf8';
        out += `<g opacity="${op}" stroke="${color}" stroke-width="${stroke}" fill="none">` +
          `<circle cx="${m.x}" cy="${m.y}" r="${r * 0.85}"/>` +
          `<line x1="${m.x - r * 1.4}" y1="${m.y}" x2="${m.x + r * 1.4}" y2="${m.y}"/>` +
          `<line x1="${m.x}" y1="${m.y - r * 1.4}" x2="${m.x}" y2="${m.y + r * 1.4}"/></g>`;
        badge(m.x + r * 1.2 + fs * 0.7, m.y - r * 1.2 - fs * 0.7, color);
      } else if (m.kind === 'drag') {
        const color = '#fbbf24';
        const ang = Math.atan2(m.y2 - m.y1, m.x2 - m.x1);
        const ah = r * 1.0;
        const ax = m.x2 - ah * Math.cos(ang - 0.45), ay = m.y2 - ah * Math.sin(ang - 0.45);
        const bx = m.x2 - ah * Math.cos(ang + 0.45), by = m.y2 - ah * Math.sin(ang + 0.45);
        out += `<g opacity="${op}"><line x1="${m.x1}" y1="${m.y1}" x2="${m.x2}" y2="${m.y2}" stroke="${color}" stroke-width="${stroke}" stroke-dasharray="${r * 0.45} ${r * 0.3}"/>` +
          `<polygon points="${m.x2},${m.y2} ${ax},${ay} ${bx},${by}" fill="${color}"/>` +
          `<circle cx="${m.x1}" cy="${m.y1}" r="${r * 0.55}" fill="none" stroke="${color}" stroke-width="${stroke}"/>` +
          `<circle cx="${m.x2}" cy="${m.y2}" r="${r * 0.25}" fill="${color}" fill-opacity="0"/></g>`;
        badge(m.x1 - r * 1.1 - fs, m.y1 - r * 1.1 - fs, color);
      } else if (m.kind === 'scroll') {
        const color = '#34d399';
        const arrow = m.dy > 0 ? '↓' : (m.dy < 0 ? '↑' : (m.dx > 0 ? '→' : '←'));
        out += `<g opacity="${op}"><circle cx="${m.x}" cy="${m.y}" r="${r}" fill="${color}" fill-opacity="0.12" stroke="${color}" stroke-width="${stroke}"/>` +
          `<text x="${m.x}" y="${m.y}" text-anchor="middle" dominant-baseline="central" fill="${color}" font-size="${fs * 1.5}" font-weight="700" font-family="Segoe UI, Arial, sans-serif">${arrow}</text>` +
          `<text x="${m.x + r * 1.35}" y="${m.y + fs * 0.4}" fill="${color}" font-size="${fs}" font-weight="600" font-family="Segoe UI, Arial, sans-serif">${m.dx || m.dy}</text></g>`;
        badge(m.x - r * 1.1 - fs, m.y - r * 1.1 - fs, color);
      } else if (m.kind === 'inspect') {
        const color = '#a78bfa';
        out += `<g opacity="${op}"><rect x="${m.x}" y="${m.y}" width="${m.w}" height="${m.h}" fill="${color}" fill-opacity="0.14" stroke="${color}" stroke-width="${stroke}" stroke-dasharray="${r * 0.4} ${r * 0.3}" rx="${r * 0.25}"/>` +
          `<text x="${m.x + m.w - r * 0.4}" y="${m.y + m.h - r * 0.2}" text-anchor="end" fill="${color}" font-size="${fs * 1.2}" font-family="Segoe UI, Arial, sans-serif">🔍</text></g>`;
        badge(m.x, m.y - fs * 0.9, color);
      }
    });
    svg.innerHTML = out;
  }

  // ---------- лента «что делает нейросеть» ----------
  function actionHtml(e) {
    const icon = ICONS[e.icon] || ICONS.unknown;
    const label = e.status ? actionStatusLabel(e.status) : '';
    const detailCls = e.status === 'fail' ? 'detail err' : 'detail';
    let html = `<div class="tl-action" data-status="${esc(e.status || '')}">` +
      `<div class="ico">${icon}</div>` +
      `<div class="body">` +
      `<div class="desc">${esc(e.desc || '')}</div>` +
      (e.raw ? `<div class="raw">${esc(e.raw)}</div>` : '') +
      (e.detail ? `<div class="${detailCls}">${esc(e.detail)}</div>` : '') +
      (e.image ? `<img class="thumb" src="${esc(e.image)}" alt="${esc(t('ui.right.zoom_alt'))}" loading="lazy">` : '') +
      `</div>` +
      `<div class="status">${esc(label)}</div>` +
      `</div>`;
    return html;
  }

  function entryHtml(e) {
    switch (e.kind) {
      case 'turn':
        return `<div class="tl-turn">${esc(e.text || t('ui.timeline.turn', { n: e.turn }))}</div>`;
      case 'action':
        return actionHtml(e);
      case 'note':
        return `<div class="tl-note">📝 ${esc(e.text)}</div>`;
      case 'plan':
        return `<div class="tl-plan"><div class="ttl">🧭 ${esc(t('ui.timeline.plan_title'))}` +
          (e.model ? ` <span class="st">${esc(e.model)}</span>` : '') +
          `</div><pre>${esc(e.text || '')}</pre></div>`;
      case 'say':
        return `<div class="tl-say">💬 ${esc(e.text)}</div>`;
      case 'answer':
        return `<div class="tl-answer">👤 ${esc(e.text)}</div>`;
      case 'done':
        return `<div class="tl-done"><div class="ttl">${esc(t('ui.timeline.done_title'))}</div>${esc(e.text || '')}</div>`;
      case 'error':
        return `<div class="tl-error">⛔ ${esc(e.text)}</div>`;
      case 'info':
        return `<div class="tl-info">ℹ️ ${esc(e.text)}</div>`;
      case 'ask':
      case 'confirm': {
        const isAsk = e.kind === 'ask';
        let stLabel = '';
        if (e.status === 'waiting') stLabel = t('ui.timeline.st_waiting');
        else if (e.status === 'answered') stLabel = t('ui.timeline.st_answered');
        else if (e.status === 'allowed') stLabel = t('ui.timeline.st_allowed');
        else if (e.status === 'denied') stLabel = t('ui.timeline.st_denied');
        else if (e.status === 'cancelled') stLabel = t('ui.timeline.st_cancelled');
        return `<div class="tl-ask" data-status="${esc(e.status || '')}">` +
          `<div class="ttl">${isAsk ? esc(t('ui.timeline.ask_title')) : esc(t('ui.timeline.confirm_title'))} <span class="st">${esc(stLabel)}</span></div>` +
          `<div>${esc(e.text || '')}</div>` +
          (e.answer != null && e.answer !== '' ? `<div class="ans">👤 ${esc(e.answer)}</div>` : '') +
          `</div>`;
      }
      default:
        return `<div class="tl-info">${esc(e.text || e.raw || JSON.stringify(e))}</div>`;
    }
  }

  function makeStepNode(e, isUpdate) {
    const wrap = document.createElement('div');
    wrap.className = 'tl-item' + (isUpdate ? ' noanim' : '');
    wrap.dataset.id = e.id;
    wrap.dataset.kind = e.kind;
    wrap.innerHTML = entryHtml(e);
    return wrap;
  }

  function upsertStep(e, opts) {
    opts = opts || {};
    const tl = $('timeline');
    const existing = S.tlNodes.get(e.id);
    const nearBottom = tl.scrollHeight - tl.scrollTop - tl.clientHeight < 90;
    if (existing && existing.parentNode) {
      const node = makeStepNode(e, true);
      existing.replaceWith(node);
      S.tlNodes.set(e.id, node);
    } else if (!opts.noAppend) {
      const node = makeStepNode(e, false);
      tl.appendChild(node);
      S.tlNodes.set(e.id, node);
      if (nearBottom || opts.forceScroll) tl.scrollTop = tl.scrollHeight;
    }
    $('tlEmpty').classList.add('hidden');
    // озвучка say/done
    if ((e.kind === 'say' || (e.kind === 'done' && e.ok !== false)) && !S.spoken.has(e.id)) {
      S.spoken.add(e.id);
      speak(e.text || '');
    }
    if (e.kind === 'turn') {
      // новый ход — очищаем старые метки
      renderOverlay();
    }
  }

  function renderTimelineFull() {
    const tl = $('timeline');
    const empty = $('tlEmpty');
    tl.innerHTML = '';
    tl.appendChild(empty);
    S.tlNodes.clear();
    const list = (S.state && S.state.timeline) || [];
    if (!list.length) { empty.classList.remove('hidden'); return; }
    empty.classList.add('hidden');
    const frag = document.createDocumentFragment();
    list.forEach(e => {
      const node = makeStepNode(e, true);
      frag.appendChild(node);
      S.tlNodes.set(e.id, node);
      if (e.kind === 'say' || (e.kind === 'done' && e.ok !== false)) S.spoken.add(e.id);
    });
    tl.appendChild(frag);
    tl.scrollTop = tl.scrollHeight;
  }

  function speak(text) {
    if (!S.tts || !text) return;
    try {
      if (!('speechSynthesis' in window)) return;
      const clean = String(text).replace(/\s+/g, ' ').trim();
      if (!clean) return;
      const u = new SpeechSynthesisUtterance(clean);
      u.lang = /[а-яё]/i.test(clean) ? 'ru-RU' : 'en-US';
      u.rate = 1.05;
      window.speechSynthesis.speak(u);
    } catch (e) { /* ignore */ }
  }

  // ---------- размышления и поток ответа ----------
  function setThoughtsCollapsed(collapsed) {
    S.thoughtsCollapsed = collapsed;
    localStorage.setItem('sky.thoughts', collapsed ? '1' : '0');
    $('thoughtsBox').classList.toggle('collapsed', collapsed);
    $('thoughtsToggle').textContent = collapsed ? t('ui.right.expand') : t('ui.right.collapse');
  }
  function resetThoughts() {
    $('thoughtsText').textContent = '';
    $('thoughtsBox').classList.add('empty');
    $('thoughtsInfo').textContent = '';
  }
  function appendThought(text) {
    const el = $('thoughtsText');
    el.textContent += text;
    $('thoughtsBox').classList.remove('empty');
    $('thoughtsInfo').textContent = t('ui.right.chars', { n: el.textContent.length });
    stickBottom(el, 40);
  }
  function resetStream() {
    $('streamText').textContent = '';
    $('streamInfo').textContent = '';
  }
  function appendStream(text) {
    const el = $('streamText');
    el.textContent += text;
    $('streamInfo').textContent = t('ui.right.chars', { n: el.textContent.length });
    stickBottom(el, 40);
  }

  // ---------- ожидание ответа/подтверждения ----------
  function renderPending() {
    const box = $('pendingBox');
    const p = S.state && S.state.pending;
    if (!p) {
      box.classList.add('hidden');
      box.innerHTML = '';
      S.pendingKey = null;
      return;
    }
    const key = p.kind + ':' + p.id;
    if (S.pendingKey === key) return;
    S.pendingKey = key;
    box.classList.remove('hidden');
    if (p.kind === 'ask') {
      const opts = Array.isArray(p.options) ? p.options : [];
      const optionsHtml = opts.length
        ? '<div class="pending-options">' + opts.map((o, i) =>
            `<button class="btn pending-option" data-idx="${i}"><span class="po-num">${i + 1}</span>${esc(o)}</button>`
          ).join('') + '</div>'
        : '';
      box.innerHTML = `<div class="pending-head">${esc(t('ui.pending.ask_head'))}</div>` +
        `<div class="pending-text">${esc(p.text || '')}</div>` +
        optionsHtml +
        `<div class="pending-row"><input type="text" id="pendingInput" placeholder="${esc(opts.length ? t('ui.pending.answer_placeholder_options') : t('ui.pending.answer_placeholder'))}" autocomplete="off">` +
        `<button class="btn primary" id="pendingSend">${esc(t('ui.pending.answer_btn'))}</button></div>` +
        `<span class="hint-inline">${esc(opts.length ? t('ui.pending.options_hint') : t('ui.pending.answer_hint'))}</span>`;
      const input = $('pendingInput');
      const sendValue = (text) => {
        post('/api/answer', { text }).then(() => {
          box.classList.add('hidden'); box.innerHTML = ''; S.pendingKey = null;
        }).catch(e => toast(e.message, 'error'));
      };
      const send = () => {
        const text = input.value.trim();
        if (!text) { input.focus(); return; }
        sendValue(text);
      };
      box.querySelectorAll('.pending-option').forEach(b => {
        b.onclick = () => sendValue(opts[parseInt(b.dataset.idx, 10)]);
      });
      $('pendingSend').onclick = send;
      input.onkeydown = (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); send(); } };
      setTimeout(() => { try { input.focus(); } catch (e) {} }, 30);
    } else {
      box.innerHTML = `<div class="pending-head">${esc(t('ui.pending.confirm_head'))}</div>` +
        `<div class="pending-text">${esc(p.text || '')}</div>` +
        `<div class="pending-row"><button class="btn primary" id="pendingYes">${esc(t('ui.pending.allow'))}</button>` +
        `<button class="btn danger" id="pendingNo">${esc(t('ui.pending.deny'))}</button></div>`;
      const done = (allow) => {
        post('/api/confirm', { allow }).then(() => {
          box.classList.add('hidden'); box.innerHTML = ''; S.pendingKey = null;
        }).catch(e => toast(e.message, 'error'));
      };
      $('pendingYes').onclick = () => done(true);
      $('pendingNo').onclick = () => done(false);
    }
  }

  // ---------- логи ----------
  function logMatches(entry) {
    if (S.filter === 'error') {
      if (entry.level !== 'error' && entry.level !== 'warn') return false;
    } else if (S.filter !== 'all' && entry.cat !== S.filter) {
      return false;
    }
    if (S.search) {
      const hay = (entry.msg || '') + ' ' + (entry.cat || '') + ' ' + (entry.data ? JSON.stringify(entry.data) : '');
      if (hay.toLowerCase().indexOf(S.search) < 0) return false;
    }
    return true;
  }

  function currentLogSource() {
    if (S.viewingRun === 'current') return S.logs;
    return S.runLogs || [];
  }

  function makeLogNodes(entry) {
    const frag = document.createDocumentFragment();
    const row = document.createElement('div');
    row.className = 'log-row lvl-' + (entry.level || 'info');
    const hasData = entry.data && Object.keys(entry.data).length > 0;
    row.innerHTML = `<span class="t">${esc((entry.clock || '').slice(0, 8))}</span>` +
      `<span class="c" data-cat="${esc(entry.cat || '')}" title="${esc(catLabel(entry.cat || ''))}">${esc(entry.cat || '')}</span>` +
      `<span class="m">${esc(entry.msg || '')}</span>` +
      (hasData ? `<button class="more" title="${esc(t('ui.logs.more_title'))}">▸</button>` : '');
    frag.appendChild(row);
    if (hasData) {
      const dataDiv = document.createElement('div');
      dataDiv.className = 'log-data hidden';
      dataDiv.textContent = JSON.stringify(entry.data, null, 2);
      const btn = row.querySelector('.more');
      btn.onclick = () => {
        const hidden = dataDiv.classList.toggle('hidden');
        btn.textContent = hidden ? '▸' : '▾';
      };
      frag.appendChild(dataDiv);
    }
    return frag;
  }

  function renderLogs() {
    const list = $('logList');
    list.innerHTML = '';
    const src = currentLogSource();
    const matched = src.filter(logMatches);
    const LIMIT = 600;
    const show = matched.slice(-LIMIT);
    const frag = document.createDocumentFragment();
    show.forEach(e => frag.appendChild(makeLogNodes(e)));
    list.appendChild(frag);
    list.scrollTop = list.scrollHeight;
    S.logRenderCount = show.length;
    $('logCount').textContent = matched.length > LIMIT ? t('ui.logs.count_shown', { shown: LIMIT, total: matched.length }) : t('ui.logs.count_entries', { n: matched.length });
  }

  function appendLog(entry) {
    if (S.viewingRun !== 'current') return;
    const list = $('logList');
    if (!logMatches(entry)) return;
    const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 60;
    list.appendChild(makeLogNodes(entry));
    // ограничиваем DOM
    while (list.children.length > 1300) list.removeChild(list.firstChild);
    if (nearBottom) list.scrollTop = list.scrollHeight;
    $('logCount').textContent = t('ui.logs.count_entries', { n: S.logs.length });
  }

  function loadRuns() {
    api('/api/runs').then(data => {
      S.runs = data.runs || [];
      const sel = $('runSelect');
      const prev = sel.value;
      let html = '<option value="current">' + esc(t('ui.logs.run_current')) + '</option>';
      S.runs.forEach(r => {
        const taskTxt = (r.task || r.run_id || '').replace(/\s+/g, ' ').slice(0, 42);
        const st = r.status ? statusLabel(r.status) : '';
        html += `<option value="${esc(r.run_id)}">${esc(fmtTime(r.started_at))} · ${esc(taskTxt)} · ${esc(st)}${r.dry_run ? ' · dry' : ''}</option>`;
      });
      sel.innerHTML = html;
      if (prev && Array.from(sel.options).some(o => o.value === prev)) sel.value = prev;
    }).catch(() => {});
  }

  function onRunSelectChange() {
    const val = $('runSelect').value;
    S.viewingRun = val;
    if (val === 'current') {
      S.runLogs = null;
      renderLogs();
      return;
    }
    $('logCount').textContent = t('ui.logs.loading');
    api('/api/runs/' + encodeURIComponent(val) + '/log').then(data => {
      S.runLogs = data.entries || [];
      renderLogs();
    }).catch(e => {
      toast(t('ui.logs.load_error', { error: e.message }), 'error');
      S.viewingRun = 'current';
      $('runSelect').value = 'current';
      renderLogs();
    });
  }

  function downloadLog() {
    let entries, name;
    if (S.viewingRun !== 'current') {
      entries = S.runLogs || [];
      name = 'sky-' + S.viewingRun + '.jsonl';
    } else if (S.state && S.state.run_id) {
      name = 'sky-' + S.state.run_id + '.jsonl';
      api('/api/runs/' + encodeURIComponent(S.state.run_id) + '/log').then(data => {
        saveJsonl(data.entries || [], name);
      }).catch(() => saveJsonl(S.logs, name));
      return;
    } else {
      entries = S.logs;
      name = 'sky-logs.jsonl';
    }
    saveJsonl(entries, name);
  }
  function saveJsonl(entries, name) {
    const text = entries.map(e => JSON.stringify(e)).join('\n') + '\n';
    const blob = new Blob([text], { type: 'application/x-ndjson' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
    toast(t('ui.logs.saved', { name: name }), 'ok');
  }

  // ---------- настройки ----------
  function toggleTtsEngine() {
    const eng = $('cfgTtsEngine').value || 'sapi';
    $('ttsSapiFields').classList.toggle('hidden', eng !== 'sapi');
    $('ttsApiFields').classList.toggle('hidden', eng !== 'api');
  }

  function fillTtsModelList(models) {
    const dl = $('ttsModelList');
    if (!dl) return;
    dl.innerHTML = '';
    (models || []).forEach(m => {
      if (!m || !m.id) return;
      const opt = document.createElement('option');
      opt.value = m.id;
      if (m.name && m.name !== m.id) opt.label = m.name;
      dl.appendChild(opt);
    });
  }

  function loadTtsModels() {
    const st = $('ttsModelsStatus');
    if (st) { st.style.color = ''; st.textContent = t('ui.settings.tts_models_loading'); }
    post('/api/tts/models', {
      base_url: $('cfgTtsBaseUrl').value.trim(),
      api_key: $('cfgTtsApiKey').value.trim(),
    }).then(data => {
      const models = data.models || [];
      fillTtsModelList(models);
      if (st) {
        st.style.color = '';
        st.textContent = t('ui.settings.tts_models_loaded', { n: models.length });
      }
    }).catch(e => {
      if (st) {
        st.style.color = 'var(--red)';
        st.textContent = t('ui.settings.tts_models_fail', { error: e.message });
      }
    });
  }

  function openSettings() {
    const cfg = S.config || {};
    $('cfgBaseUrl').value = cfg.base_url || 'https://routerai.ru/api/v1';
    $('cfgApiKey').value = '';
    $('cfgApiKey').type = 'password';
    $('cfgApiKey').placeholder = cfg.has_key ? t('ui.settings.key_placeholder_saved', { hint: cfg.key_hint || '…' }) : t('ui.settings.key_placeholder_empty');
    $('keyStatusHint').textContent = cfg.has_key ? t('ui.settings.key_saved') : t('ui.settings.key_not_set');
    $('keyCheckResult').textContent = '';
    $('keyCheckResult').style.color = '';
    $('cfgTemperature').value = cfg.temperature;
    $('cfgMaxTurns').value = cfg.max_turns;
    $('cfgMaxActions').value = cfg.max_actions_per_turn;
    $('cfgSettle').value = cfg.settle_ms;
    $('cfgShotSide').value = cfg.screenshot_max_side;
    $('cfgJpegQuality').value = cfg.jpeg_quality;
    $('cfgHistory').value = cfg.history_turns;
    $('cfgLang').value = cfg.reply_language || 'auto';
    $('cfgCaptureMode').value = cfg.capture_mode || 'monitor';
    $('cfgReasoningMode').value = cfg.reasoning_mode || 'auto';
    $('cfgConfirmShell').checked = cfg.confirm_shell !== false;
    $('cfgTts').checked = !!S.tts;
    $('cfgFallbackModels').value = (cfg.fallback_models || []).join('\n');
    $('cfgPlannerEnabled').checked = !!cfg.planner_enabled;
    $('cfgPlannerModel').value = cfg.planner_model || '';
    $('cfgServerTts').checked = !!cfg.tts_enabled;
    $('cfgTtsVoice').value = cfg.tts_voice || '';
    $('cfgTtsVolume').value = cfg.tts_volume != null ? cfg.tts_volume : 100;
    $('cfgTtsVolumeVal').textContent = $('cfgTtsVolume').value + '%';
    $('cfgTtsEngine').value = cfg.tts_engine === 'api' ? 'api' : 'sapi';
    $('cfgTtsBaseUrl').value = cfg.tts_base_url || '';
    $('cfgTtsApiKey').value = '';
    $('cfgTtsApiKey').type = 'password';
    $('cfgTtsApiKey').placeholder = cfg.has_tts_key
      ? t('ui.settings.key_placeholder_saved', { hint: cfg.tts_key_hint || '…' })
      : t('ui.settings.tts_key_placeholder_empty');
    $('cfgTtsModel').value = cfg.tts_model || '';
    $('cfgTtsApiVoice').value = cfg.tts_api_voice || '';
    $('ttsModelsStatus').textContent = '';
    $('ttsModelsStatus').style.color = '';
    fillTtsModelList([]);
    toggleTtsEngine();
    $('cfgUpdateUrl').value = cfg.update_url || '';
    $('cfgAutoCheckUpdates').checked = cfg.auto_check_updates !== false;
    $('updateStatus').textContent = '';
    $('updateStatus').style.color = '';
    $('updateChangelog').textContent = '';
    $('updateChangelog').classList.add('hidden');
    $('btnUpdateApply').classList.add('hidden');
    $('backupStatus').textContent = '';
    $('backupStatus').style.color = '';
    $('cfgExportKey').checked = false;
    if (S.updateInfo) renderUpdateInfo(S.updateInfo);
    $('cfgVoiceWake').value = cfg.voice_wake_words || 'скай, скай дайв, скайдей, эй скай, окей скай';
    fillVoiceEngines(cfg.voice_engine || 'tinyasr', cfg.voice_model || '');
    refreshVoiceStatusForSettings();
    $('cfgVoiceTimeout').value = cfg.voice_timeout != null ? cfg.voice_timeout : 8;
    $('cfgVoiceAutoStart').checked = cfg.voice_auto_start !== false;
    $('cfgVoiceDevice').innerHTML = '<option value="">' + esc(t('ui.voice.system_default')) + '</option>';
    $('cfgVoiceDevice').value = cfg.voice_device || '';
    fetchVoiceDevices();
    renderVoiceModelStatus();
    $('cfgModelManual').value = '';
    S.selectedModel = cfg.model || '';
    $('modelSearch').value = '';
    S.modelSearch = '';
    fillUiLanguageSelect();
    $('cfgUiLanguage').value = cfg.ui_language || 'auto';
    if (!$('cfgUiLanguage').value) $('cfgUiLanguage').value = 'auto';
    $('settingsSaved').textContent = '';
    renderModelCurrent();
    $('settingsModal').classList.remove('hidden');
    if (!S.models.length) fetchModels(false);
    else renderModelList();
    setTimeout(() => { try { $('cfgApiKey').focus(); } catch (e) {} }, 50);
  }
  function closeSettings() {
    $('settingsModal').classList.add('hidden');
  }

  function renderModelCurrent() {
    const id = S.selectedModel || '';
    const m = S.models.find(x => x.id === id);
    if (!id) { $('modelCurrent').innerHTML = esc(t('ui.settings.model_none')); return; }
    let html = t('ui.settings.model_selected_html', { name: esc(m ? m.name : id), id: esc(id) });
    if (m) {
      html += t('ui.settings.model_meta', { ctx: fmtCtx(m.context), prompt: fmtPrice(m.prompt_per_m), completion: fmtPrice(m.completion_per_m) });
      if (!m.supports_temperature) html += t('ui.settings.model_no_temperature');
    }
    $('modelCurrent').innerHTML = html;
  }

  function fetchModels(force) {
    S.modelsLoading = true;
    S.modelsError = '';
    $('modelListInfo').textContent = t('ui.settings.models_loading');
    $('modelList').innerHTML = '<div class="model-empty">' + esc(t('ui.settings.loading')) + '</div>';
    api('/api/models' + (force ? '?refresh=1' : '')).then(data => {
      S.models = data.models || [];
      S.modelsTotal = data.total || 0;
      S.modelsFetched = data.fetched_at || 0;
      S.modelsLoading = false;
      $('modelListInfo').textContent = t('ui.settings.models_info', { n: S.models.length, total: S.modelsTotal, time: fmtTime(S.modelsFetched) }) + (data.cached ? t('ui.settings.models_cached') : '');
      renderModelList();
    }).catch(e => {
      S.modelsLoading = false;
      S.modelsError = e.message;
      S.models = [];
      $('modelListInfo').textContent = t('ui.settings.models_info_fail', { error: e.message });
      $('modelList').innerHTML = '<div class="model-empty">' + esc(t('ui.settings.models_unavailable')) + '</div>';
    });
  }

  function renderModelList() {
    const box = $('modelList');
    const q = S.modelSearch.trim().toLowerCase();
    let list = S.models;
    if (q) list = list.filter(m => (m.id + ' ' + m.name).toLowerCase().indexOf(q) >= 0);
    if (!list.length) {
      box.innerHTML = '<div class="model-empty">' + (S.models.length ? esc(t('ui.settings.models_nothing_found')) : esc(t('ui.settings.models_empty'))) + '</div>';
      return;
    }
    const shown = list.slice(0, 250);
    let html = '';
    shown.forEach(m => {
      const sel = m.id === S.selectedModel;
      html += `<div class="model-item${sel ? ' selected' : ''}" data-id="${esc(m.id)}">` +
        `<div class="mi-radio"></div>` +
        `<div class="mi-main"><div class="mi-name">${esc(m.name)}${m.alias ? '<span class="mi-badge">' + esc(t('ui.settings.model_alias')) + '</span>' : ''}</div>` +
        `<div class="mi-id">${esc(m.id)}</div></div>` +
        `<div class="mi-meta"><div class="mi-price">${fmtPrice(m.prompt_per_m)} → ${fmtPrice(m.completion_per_m)} / 1M</div>` +
        `<div>${esc(t('ui.settings.model_context', { ctx: fmtCtx(m.context) }))}</div></div></div>`;
    });
    if (list.length > shown.length) html += `<div class="model-empty">${esc(t('ui.settings.models_more', { n: list.length - shown.length }))}</div>`;
    box.innerHTML = html;
    box.querySelectorAll('.model-item').forEach(el => {
      el.onclick = () => {
        S.selectedModel = el.dataset.id;
        $('cfgModelManual').value = '';
        renderModelCurrent();
        box.querySelectorAll('.model-item').forEach(x => x.classList.toggle('selected', x === el));
      };
    });
  }

  function checkKey() {
    const res = $('keyCheckResult');
    res.style.color = '';
    res.textContent = t('ui.settings.checking');
    post('/api/key/check', { api_key: $('cfgApiKey').value.trim(), base_url: $('cfgBaseUrl').value.trim() }).then(data => {
      res.style.color = data.ok ? 'var(--green)' : 'var(--red)';
      res.textContent = (data.ok ? '✅ ' : '❌ ') + (data.message || '');
    }).catch(e => {
      res.style.color = 'var(--red)';
      res.textContent = '❌ ' + e.message;
    });
  }

  function saveSettings() {
    const base = $('cfgBaseUrl').value.trim();
    const manual = $('cfgModelManual').value.trim();
    const model = manual || S.selectedModel || (S.config && S.config.model) || '';
    const patch = {
      base_url: base,
      model: model,
      reply_language: $('cfgLang').value,
      ui_language: $('cfgUiLanguage') ? ($('cfgUiLanguage').value || 'auto') : ((S.config && S.config.ui_language) || 'auto'),
      capture_mode: $('cfgCaptureMode').value,
      reasoning_mode: $('cfgReasoningMode').value,
      confirm_shell: $('cfgConfirmShell').checked,
      voice_engine: $('cfgVoiceEngine').value || 'tinyasr',
      voice_model: $('cfgVoiceModel').value || '',
      voice_wake_words: $('cfgVoiceWake').value.trim(),
      voice_device: $('cfgVoiceDevice').value || '',
      voice_auto_start: $('cfgVoiceAutoStart').checked,
      fallback_models: $('cfgFallbackModels').value,
      planner_enabled: $('cfgPlannerEnabled').checked,
      planner_model: $('cfgPlannerModel').value.trim(),
      tts_enabled: $('cfgServerTts').checked,
      tts_voice: $('cfgTtsVoice').value.trim(),
      tts_engine: $('cfgTtsEngine').value === 'api' ? 'api' : 'sapi',
      tts_base_url: $('cfgTtsBaseUrl').value.trim(),
      tts_model: $('cfgTtsModel').value.trim(),
      tts_api_voice: $('cfgTtsApiVoice').value.trim(),
      tts_volume: parseInt($('cfgTtsVolume').value, 10) || 0,
      update_url: $('cfgUpdateUrl').value.trim(),
      auto_check_updates: $('cfgAutoCheckUpdates').checked,
    };
    const nums = {
      temperature: ['cfgTemperature', parseFloat],
      max_turns: ['cfgMaxTurns', (v) => parseInt(v, 10)],
      max_actions_per_turn: ['cfgMaxActions', (v) => parseInt(v, 10)],
      settle_ms: ['cfgSettle', (v) => parseInt(v, 10)],
      screenshot_max_side: ['cfgShotSide', (v) => parseInt(v, 10)],
      jpeg_quality: ['cfgJpegQuality', (v) => parseInt(v, 10)],
      history_turns: ['cfgHistory', (v) => parseInt(v, 10)],
      voice_timeout: ['cfgVoiceTimeout', (v) => parseInt(v, 10)],
    };
    Object.keys(nums).forEach(k => {
      const v = nums[k][1]($(nums[k][0]).value);
      if (!isNaN(v)) patch[k] = v;
    });
    const key = $('cfgApiKey').value.trim();
    if (key) patch.api_key = key;
    const ttsKey = $('cfgTtsApiKey').value.trim();
    if (ttsKey) patch.tts_api_key = ttsKey;
    S.tts = $('cfgTts').checked;
    localStorage.setItem('sky.tts', S.tts ? '1' : '0');
    const prevUiLang = (S.config && S.config.ui_language) || 'auto';
    $('settingsSaved').textContent = t('ui.settings.saving');
    post('/api/config', { patch }).then(data => {
      S.config = data.config;
      $('settingsSaved').textContent = '';
      if (((S.config && S.config.ui_language) || 'auto') !== prevUiLang) {
        closeSettings();
        location.reload();
        return;
      }
      renderHeader();
      closeSettings();
      toast(t('ui.settings.saved'), 'ok');
      if (S.models.length) renderModelList();
    }).catch(e => {
      $('settingsSaved').textContent = '';
      toast(t('ui.settings.save_fail', { error: e.message }), 'error');
    });
  }

  // ---------- обновления и резервная копия ----------
  function renderUpdateInfo(info) {
    const st = $('updateStatus');
    const cl = $('updateChangelog');
    const apply = $('btnUpdateApply');
    if (!st) return;
    apply.classList.add('hidden');
    apply.disabled = false;
    cl.classList.add('hidden');
    cl.textContent = '';
    st.style.color = '';
    if (!info) return;
    if (info.has_update) {
      st.style.color = 'var(--green)';
      st.textContent = t('ui.settings.update_available', { current: info.current || '?', latest: info.latest || '?' });
      const text = info.changelog || info.notes || '';
      if (text) { cl.textContent = text; cl.classList.remove('hidden'); }
      if (info.url) apply.classList.remove('hidden');
    } else {
      st.textContent = t('ui.settings.update_latest', { current: info.current || '?' });
    }
  }

  function checkUpdate(silent, urlOverride) {
    if (S.updateBusy) return Promise.resolve(null);
    let url;
    if (urlOverride != null) url = String(urlOverride).trim();
    else url = $('cfgUpdateUrl') ? $('cfgUpdateUrl').value.trim() : '';
    if (!silent) {
      $('updateStatus').style.color = '';
      $('updateStatus').textContent = t('ui.settings.update_checking');
      $('updateChangelog').classList.add('hidden');
      $('btnUpdateApply').classList.add('hidden');
    }
    S.updateBusy = true;
    const q = url ? ('?url=' + encodeURIComponent(url)) : '';
    return api('/api/update/check' + q).then(info => {
      S.updateBusy = false;
      S.updateInfo = info;
      if ($('updateStatus')) renderUpdateInfo(info);
      if (info && info.has_update) {
        toast(t('ui.settings.update_available', { current: info.current || '?', latest: info.latest || '?' }), 'ok');
      } else if (!silent) {
        toast(t('ui.settings.update_latest', { current: (info && info.current) || '?' }), 'ok');
      }
      return info;
    }).catch(e => {
      S.updateBusy = false;
      if (!silent) {
        $('updateStatus').style.color = 'var(--red)';
        $('updateStatus').textContent = t('ui.settings.update_check_fail', { error: e.message });
        toast(t('ui.settings.update_check_fail', { error: e.message }), 'error');
      }
      return null;
    });
  }

  function waitForRestart() {
    let sawDown = false;
    const started = Date.now();
    const timer = setInterval(() => {
      fetch('/api/state', { cache: 'no-store' }).then(res => {
        if (res.ok && sawDown) {
          clearInterval(timer);
          location.reload();
        }
      }).catch(() => { sawDown = true; });
      if (Date.now() - started > 60000) { clearInterval(timer); location.reload(); }
    }, 1000);
  }

  function applyUpdate() {
    if (S.updateBusy) return;
    const info = S.updateInfo || {};
    const url = info.url || '';
    if (!url) { toast(t('ui.settings.update_no_file'), 'error'); return; }
    S.updateBusy = true;
    $('btnUpdateApply').disabled = true;
    $('updateStatus').style.color = '';
    $('updateStatus').textContent = t('ui.settings.update_downloading');
    post('/api/update/apply', { url }).then(() => {
      S.updateBusy = false;
      $('updateStatus').style.color = 'var(--green)';
      $('updateStatus').textContent = t('ui.settings.update_installed_restart');
      $('btnUpdateApply').classList.add('hidden');
      toast(t('ui.settings.update_installed_restart'), 'ok');
      waitForRestart();
    }).catch(e => {
      S.updateBusy = false;
      $('btnUpdateApply').disabled = false;
      $('updateStatus').style.color = 'var(--red)';
      $('updateStatus').textContent = t('ui.settings.update_apply_fail', { error: e.message });
      toast(t('ui.settings.update_apply_fail', { error: e.message }), 'error');
    });
  }

  function maybeAutoCheckUpdates() {
    if (S.updateChecked) return;
    const cfg = S.config || {};
    if (!cfg.auto_check_updates || !cfg.update_url) return;
    S.updateChecked = true;
    checkUpdate(true, cfg.update_url);
  }

  function exportSettings() {
    const withKey = $('cfgExportKey') && $('cfgExportKey').checked;
    const st = $('backupStatus');
    st.style.color = '';
    st.textContent = t('ui.settings.export_started');
    const a = document.createElement('a');
    a.href = '/api/export' + (withKey ? '?key=1' : '');
    a.download = '';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => {
      if ($('backupStatus')) $('backupStatus').textContent = t('ui.settings.export_done');
    }, 800);
  }

  function importSettingsFile(ev) {
    const input = ev && ev.target;
    const file = input && input.files && input.files[0];
    if (!file) return;
    const st = $('backupStatus');
    const fail = (msg) => {
      st.style.color = 'var(--red)';
      st.textContent = msg;
      toast(msg, 'error');
      if (input) input.value = '';
    };
    const reader = new FileReader();
    reader.onload = () => {
      let data = null;
      try { data = JSON.parse(String(reader.result || '')); } catch (e) { data = null; }
      if (!data || typeof data !== 'object' || Array.isArray(data)) {
        fail(t('ui.settings.import_bad_json'));
        return;
      }
      if (!confirm(t('ui.settings.import_confirm', { name: file.name }))) {
        if (input) input.value = '';
        return;
      }
      st.style.color = '';
      st.textContent = t('ui.settings.importing');
      post('/api/import', { data: data, mode: 'merge' }).then(res => {
        const n = (res && res.imported != null) ? res.imported : 0;
        st.style.color = 'var(--green)';
        st.textContent = t('ui.settings.import_done', { n: n });
        toast(t('ui.settings.import_done', { n: n }), 'ok');
        if (input) input.value = '';
        setTimeout(() => { try { location.reload(); } catch (e) {} }, 700);
      }).catch(e => fail(e.message));
    };
    reader.onerror = () => fail(t('ui.settings.import_bad_json'));
    reader.readAsText(file, 'utf-8');
  }

  // ---------- пресеты (макросы) ----------
  function loadPresets() {
    return api('/api/presets').then(data => {
      S.presets = data.presets || [];
      S.lastActions = data.last_actions || [];
      S.lastMeta = data.last_meta || {};
      S.monitors = data.monitors || [];
      S.actions = data.actions || [];
      fillPresetMonitors();
      fillPresetActions();
      renderPresets();
      return data;
    }).catch(e => toast(t('ui.presets.toast_load_fail', { error: e.message }), 'error'));
  }
  function fillPresetActions() {
    const sel = $('presetAction');
    if (!sel) return;
    const cur = sel.value || '';
    const groups = [];
    const byGroup = {};
    (S.actions || []).forEach(a => {
      const g = a.group || 'Прочее';
      if (!byGroup[g]) { byGroup[g] = []; groups.push(g); }
      byGroup[g].push(a);
    });
    let html = '<option value="">' + esc(t('ui.presets.action_choose')) + '</option>';
    groups.forEach(g => {
      html += '<optgroup label="' + esc(actionGroupLabel(g)) + '">';
      byGroup[g].forEach(a => {
        html += '<option value="' + esc(a.cmd) + '">' + esc(a.template) + ' — ' + esc(actionTitle(a)) + '</option>';
      });
      html += '</optgroup>';
    });
    sel.innerHTML = html;
    sel.value = cur;
    if (sel.value !== cur) sel.value = '';
    updatePresetActionHint();
  }
  function presetActionByCmd(cmd) {
    return (S.actions || []).find(a => a.cmd === cmd) || null;
  }
  function updatePresetActionHint() {
    const el = $('presetActionHint');
    if (!el) return;
    const a = presetActionByCmd($('presetAction').value);
    el.textContent = a ? actionHint(a) : t('ui.presets.action_hint_default');
  }
  function insertPresetLine(line, what) {
    const ta = $('presetSteps');
    let text = ta.value;
    const selStart = ta.selectionStart, selEnd = ta.selectionEnd;
    if (selEnd > selStart && text.slice(selStart, selEnd).trim()) {
      // в шагах выделена строка — заменяем её (удобно перезаписать устаревший шаг)
      let a = selStart, b = selEnd;
      while (a > 0 && text[a - 1] !== '\n') a--;
      while (b < text.length && text[b] !== '\n') b++;
      ta.value = text.slice(0, a) + line + text.slice(b);
      const pos = a + line.length;
      ta.setSelectionRange(pos, pos);
      toast(t('ui.presets.toast_step', { what: what || t('ui.presets.step_replaced'), line: line }), 'ok');
    } else {
      // вставляем в текущую строку (если курсор в пустой строке — заменяем её)
      let a = selStart;
      while (a > 0 && text[a - 1] !== '\n') a--;
      let b = selStart;
      while (b < text.length && text[b] !== '\n') b++;
      const before = text.slice(0, a), cur = text.slice(a, b), after = text.slice(b);
      let out, pos;
      if (!cur.trim()) {
        out = before + line + after;
        pos = before.length + line.length;
      } else {
        out = before + cur + '\n' + line + after;
        pos = before.length + cur.length + 1 + line.length;
      }
      ta.value = out;
      ta.setSelectionRange(pos, pos);
      toast(t('ui.presets.toast_step', { what: what || t('ui.presets.step_added'), line: line }), 'ok');
    }
    ta.focus();
  }
  function insertPresetAction() {
    const a = presetActionByCmd($('presetAction').value);
    if (!a) { toast(t('ui.presets.toast_choose_action'), 'error'); $('presetAction').focus(); return; }
    insertPresetLine(a.template, t('ui.presets.step_added'));
  }
  function fillPresetMonitors(selected) {
    const sel = $('presetMonitor');
    if (!sel) return;
    const cur = selected != null && selected !== '' ? String(selected) : '';
    let html = '<option value="">' + esc(t('ui.presets.monitor_auto')) + '</option>';
    (S.monitors || []).forEach(m => {
      html += '<option value="' + esc(m.index) + '">' + esc(t('ui.presets.monitor_option', { n: m.index, w: m.width, h: m.height })) +
        (m.primary ? esc(t('ui.presets.monitor_primary')) : '') + '</option>';
    });
    sel.innerHTML = html;
    sel.value = cur;
    if (sel.value !== cur) sel.value = '';
  }
  function openPresets() {
    $('presetsModal').classList.remove('hidden');
    closePresetEditor();
    loadPresets();
  }
  function closePresets() {
    $('presetsModal').classList.add('hidden');
  }
  function paramsToText(params) {
    return (params || []).map(p => {
      if (!p || !p.name) return '';
      return p.default ? (p.name + '=' + p.default) : p.name;
    }).filter(Boolean).join('\n');
  }
  function triggersToText(triggers) {
    return (triggers || []).map(tr => {
      if (!tr) return '';
      if (tr.type === 'hotkey') return tr.combo ? ('hotkey ' + tr.combo) : '';
      if (tr.type === 'schedule') {
        const days = (tr.days || []).join(',');
        return tr.time ? ('schedule ' + tr.time + (days ? ' ' + days : '')) : '';
      }
      return '';
    }).filter(Boolean).join('\n');
  }
  function renderPresets() {
    const box = $('presetList');
    if (!S.presets.length) {
      box.innerHTML = '<div class="muted small preset-empty">' + esc(t('ui.presets.empty')) + '</div>';
    } else {
      box.innerHTML = S.presets.map(p => {
        const steps = p.steps || [];
        const instr = (p.instruction || '').trim();
        const aliases = (p.aliases || []).join(', ');
        const params = p.params || [];
        const triggers = p.triggers || [];
        const badge = instr
          ? (steps.length ? t('ui.presets.badge_ai_steps', { n: steps.length }) : t('ui.presets.badge_ai'))
          : t('ui.presets.badge_steps', { n: steps.length });
        return '<div class="preset-item" data-id="' + esc(p.id) + '">' +
          '<div class="preset-item-main">' +
            '<div class="preset-item-name">' + esc(p.name) + ' <span class="muted small">' + esc(badge) + '</span></div>' +
            (aliases ? '<div class="muted small">' + esc(t('ui.presets.voice_aliases', { aliases: aliases })) + '</div>' : '') +
            '<div class="muted small">' + esc(p.monitor ? t('ui.presets.monitor_value', { n: p.monitor }) : t('ui.presets.monitor_auto_short')) + '</div>' +
            (p.description ? '<div class="muted small">' + esc(p.description) + '</div>' : '') +
            (instr ? '<div class="preset-instr small">' + esc(t('ui.presets.instruction_row', { text: instr })) + '</div>' : '') +
            (params.length ? '<div class="muted small">' + esc(t('ui.presets.params_row', { list: params.map(x => x.name).join(', ') })) + '</div>' : '') +
            (triggers.length ? '<div class="muted small">' + esc(t('ui.presets.triggers_row', { list: triggersToText(triggers).replace(/\n/g, ' · ') })) + '</div>' : '') +
            (steps.length ? '<details><summary class="muted small">' + esc(t('ui.presets.show_steps')) + '</summary><pre class="preset-steps">' + esc(steps.join('\n')) + '</pre></details>' : '') +
          '</div>' +
          '<div class="preset-item-actions">' +
            '<button class="btn small primary" data-act="run" title="' + esc(instr ? t('ui.presets.run_title_ai') : t('ui.presets.run_title')) + '">' + esc(t('ui.presets.run')) + '</button>' +
            '<button class="btn small" data-act="edit" title="' + esc(t('ui.presets.edit_title')) + '">✎</button>' +
            '<button class="btn small danger" data-act="del" title="' + esc(t('ui.presets.delete_title')) + '">🗑</button>' +
          '</div>' +
        '</div>';
      }).join('');
    }
    $('presetsInfo').textContent = S.presets.length ? t('ui.presets.total', { n: S.presets.length }) : '';
    box.querySelectorAll('.preset-item').forEach(el => {
      const id = el.dataset.id;
      const p = S.presets.find(x => x.id === id);
      if (!p) return;
      el.querySelectorAll('button[data-act]').forEach(b => {
        b.onclick = () => {
          if (b.dataset.act === 'run') runPreset(p);
          else if (b.dataset.act === 'edit') editPreset(p);
          else if (b.dataset.act === 'del') deletePreset(p);
        };
      });
    });
  }
  function runPreset(p) {
    if (S.state && isActive(S.state.status)) {
      toast(t('ui.presets.toast_running'), 'error');
      return;
    }
    const params = Array.isArray(p.params) ? p.params : [];
    const variables = {};
    for (const prm of params) {
      if (!prm || !prm.name) continue;
      const label = prm.label ? (prm.label + ' (' + prm.name + ')') : prm.name;
      const val = window.prompt(t('ui.presets.prompt_param', { name: label }), prm.default || '');
      if (val === null) return;
      variables[prm.name] = val;
    }
    const payload = { id: p.id };
    if (params.length) payload.variables = variables;
    post('/api/presets/run', payload).then(() => {
      toast(t('ui.presets.toast_started', { name: p.name }), 'ok');
      closePresets();
    }).catch(e => toast(t('ui.presets.toast_start_fail', { error: e.message }), 'error'));
  }
  function editPreset(p) {
    const src = p || { name: '', aliases: [], description: '', delay_ms: 250, steps: [], instruction: '', params: [], triggers: [] };
    S.presetEditing = p && p.id ? p.id : null;
    closePicker();
    $('presetEditorTitle').textContent = S.presetEditing ? t('ui.presets.editor_title_edit', { name: src.name }) : t('ui.presets.editor_title_new');
    $('presetName').value = src.name || '';
    $('presetAliases').value = (src.aliases || []).join(', ');
    $('presetDesc').value = src.description || '';
    $('presetInstruction').value = src.instruction || '';
    $('presetDelay').value = (src.delay_ms != null ? src.delay_ms : 250);
    S.presetShotSize = (src.shot_size && src.shot_size.length === 2) ? src.shot_size.slice() : null;
    fillPresetMonitors(src.monitor != null ? src.monitor : '');
    $('presetMonitor').value = src.monitor != null ? String(src.monitor) : '';
    $('presetSteps').value = (src.steps || []).join('\n');
    if ($('presetParams')) $('presetParams').value = paramsToText(src.params || []);
    if ($('presetTriggers')) $('presetTriggers').value = triggersToText(src.triggers || []);
    if ($('presetAction')) { $('presetAction').value = ''; updatePresetActionHint(); }
    $('presetEditor').classList.remove('hidden');
    $('presetName').focus();
  }
  function newPreset() {
    editPreset(null);
  }
  function presetFromLast() {
    if (!S.lastActions || !S.lastActions.length) {
      toast(t('ui.presets.toast_no_last'), 'error');
      return;
    }
    S.presetEditing = null;
    editPreset({
      name: '', aliases: [], description: '', delay_ms: 250, steps: S.lastActions.slice(),
      monitor: S.lastMeta && S.lastMeta.monitor ? S.lastMeta.monitor : null,
      shot_size: S.lastMeta && S.lastMeta.shot_size ? S.lastMeta.shot_size : null,
    });
    $('presetEditorTitle').textContent = t('ui.presets.editor_title_from_last', { n: S.lastActions.length });
  }
  function closePresetEditor() {
    $('presetEditor').classList.add('hidden');
    closePicker();
    S.presetEditing = null;
  }
  function savePreset() {
    const name = $('presetName').value.trim();
    if (!name) { toast(t('ui.presets.toast_need_name'), 'error'); $('presetName').focus(); return; }
    const instruction = $('presetInstruction').value.trim();
    const steps = $('presetSteps').value;
    if (!instruction && !steps.trim()) {
      toast(t('ui.presets.toast_need_steps'), 'error');
      $('presetInstruction').focus();
      return;
    }
    const data = {
      name: name,
      aliases: $('presetAliases').value,
      description: $('presetDesc').value.trim(),
      instruction: instruction,
      delay_ms: parseInt($('presetDelay').value || '250', 10) || 0,
      monitor: parseInt($('presetMonitor').value, 10) || null,
      shot_size: S.presetShotSize || null,
      steps: steps,
      params: $('presetParams') ? $('presetParams').value : '',
      triggers: $('presetTriggers') ? $('presetTriggers').value : '',
    };
    if (S.presetEditing) data.id = S.presetEditing;
    post('/api/presets/save', { preset: data }).then(res => {
      S.presets = res.presets || [];
      closePresetEditor();
      renderPresets();
      toast(t('ui.presets.toast_saved', { name: res.preset.name }), 'ok');
    }).catch(e => toast(t('ui.presets.toast_save_fail', { error: e.message }), 'error'));
  }
  function deletePreset(p) {
    if (!confirm(t('ui.presets.confirm_delete', { name: p.name }))) return;
    post('/api/presets/delete', { id: p.id }).then(res => {
      S.presets = res.presets || [];
      if (S.presetEditing === p.id) closePresetEditor();
      renderPresets();
      toast(t('ui.presets.toast_deleted'), '');
    }).catch(e => toast(t('ui.presets.toast_delete_fail', { error: e.message }), 'error'));
  }

  // ---------- пипетка координат в редакторе пресета ----------
  const PICK = { sw: 0, sh: 0, mon: null, point: null };

  function pickerGrid() {
    if (S.presetShotSize && S.presetShotSize.length === 2) return S.presetShotSize.slice();
    return (PICK.sw && PICK.sh) ? [PICK.sw, PICK.sh] : null;
  }
  function setPickerButtons(on) {
    ['pickerAddClick', 'pickerAddDouble', 'pickerAddRight', 'pickerAddMove'].forEach(id => { $(id).disabled = !on; });
  }
  function openPicker() {
    $('presetPicker').classList.remove('hidden');
    fillPickerMonitors($('presetMonitor').value);
    loadPickerShot();
  }
  function closePicker() {
    $('presetPicker').classList.add('hidden');
    PICK.point = null;
  }
  function fillPickerMonitors(selected) {
    const sel = $('pickerMonitor');
    if (!sel) return;
    const cur = selected != null ? String(selected) : (sel.value || '');
    let html = '<option value="">' + esc(t('ui.presets.monitor_auto')) + '</option>';
    (S.monitors || []).forEach(m => {
      html += '<option value="' + esc(m.index) + '">' + esc(t('ui.presets.monitor_option', { n: m.index, w: m.width, h: m.height })) +
        (m.primary ? esc(t('ui.presets.monitor_primary')) : '') + '</option>';
    });
    sel.innerHTML = html;
    sel.value = cur;
    if (sel.value !== cur) sel.value = '';
  }
  function updatePickerInfo() {
    const g = pickerGrid();
    if (!PICK.sw) return;
    const target = PICK.mon ? t('ui.picker.monitor_label', { n: PICK.mon }) : t('ui.picker.desktop_label');
    let s = t('ui.picker.info', { target: target, w: PICK.sw, h: PICK.sh });
    if (g) {
      if (g[0] === PICK.sw && g[1] === PICK.sh) {
        s += t('ui.picker.info_same', { w: g[0], h: g[1] });
      } else {
        s += t('ui.picker.info_rescale', { w: g[0], h: g[1] });
      }
    }
    $('pickerGridInfo').textContent = s;
  }
  function loadPickerShot() {
    const sel = $('pickerMonitor');
    const mon = sel ? sel.value : '';
    $('pickerCoords').textContent = t('ui.picker.screenshot_making');
    $('pickerGridInfo').textContent = '';
    PICK.point = null;
    setPickerButtons(false);
    return api('/api/screen/shot' + (mon ? ('?monitor=' + encodeURIComponent(mon)) : '')).then(data => {
      PICK.sw = data.width || 0;
      PICK.sh = data.height || 0;
      PICK.mon = data.monitor || null;
      if (data.monitors && data.monitors.length) {
        S.monitors = data.monitors;
        fillPresetMonitors($('presetMonitor').value);
        fillPickerMonitors(mon);
      }
      const img = $('pickerImg');
      img.onload = () => { drawPicker(); updatePickerInfo(); };
      img.src = data.data_url;
      $('pickerCoords').textContent = t('ui.presets.picker_coords_initial');
      updatePickerInfo();
      return data;
    }).catch(e => {
      $('pickerCoords').textContent = t('ui.picker.shot_fail', { error: e.message });
    });
  }
  function drawPicker() {
    const img = $('pickerImg');
    const cv = $('pickerCanvas');
    if (!img || !cv || !img.naturalWidth || !PICK.sw) return;
    const w = img.clientWidth, h = img.clientHeight;
    if (!w || !h) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
    cv.style.width = w + 'px';
    cv.style.height = h + 'px';
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const g = pickerGrid();
    if (!g) return;
    const step = 100;
    ctx.font = '10px Consolas, "Courier New", monospace';
    ctx.textBaseline = 'top';
    ctx.lineWidth = 1;
    for (let gx = step; gx < g[0]; gx += step) {
      const x = gx * w / g[0];
      ctx.strokeStyle = 'rgba(79,156,255,.38)';
      ctx.beginPath(); ctx.moveTo(x + .5, 0); ctx.lineTo(x + .5, h); ctx.stroke();
      ctx.fillStyle = 'rgba(8,14,24,.75)';
      ctx.fillRect(x + 1, 1, 30, 12);
      ctx.fillStyle = '#9ecbff';
      ctx.fillText(String(gx), x + 3, 2);
    }
    for (let gy = step; gy < g[1]; gy += step) {
      const y = gy * h / g[1];
      ctx.strokeStyle = 'rgba(79,156,255,.38)';
      ctx.beginPath(); ctx.moveTo(0, y + .5); ctx.lineTo(w, y + .5); ctx.stroke();
      ctx.fillStyle = 'rgba(8,14,24,.75)';
      ctx.fillRect(1, y + 1, 30, 12);
      ctx.fillStyle = '#9ecbff';
      ctx.fillText(String(gy), 3, y + 2);
    }
    if (PICK.point) {
      const px = PICK.point.x * w / g[0];
      const py = PICK.point.y * h / g[1];
      ctx.strokeStyle = '#ffd166';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(px - 14, py); ctx.lineTo(px + 14, py);
      ctx.moveTo(px, py - 14); ctx.lineTo(px, py + 14);
      ctx.stroke();
      ctx.beginPath(); ctx.arc(px, py, 5, 0, Math.PI * 2); ctx.stroke();
      const label = PICK.point.x + ', ' + PICK.point.y;
      const tw = ctx.measureText(label).width + 8;
      const lx = Math.min(w - tw, px + 8), ly = Math.min(h - 16, py + 8);
      ctx.fillStyle = 'rgba(8,14,24,.82)';
      ctx.fillRect(lx, ly, tw, 16);
      ctx.fillStyle = '#ffd166';
      ctx.fillText(label, lx + 4, ly + 3);
    }
  }
  function onPickerClick(e) {
    const img = $('pickerImg');
    const g = pickerGrid();
    if (!img || !g || !img.naturalWidth) return;
    const r = img.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const nx = (e.clientX - r.left) / r.width;
    const ny = (e.clientY - r.top) / r.height;
    if (nx < 0 || nx > 1 || ny < 0 || ny > 1) return;
    const x = Math.max(0, Math.min(g[0] - 1, Math.round(nx * g[0])));
    const y = Math.max(0, Math.min(g[1] - 1, Math.round(ny * g[1])));
    PICK.point = { x: x, y: y };
    $('pickerCoords').textContent = t('ui.picker.coords', { x: x, y: y, w: g[0], h: g[1] });
    setPickerButtons(true);
    drawPicker();
  }
  function addPicked(kind) {
    if (!PICK.point) return;
    const x = PICK.point.x, y = PICK.point.y;
    let line = 'click ' + x + ' ' + y;
    if (kind === 'double') line = 'double ' + x + ' ' + y;
    else if (kind === 'right') line = 'click ' + x + ' ' + y + ' right';
    else if (kind === 'move') line = 'move ' + x + ' ' + y;
    const ta = $('presetSteps');
    let text = ta.value;
    const selStart = ta.selectionStart, selEnd = ta.selectionEnd;
    if (selEnd > selStart && text.slice(selStart, selEnd).trim()) {
      // в шагах выделена строка — заменяем её (удобно перезаписать устаревший клик)
      let a = selStart, b = selEnd;
      while (a > 0 && text[a - 1] !== '\n') a--;
      while (b < text.length && text[b] !== '\n') b++;
      const pre = text.slice(0, a);
      const post = text.slice(b);
      ta.value = pre + line + post;
      const pos = (pre + line).length;
      ta.setSelectionRange(pos, pos);
      toast(t('ui.presets.toast_step', { what: t('ui.presets.step_replaced'), line: line }), 'ok');
    } else {
      if (text && !/\n$/.test(text)) text += '\n';
      ta.value = text + line;
      toast(t('ui.presets.toast_step', { what: t('ui.presets.step_added'), line: line }), 'ok');
    }
    const g = pickerGrid();
    if (g) S.presetShotSize = [g[0], g[1]];
    // координаты привязаны к монитору, который сейчас показан в пипетке
    if (PICK.mon && $('presetMonitor').querySelector('option[value="' + PICK.mon + '"]')) {
      $('presetMonitor').value = String(PICK.mon);
    }
  }

  // ---------- обработка событий SSE ----------
  function handleEvent(ev) {
    switch (ev.type) {
      case 'snapshot': {
        S.state = ev.state;
        S.logs = ev.logs || [];
        S.config = ev.config || S.config;
        S.hotkeys = ev.hotkeys || S.hotkeys;
        S.voice = ev.voice || S.voice;
        if (ev.version) $('verLabel').textContent = 'v' + ev.version;
        resetThoughts();
        appendThought(S.state.thoughts || '');
        $('streamText').textContent = S.state.stream_text || '';
        renderAll();
        loadRuns();
        maybeAutoCheckUpdates();
        break;
      }
      case 'reset': {
        S.state = ev.state;
        S.logs = [];
        S.spoken.clear();
        $('pendingBox').classList.add('hidden');
        $('pendingBox').innerHTML = '';
        S.pendingKey = null;
        resetThoughts();
        resetStream();
        renderTimelineFull();
        renderLogs();
        renderHeader();
        renderPending();
        setThoughtsCollapsed(S.thoughtsCollapsed);
        break;
      }
      case 'patch': {
        if (!S.state) S.state = {};
        Object.assign(S.state, ev.fields || {});
        renderHeader();
        renderPending();
        if (ev.fields && ev.fields.shot_size) renderOverlay();
        break;
      }
      case 'step': {
        if (!S.state) S.state = { timeline: [] };
        if (!S.state.timeline) S.state.timeline = [];
        const e = ev.entry;
        const idx = S.state.timeline.findIndex(x => x.id === e.id);
        if (idx >= 0) S.state.timeline[idx] = e; else S.state.timeline.push(e);
        upsertStep(e);
        if (e.kind === 'turn') renderOverlay();
        if (e.kind === 'action' && e.marker && e.turn === S.state.turn) renderOverlay();
        break;
      }
      case 'text_delta': appendStream(ev.text || ''); break;
      case 'text_reset': resetStream(); break;
      case 'thought_delta': appendThought(ev.text || ''); break;
      case 'thought_reset': resetThoughts(); break;
      case 'shot': {
        if (S.state) {
          S.state.shot_url = ev.url;
          if (ev.w) S.state.shot_size = [ev.w, ev.h];
        }
        setShot(ev.url, ev.w, ev.h);
        renderCaption();
        break;
      }
      case 'pending': {
        if (S.state) S.state.pending = ev.pending;
        if (!ev.pending) { $('pendingBox').classList.add('hidden'); $('pendingBox').innerHTML = ''; S.pendingKey = null; }
        renderPending();
        renderHeader();
        break;
      }
      case 'log': {
        const entry = ev.entry;
        if (!entry) break;
        S.logs.push(entry);
        if (S.logs.length > 1000) S.logs.splice(0, S.logs.length - 1000);
        appendLog(entry);
        break;
      }
      case 'config': {
        S.config = ev.config;
        renderHeader();
        if (!S.models.length && S.modelsError) fetchModels(false);
        break;
      }
      case 'voice': {
        S.voice = ev.voice || null;
        renderVoice();
        const v = S.voice;
        if (v && v.last_command && !v.auto_start && v.last_command !== S.lastVoiceCommand) {
          S.lastVoiceCommand = v.last_command;
          const st = (S.state && S.state.status) || 'idle';
          if (!isActive(st)) {
            $('taskInput').value = v.last_command;
            toast(t('ui.voice.voice_subst', { text: v.last_command }), 'ok');
          }
        }
        break;
      }
      case 'finished': {
        if (ev.status === 'done') {
          const txt = (ev.result && ev.result.text) || '';
          const isPreset = S.state && S.state.kind === 'preset';
          toast(ev.result && ev.result.ok ? (isPreset ? '✅ ' + txt : t('ui.toasts.task_done')) : t('ui.toasts.finished', { text: txt }), ev.result && ev.result.ok ? 'ok' : '');
        } else if (ev.status === 'stopped') {
          toast(t('ui.toasts.stopped'));
        } else if (ev.status === 'error') {
          toast(t('ui.toasts.error', { error: ev.error || '' }), 'error');
        }
        loadRuns();
        break;
      }
      default: break;
    }
  }

  function renderAll() {
    renderHeader();
    renderVoice();
    renderTimelineFull();
    setThoughtsCollapsed(S.thoughtsCollapsed);
    renderLogs();
    renderPending();
    if (S.state && S.state.shot_url) setShot(S.state.shot_url);
    renderOverlay();
  }

  // ---------- действия пользователя ----------
  function startTask() {
    const task = $('taskInput').value.trim();
    if (!task) {
      toast(t('ui.toasts.task_required'), 'error');
      $('taskInput').focus();
      return;
    }
    if (S.config && !S.config.has_key) {
      toast(t('ui.toasts.key_required'), 'error');
      openSettings();
      return;
    }
    localStorage.setItem('sky.lastTask', task);
    const dry = $('dryRun').checked;
    $('btnStart').disabled = true;
    post('/api/start', { task, dry_run: dry }).then(() => {
      toast(dry ? t('ui.toasts.started_dry') : t('ui.toasts.started'), 'ok');
    }).catch(e => {
      toast(t('ui.toasts.start_fail', { error: e.message }), 'error');
      renderHeader();
    });
  }

  function togglePause() {
    const st = S.state && S.state.status;
    if (st === 'paused') post('/api/resume', {}).catch(e => toast(e.message, 'error'));
    else post('/api/pause', {}).catch(e => toast(e.message, 'error'));
  }
  function stopTask() {
    post('/api/stop', {}).catch(e => toast(e.message, 'error'));
  }

  function bind() {
    $('btnStart').onclick = startTask;
    $('btnStop').onclick = stopTask;
    $('btnPause').onclick = togglePause;
    $('btnVoice').onclick = toggleVoice;
    $('btnVoiceDevicesRefresh').onclick = fetchVoiceDevices;
    $('cfgVoiceEngine').onchange = (e) => fillVoiceModels(e.target.value, '');
    $('btnSettings').onclick = openSettings;
    $('bannerSettings').onclick = openSettings;
    $('modelChip').onclick = openSettings;
    $('btnPresets').onclick = openPresets;
    $('btnPresetsClose').onclick = closePresets;
    $('btnPresetsClose2').onclick = closePresets;
    $('btnPresetNew').onclick = newPreset;
    $('btnPresetFromLast').onclick = presetFromLast;
    $('btnPresetSave').onclick = savePreset;
    $('btnPresetCancel').onclick = closePresetEditor;
    $('btnPresetPick').onclick = openPicker;
    $('presetAction').onchange = updatePresetActionHint;
    $('btnPresetInsertAction').onclick = insertPresetAction;
    $('pickerClose').onclick = closePicker;
    $('pickerRefresh').onclick = loadPickerShot;
    $('pickerMonitor').onchange = loadPickerShot;
    $('pickerStage').onclick = onPickerClick;
    $('pickerAddClick').onclick = () => addPicked('click');
    $('pickerAddDouble').onclick = () => addPicked('double');
    $('pickerAddRight').onclick = () => addPicked('right');
    $('pickerAddMove').onclick = () => addPicked('move');
    window.addEventListener('resize', () => {
      if (!$('presetPicker').classList.contains('hidden')) drawPicker();
    });
    $('presetsModal').addEventListener('mousedown', (e) => {
      if (e.target === $('presetsModal')) closePresets();
    });
    $('btnSettingsClose').onclick = closeSettings;
    $('btnSettingsCancel').onclick = closeSettings;
    $('btnSettingsSave').onclick = saveSettings;
    $('btnCheckKey').onclick = checkKey;
    $('cfgTtsEngine').onchange = toggleTtsEngine;
    $('btnTtsModels').onclick = loadTtsModels;
    $('cfgTtsVolume').oninput = (e) => { $('cfgTtsVolumeVal').textContent = e.target.value + '%'; };
    $('btnUpdateCheck').onclick = () => checkUpdate(false);
    $('btnUpdateApply').onclick = applyUpdate;
    $('btnExportSettings').onclick = exportSettings;
    $('fileImportSettings').onchange = importSettingsFile;
    $('btnShowKey').onclick = () => {
      const inp = $('cfgApiKey');
      inp.type = inp.type === 'password' ? 'text' : 'password';
    };
    $('btnModelsRefresh').onclick = () => fetchModels(true);
    $('modelSearch').oninput = (e) => { S.modelSearch = e.target.value; renderModelList(); };
    $('cfgModelManual').oninput = (e) => {
      const v = e.target.value.trim();
      if (v) { S.selectedModel = v; renderModelCurrent(); $('modelList').querySelectorAll('.model-item').forEach(x => x.classList.remove('selected')); }
    };
    $('settingsModal').addEventListener('mousedown', (e) => {
      if (e.target === $('settingsModal')) closeSettings();
    });
    $('taskInput').addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); startTask(); }
    });
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (!$('presetsModal').classList.contains('hidden')) closePresets();
      else if (!$('settingsModal').classList.contains('hidden')) closeSettings();
    });
    $('thoughtsHead').onclick = () => setThoughtsCollapsed(!S.thoughtsCollapsed);

    $('logFilters').querySelectorAll('.fchip').forEach(btn => {
      btn.onclick = () => {
        S.filter = btn.dataset.filter;
        $('logFilters').querySelectorAll('.fchip').forEach(b => b.classList.toggle('active', b === btn));
        renderLogs();
      };
    });
    $('logSearch').oninput = (e) => { S.search = e.target.value.trim().toLowerCase(); renderLogs(); };
    $('btnLogClear').onclick = () => {
      $('logList').innerHTML = '';
      $('logCount').textContent = t('ui.logs.cleared');
    };
    $('btnLogDownload').onclick = downloadLog;
    $('runSelect').onchange = onRunSelectChange;
    $('btnLogsToggle').onclick = () => {
      const p = $('logsPanel');
      if (p.classList.contains('collapsed')) {
        p.classList.remove('collapsed');
        p.classList.add('expanded');
        $('btnLogsToggle').textContent = '▾';
      } else if (p.classList.contains('expanded')) {
        p.classList.remove('expanded');
        $('btnLogsToggle').textContent = '▾';
      } else {
        p.classList.add('collapsed');
        $('btnLogsToggle').textContent = '▸';
      }
    };

    // сохранённая задача
    const last = localStorage.getItem('sky.lastTask');
    if (last) $('taskInput').value = last;
  }

  function connect() {
    const es = new EventSource('/api/events');
    es.onmessage = (e) => {
      let ev;
      try { ev = JSON.parse(e.data); } catch (err) { return; }
      try { handleEvent(ev); } catch (err) { console.error('event error', err, ev && ev.type); }
    };
    es.onerror = () => { /* EventSource переподключится сам */ };
  }

  async function init() {
    try { await loadI18n(); } catch (e) { /* остаёмся на английском */ }
    applyI18n();
    bind();
    setThoughtsCollapsed(S.thoughtsCollapsed);
    renderHeader();
    renderVoice();
    connect();
    setInterval(renderStats, 1000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
