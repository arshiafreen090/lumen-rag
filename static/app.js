/* Lumen front end — no framework, no build step. */
(() => {
  'use strict';
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const el = (tag, attrs = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === 'class') node.className = v;
      else if (k === 'html') node.innerHTML = v;
      else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? '' : v);
    }
    for (const c of children.flat()) if (c != null) node.append(c);
    return node;
  };
  const icon = (d, extra = '') => `<svg viewBox="0 0 24 24" ${extra}><path d="${d}"/></svg>`;
  const ICONS = {
    pdf: 'M7 3h7l5 5v12a1 1 0 01-1 1H7a1 1 0 01-1-1V4a1 1 0 011-1zM14 3v5h5M9 13h6M9 17h4',
    web: 'M12 3a9 9 0 100 18 9 9 0 000-18zM3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.500 5.600 12 3z',
    doc: 'M7 3h7l5 5v12a1 1 0 01-1 1H7a1 1 0 01-1-1V4a1 1 0 011-1zM14 3v5h5M9 12h6M9 15h6M9 18h4',
    note: 'M5 4h14a1 1 0 011 1v10l-5 5H5a1 1 0 01-1-1V5a1 1 0 011-1zM15 20v-5h5M8 9h8M8 13h5',
    table: 'M4 5h16v14H4zM4 10h16M4 15h16M10 5v14',
    text: 'M5 6h14M5 10h14M5 14h10M5 18h7',
    trash: 'M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13',
    arrow: 'M5 12h14M13 6l6 6-6 6',
    chev: 'M9 6l6 6-6 6',
    copy: 'M9 9h10v11H9zM5 15V4h10',
    retry: 'M4 12a8 8 0 0113.700-5.600L20 8M20 4v4h-4M20 12a8 8 0 01-13.700 5.600L4 16M4 20v-4h4',
    upload: 'M12 16V4M7 9l5-5 5 5M5 20h14',
    link: 'M10 14a4 4 0 005.700 0l3-3a4 4 0 00-5.700-5.700l-1 1M14 10a4 4 0 00-5.700 0l-3 3a4 4 0 005.700 5.700l1-1',
    chat: 'M5 5h14a1 1 0 011 1v9a1 1 0 01-1 1h-7l-5 4v-4H5a1 1 0 01-1-1V6a1 1 0 011-1z',
    lock: 'M7 11V8a5 5 0 0110 0v3M6 11h12v9H6z',
  };

  const state = { user: null, chats: [], chatId: null, messages: [], sources: [], busy: false, abort: null, settings: null };

  // ── API ────────────────────────────────────────────────────────────────
  // Each tab has a random visitor id. On the public demo it keys a private workspace that lives
  // as long as the tab does (it survives a reload, but a new tab starts fresh).
  const visitor = (() => {
    try {
      let id = sessionStorage.getItem('lumen-visitor');
      if (!/^[0-9a-f]{32}$/.test(id || '')) {
        id = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, '0')).join('');
        sessionStorage.setItem('lumen-visitor', id);
      }
      return id;
    } catch { return [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, '0')).join(''); }
  })();
  function accessHeaders() { return { 'X-Lumen-Visitor': visitor }; }

  async function api(path, opts = {}) {
    const init = { method: opts.method || 'GET', headers: accessHeaders(), credentials: 'same-origin' };
    if (opts.body instanceof FormData) init.body = opts.body;
    else if (opts.body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.body); }
    let res;
    try { res = await fetch(path, init); }
    catch { throw new Error("Lumen's server isn't responding. Is it still running?"); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const d = data.detail;
      throw new Error(typeof d === 'string' ? d : Array.isArray(d) ? 'Please check the form and try again.' : `Request failed (${res.status}).`);
    }
    return data;
  }

  function toast(text) {
    const t = el('div', { class: 'toast' }, text);
    $('#toasts').append(t);
    setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 300); }, 3200);
  }

  // ── Theme ──────────────────────────────────────────────────────────────
  $$('[data-theme-toggle]').forEach((btn, i) => {
    const svg = $('#theme-icon').content.cloneNode(true);
    // Each copy needs its own mask id: a mask inside a hidden screen stops working.
    $('mask', svg).id = 'moon-mask-' + i;
    $('.core', svg).setAttribute('mask', `url(#moon-mask-${i})`);
    btn.append(svg);
    btn.addEventListener('click', () => {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      const apply = () => {
        document.documentElement.dataset.theme = next;
        try { localStorage.setItem('lumen-theme', next); } catch {}
      };
      const r = btn.getBoundingClientRect();
      const x = r.left + r.width / 2, y = r.top + r.height / 2;
      const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
      const root = document.documentElement.style;
      root.setProperty('--tx', x + 'px'); root.setProperty('--ty', y + 'px'); root.setProperty('--tr', radius + 'px');
      const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
      if (document.startViewTransition && !reduce) {
        document.documentElement.dataset.vt = 'theme';
        document.startViewTransition(apply).finished.finally(() => delete document.documentElement.dataset.vt);
      } else apply();
    });
  });

  // Soft crossfade for big layout changes (start screen <-> conversation).
  function morph(update) {
    const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!document.startViewTransition || reduce || $('#app').classList.contains('booting')) { update(); return Promise.resolve(); }
    document.documentElement.dataset.vt = 'morph';
    const vt = document.startViewTransition(update);
    vt.finished.finally(() => delete document.documentElement.dataset.vt);
    return vt.updateCallbackDone;
  }

  // ── Boot ───────────────────────────────────────────────────────────────
  // The app stays hidden until its data and font are ready, then fades in once.
  async function enterApp() {
    const shell = $('#app');
    try {
      state.user = await api('/api/me');
      if (state.user.demo) startDemo();
      paintUser();
      state.chatId = null; state.messages = [];
      await Promise.all([loadChats(), loadSources()]);
      renderThread();
      refreshModel();
      await Promise.race([document.fonts?.ready, new Promise((r) => setTimeout(r, 1200))]);
    } finally {
      requestAnimationFrame(() => requestAnimationFrame(() => {
        shell.classList.remove('booting');
        setTimeout(() => shell.classList.remove('intro'), 1800);
        if (matchMedia('(pointer: fine)').matches) $('#question').focus({ preventScroll: true });
      }));
    }
  }
  // Public demo: settings are the owner's, and the tab keeps its private workspace alive while open.
  let demoStarted = false;
  function startDemo() {
    $('#open-settings').hidden = true;
    const storage = $('#cap-storage'); if (storage) storage.textContent = 'Private to this tab';
    if (demoStarted) return;
    demoStarted = true;
    setInterval(async () => {
      try {
        const { since } = await api('/api/ping', { method: 'POST' });
        // The workspace was erased (e.g. the computer slept for a long time): start over cleanly.
        if (since !== state.user.created_at && !state.busy) { toast('This visit timed out, so Lumen started a fresh, empty workspace.'); await enterApp(); }
      } catch {}
    }, 45000);
    // When the tab closes, ask for the workspace to be erased (a reload checks straight back in and keeps it).
    addEventListener('pagehide', () => { try { navigator.sendBeacon('/api/leave', new Blob([visitor], { type: 'text/plain' })); } catch {} });
  }
  function paintUser() {
    const u = state.user;
    for (const id of ['#chip-avatar', '#profile-avatar']) { $(id).textContent = u.name[0]; $(id).dataset.color = u.color; }
    $('#chip-name').textContent = u.name; $('#chip-user').textContent = 'Profile & settings';
  }
  async function refreshModel() {
    const pill = $('#model-pill'), text = $('#model-pill-text');
    try {
      const s = state.settings = await api('/api/settings');
      pill.classList.toggle('ok', s.has_key && !s.error);
      pill.classList.toggle('warn', !s.has_key || !!s.error);
      text.textContent = !s.has_key ? 'Connect an AI model' : s.error ? 'Model needs attention' : s.active_model;
    } catch { text.textContent = 'Offline'; }
  }

  // ── Chats ──────────────────────────────────────────────────────────────
  async function loadChats() { state.chats = await api('/api/chats'); renderChats(); }
  function groupOf(ts) {
    const d = new Date(ts * 1000), today = new Date(); today.setHours(0, 0, 0, 0);
    const days = Math.floor((today - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
    return days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : days < 7 ? 'This week' : 'Earlier';
  }
  function renderChats() {
    const list = $('#chat-list'); list.textContent = '';
    if (!state.chats.length) { list.append(el('p', { class: 'chat-empty' }, 'Your conversations will appear here.')); return; }
    let group = '';
    for (const c of state.chats) {
      const g = groupOf(c.updated_at);
      if (g !== group) { group = g; list.append(el('div', { class: 'chat-group' }, g)); }
      list.append(el('div', { class: 'chat-item' + (c.id === state.chatId ? ' active' : '') },
        el('button', { class: 'chat-open', type: 'button', title: c.title, onclick: () => openChat(c.id) }, c.title),
        el('button', { class: 'icon-btn chat-del', type: 'button', 'aria-label': `Delete “${c.title}”`, html: icon(ICONS.trash), onclick: () => deleteChat(c) })));
    }
  }
  async function openChat(id) {
    if (state.busy) state.abort?.abort();
    closeDrawers();
    try {
      const chat = await api('/api/chats/' + id);
      await morph(() => {
        state.chatId = id; state.messages = chat.messages;
        $('#chat-title').textContent = chat.title;
        renderChats(); renderThread();
      });
      scrollDown(false);
    } catch (ex) { toast(ex.message); loadChats(); }
  }
  function newChat() {
    if (state.busy) state.abort?.abort();
    closeDrawers();
    morph(() => {
      state.chatId = null; state.messages = [];
      $('#chat-title').textContent = 'New conversation';
      renderChats(); renderThread();
    }).then(() => $('#question').focus());
  }
  async function deleteChat(c) {
    if (!confirm(`Delete “${c.title}”? This can't be undone.`)) return;
    await api('/api/chats/' + c.id, { method: 'DELETE' });
    if (c.id === state.chatId) newChat();
    await loadChats();
  }
  $('#new-chat').addEventListener('click', newChat);

  // ── Markdown (small and safe: escapes everything first) ────────────────
  const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  function inline(s) {
    const codes = [];
    s = s.replace(/`([^`\n]+)`/g, (_, c) => { codes.push(c); return `\u0001${codes.length - 1}\u0001`; });
    s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
      .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, '$1<em>$2</em>')
      .replace(/(^|[^_\w])_([^_\n]+)_(?!\w)/g, '$1<em>$2</em>')
      .replace(/\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]/g, (_, nums) => nums.split(',').map((n) =>
        `<button type="button" class="cite" data-n="${n.trim()}" aria-label="Source ${n.trim()}">${n.trim()}</button>`).join(''));
    return s.replace(/\u0001(\d+)\u0001/g, (_, i) => `<code>${codes[i]}</code>`);
  }
  function markdown(src) {
    const blocks = [];
    src = esc(src).replace(/```([\w+-]*)\n([\s\S]*?)(?:```|$)/g, (_, lang, code) => {
      blocks.push(`<pre><code>${code.replace(/\n$/, '')}</code></pre>`); return `\u0002${blocks.length - 1}\u0002`;
    });
    const lines = src.split('\n'), out = [];
    let para = [], list = null;
    const flushPara = () => { if (para.length) { out.push(`<p>${inline(para.join(' '))}</p>`); para = []; } };
    const flushList = () => { if (list) { out.push(`<${list.tag}>${list.items.map((i) => `<li>${inline(i)}</li>`).join('')}</${list.tag}>`); list = null; } };
    const flush = () => { flushPara(); flushList(); };
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      let m;
      if ((m = line.match(/^\u0002(\d+)\u0002\s*$/))) { flush(); out.push(blocks[m[1]]); }
      else if (!line.trim()) flush();
      else if ((m = line.match(/^(#{1,4})\s+(.*)$/))) { flush(); out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); }
      else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flush(); out.push('<hr>'); }
      else if ((m = line.match(/^\s*[-*+]\s+(.*)$/))) { flushPara(); if (list?.tag !== 'ul') { flushList(); list = { tag: 'ul', items: [] }; } list.items.push(m[1]); }
      else if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { flushPara(); if (list?.tag !== 'ol') { flushList(); list = { tag: 'ol', items: [] }; } list.items.push(m[1]); }
      else if ((m = line.match(/^&gt;\s?(.*)$/))) { flush(); out.push(`<blockquote><p>${inline(m[1])}</p></blockquote>`); }
      else if (line.includes('|') && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1] || '')) {
        flush();
        const cells = (r) => r.trim().replace(/^\||\|$/g, '').split('|').map((c) => inline(c.trim()));
        let html = `<table><thead><tr>${cells(line).map((c) => `<th>${c}</th>`).join('')}</tr></thead><tbody>`;
        i += 2;
        while (i < lines.length && lines[i].includes('|')) { html += `<tr>${cells(lines[i]).map((c) => `<td>${c}</td>`).join('')}</tr>`; i++; }
        i--; out.push(html + '</tbody></table>');
      }
      else if (list && /^\s{2,}\S/.test(line)) list.items[list.items.length - 1] += ' ' + line.trim();
      else { flushList(); para.push(line.trim()); }
    }
    flush();
    return out.join('');
  }

  // ── Thread ─────────────────────────────────────────────────────────────
  const thread = $('#thread'), wrap = $('#thread-wrap');
  const scrollDown = (smooth = true) => wrap.scrollTo({ top: wrap.scrollHeight, behavior: smooth ? 'smooth' : 'instant' });
  const nearBottom = () => wrap.scrollHeight - wrap.scrollTop - wrap.clientHeight < 140;

  function greeting() {
    const h = new Date().getHours();
    return h < 5 ? 'Still up' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
  }
  function renderWelcome() {
    const ready = state.sources.filter((s) => s.enabled).length;
    const w = el('div', { class: 'welcome' },
      el('div', { class: 'brand brand-lg' }, el('span', { class: 'brand-mark' }), el('span', {}, 'Lumen')),
      el('span', { class: 'eyebrow' }, greeting()),
      el('h1', { html: ready ? 'What would you like<br>to <em>find out?</em>' : 'Ask your documents<br><em>anything.</em>' }),
      el('p', {}, ready
        ? `You have ${ready} ${ready === 1 ? 'source' : 'sources'} ready. Ask a question and Lumen will answer from them, showing exactly where each fact came from.`
        : 'Add a document or a web page, then ask questions in your own words. Lumen answers from your sources and shows where each fact came from.'));
    if (state.user?.demo) {
      w.append(el('p', { class: 'demo-note', html: `${icon(ICONS.lock)}<span>Private to you, and erased when you close this tab.</span>` }));
    }
    if (!ready) {
      w.append(el('div', { class: 'steps' },
        el('button', { class: 'step', type: 'button', onclick: () => { openSources(); $('#file-input').click(); }, html: `${icon(ICONS.upload)}<strong>Upload a file</strong><span>PDF, Word, text, Markdown or CSV</span>` }),
        el('button', { class: 'step', type: 'button', onclick: () => { openSources(); $('#url-input').focus(); }, html: `${icon(ICONS.link)}<strong>Add a web page</strong><span>Paste a link and Lumen reads the article</span>` }),
        el('button', { class: 'step', type: 'button', onclick: () => $('#note-modal').showModal(), html: `${icon(ICONS.note)}<strong>Paste some text</strong><span>Notes, emails, transcripts — anything</span>` })));
    } else {
      const first = state.sources.find((s) => s.enabled).title.replace(/\.[a-z0-9]+$/i, '');
      const starters = [`Summarise the key points of “${first}”`, 'What are the most important takeaways across my sources?', 'What questions do these sources leave unanswered?'];
      w.append(el('div', { class: 'starters' }, el('div', { class: 'starters-label' }, 'Try asking'),
        starters.map((q) => el('button', { class: 'chip', type: 'button', html: icon(ICONS.arrow), onclick: () => ask(q) }, q))));
    }
    return w;
  }
  function renderThread() {
    thread.textContent = '';
    $('#app').classList.toggle('home', !state.messages.length);
    if (!state.messages.length) { thread.append(renderWelcome()); updateHint(); return; }
    state.messages.forEach((m, i) => thread.append(m.role === 'user' ? userNode(m.content) : aiNode(m, i === state.messages.length - 1, state.messages[i - 1]?.content)));
    updateHint();
  }
  const userNode = (text) => el('div', { class: 'msg msg-user' }, el('div', { class: 'bubble' }, text));

  function refsNode(sources) {
    if (!sources?.length) return null;
    const refs = el('div', { class: 'refs' });
    refs.append(el('button', { class: 'refs-toggle', type: 'button', 'aria-expanded': 'false', html: `${icon(ICONS.chev)}${sources.length} ${sources.length === 1 ? 'source' : 'sources'} used`,
      onclick: (e) => { const open = refs.classList.toggle('open'); e.currentTarget.setAttribute('aria-expanded', open); } }));
    const inner = el('div', { class: 'refs-inner' });
    for (const s of sources) {
      const title = s.origin
        ? el('a', { class: 'ref-title', href: s.origin, target: '_blank', rel: 'noopener', title: s.title }, s.title)
        : el('span', { class: 'ref-title', title: s.title }, s.title);
      inner.append(el('div', { class: 'ref', 'data-n': s.n },
        el('div', { class: 'ref-head' }, el('span', { class: 'cite' }, String(s.n)), title, s.page ? el('span', { class: 'ref-page' }, 'p. ' + s.page) : null),
        el('p', {}, s.snippet + (s.snippet.length >= 420 ? '…' : ''))));
    }
    refs.append(el('div', { class: 'refs-grid' }, inner));
    return refs;
  }
  function followupsNode(items) {
    if (!items?.length) return null;
    return el('div', { class: 'followups' }, el('div', { class: 'followups-label' }, 'Keep going'),
      items.map((q) => el('button', { class: 'chip', type: 'button', html: icon(ICONS.arrow), onclick: () => ask(q) }, q)));
  }
  function aiNode(m, isLast, question = '') {
    const body = el('div', { class: 'ai-body' }, el('div', { class: 'prose', html: markdown(m.content) }));
    body.append(el('div', { class: 'msg-tools' },
      el('button', { class: 'tool', type: 'button', html: icon(ICONS.copy) + 'Copy', onclick: async (e) => {
        const b = e.currentTarget;
        try { await navigator.clipboard.writeText(m.content); b.lastChild.textContent = 'Copied'; setTimeout(() => (b.lastChild.textContent = 'Copy'), 1500); }
        catch { toast("Couldn't copy — select the text instead."); }
      } })));
    const refs = refsNode(m.sources); if (refs) body.append(refs);
    // Answers made without the AI (quoted from sources, or cut off) offer a one-tap retry.
    if (isLast && question && (m.mode === 'sources' || m.mode === 'partial')) {
      body.append(el('div', { class: 'retry-ai' },
        el('span', {}, m.mode === 'sources' ? 'Quoted from your sources while the AI was busy.' : 'This answer was cut short.'),
        el('button', { class: 'btn btn-soft', type: 'button', html: icon(ICONS.retry) + 'Retry with AI', onclick: (e) => { if (state.busy) return; e.currentTarget.closest('.retry-ai').remove(); ask(question); } })));
    }
    if (isLast) { const f = followupsNode(m.followups); if (f) body.append(f); }
    return el('div', { class: 'msg msg-ai' + (m.mode === 'sources' ? ' from-sources' : '') }, el('div', { class: 'ai-mark', 'aria-hidden': 'true' }), body);
  }
  // Clicking a citation opens the sources and highlights the matching passage.
  thread.addEventListener('click', (e) => {
    const cite = e.target.closest('button.cite'); if (!cite) return;
    const msg = cite.closest('.msg-ai'), refs = $('.refs', msg); if (!refs) return;
    refs.classList.add('open'); $('.refs-toggle', refs).setAttribute('aria-expanded', 'true');
    const card = $(`.ref[data-n="${cite.dataset.n}"]`, refs); if (!card) return;
    $$('.ref.lit', refs).forEach((r) => r.classList.remove('lit'));
    card.classList.add('lit');
    setTimeout(() => card.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 120);
    setTimeout(() => card.classList.remove('lit'), 2600);
  });

  // ── Asking ─────────────────────────────────────────────────────────────
  const input = $('#question'), sendBtn = $('#send');
  function updateHint() {
    const on = state.sources.filter((s) => s.enabled).length, hint = $('#composer-hint');
    hint.textContent = state.sources.length === 0 ? 'No sources yet — answers will come from general knowledge until you add one.'
      : on === 0 ? 'All sources are switched off — answers will come from general knowledge.'
      : `Answering from ${on} ${on === 1 ? 'source' : 'sources'}. Enter to send, Shift + Enter for a new line.`;
    const badge = $('#sources-badge'); badge.hidden = !on; badge.textContent = on;
  }
  function autosize() { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 180) + 'px'; sendBtn.disabled = !state.busy && !input.value.trim(); }
  input.addEventListener('input', autosize);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('#composer').requestSubmit(); } });
  $('#composer').addEventListener('submit', (e) => {
    e.preventDefault();
    if (state.busy) { state.abort?.abort(); return; }
    const q = input.value.trim(); if (!q) return;
    input.value = ''; autosize(); ask(q);
  });
  function setBusy(busy) {
    state.busy = busy;
    sendBtn.classList.toggle('stop', busy);
    sendBtn.setAttribute('aria-label', busy ? 'Stop' : 'Send');
    sendBtn.disabled = !busy && !input.value.trim();
  }

  async function ask(question) {
    if (state.busy) return;
    setBusy(true);
    if ($('#app').classList.contains('home')) {
      await morph(() => { $('#app').classList.remove('home', 'drawer-sources', 'drawer-sidebar'); $('.welcome', thread)?.remove(); });
    }
    $('.welcome', thread)?.remove();
    $$('.followups', thread).forEach((f) => f.remove());
    thread.append(userNode(question));
    const prose = el('div', { class: 'prose' }), status = el('div', { class: 'status' }, 'Getting started…');
    const body = el('div', { class: 'ai-body' }, status, prose);
    const node = el('div', { class: 'msg msg-ai working' }, el('div', { class: 'ai-mark', 'aria-hidden': 'true' }), body);
    thread.append(node); scrollDown();

    let text = '', sources = [], followups = [], pending = false, finished = false;
    const paint = () => { pending = false; const stick = nearBottom(); prose.innerHTML = markdown(text); prose.classList.toggle('caret', !finished); if (stick) scrollDown(false); };
    const fail = (message, code) => {
      status.remove(); prose.classList.remove('caret');
      const actions = el('div', { class: 'notice-actions' });
      if (code === 'no_key') actions.append(el('button', { class: 'btn btn-primary', type: 'button', onclick: openSettings }, 'Connect a free AI model'));
      actions.append(el('button', { class: 'btn btn-soft', type: 'button', html: icon(ICONS.retry) + 'Try again', onclick: () => { node.previousElementSibling?.remove(); node.remove(); ask(question); } }));
      body.append(el('div', { class: 'notice' + (code === 'no_key' ? '' : ' err') }, el('p', {}, message), actions));
    };

    state.abort = new AbortController();
    try {
      if (!state.chatId) {
        const chat = await api('/api/chats', { method: 'POST' });
        state.chatId = chat.id;
      }
      const res = await fetch(`/api/chats/${state.chatId}/messages`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', ...accessHeaders() }, credentials: 'same-origin',
        body: JSON.stringify({ question }), signal: state.abort.signal,
      });
      if (!res.ok || !res.body) { const d = await res.json().catch(() => ({})); throw new Error(d.detail || `Request failed (${res.status}).`); }
      const reader = res.body.getReader(), decoder = new TextDecoder();
      let buffer = '', errored = false;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buffer.indexOf('\n\n')) >= 0) {
          const frame = buffer.slice(0, idx); buffer = buffer.slice(idx + 2);
          if (!frame.startsWith('data:')) continue;
          const ev = JSON.parse(frame.slice(5));
          if (ev.type === 'status') status.textContent = ev.text;
          else if (ev.type === 'sources') sources = ev.sources;
          else if (ev.type === 'delta') { if (!text) status.remove(); text += ev.text; if (!pending) { pending = true; requestAnimationFrame(paint); } }
          else if (ev.type === 'followups') followups = ev.items;
          else if (ev.type === 'error') { errored = true; fail(ev.message, ev.code); }
          else if (ev.type === 'done') {
            finished = true; sources = ev.sources;
            state.messages.push({ role: 'user', content: question }, { role: 'assistant', content: text.trim(), sources, followups, mode: ev.mode || 'ai' });
            $('#chat-title').textContent = ev.title;
          }
        }
      }
      if (finished) {
        const fresh = aiNode(state.messages[state.messages.length - 1], true, question);
        fresh.style.animation = 'none'; node.replaceWith(fresh);
        if (nearBottom()) scrollDown();
        loadChats(); refreshModel();
      } else if (!errored) fail('The answer was cut off before it finished.');
    } catch (ex) {
      if (ex.name === 'AbortError') {
        status.remove(); finished = true; paint();
        body.append(el('p', { class: 'muted' }, text ? 'Stopped. This partial answer was not saved.' : 'Stopped.'));
      } else fail(ex.message);
    } finally {
      node.classList.remove('working'); setBusy(false); state.abort = null;
      if (matchMedia('(pointer: fine)').matches) input.focus();
    }
  }

  // ── Sources ────────────────────────────────────────────────────────────
  const KIND_LABEL = { pdf: 'PDF', web: 'Web page', doc: 'Word document', note: 'Note', table: 'Spreadsheet', text: 'Text file' };
  async function loadSources() { state.sources = await api('/api/sources'); renderSources(); }
  function sourceNode(s) {
    const words = Math.max(1, Math.round(s.chars / 6));
    const size = words >= 1000 ? `${(words / 1000).toFixed(words >= 10000 ? 0 : 1)}k words` : `${words} words`;
    const toggle = el('button', { class: 'switch', type: 'button', role: 'switch', 'aria-checked': String(!!s.enabled), 'aria-label': `Use “${s.title}” in answers`, title: s.enabled ? 'Used in answers' : 'Not used in answers',
      onclick: async () => {
        s.enabled = s.enabled ? 0 : 1; renderSources(); updateHint();
        try { await api('/api/sources/' + s.id, { method: 'PATCH', body: { enabled: !!s.enabled } }); } catch (ex) { toast(ex.message); loadSources(); }
      } });
    return el('div', { class: 'source' + (s.enabled ? '' : ' off') },
      el('div', { class: 'source-icon', html: icon(ICONS[s.kind] || ICONS.text) }),
      el('div', {}, el('div', { class: 'source-title', title: s.title }, s.title), el('div', { class: 'source-meta' }, `${KIND_LABEL[s.kind] || 'File'} · ${size}`)),
      el('div', { class: 'source-actions' }, toggle,
        el('button', { class: 'icon-btn', type: 'button', 'aria-label': `Remove “${s.title}”`, html: icon(ICONS.trash), onclick: async () => {
          if (!confirm(`Remove “${s.title}” from your sources?`)) return;
          await api('/api/sources/' + s.id, { method: 'DELETE' }); await loadSources(); refreshWelcome();
        } })));
  }
  function renderSources() {
    const list = $('#source-list');
    $$('.source:not(.loading):not(.failed)', list).forEach((n) => n.remove());
    $('.source-empty', list)?.remove();
    if (!state.sources.length && !$('.source', list)) list.append(el('p', { class: 'source-empty' }, 'Nothing here yet. Everything you add stays on this computer.'));
    state.sources.forEach((s) => list.append(sourceNode(s)));
    updateHint();
  }
  const refreshWelcome = () => { if (!state.messages.length && !state.busy) renderThread(); };

  async function addSource(label, kind, run) {
    const list = $('#source-list'); $('.source-empty', list)?.remove();
    const meta = el('div', { class: 'source-meta' }, 'Reading and indexing…');
    const actions = el('div', { class: 'source-actions' });
    const row = el('div', { class: 'source loading' }, el('div', { class: 'source-icon', html: icon(ICONS[kind] || ICONS.text) }),
      el('div', {}, el('div', { class: 'source-title', title: label }, label), meta), actions);
    list.prepend(row);
    try {
      const s = await run();
      row.remove(); state.sources.unshift(s); renderSources(); refreshWelcome();
      toast(`“${s.title}” is ready to ask about.`);
    } catch (ex) {
      row.classList.replace('loading', 'failed'); meta.textContent = ex.message;
      actions.append(el('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Dismiss', html: icon('M6 6l12 12M18 6L6 18'), onclick: () => { row.remove(); renderSources(); } }));
    }
  }
  const kindOfFile = (name) => ({ pdf: 'pdf', docx: 'doc', csv: 'table', html: 'web', htm: 'web' }[name.split('.').pop().toLowerCase()] || 'text');
  function addFiles(files) {
    openSources();
    [...files].forEach((file) => addSource(file.name, kindOfFile(file.name), () => {
      const form = new FormData(); form.append('file', file);
      return api('/api/sources/file', { method: 'POST', body: form });
    }));
  }
  const drop = $('#dropzone');
  $('#file-input').addEventListener('change', (e) => { addFiles(e.target.files); e.target.value = ''; });
  let dragDepth = 0;
  addEventListener('dragenter', (e) => { if (e.dataTransfer?.types.includes('Files')) { dragDepth++; drop.classList.add('over'); openSources(); } });
  addEventListener('dragleave', () => { if (--dragDepth <= 0) { dragDepth = 0; drop.classList.remove('over'); } });
  addEventListener('dragover', (e) => e.preventDefault());
  addEventListener('drop', (e) => { e.preventDefault(); dragDepth = 0; drop.classList.remove('over'); if (e.dataTransfer?.files.length) addFiles(e.dataTransfer.files); });
  $('#url-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const url = $('#url-input').value.trim(); if (!url) return;
    $('#url-input').value = '';
    addSource(url.replace(/^https?:\/\//, ''), 'web', () => api('/api/sources/url', { method: 'POST', body: { url } }));
  });
  $('#open-note').addEventListener('click', () => $('#note-modal').showModal());
  $('#note-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const err = $('#note-error'), title = $('#note-title').value.trim(), text = $('#note-text').value;
    if (text.trim().length < 20) { err.textContent = 'Add a little more text — at least a sentence or two.'; err.hidden = false; return; }
    err.hidden = true; $('#note-modal').close(); $('#note-title').value = ''; $('#note-text').value = '';
    openSources();
    addSource(title || 'Pasted note', 'note', () => api('/api/sources/text', { method: 'POST', body: { title, text } }));
  });

  // ── Panels & drawers ───────────────────────────────────────────────────
  const app = $('#app'), narrow = () => innerWidth <= 1080 || app.classList.contains('home');
  function openSources() { if (narrow()) app.classList.add('drawer-sources'); else app.classList.remove('sources-closed'); syncToggle(); }
  function closeDrawers() { app.classList.remove('drawer-sources', 'drawer-sidebar'); }
  function syncToggle() { $('#toggle-sources').setAttribute('aria-pressed', String(narrow() ? app.classList.contains('drawer-sources') : !app.classList.contains('sources-closed'))); }
  $('#toggle-sources').addEventListener('click', () => {
    if (narrow()) app.classList.toggle('drawer-sources'); else app.classList.toggle('sources-closed');
    try { localStorage.setItem('lumen-sources', app.classList.contains('sources-closed') ? 'closed' : 'open'); } catch {}
    syncToggle();
  });
  try { if (localStorage.getItem('lumen-sources') === 'closed') app.classList.add('sources-closed'); } catch {}
  $('#open-sidebar').addEventListener('click', () => app.classList.add('drawer-sidebar'));
  $$('[data-close-drawers]').forEach((b) => b.addEventListener('click', closeDrawers));
  addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawers(); });

  // ── Profile ────────────────────────────────────────────────────────────
  const COLORS = ['amber', 'coral', 'rose', 'violet', 'indigo', 'sky', 'teal', 'moss'];
  const draft = { color: 'amber', style: 'balanced' };
  const pick = (group, attr, value) => $$('button', group).forEach((b) => b.setAttribute('aria-checked', String(b.dataset[attr] === value)));
  COLORS.forEach((c) => $('#swatches').append(el('button', { class: 'swatch', type: 'button', role: 'radio', 'data-color': c, 'aria-label': c,
    onclick: () => { draft.color = c; pick($('#swatches'), 'color', c); $('#profile-avatar').dataset.color = c; } })));
  $$('#style-seg button').forEach((b) => b.addEventListener('click', () => { draft.style = b.dataset.style; pick($('#style-seg'), 'style', draft.style); }));
  $('#open-profile').addEventListener('click', async () => {
    closeDrawers();
    const u = state.user = await api('/api/me');
    draft.color = u.color; draft.style = u.style; paintUser();
    $('#profile-name').value = u.name;
    pick($('#swatches'), 'color', u.color); pick($('#style-seg'), 'style', u.style);
    $('#profile-since').textContent = `Local profile · since ${new Date(u.created_at * 1000).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })}`;
    const stats = [['sources', 'Sources'], ['chats', 'Conversations'], ['questions', 'Questions asked']];
    $('#profile-stats').replaceChildren(...stats.map(([k, label]) => el('div', { class: 'stat' }, el('strong', {}, String(u.stats[k])), el('span', {}, label))));
    $('#profile-modal').showModal();
  });
  $('#profile-name').addEventListener('input', (e) => { $('#profile-avatar').textContent = (e.target.value.trim() || state.user.name)[0]; });
  $('#profile-modal').addEventListener('close', paintUser);
  $('#profile-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      Object.assign(state.user, await api('/api/me', { method: 'PATCH', body: { name: $('#profile-name').value, color: draft.color, style: draft.style } }));
      $('#profile-modal').close(); refreshWelcome(); toast('Profile saved.');
    } catch (ex) { toast(ex.message); }
  });

  // ── AI settings ────────────────────────────────────────────────────────
  let provider = 'gemini';
  function paintSettings(s) {
    state.settings = s;
    provider = s.providers[s.provider] ? s.provider : 'gemini';
    pick($('#provider-seg'), 'provider', provider); paintProvider();
    $('#key-hint').textContent = s.has_key ? `A key is saved (${s.key_hint}). Leave this empty to keep it.` : 'Free to create, no card needed. The key is stored only on this computer.';
    const select = $('#settings-model');
    select.replaceChildren(el('option', { value: '' }, 'Automatic — best free model'), ...s.models.map((m) => el('option', { value: m }, m)));
    select.value = s.model && s.models.includes(s.model) ? s.model : '';
    $('#model-hint').textContent = s.active_model ? `Currently answering with ${s.active_model}.` : 'Models appear here once a key is connected.';
    const b = s.backup || {};
    $('#backup-hint').textContent = b.error ? `The backup key didn't work: ${b.error}`
      : b.has_key ? `Saved (${b.key_hint}). When every ${s.providers[provider]?.label || 'main'} model is busy, Lumen answers with ${b.models[0] || b.label} instead.`
      : 'Used automatically when the main provider is busy or out of quota.';
    $('#backup-hint').classList.toggle('form-error', !!b.error);
    const err = $('#settings-error'); err.hidden = !s.error; err.textContent = s.error;
  }
  function paintProvider() {
    const p = state.settings.providers[provider];
    $('#key-link').href = p.key_url; $('#key-link').textContent = `Get a free ${p.label} key ↗`;
  }
  $$('#provider-seg button').forEach((b) => b.addEventListener('click', () => { provider = b.dataset.provider; pick($('#provider-seg'), 'provider', provider); paintProvider(); }));
  async function openSettings() {
    $('#profile-modal').close(); closeDrawers();
    if (state.user?.demo) { toast(`This demo answers with ${state.settings?.active_model || 'a free AI model'}, with a backup model if it's busy.`); return; }
    try { paintSettings(await api('/api/settings')); $('#settings-key').value = ''; $('#settings-backup-key').value = ''; $('#settings-modal').showModal(); }
    catch (ex) { toast(ex.message); }
  }
  $('#open-settings').addEventListener('click', openSettings);
  $('#model-pill').addEventListener('click', openSettings);
  $('#settings-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = $('#settings-save'); btn.disabled = true; btn.textContent = 'Connecting…';
    try {
      const changed = provider !== state.settings.provider;
      const s = await api('/api/settings', { method: 'PUT', body: { provider, api_key: $('#settings-key').value, model: changed ? '' : $('#settings-model').value, backup_api_key: $('#settings-backup-key').value } });
      paintSettings(s); $('#settings-key').value = ''; $('#settings-backup-key').value = ''; refreshModel();
      if (s.has_key && !s.error && !s.backup?.error) { $('#settings-modal').close(); toast(`Connected — answering with ${s.active_model}${s.backup?.has_key ? `, with ${s.backup.label} as backup` : ''}.`); }
      else if (!s.has_key) { const err = $('#settings-error'); err.textContent = 'Paste an API key to connect.'; err.hidden = false; }
    } catch (ex) { const err = $('#settings-error'); err.textContent = ex.message; err.hidden = false; }
    finally { btn.disabled = false; btn.textContent = 'Save and connect'; }
  });

  // Close dialogs when the backdrop is clicked.
  $$('dialog').forEach((d) => d.addEventListener('click', (e) => { if (e.target === d) d.close(); }));

  // ── Go ─────────────────────────────────────────────────────────────────
  enterApp().catch((ex) => toast(ex.message));
})();
