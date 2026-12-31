// Fixed, read-only site mapper for UAT Testing. It signs in as one role and records every screen it can reach:
// menus and submenus, tabs, lists, one sample detail page, actions, forms and the data requests each screen uses.
// After sign-in every write request is aborted, and requests may only go to the approved origins.
const fs = require('fs');
const path = require('path');
const { chromium } = require(path.join(process.env.QA_OS_NODE_MODULES, 'playwright'));

const cfg = JSON.parse(fs.readFileSync(process.env.QA_OS_MAP_CONFIG, 'utf8'));
const outDir = process.env.QA_OS_MAP_OUT_DIR;
const stateFile = process.env.QA_OS_MAP_STATE;
const BASE = process.env.QA_OS_TARGET_URL;
const ORIGIN = new URL(BASE).origin;
const ALLOWED = new Set([ORIGIN, cfg.api_origin].filter(Boolean));
const READ_PATHS = new Set(cfg.read_requests || []);
const IGNORED_PATHS = new Set(cfg.ignored_requests || []);
const LOGIN_USER = process.env.QA_OS_LOGIN_USER || '';
const LOGIN_PASS = process.env.QA_OS_LOGIN_PASS || '';
const deadline = Date.now() + cfg.max_minutes * 60000;
const stopFile = path.join(outDir, 'stop.flag');
const stopped = () => fs.existsSync(stopFile) || Date.now() > deadline;

const state = fs.existsSync(stateFile) ? JSON.parse(fs.readFileSync(stateFile, 'utf8')) : {};
state.screens = state.screens || [];
state.queue = state.queue || [];
state.seen = state.seen || [];
state.nav_done = state.nav_done || [];
state.menus = state.menus || [];
state.problems = state.problems || [];
state.blocked_writes = state.blocked_writes || 0;
state.blocked_write_urls = state.blocked_write_urls || [];
state.blocked_offsite = state.blocked_offsite || 0;
state.ended = null;
state.fatal = null;

const seen = new Set(state.seen);
const navDone = new Set(state.nav_done);

const LOGIN_PATH = /\/(login|sign-?in|signin|auth|otp)(\/|$)/i;
const BAD_EXT = /\.(pdf|xlsx?|csv|zip|docx?|png|jpe?g|gif|svg|txt|json|xml)$/i;
const LEAVE = /\b(log ?out|sign ?out|log ?off|switch (account|user|company|tenant)|impersonat\w*|delete|remove|deactivat\w*|disable|revoke|reset|mark (all )?(as )?read|clear all|archive|uninstall|purge)\b/i;
const NAV_SKIP = /^(search|open command palette|command palette|notifications?|theme|light|dark|system|language|collapse|expand|toggle|close|open navigation menu|close navigation menu|help|chat|assistant|back|next|previous|skip to)\b|⌘|ctrl\s*\+?\s*k/i;
const FORM_BUTTON = /^\+?\s*(new|add|create|edit|register|raise|request|apply for|onboard|issue|record|book|schedule|plan|start new|open new|log a|file a)\b/i;
const RISKY_ACTION = /\b(save|submit|confirm|approve|reject|delete|remove|send|pay|publish|release|post|cancel|close|activate|deactivate|import|upload|export|download|print|sync|generate|run|start|stop|check ?in|check ?out)\b/i;
const NEXT_STEP = /^(next|continue|next step|proceed)\s*[›>→]?$/i;
const ID_SEG = /^(\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{16,}|[A-Za-z]{1,8}[-_]?\d{3,}[\w-]*|(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{20,})$/i;
const ERROR_TEXTS = ['Something went wrong', 'An unexpected error occurred', 'Internal Server Error', 'Page not found', 'Failed to load', 'Could not load', 'Unable to load', ...(cfg.error_texts || [])];
const DENIED = /\b(access denied|not authori[sz]ed|unauthori[sz]ed|forbidden|you (do not|don't) have (permission|access)|no access)\b/i;

let signInWindow = false;
let current = null;
let visiting = null;

function save() {
  state.seen = [...seen];
  state.nav_done = [...navDone];
  const temp = `${stateFile}.tmp`;
  fs.writeFileSync(temp, JSON.stringify(state));
  for (let i = 0; i < 20; i += 1) {
    try { fs.renameSync(temp, stateFile); return; } catch (_) { Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 50); }
  }
  fs.renameSync(temp, stateFile);
}

const esc = (t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const clean = (t) => String(t || '').replace(/\s+/g, ' ').trim();
const shortPath = (url) => { try { return new URL(url).pathname; } catch (_) { return '(unknown)'; } };
const pattern = (p) => p.split('/').map((s) => (ID_SEG.test(s) ? ':id' : s)).join('/');

function routeOf(url) {
  const u = new URL(url, BASE);
  const hash = u.hash.startsWith('#/') ? u.hash : '';
  return u.pathname + u.search + hash;
}
function keyOf(route) {
  const p = route.split(/[?#]/)[0];
  const tail = route.slice(p.length);
  // Query strings that only carry ids or paging are the same screen.
  const kept = tail.startsWith('?') ? [...new URLSearchParams(tail.split('#')[0])].filter(([k, v]) => !/page|offset|limit|size|token|id$/i.test(k) && !ID_SEG.test(v)).map(([k, v]) => `${k}=${v}`).join('&') : '';
  const hash = tail.includes('#/') ? pattern(tail.slice(tail.indexOf('#/'))) : '';
  return pattern(p.replace(/\/+$/, '') || '/') + (kept ? `?${kept}` : '') + hash;
}

function enqueue(url, menu, via, kind) {
  let u;
  try { u = new URL(url, BASE); } catch (_) { return false; }
  if (u.origin !== ORIGIN || BAD_EXT.test(u.pathname) || /log-?out|sign-?out|delete|remove/i.test(u.pathname) || LOGIN_PATH.test(u.pathname)) return false;
  const route = routeOf(u.href);
  const key = keyOf(route);
  if (seen.has(key)) {
    if (via === 'menu') {
      const known = state.queue.find((q) => q.key === key) || state.screens.find((s) => s.key === key) || (visiting && visiting.key === key ? visiting : null);
      if (known && known.via !== 'menu' && known.kind !== 'detail') { known.menu = menu.slice(0, 6); known.via = 'menu'; }
    }
    return false;
  }
  if (seen.size > cfg.max_screens * 3) return false;
  seen.add(key);
  state.queue.push({ path: route, key, menu: menu.slice(0, 6), via, kind: kind || (key.includes(':id') ? 'detail' : 'page') });
  return true;
}

function problem(where, what) {
  if (state.problems.length < 300) state.problems.push({ where, what });
}

async function ready(page, cap = 10000) {
  const start = Date.now();
  let last = -1;
  let since = start;
  while (Date.now() - start < cap) {
    const s = await page.evaluate(() => {
      const m = document.querySelector('main') || document.body;
      if (!m) return { n: 0, busy: true };
      const t = m.innerText || '';
      return { n: t.length, busy: /^\s*Loading(…|\.\.\.)?\s*$/m.test(t) || Boolean(m.querySelector('[aria-busy="true"], .animate-pulse')) };
    }).catch(() => ({ n: 0, busy: true }));
    if (s.n !== last || s.busy) { last = s.n; since = Date.now(); }
    else if (s.n > 0 && Date.now() - since >= 600) break;
    await page.waitForTimeout(150);
  }
  await dismiss(page);
}

async function dismiss(page) {
  const b = page.getByRole('button', { name: /^(not now|maybe later|dismiss|got it|no thanks)$/i }).first();
  if (await b.isVisible().catch(() => false)) await b.click({ timeout: 1500 }).catch(() => {});
}

async function goto(page, route) {
  const res = await page.goto(new URL(route, BASE).href, { waitUntil: 'domcontentloaded', timeout: 40000 });
  await ready(page);
  return res ? res.status() : null;
}

async function signedOut(page) {
  try {
    if (cfg.role.kind === 'none') return false;
    if (LOGIN_PATH.test(new URL(page.url()).pathname)) return true;
    if (cfg.demo_sign_in_button && await page.getByRole('button', { name: new RegExp(esc(cfg.demo_sign_in_button), 'i') }).count()) return true;
    return false;
  } catch (_) { return false; }
}

async function signIn(page) {
  const role = cfg.role;
  if (role.kind === 'none' || role.kind === 'session') {
    await goto(page, '/');
    if (role.kind === 'session' && await signedOut(page)) { state.login = { status: 'BLOCKED', detail: 'The saved browser sign-in has expired' }; return false; }
    state.login = { status: role.kind === 'none' ? 'SKIPPED' : 'PASS', detail: role.kind === 'none' ? 'No sign-in required' : 'Using the saved browser sign-in' };
    return true;
  }
  signInWindow = true;
  try {
    await page.goto(BASE, { waitUntil: 'domcontentloaded', timeout: 40000 });
    if (role.kind === 'demo') {
      const button = () => page.getByRole('button', { name: new RegExp(esc(cfg.demo_sign_in_button), 'i') });
      await button().first().click({ timeout: 20000 });
      await page.getByRole('button', { name: new RegExp(esc(role.account), 'i') }).first().click({ timeout: 20000 });
      const end = Date.now() + 25000;
      while (Date.now() < end && (await button().count()) > 0) await page.waitForTimeout(400);
      if (await button().count()) { state.login = { status: 'BLOCKED', detail: 'Still on the sign-in screen after choosing the demo account' }; return false; }
    } else {
      const user = page.getByLabel(/user ?name|email|login|mobile/i).first();
      await user.fill(LOGIN_USER, { timeout: 20000 });
      await page.getByLabel(/password/i).first().fill(LOGIN_PASS, { timeout: 20000 });
      await page.getByRole('button', { name: /log ?in|sign ?in|continue/i }).first().click({ timeout: 20000 });
      const end = Date.now() + 25000;
      while (Date.now() < end && (await page.locator('input[type="password"]').count()) > 0) await page.waitForTimeout(400);
      if (await page.locator('input[type="password"]').count()) { state.login = { status: 'BLOCKED', detail: 'Still on the sign-in screen after submitting' }; return false; }
    }
    state.login = { status: 'PASS', detail: 'Signed in' };
    return true;
  } catch (error) {
    state.login = { status: 'BLOCKED', detail: `Sign-in did not complete (${error.name})` };
    return false;
  } finally {
    signInWindow = false;
  }
}

// ---------- reading a screen ----------
// Runs in the page. Records labels and limits only, never the values typed into fields.
function readScope(arg) {
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const txt = (el) => (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
  const name = (el) => (txt(el) || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim();
  let root;
  if (arg === 'dialog') root = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], dialog[open]')].filter(visible).pop();
  else root = document.querySelector('main') || document.querySelector('[role="main"]') || document.body;
  if (!root) return null;
  const own = (label) => { const c = label.cloneNode(true); c.querySelectorAll('select, input, textarea, button, [role="combobox"]').forEach((n) => n.remove()); return (c.textContent || '').replace(/\s+/g, ' ').trim(); };
  const labelOf = (el) => {
    if (el.labels && el.labels[0] && own(el.labels[0])) return own(el.labels[0]);
    const by = el.getAttribute('aria-labelledby');
    if (by) { const t = by.split(/\s+/).map((id) => document.getElementById(id)).filter(Boolean).map(txt).join(' '); if (t) return t; }
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label').trim();
    let box = el.parentElement;
    for (let i = 0; i < 3 && box && box !== root; i += 1, box = box.parentElement) {
      const l = box.querySelector('label');
      if (l && box.querySelectorAll('input:not([type=hidden]), select, textarea, [role="combobox"]').length <= 2) return own(l);
    }
    return (el.getAttribute('placeholder') || el.getAttribute('name') || '').trim();
  };
  const num = (v) => (v === null || v === '' || Number.isNaN(Number(v)) ? null : Number(v));
  const fields = [];
  const radios = new Map();
  const controls = [...root.querySelectorAll('input, select, textarea, [role="combobox"], [role="switch"], [role="checkbox"], [role="radiogroup"]')];
  let n = 0;
  root.querySelectorAll('[data-pios-f]').forEach((e) => e.removeAttribute('data-pios-f'));
  for (const el of controls) {
    if (fields.length >= 60) break;
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || '';
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'password'].includes(type)) continue;
    if (type !== 'file' && !visible(el)) continue;
    if (el.closest('thead, tbody, [role="row"]')) continue;
    if (el.closest('[role="listbox"], [cmdk-root]')) continue;
    if (el.parentElement && el.parentElement.closest('[role="combobox"], [role="switch"], [role="checkbox"], [role="radiogroup"]')) continue;
    if (el.getAttribute('aria-hidden') === 'true') continue;
    const raw = labelOf(el);
    const required = el.required === true || el.getAttribute('aria-required') === 'true' || /\*\s*$/.test(raw) || /\(required\)/i.test(raw);
    const label = raw.replace(/\s*\*\s*$/, '').slice(0, 80);
    if (type === 'radio') {
      const group = el.closest('fieldset');
      const key = el.name || label;
      if (!radios.has(key)) {
        const legend = group && group.querySelector('legend');
        const f = { label: (legend ? txt(legend) : el.name || label).slice(0, 80), type: 'choice', required, options: [] };
        radios.set(key, f); fields.push(f);
      }
      radios.get(key).options.push(label);
      continue;
    }
    const kind = role === 'combobox' ? 'dropdown' : role === 'switch' ? 'switch' : role === 'checkbox' ? 'checkbox' : role === 'radiogroup' ? 'choice'
      : tag === 'select' ? 'dropdown' : tag === 'textarea' ? 'long text' : (type || 'text');
    const f = { label: label || '(no label)', type: kind, required };
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') f.disabled = true;
    if (el.readOnly) f.read_only = true;
    const maxL = num(el.getAttribute('maxlength')); const minL = num(el.getAttribute('minlength'));
    if (maxL !== null) f.max_length = maxL;
    if (minL !== null) f.min_length = minL;
    if (el.getAttribute('min') !== null) f.min = el.getAttribute('min');
    if (el.getAttribute('max') !== null) f.max = el.getAttribute('max');
    if (el.getAttribute('step') !== null) f.step = el.getAttribute('step');
    if (el.getAttribute('pattern')) f.pattern = el.getAttribute('pattern').slice(0, 120);
    if (type === 'file' && el.getAttribute('accept')) f.accept = el.getAttribute('accept').slice(0, 120);
    if (tag === 'select') f.options = [...el.options].map((o) => o.text.trim()).filter((t) => t && !/^(select|choose|--|—)/i.test(t)).slice(0, 40);
    if (role === 'radiogroup') f.options = [...el.querySelectorAll('[role="radio"], input[type=radio]')].map((r) => labelOf(r) || name(r)).filter(Boolean).slice(0, 20);
    if (role === 'combobox' && !f.disabled) { n += 1; el.setAttribute('data-pios-f', String(n)); f.ref = n; }
    fields.push(f);
  }
  const tables = [...root.querySelectorAll('table, [role="grid"], [role="table"]')].filter(visible);
  const lists = tables.slice(0, 4).map((t) => ({
    columns: [...t.querySelectorAll('th, [role="columnheader"]')].map(txt).filter(Boolean).slice(0, 25),
    rows: t.querySelectorAll('tbody tr, [role="rowgroup"] [role="row"]').length || Math.max(0, t.querySelectorAll('[role="row"]').length - 1),
  }));
  const actions = [];
  const rowActions = new Set();
  const names = new Set();
  for (const b of root.querySelectorAll('button, [role="button"], input[type="submit"], a[role="button"]')) {
    if (!visible(b) || ['tab', 'combobox', 'switch', 'checkbox', 'radio', 'option', 'menuitem'].includes(b.getAttribute('role'))) continue;
    const label = (name(b) || b.value || '').slice(0, 60);
    if (!label || /^\d+$/.test(label)) continue;
    if (b.closest('tbody, [role="row"]')) { if (rowActions.size < 20) rowActions.add(label); continue; }
    if (b.closest('thead')) continue;
    if (names.has(label)) continue;
    names.add(label);
    if (actions.length < 60) actions.push({ label, ...(b.disabled || b.getAttribute('aria-disabled') === 'true' ? { disabled: true } : {}), ...(b.getAttribute('aria-haspopup') === 'menu' ? { menu: true } : {}) });
  }
  for (const a of root.querySelectorAll('tbody a[href]')) {
    const t = name(a);
    if (visible(a) && /^(view|open|edit|details?)$/i.test(t)) rowActions.add(t);
  }
  const tabs = [...root.querySelectorAll('[role="tab"]')].filter(visible).map((t) => ({ name: name(t).slice(0, 60), selected: t.getAttribute('aria-selected') === 'true' })).filter((t) => t.name).slice(0, 30);
  const text = root.innerText || '';
  const heading = [...root.querySelectorAll('h1, h2, [role="heading"]')].filter(visible).map(txt).find(Boolean) || '';
  const steps = [...root.querySelectorAll('[aria-current="step"], ol[class*="step" i] li, [class*="stepper" i] li, [data-step]')].filter(visible).map(txt).filter((t) => t && t.length < 50).slice(0, 12);
  return {
    heading: heading.slice(0, 120), fields, lists, actions, row_actions: [...rowActions], tabs, steps: [...new Set(steps)],
    search: Boolean(root.querySelector('input[type="search"], input[placeholder*="search" i], input[placeholder*="find" i]')),
    pagination: /\b(page \d+|rows per page|\d+\s*[–-]\s*\d+\s+of\s+\d+)\b/i.test(text) || Boolean(root.querySelector('[aria-label*="pagination" i]')),
    text: text.slice(0, 4000),
  };
}

async function readOptions(page, fields, limit = 8) {
  let done = 0;
  for (const f of fields) {
    if (!f.ref) continue;
    const ref = f.ref;
    delete f.ref;
    if (done >= limit || stopped()) continue;
    done += 1;
    const el = page.locator(`[data-pios-f="${ref}"]`).first();
    try {
      await el.click({ timeout: 2000 });
      await page.waitForTimeout(450);
      const opts = await page.evaluate(() => [...document.querySelectorAll('[role="option"], [cmdk-item], [role="menuitemradio"]')]
        .filter((o) => o.getClientRects().length).map((o) => (o.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 80)).filter(Boolean));
      if (opts.length) f.options = [...new Set(opts)].slice(0, 40);
      if (opts.length) await page.keyboard.press('Escape');
      else if (await el.getAttribute('aria-expanded').catch(() => null) === 'true') await page.keyboard.press('Escape');
      await page.waitForTimeout(150);
    } catch (_) { /* leave the choices unknown */ }
  }
  return fields;
}

const strip = (fields) => fields.map(({ ref, ...rest }) => rest);

async function dialogOpen(page) {
  return page.locator('[role="dialog"]:visible, [role="alertdialog"]:visible, dialog[open]').count().catch(() => 0);
}

async function closeDialog(page) {
  for (let i = 0; i < 3 && await dialogOpen(page); i += 1) {
    await page.keyboard.press('Escape').catch(() => {});
    await page.waitForTimeout(250);
    if (await dialogOpen(page)) {
      const c = page.locator('[role="dialog"]:visible, [role="alertdialog"]:visible, dialog[open]').last().getByRole('button', { name: /^(close|cancel|×|✕)$/i }).first();
      if (await c.count()) { await c.click({ timeout: 1500 }).catch(() => {}); await page.waitForTimeout(250); }
    }
  }
}

async function back(page, route) {
  await closeDialog(page);
  await page.keyboard.press('Escape').catch(() => {});
  if (routeOf(page.url()) !== route || await dialogOpen(page)) await goto(page, route);
}

function mainScope(page) { return page.locator('main, [role="main"]').first().or(page.locator('body:not(:has(main, [role="main"]))')).first(); }

async function findButton(page, label) {
  const scope = mainScope(page);
  const exact = scope.getByRole('button', { name: label, exact: true }).first();
  if (await exact.count()) return exact;
  return scope.getByRole('button', { name: label }).first();
}

async function readForm(page, opener, route) {
  const before = await page.evaluate(readScope, 'main');
  const button = await findButton(page, opener);
  if (!(await button.count())) return null;
  // A submit button inside an existing form would send that form.
  const submits = await button.evaluate((b) => Boolean(b.form) && (b.getAttribute('type') || 'submit') === 'submit' && b.form.querySelectorAll('input, select, textarea').length > 0).catch(() => true);
  if (submits) return null;
  const blockedBefore = state.blocked_writes;
  await button.click({ timeout: 4000 });
  await page.waitForTimeout(700);
  if (state.blocked_writes > blockedBefore && !(await dialogOpen(page)) && routeOf(page.url()) === route) {
    return { opener, kind: 'immediate', note: 'This button tries to save straight away, so PIOS blocked it.', fields: [] };
  }
  let where = (await dialogOpen(page)) ? 'dialog' : 'main';
  if (where === 'main') await ready(page, 6000);
  let scope = await page.evaluate(readScope, where);
  if (!scope) return null;
  const moved = routeOf(page.url()) !== route;
  if (where === 'main' && !moved) {
    const old = new Set((before ? before.fields : []).map((f) => f.label));
    const added = scope.fields.filter((f) => !old.has(f.label));
    if (!added.length) return null;
    scope.fields = added;
  }
  if (!scope.fields.length) return where === 'dialog' ? { opener, kind: 'dialog', title: scope.heading, fields: [], buttons: scope.actions.map((a) => a.label).slice(0, 15) } : null;
  const form = { opener, kind: where === 'dialog' ? 'dialog' : moved ? 'page' : 'inline', title: scope.heading, path: moved ? routeOf(page.url()) : undefined,
    fields: await readOptions(page, scope.fields), buttons: scope.actions.map((a) => a.label).slice(0, 20) };
  if (moved) seen.add(keyOf(form.path));
  const next = scope.actions.find((a) => NEXT_STEP.test(a.label));
  if (next || scope.steps.length > 1) {
    form.kind = 'steps';
    form.steps = [{ name: scope.steps[0] || 'Step 1', fields: form.fields.map((f) => f.label) }];
    form.step_names = scope.steps;
    for (let i = 2; i <= 8 && !stopped(); i += 1) {
      const root = where === 'dialog' ? page.locator('[role="dialog"]:visible, dialog[open]').last() : mainScope(page);
      const nb = root.getByRole('button', { name: NEXT_STEP }).first();
      if (!(await nb.count()) || await nb.isDisabled().catch(() => true)) { if (await nb.count()) form.note = 'The next step opens only after the required fields are filled.'; break; }
      const isSubmit = await nb.evaluate((b) => Boolean(b.form) && (b.getAttribute('type') || 'submit') === 'submit').catch(() => true);
      if (isSubmit) { form.note = 'The next step sends the form, so PIOS did not open it.'; break; }
      const known = new Set(form.fields.map((f) => f.label));
      await nb.click({ timeout: 3000 }).catch(() => {});
      await page.waitForTimeout(600);
      const s = await page.evaluate(readScope, where);
      if (!s) break;
      const fresh = s.fields.filter((f) => !known.has(f.label));
      if (!fresh.length) { form.note = 'The next step opens only after the required fields are filled.'; break; }
      form.fields.push(...await readOptions(page, fresh, 4));
      form.steps.push({ name: s.steps[i - 1] || `Step ${i}`, fields: fresh.map((f) => f.label) });
      form.buttons.push(...s.actions.map((a) => a.label).filter((label) => !form.buttons.includes(label)));
    }
  }
  return form;
}

// ---------- navigation ----------
function navControls() {
  const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
  const main = document.querySelector('main, [role="main"]');
  const roots = [...document.querySelectorAll('nav, aside, header, [role="navigation"], [role="banner"], [role="menubar"], [class*="sidebar" i], [class*="sidenav" i], [class*="navbar" i]')];
  const out = [];
  const done = new Set();
  document.querySelectorAll('[data-pios-n]').forEach((e) => e.removeAttribute('data-pios-n'));
  let i = 0;
  for (const r of roots) {
    if (main && main.contains(r) && !/tab|sub/i.test(r.getAttribute('aria-label') || '')) continue;
    for (const el of r.querySelectorAll('a[href], button, summary, [role="menuitem"], [role="tab"], [role="treeitem"], [role="link"]')) {
      if (done.has(el) || !visible(el)) continue;
      done.add(el);
      if (el.closest('[role="dialog"], [role="menu"]:not(nav [role="menu"])') && !el.closest('nav, aside')) continue;
      if (el.parentElement && el.parentElement.closest('a[href], button')) continue;
      const label = ((el.innerText || '').trim().split('\n')[0] || el.getAttribute('aria-label') || el.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 60);
      if (!label) continue;
      i += 1;
      el.setAttribute('data-pios-n', String(i));
      out.push({ ref: i, label, href: el.tagName === 'A' ? el.href : null, popup: el.getAttribute('aria-haspopup') || '', expanded: el.getAttribute('aria-expanded'),
        role: el.getAttribute('role') || el.tagName.toLowerCase(),
        active: el.getAttribute('aria-current') !== null || el.getAttribute('aria-selected') === 'true' || el.getAttribute('data-state') === 'active' || /(^|[\s_-])active($|[\s_-])/i.test(el.getAttribute('class') || '') });
    }
  }
  return out;
}

function popupItems(anywhere) {
  const visible = (el) => el.getClientRects().length > 0;
  const boxes = [...document.querySelectorAll('[role="menu"], [data-radix-popper-content-wrapper], [data-radix-menu-content], [class*="dropdown-menu" i]')]
    .filter((b) => visible(b) && (anywhere || !b.closest('main, [role="main"]')) && !b.matches('nav, aside, header'));
  const box = boxes.pop();
  if (!box) return [];
  document.querySelectorAll('[data-pios-m]').forEach((e) => e.removeAttribute('data-pios-m'));
  const out = [];
  let i = 0;
  for (const el of box.querySelectorAll('[role^="menuitem"], a[href], button')) {
    if (!visible(el) || (el.parentElement && el.parentElement.closest('[role^="menuitem"], a[href], button'))) continue;
    const label = ((el.innerText || '').trim().split('\n')[0] || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    if (!label) continue;
    i += 1;
    el.setAttribute('data-pios-m', String(i));
    const a = el.tagName === 'A' ? el : el.querySelector('a[href]');
    out.push({ ref: i, label, href: a ? a.href : null, sub: el.getAttribute('aria-haspopup') === 'menu', role: el.getAttribute('role') || '' });
  }
  return out;
}

const navName = (label) => clean(label).replace(/\s+\d+\+?$/, '').replace(/[↗›»→]$/, '').trim();
const skipNav = (label) => !label || /^\d+\+?$/.test(label) || LEAVE.test(label) || NAV_SKIP.test(label);

async function navEl(page, label) {
  let list = await page.evaluate(navControls);
  let hit = list.find((c) => navName(c.label) === label);
  if (!hit) {
    for (const parent of (state.parents || {})[label] || []) {
      const p = list.find((c) => navName(c.label) === parent && !c.href && c.expanded !== 'true');
      if (!p) continue;
      await page.locator(`[data-pios-n="${p.ref}"]`).first().click({ timeout: 3000 }).catch(() => {});
      await page.waitForTimeout(400);
      list = await page.evaluate(navControls);
    }
    hit = list.find((c) => navName(c.label) === label);
  }
  return hit ? page.locator(`[data-pios-n="${hit.ref}"]`).first() : null;
}

async function openMenu(page, trail) {
  await page.keyboard.press('Escape').catch(() => {});
  const trigger = await navEl(page, trail[0]);
  if (!trigger) return [];
  await trigger.click({ timeout: 3000 });
  await page.waitForTimeout(400);
  let items = await page.evaluate(popupItems);
  for (const sub of trail.slice(1)) {
    const it = items.find((x) => navName(x.label) === sub);
    if (!it) return [];
    const el = page.locator(`[data-pios-m="${it.ref}"]`).first();
    await el.hover({ timeout: 2000 }).catch(() => {});
    await page.waitForTimeout(300);
    if (await el.getAttribute('aria-expanded').catch(() => null) !== 'true') await el.click({ timeout: 2000 }).catch(() => {});
    await page.waitForTimeout(300);
    items = await page.evaluate(popupItems);
  }
  return items;
}

async function exploreMenu(page, trail, menu, home) {
  const items = await openMenu(page, trail);
  await page.keyboard.press('Escape').catch(() => {});
  if (!items.length) return false;
  const labels = items.map((i) => navName(i.label));
  const account = items.some((i) => /log ?out|sign ?out|log ?off/i.test(i.label));
  const notices = items.some((i) => /mark (all )?(as )?read/i.test(i.label)) || items.filter((i) => i.label.length > 45).length > 3;
  if (notices) return true;
  state.menus.push({ menu: [...menu, ...trail], items: labels.slice(0, 80) });
  for (const item of items.slice(0, 80)) {
    if (stopped()) break;
    const label = navName(item.label);
    if (skipNav(label) || item.role === 'menuitemradio' || item.role === 'menuitemcheckbox') continue;
    if (account && !/profile|settings|account|preferences|api keys|security/i.test(label)) continue;
    const path2 = [...menu, ...trail, label];
    if (item.href) { enqueue(item.href, path2, 'menu'); continue; }
    if (item.sub) { if (trail.length < 3) await exploreMenu(page, [...trail, label], menu, home); continue; }
    try {
      if (routeOf(page.url()) !== home) await goto(page, home);
      const now = await openMenu(page, trail);
      const hit = now.find((x) => navName(x.label) === label);
      if (!hit) { problem(path2.join(' › '), 'The menu item could not be opened'); continue; }
      await page.locator(`[data-pios-m="${hit.ref}"]`).first().click({ timeout: 3000 });
      await page.waitForTimeout(700);
      const route = routeOf(page.url());
      if (route !== home) enqueue(page.url(), path2, 'menu');
      else if (await dialogOpen(page)) { problem(path2.join(' › '), 'This menu item opens a dialog instead of a screen'); await closeDialog(page); }
      else enqueue(page.url(), path2, 'menu');
    } catch (error) {
      problem(path2.join(' › '), `The menu item could not be opened (${error.name})`);
    }
  }
  await back(page, home);
  return true;
}

// Walks the navigation on the current screen. Controls revealed by a click are explored under that click.
async function exploreNav(page, outer, home, depth = 0, only = null) {
  const controls = await page.evaluate(navControls);
  state.parents = state.parents || {};
  for (const c of controls) {
    if (stopped()) return;
    const label = navName(c.label);
    if (skipNav(label) || (only && !only.has(label))) continue;
    const menu = only ? outer : (state.parents[label] || outer);
    if (c.href) {
      if (/^(mailto|tel|javascript):/i.test(c.href)) continue;
      enqueue(c.href, [...menu, label], 'menu');
      continue;
    }
    const id = `${c.popup ? 'p' : 'b'}:${label}`;
    if (navDone.has(id)) continue;
    navDone.add(id);
    if (c.popup === 'listbox' || c.role === 'combobox' || c.role === 'switch') continue;
    try {
      if (c.popup && c.popup !== 'false') {
        if (c.popup === 'dialog') continue;
        if (await exploreMenu(page, [label], menu, home)) continue;
      }
      if (routeOf(page.url()) !== home) await goto(page, home);
      if (!(await navEl(page, label))) continue;
      const beforeList = await page.evaluate(navControls);
      const target = beforeList.find((x) => navName(x.label) === label);
      if (!target) continue;
      if (target.expanded === 'true') continue;
      const before = new Set(beforeList.map((x) => navName(x.label)));
      await page.locator(`[data-pios-n="${target.ref}"]`).first().click({ timeout: 3000 });
      await page.waitForTimeout(600);
      const popup = await page.evaluate(popupItems);
      if (popup.length) {
        await page.keyboard.press('Escape').catch(() => {});
        await exploreMenu(page, [label], menu, home);
        continue;
      }
      const route = routeOf(page.url());
      if (route !== home) {
        await ready(page, 6000);
        enqueue(page.url(), [...menu, label], 'menu');
        const after = (await page.evaluate(navControls)).map((x) => navName(x.label)).filter((l) => !before.has(l));
        for (const l of after) state.parents[l] = [...menu, label];
        if (after.length && depth < 3) await exploreNav(page, [...menu, label], route, depth + 1, new Set(after));
        await back(page, home);
        continue;
      }
      if (await dialogOpen(page)) {
        // A drawer that lists links is navigation; any other dialog is left alone.
        const links = await page.locator('[role="dialog"]:visible').last().locator('a[href]').evaluateAll((as) => as.map((a) => ({ href: a.href, t: (a.innerText || '').trim().split('\n')[0] })));
        if (links.length >= 2) {
          state.menus.push({ menu: [...menu, label], items: links.map((l) => l.t).filter(Boolean).slice(0, 80) });
          for (const l of links) if (!skipNav(navName(l.t))) enqueue(l.href, [...menu, label, navName(l.t)], 'menu');
        }
        await closeDialog(page);
        continue;
      }
      const after = (await page.evaluate(navControls)).map((x) => navName(x.label)).filter((l) => !before.has(l));
      if (after.length && depth < 3) {
        for (const l of after) state.parents[l] = [...menu, label];
        state.menus.push({ menu: [...menu, label], items: [...new Set(after)].slice(0, 80) });
        await exploreNav(page, [...menu, label], home, depth + 1, new Set(after));
      }
    } catch (error) {
      problem([...menu, label].join(' › '), `The menu could not be opened (${error.name})`);
      await back(page, home).catch(() => {});
    }
  }
}

async function pageLinks(page) {
  return page.evaluate(() => {
    const root = document.querySelector('main, [role="main"]') || document.body;
    return [...root.querySelectorAll('a[href]')].filter((a) => a.getClientRects().length && !a.hasAttribute('download'))
      .map((a) => ({ href: a.href, t: ((a.innerText || '').trim().split('\n')[0] || a.getAttribute('aria-label') || '').slice(0, 60), row: Boolean(a.closest('tbody, [role="row"], li')) }));
  }).catch(() => []);
}

async function followLinks(page, screen) {
  const links = await pageLinks(page);
  let added = 0;
  const rowsSeen = new Set();
  for (const l of links) {
    if (added >= 25) break;
    if (/^(mailto|tel|javascript):/i.test(l.href) || LEAVE.test(l.t) || /^(export|download|print)\b/i.test(l.t)) continue;
    let route;
    try { route = routeOf(l.href); } catch (_) { continue; }
    const key = keyOf(route);
    if (l.row && !key.includes(':id')) {
      // Slug-based detail links: keep one sample per parent folder.
      const parent = key.split('/').slice(0, -1).join('/');
      if (rowsSeen.has(parent)) continue;
      rowsSeen.add(parent);
      if (enqueue(l.href, screen.menu, `list on ${screen.path}`, 'detail')) added += 1;
      continue;
    }
    if (key.includes(':id') && screen.kind === 'detail') continue;
    if (enqueue(l.href, screen.menu, `link on ${screen.path}`)) added += 1;
  }
  return links.some((l) => l.row || keyOf(routeOf(l.href)).includes(':id'));
}

async function sampleRow(page, screen, route) {
  const cell = page.locator('main tbody tr td, main [role="rowgroup"] [role="row"] [role="gridcell"], main [role="rowgroup"] [role="row"] [role="cell"]').first();
  if (!(await cell.count())) return;
  const hasControl = await cell.evaluate((c) => Boolean(c.querySelector('input, button, select, a'))).catch(() => true);
  const target = hasControl ? page.locator('main tbody tr').first().locator('td').nth(1) : cell;
  if (!(await target.count())) return;
  await target.click({ timeout: 2500 }).catch(() => {});
  await page.waitForTimeout(700);
  const now = routeOf(page.url());
  if (now !== route) enqueue(page.url(), screen.menu, `list on ${screen.path}`, 'detail');
  else if (await dialogOpen(page)) {
    const d = await page.evaluate(readScope, 'dialog');
    if (d) screen.row_detail = { title: d.heading, actions: d.actions.map((a) => a.label).slice(0, 20), fields: strip(d.fields) };
  }
  await back(page, route);
}

async function rowMenu(page, screen) {
  const trigger = page.locator('main tbody tr').first().locator('button[aria-haspopup="menu"]').first();
  if (!(await trigger.count())) return;
  try {
    await trigger.click({ timeout: 2000 });
    await page.waitForTimeout(350);
    const items = (await page.evaluate(popupItems, true)).map((i) => i.label);
    screen.row_actions = [...new Set([...screen.row_actions, ...items])].slice(0, 30);
  } catch (_) { /* no row menu */ }
  await page.keyboard.press('Escape').catch(() => {});
}

async function visit(page, item) {
  const screen = { path: item.path, key: item.key, menu: item.menu, via: item.via, kind: item.kind, title: '', requests: [], forms: [], tabs: [] };
  current = screen;
  const t0 = Date.now();
  try {
    const status = await goto(page, item.path);
    if (await signedOut(page)) return 'signed_out';
    screen.ms = Date.now() - t0;
    const route = routeOf(page.url());
    if (route !== item.path) {
      screen.landed = route;
      const k = keyOf(route);
      if (k !== item.key && state.screens.some((s) => s.key === k || (s.landed && keyOf(s.landed) === k))) { screen.duplicate = true; return screen; }
      seen.add(k);
    }
    const info = await page.evaluate(readScope, 'main');
    screen.heading = info.heading;
    screen.title = info.heading || clean(await page.title()) || item.path;
    if (status && status >= 400) screen.error = `The screen returned HTTP ${status}`;
    const err = ERROR_TEXTS.find((e) => e && info.text.includes(e));
    if (err) screen.error = `The screen shows "${err}"`;
    const denied = info.text.slice(0, 600).match(DENIED);
    if (denied) screen.denied = denied[0];
    Object.assign(screen, { lists: info.lists, actions: info.actions, row_actions: info.row_actions, search: info.search, pagination: info.pagination });
    if (screen.kind === 'page' && info.lists.length) screen.kind = 'list';
    screen.fields = await readOptions(page, info.fields, 6);
    if (routeOf(page.url()) !== route || await dialogOpen(page)) await back(page, route);

    for (const a of info.actions.filter((x) => x.menu && !x.disabled).slice(0, 4)) {
      if (stopped()) break;
      try {
        await (await findButton(page, a.label)).click({ timeout: 2500 });
        await page.waitForTimeout(350);
        a.items = (await page.evaluate(popupItems, true)).map((i) => i.label).slice(0, 30);
      } catch (_) { /* menu did not open */ }
      await back(page, route);
    }
    if (info.lists.length) await rowMenu(page, screen);
    const linked = await followLinks(page, screen);
    if (info.lists.length && info.lists[0].rows && !linked && screen.kind !== 'detail') await sampleRow(page, screen, route);

    const opened = new Set();
    const forms = async (actions) => {
      for (const a of actions) {
        if (stopped() || screen.forms.length >= 6) return;
        if (a.disabled || a.menu || opened.has(a.label) || !FORM_BUTTON.test(a.label) || RISKY_ACTION.test(a.label)) continue;
        opened.add(a.label);
        try {
          const f = await readForm(page, a.label, route);
          if (f) screen.forms.push(f);
        } catch (error) {
          problem(`${screen.title} › ${a.label}`, `The form could not be opened (${error.name})`);
        }
        await back(page, route);
      }
    };
    await forms(info.actions);

    for (const tab of info.tabs) {
      if (stopped()) break;
      if (tab.selected) { screen.tabs.push({ name: tab.name, selected: true }); continue; }
      const entry = { name: tab.name };
      screen.tabs.push(entry);
      try {
        await mainScope(page).getByRole('tab', { name: tab.name, exact: true }).first().click({ timeout: 3000 });
        await page.waitForTimeout(400);
        await ready(page, 6000);
        const t = await page.evaluate(readScope, 'main');
        const r = routeOf(page.url());
        if (r !== route) { entry.path = r; seen.add(keyOf(r)); }
        const base = new Set(info.actions.map((a) => a.label));
        entry.actions = t.actions.filter((a) => !base.has(a.label));
        entry.lists = t.lists;
        entry.fields = strip(t.fields);
        await followLinks(page, screen);
        for (const a of entry.actions) {
          if (screen.forms.length >= 6 || stopped()) break;
          if (a.disabled || a.menu || opened.has(a.label) || !FORM_BUTTON.test(a.label) || RISKY_ACTION.test(a.label)) continue;
          opened.add(a.label);
          const f = await readForm(page, a.label, r).catch(() => null);
          if (f) screen.forms.push({ ...f, tab: tab.name });
          await closeDialog(page);
          if (routeOf(page.url()) !== r) {
            await goto(page, route);
            await mainScope(page).getByRole('tab', { name: tab.name, exact: true }).first().click({ timeout: 3000 });
            await ready(page, 5000);
          }
        }
      } catch (error) {
        entry.error = `The tab could not be opened (${error.name})`;
        problem(`${screen.title} › ${tab.name}`, entry.error);
        await back(page, route);
      }
    }
    if (info.tabs.length) await goto(page, route);
  } catch (error) {
    screen.error = `The screen could not be opened (${error.name}: ${clean(String(error.message).split('\n')[0]).slice(0, 160)})`;
  } finally {
    current = null;
  }
  return screen;
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const viewport = cfg.viewport ? { width: cfg.viewport[0], height: cfg.viewport[1] } : { width: 1440, height: 900 };
    const geo = cfg.location ? { geolocation: { latitude: cfg.location[0], longitude: cfg.location[1], accuracy: 10 }, permissions: ['geolocation'] } : {};
    const storage = process.env.QA_OS_STORAGE_STATE && fs.existsSync(process.env.QA_OS_STORAGE_STATE) ? process.env.QA_OS_STORAGE_STATE : undefined;
    const context = await browser.newContext({ viewport, baseURL: BASE, acceptDownloads: false, serviceWorkers: 'block', ...geo, ...(storage ? { storageState: storage } : {}) });
    await context.route('**/*', (route) => {
      const req = route.request();
      const url = req.url();
      if (/^(data|blob|about):/i.test(url)) return route.continue();
      let origin = null;
      try { origin = new URL(url).origin; } catch (_) { /* treated as off-site */ }
      if (!origin || !ALLOWED.has(origin)) { state.blocked_offsite += 1; return route.abort(); }
      const method = req.method();
      if (method === 'GET' || method === 'HEAD' || method === 'OPTIONS') return route.continue();
      if (signInWindow) return route.continue();
      const p = shortPath(url);
      if (method === 'POST' && READ_PATHS.has(p)) return route.continue();
      if (IGNORED_PATHS.has(p)) return route.abort();
      state.blocked_writes += 1;
      const entry = `${method} ${pattern(p)}`;
      if (!state.blocked_write_urls.includes(entry) && state.blocked_write_urls.length < 40) state.blocked_write_urls.push(entry);
      if (current) {
        current.blocked = current.blocked || [];
        if (!current.blocked.includes(entry) && current.blocked.length < 10) current.blocked.push(entry);
      }
      return route.abort();
    });
    const page = await context.newPage();
    context.on('page', (p) => { if (p !== page) p.close().catch(() => {}); });
    page.on('dialog', (d) => d.dismiss().catch(() => {}));
    page.on('response', (res) => {
      if (!current) return;
      const req = res.request();
      if (!['xhr', 'fetch'].includes(req.resourceType())) return;
      const p = pattern(shortPath(res.url()));
      if (IGNORED_PATHS.has(shortPath(res.url()))) return;
      const key = `${req.method()} ${p}`;
      if (current.requests.length < 40 && !current.requests.some((r) => r.request === key)) current.requests.push({ request: key, status: res.status() });
    });

    if (!(await signIn(page))) { state.ended = 'blocked'; save(); return; }
    await ready(page);
    if (!state.started) {
      state.started = true;
      state.home = routeOf(page.url());
      enqueue(page.url(), [], 'start');
    }
    save();
    let relogins = 0;
    while (state.queue.length) {
      if (fs.existsSync(stopFile)) { state.ended = 'paused'; break; }
      if (Date.now() > deadline) { state.ended = 'limit'; state.limit = `Time limit of ${cfg.max_minutes} minutes reached`; break; }
      if (state.screens.length >= cfg.max_screens) { state.ended = 'limit'; state.limit = `Screen limit of ${cfg.max_screens} reached`; break; }
      const item = state.queue[0];
      state.current = item.path;
      const screen = await visit(page, item);
      if (screen === 'signed_out') {
        relogins += 1;
        if (relogins > 5 || cfg.role.kind === 'session' || !(await signIn(page))) {
          state.ended = 'blocked';
          state.login = { status: 'BLOCKED', detail: 'The website signed this role out and signing in again did not work' };
          break;
        }
        await ready(page);
        continue;
      }
      if (stopped() && !screen.error && !screen.duplicate) { state.ended = fs.existsSync(stopFile) ? 'paused' : 'limit'; if (state.ended === 'limit') state.limit = `Time limit of ${cfg.max_minutes} minutes reached`; break; }
      if (!screen.duplicate && !screen.error) {
        const home = routeOf(page.url());
        visiting = screen;
        await exploreNav(page, [], home).catch((e) => problem(item.path, `Menus could not be read (${e.name})`));
        visiting = null;
      }
      state.queue.shift();
      if (!screen.duplicate) state.screens.push(screen);
      save();
    }
    state.current = null;
    if (!state.ended) state.ended = 'finished';
    if (storage && cfg.role.kind === 'session' && !(await signedOut(page))) {
      try { await context.storageState({ path: `${storage}.tmp` }); fs.renameSync(`${storage}.tmp`, storage); } catch (_) { /* keep the old one */ }
    }
    save();
  } finally {
    await browser.close();
  }
})().catch((error) => {
  state.fatal = `${error.name}: ${String(error.message).split('\n')[0].slice(0, 300)}`;
  state.ended = 'failed';
  save();
  process.exitCode = 1;
});
