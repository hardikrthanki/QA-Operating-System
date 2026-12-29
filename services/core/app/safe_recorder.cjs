// Fixed flow recorder. Opens a visible browser on the allowlisted test site and records what the person does:
// screens opened, buttons clicked, values typed into fields and choices picked. It records names and values only,
// never selectors or code, and never anything typed on a sign-in screen or into a password, PIN, OTP or secret field.
// Requests to other sites are aborted. Write requests are aborted unless the environment may hold QA-TEST records and
// the request carries the QA-TEST marker; sign-in requests are allowed only while a password field is on screen.
// The recording ends when the person closes the browser window, when PIOS writes stop.flag, or at the time limit.
const fs = require('fs');
const path = require('path');
const { chromium } = require(path.join(process.env.QA_OS_NODE_MODULES, 'playwright'));

const MARK = 'PIOS_RECORD_RESULT ';
const READ_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);
const TARGET_URL = process.env.QA_OS_TARGET_URL;
const TARGET_ORIGIN = (() => { try { return new URL(TARGET_URL).origin; } catch (_) { return null; } })();
const API_ORIGIN = process.env.QA_OS_API_ORIGIN || TARGET_ORIGIN;
const ALLOWED = new Set([TARGET_ORIGIN, API_ORIGIN].filter(Boolean));
const ALLOW_TEST_WRITES = process.env.QA_OS_RECORD_WRITES === '1';
const RECORD_MARK = 'qa-test';
const outDir = process.env.QA_OS_RECORD_OUT_DIR;
const maxMs = Math.max(60, Number(process.env.QA_OS_RECORD_MAX_SECONDS || 900)) * 1000;
const LOGIN_USER = process.env.QA_OS_LOGIN_USER || '';
const LOGIN_PASS = process.env.QA_OS_LOGIN_PASS || '';

const result = { events: [], blocked_offsite: 0, blocked_writes: 0, allowed_writes: 0, signed_in: null, ended: 'finished', fatal: null };
let emitted = false;
let signInWindow = false;

function emit() {
  if (emitted) return;
  emitted = true;
  process.stdout.write('\n' + MARK + JSON.stringify(result) + '\n');
}

// Runs in the page. Reports names and values through the exposed binding; it never changes the page.
const LISTENER = `(() => {
  if (window.__piosRecorder) return;
  window.__piosRecorder = true;
  const SECRET = /pass(word|code)?|\\bpin\\b|otp|one.?time|secret|token|cvv|card number/i;
  const first = (text) => String(text || '').trim().split('\\n')[0].trim().slice(0, 80);
  const labelOf = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria) return first(aria);
    const by = el.getAttribute('aria-labelledby');
    if (by) { const ref = document.getElementById(by.split(' ')[0]); if (ref) return first(ref.innerText); }
    if (el.labels && el.labels[0]) {
      const copy = el.labels[0].cloneNode(true);
      copy.querySelectorAll('select, input, textarea, button').forEach((node) => node.remove());
      return first(copy.textContent).replace(/\\s*\\*\\s*$/, '');
    }
    return first(el.getAttribute('placeholder') || el.getAttribute('name') || '');
  };
  const onSignIn = () => Boolean(document.querySelector('input[type="password"]')) || /\\/(login|sign-?in|auth|otp)\\b/i.test(location.pathname);
  const send = (event) => { try { window.__piosRecord({ ...event, path: location.pathname + location.search, sign_in: onSignIn() }); } catch (_) {} };
  document.addEventListener('click', (e) => {
    const el = e.target && e.target.closest ? e.target.closest('button, a[href], [role="button"], [role="tab"], [role="menuitem"], [role="option"], input[type="submit"], input[type="checkbox"], input[type="radio"]') : null;
    if (!el) return;
    const name = first(el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('title'));
    if (!name) return;
    send({ type: 'click', target: name, link: el.tagName === 'A' });
  }, true);
  document.addEventListener('change', (e) => {
    const el = e.target;
    if (!el || !el.tagName) return;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (!['input', 'select', 'textarea'].includes(tag) || ['hidden', 'submit', 'button', 'checkbox', 'radio', 'file'].includes(type)) return;
    const label = labelOf(el);
    if (type === 'password' || SECRET.test(label) || onSignIn()) { send({ type: 'secret_skipped' }); return; }
    if (tag === 'select') {
      const option = el.selectedOptions && el.selectedOptions[0] ? first(el.selectedOptions[0].text) : '';
      send({ type: 'select', label, value: option });
    } else {
      send({ type: 'fill', label, value: String(el.value || '').slice(0, 200) });
    }
  }, true);
})();`;

function isWriteAllowed(request, pageHasPassword) {
  if (signInWindow || pageHasPassword) return true;
  if (!ALLOW_TEST_WRITES) return false;
  let body = '';
  try { body = request.postData() || ''; } catch (_) { body = ''; }
  let url = request.url();
  try { url = decodeURIComponent(url); } catch (_) { /* keep raw */ }
  return body.toLowerCase().includes(RECORD_MARK) || url.toLowerCase().includes(RECORD_MARK);
}

async function signIn(page) {
  signInWindow = true;
  try {
    await page.goto('/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.getByLabel(/user ?name|email|login|mobile/i).first().fill(LOGIN_USER, { timeout: 20000 });
    await page.getByLabel(/password/i).first().fill(LOGIN_PASS, { timeout: 20000 });
    await page.getByRole('button', { name: /log ?in|sign ?in|continue/i }).first().click({ timeout: 20000 });
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline && (await page.getByLabel(/password/i).count()) > 0) await page.waitForTimeout(500);
    result.signed_in = (await page.getByLabel(/password/i).count()) === 0;
  } catch (error) {
    result.signed_in = false;
  } finally {
    signInWindow = false;
  }
}

(async () => {
  const browser = await chromium.launch({ headless: process.env.QA_OS_RECORD_HEADLESS === '1' });
  const started = Date.now();
  try {
    const storageState = process.env.QA_OS_STORAGE_STATE && fs.existsSync(process.env.QA_OS_STORAGE_STATE) ? process.env.QA_OS_STORAGE_STATE : undefined;
    const context = await browser.newContext({ viewport: { width: 1366, height: 860 }, baseURL: TARGET_URL, ...(storageState ? { storageState } : {}) });
    const pages = new Set();
    await context.route('**/*', async (route) => {
      const request = route.request();
      let origin = null;
      try { origin = new URL(request.url()).origin; } catch (_) { origin = null; }
      if (/^(data|blob|about):/.test(request.url())) return route.continue();
      if (!origin || !ALLOWED.has(origin)) { result.blocked_offsite += 1; return route.abort(); }
      if (READ_METHODS.has(request.method())) return route.continue();
      const frame = request.frame();
      const onLoginPage = frame ? /\/(login|sign-?in|auth|otp)\b/i.test(frame.url()) : false;
      const hasPassword = onLoginPage || (frame ? await frame.page().locator('input[type="password"]').count().catch(() => 0) > 0 : false);
      if (isWriteAllowed(request, hasPassword)) { result.allowed_writes += 1; return route.continue(); }
      result.blocked_writes += 1;
      return route.abort();
    });
    await context.exposeBinding('__piosRecord', (source, event) => {
      if (!event || typeof event !== 'object') return;
      result.events.push({ ...event, at: Date.now() - started });
    });
    await context.addInitScript(LISTENER);
    const page = await context.newPage();
    pages.add(page);
    page.on('framenavigated', (frame) => {
      if (frame !== page.mainFrame()) return;
      try {
        const url = new URL(frame.url());
        if (url.origin === TARGET_ORIGIN) result.events.push({ type: 'open', path: url.pathname + url.search, at: Date.now() - started });
      } catch (_) { /* ignore */ }
    });
    if (LOGIN_USER && LOGIN_PASS) await signIn(page);
    else await page.goto('/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    result.events.push({ type: 'recording_started', at: Date.now() - started });

    const closed = new Promise((resolve) => { page.on('close', resolve); browser.on('disconnected', resolve); });
    const stopFile = path.join(outDir, 'stop.flag');
    for (;;) {
      const outcome = await Promise.race([closed.then(() => 'closed'), new Promise((r) => setTimeout(() => r('tick'), 500))]);
      if (outcome === 'closed') { result.ended = 'closed'; break; }
      if (fs.existsSync(stopFile)) { result.ended = 'stopped'; break; }
      if (Date.now() - started > maxMs) { result.ended = 'time_limit'; break; }
    }
  } catch (error) {
    result.fatal = `${error.name}: ${String(error.message).split('\n')[0].slice(0, 300)}`;
  } finally {
    emit();
    await browser.close().catch(() => {});
  }
})();
