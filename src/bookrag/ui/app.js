/* BookRAG 前端共用邏輯 —— 純 vanilla JS，零 build step、零 CDN。
 *
 * 前端唔可以直接讀檔系統：所有操作都要經 pywebview.api（Python 端）。
 */

/* ── 等 pywebview 準備好 ─────────────────────────────────── */
const bridgeReady = new Promise((resolve) => {
  if (window.pywebview && window.pywebview.api) return resolve(true);
  window.addEventListener('pywebviewready', () => resolve(true), { once: true });
  setTimeout(() => resolve(Boolean(window.pywebview && window.pywebview.api)), 4000);
});

async function call(method, ...args) {
  await bridgeReady;
  if (!window.pywebview || !window.pywebview.api) {
    throw new Error('程式未準備好，請重新開一次。');
  }
  return await window.pywebview.api[method](...args);
}

/* ── DOM 小工具 ─────────────────────────────────────────── */
const $ = (sel) => document.querySelector(sel);

function escapeHtml(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function show(el) { if (el) el.classList.remove('hidden'); }
function hide(el) { if (el) el.classList.add('hidden'); }

function notice(container, kind, html) {
  if (!container) return;
  container.className = 'notice ' + (kind || '');
  container.innerHTML = html;
  show(container);
}

/* ── 對話框 ─────────────────────────────────────────────── */
function dialog({ icon, title, body, buttons }) {
  const overlay = document.createElement('div');
  overlay.className = 'overlay show';
  const btns = (buttons || [{ label: '知道', primary: true }])
    .map((b, i) => `<button class="${b.primary ? '' : 'ghost'}" data-i="${i}">${escapeHtml(b.label)}</button>`)
    .join('');
  overlay.innerHTML = `
    <div class="dialog" role="dialog" aria-modal="true">
      ${icon ? `<div class="icon">${icon}</div>` : ''}
      <h2>${escapeHtml(title || '')}</h2>
      <div>${body || ''}</div>
      <div class="btn-row">${btns}</div>
    </div>`;
  document.body.appendChild(overlay);

  return new Promise((resolve) => {
    overlay.addEventListener('click', (ev) => {
      const btn = ev.target.closest('button[data-i]');
      if (!btn) return;
      const spec = (buttons || [{}])[Number(btn.dataset.i)] || {};
      overlay.remove();
      resolve(spec.value === undefined ? true : spec.value);
    });
  });
}

function alertBox(title, body, icon) {
  return dialog({ icon: icon || '', title, body, buttons: [{ label: '知道', primary: true }] });
}

function confirmBox(title, body, okLabel) {
  return dialog({
    icon: '⚠️', title, body,
    buttons: [{ label: okLabel || '確定', primary: true, value: true },
              { label: '取消', value: false }],
  });
}

/* ── 連接 AI 助手對話框 ───────────────────────────────────
 * 唔綁死任何一個 AI 客戶端：只顯示一段可以複製嘅文字 + JSON 設定。
 * 用戶貼去 WorkBuddy、Claude、Cursor……任何支援 MCP 嘅助手都用得。
 */
async function copyText(text) {
  // webview 入面 navigator.clipboard 唔可靠 → 交俾 Python 用系統原生工具
  try {
    const res = await call('copy_to_clipboard', text);
    if (res && res.ok) return true;
  } catch (err) { /* 落返下面嘅 fallback */ }
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (err) {
    return false;
  }
}

function guideDialog(data) {
  const guide = data.guide || '';
  const json = data.json || '';
  const overlay = document.createElement('div');
  overlay.className = 'overlay show';
  overlay.innerHTML = `
    <div class="dialog" role="dialog" aria-modal="true">
      <div class="icon">🔗</div>
      <h2>連接 AI 助手</h2>
      <p>下面呢段文字可以直接複製俾任何支援 MCP 嘅 AI 助手
        （WorkBuddy、Claude、Cursor…）。佢睇完就會知道點樣接上呢個書庫。</p>
      <pre class="text" id="guide-text"></pre>
      <div class="btn-row">
        <button id="guide-copy-guide">複製完整說明</button>
        <button class="ghost" id="guide-copy-json">只複製設定</button>
        <button class="ghost" id="guide-close">知道</button>
      </div>
      <p class="meta" id="guide-status" style="margin-top:14px;"></p>
    </div>`;
  document.body.appendChild(overlay);
  overlay.querySelector('#guide-text').textContent = guide;

  const status = overlay.querySelector('#guide-status');
  async function doCopy(text, okMsg) {
    status.textContent = '複製中…';
    const ok = await copyText(text);
    status.textContent = ok ? okMsg : '複製唔到，請自己選取上面嘅文字。';
  }
  overlay.querySelector('#guide-copy-guide').addEventListener('click',
    () => doCopy(guide, '✓ 已經複製。貼去你嘅 AI 助手就得。'));
  overlay.querySelector('#guide-copy-json').addEventListener('click',
    () => doCopy(json, '✓ 已經複製設定。貼去你嘅 MCP 設定檔就得。'));
  overlay.querySelector('#guide-close').addEventListener('click',
    () => overlay.remove());
}

/* ── 導覽 ───────────────────────────────────────────────── */
function go(page, params) {
  const q = params ? '?' + new URLSearchParams(params).toString() : '';
  window.location.href = page + q;
}

function param(name) {
  return new URLSearchParams(window.location.search).get(name);
}

/* ── 進度推送（Python 主動呼叫，前端唔需要 poll） ────────── */
window.onProgress = function (job) {
  if (typeof window.handleProgress === 'function') window.handleProgress(job);
};

/* ── 其他 ───────────────────────────────────────────────── */
function humanTime(seconds) {
  if (!seconds || seconds < 1) return '';
  if (seconds < 60) return seconds + ' 秒';
  return Math.max(1, Math.round(seconds / 60)) + ' 分鐘';
}

function humanSize(bytes) {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0, n = bytes;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return (i === 0 ? Math.round(n) : n.toFixed(1)) + ' ' + units[i];
}

function bookLine(book) {
  const bits = [];
  if (book.section_count) bits.push(book.section_count + ' 節');
  if (book.chars) bits.push(book.chars.toLocaleString() + ' 字');
  if (book.added_label) bits.push('加入於 ' + book.added_label);
  return bits.join(' · ');
}
