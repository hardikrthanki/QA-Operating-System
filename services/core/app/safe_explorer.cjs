// Fixed, data-only exploratory checker (Level 1). It signs in, discovers screens through links, menus and
// navigation buttons, and runs safe probes on each screen. AI-written code is never loaded.
// After sign-in every write request (POST/PUT/PATCH/DELETE) is aborted, so exploring cannot change data.
const fs = require('fs');
const path = require('path');
const { chromium } = require(path.join(process.env.QA_OS_NODE_MODULES, 'playwright'));

const MARK = 'PIOS_EXPLORE_RESULT ';
const cfg = JSON.parse(fs.readFileSync(process.env.QA_OS_EXPLORE_CONFIG, 'utf8'));
const outDir = process.env.QA_OS_EXPLORE_OUT_DIR;
const LOGIN_USER = process.env.QA_OS_LOGIN_USER || '';
const LOGIN_PASS = process.env.QA_OS_LOGIN_PASS || '';
const BASE = process.env.QA_OS_TARGET_URL;
const ORIGIN = new URL(BASE).origin;
const deadline = Date.now() + Math.max(1, cfg.max_minutes) * 60000;
const maxScreens = cfg.max_screens;

const ERROR_TEXT = ['Something went wrong', 'An unexpected error occurred', 'Internal Server Error', 'Traceback (most recent call last)'];
const NO_RESULTS = /\bno\b[^\n]{0,40}\b(found|results?|matches|records?)\b|nothing matches|0 results/i;
const EMPTY_STATE = /\bno\s+[a-z ]{1,30}\s+(yet|found)\b/i;
const RISKY = /log ?out|sign ?out|delete|remove|deactivat|suspend|archive|reset|approve|reject|submit|\bpay\b|send|disable|revoke|import|upload|export|download|print/i;
const NEW_BUTTON = /^\+?\s*(new|add|create)\b/i;
const SUBMIT = /^(create|save|submit|add)\b/i;
const VALIDATION = /required|invalid|must|cannot be empty|can't be empty|please (enter|select|fill)/i;
const BAD_EXT = /\.(pdf|xlsx?|csv|zip|docx?|png|jpe?g|gif|svg)$/i;
const TYPO_PATTERNS = [/\b[a-z]{2,}(?:ch|sh|x)s\b/gi, /\b[a-z]{2,}[b-df-hj-np-tv-xz]ys\b/gi, /\b[a-z]{2,}iess\b/gi];
const TYPO_ALLOW = new Set(['techs']);
const SEARCH_PROBE = 'zzqx9';
const AXE_PATH = path.join(process.env.QA_OS_NODE_MODULES, 'axe-core', 'axe.min.js');
const HAS_AXE = fs.existsSync(AXE_PATH);
const ALL_CHECKS = ['performance', 'accessibility', 'responsive', 'security', 'usability', 'validation'];
const CHECKS = new Set(Array.isArray(cfg.checks) && cfg.checks.length ? cfg.checks : ALL_CHECKS);
const PERF_NOTE_MS = 3000;
const PERF_FAIL_MS = 8000;
const SLOW_API_MS = 3000;
const DESKTOP = { width: 1440, height: 900 };
const MOBILE = { width: 390, height: 844 };
const XSS_PAYLOAD = '<img src=x onerror="window.__piosXss=1">';
const SECRET_IN_URL = /[?&](token|access_token|password|passwd|secret|api[_-]?key|session)=/i;
const AUTH_NAME = /sess|auth|token|jwt|sid/i;

const result = {
  login: null, screens: [], site_rows: [], blocked_writes: 0, blocked_write_urls: [], console_errors: 0,
  menus_explored: [], visited_paths: [], remaining_queue: [], stopped: null, fatal: null,
  axe_available: HAS_AXE, checks: [...CHECKS],
};
const axeSeen = new Map();
let anonPage = null;
let allowWrites = false;
let emitted = false;
const reportedTypos = new Set();
const stopFile = path.join(outDir, 'stop.flag');
const stopRequested = () => fs.existsSync(stopFile);

function emit() {
  if (emitted) return;
  emitted = true;
  process.stdout.write('\n' + MARK + JSON.stringify(result) + '\n');
}
const timeLeft = () => Date.now() < deadline && !stopRequested();
const shortPath = (url) => { try { return new URL(url).pathname; } catch (_) { return '(unknown)'; } };
const keyOf = (url) => { const u = new URL(url, BASE); return u.pathname + u.search; };
const sameSite = (url) => { try { return new URL(url, BASE).origin === ORIGIN; } catch (_) { return false; } };
const firstLine = (text) => String(text || '').trim().split('\n')[0].trim().slice(0, 100);
const escapeRegExp = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

async function bodyText(page) {
  try { return await page.evaluate(() => (document.body ? document.body.innerText : '')); } catch (_) { return ''; }
}
async function settle(page) {
  try { await page.waitForLoadState('networkidle', { timeout: 6000 }); } catch (_) { /* busy pages are fine */ }
  await page.waitForTimeout(600);
}

// Live updates (SSE, chat) keep the network busy, so "ready" means the visible text stopped changing for 700 ms.
async function waitStable(page, cap = 15000) {
  const start = Date.now();
  let last = -1;
  let stableSince = start;
  while (Date.now() - start < cap) {
    const length = await page.evaluate(() => (document.body ? document.body.innerText.length : 0)).catch(() => 0);
    if (length !== last) { last = length; stableSince = Date.now(); }
    else if (length > 0 && Date.now() - stableSince >= 700) return { ms: stableSince - start, capped: false };
    await page.waitForTimeout(150);
  }
  return { ms: cap, capped: true };
}

// ---------- sign-in ----------
async function credentialLogin(page) {
  if (!LOGIN_USER || !LOGIN_PASS) { result.login = { status: 'BLOCKED', detail: 'No login credentials were provided' }; return false; }
  allowWrites = true;
  try {
    await page.goto('/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.getByLabel(/user ?name|email|login|mobile/i).first().fill(LOGIN_USER, { timeout: 20000 });
    await page.getByLabel(/password/i).first().fill(LOGIN_PASS, { timeout: 20000 });
    await page.getByRole('button', { name: /log ?in|sign ?in|continue/i }).first().click({ timeout: 20000 });
    const end = Date.now() + 20000;
    while (Date.now() < end && (await page.getByLabel(/password/i).count()) > 0) await page.waitForTimeout(500);
    if ((await page.getByLabel(/password/i).count()) > 0) { result.login = { status: 'BLOCKED', detail: 'Still on the sign-in screen after submitting' }; return false; }
    result.login = { status: 'PASS', detail: 'Signed in' };
    return true;
  } catch (error) {
    result.login = { status: 'BLOCKED', detail: `Sign-in did not complete (${error.name})` };
    return false;
  } finally { allowWrites = false; }
}

async function demoLogin(page, account) {
  if (!cfg.demo_sign_in_button) {
    result.login = { status: 'BLOCKED', detail: "Demo sign-in needs the label of the demo sign-in button. Set it in the project's test profile." };
    return false;
  }
  allowWrites = true;
  const signInButton = () => page.getByRole('button', { name: new RegExp(escapeRegExp(cfg.demo_sign_in_button), 'i') });
  try {
    await page.goto('/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await signInButton().first().click({ timeout: 20000 });
    await page.getByRole('button', { name: new RegExp(escapeRegExp(account), 'i') }).first().click({ timeout: 20000 });
    const end = Date.now() + 20000;
    while (Date.now() < end && (await signInButton().count()) > 0) await page.waitForTimeout(500);
    if ((await signInButton().count()) > 0) { result.login = { status: 'BLOCKED', detail: 'Still on the sign-in screen after choosing the demo account' }; return false; }
    result.login = { status: 'PASS', detail: `Signed in with demo account ${account}` };
    return true;
  } catch (error) {
    result.login = { status: 'BLOCKED', detail: `Demo sign-in did not complete (${error.name})` };
    return false;
  } finally { allowWrites = false; }
}

async function signedOut(page) {
  try {
    if (cfg.demo_sign_in_button && (await page.getByRole('button', { name: new RegExp(escapeRegExp(cfg.demo_sign_in_button), 'i') }).count()) > 0) return true;
    return (await page.locator('input[type="password"]').count()) > 0;
  } catch (_) { return false; }
}

// ---------- discovery ----------
const queue = [];
const seen = new Set();
function enqueue(url, via) {
  if (!sameSite(url)) return;
  const href = new URL(url, BASE);
  if (BAD_EXT.test(href.pathname) || /log ?out|sign ?out/i.test(href.pathname)) return;
  const key = keyOf(href.href);
  if (seen.has(key) || seen.size >= maxScreens * 4) return;
  seen.add(key);
  queue.push({ url: href.href, key, via });
}

async function discoverLinks(page, via) {
  let links = [];
  try {
    links = await page.$$eval('a[href]', (anchors) => anchors.map((a) => ({ href: a.href, text: (a.getAttribute('aria-label') || a.innerText || '').trim() })));
  } catch (_) { return; }
  for (const link of links) {
    const text = firstLine(link.text);
    if (RISKY.test(text) || /^(mailto|tel|javascript):/i.test(link.href)) continue;
    enqueue(link.href, `${via} → link "${text || shortPath(link.href)}"`);
  }
}

async function visibleNames(page, selector) {
  try {
    return await page.$$eval(selector, (els) => els
      .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
      .map((el) => (el.getAttribute('aria-label') || el.innerText || '').trim().split('\n')[0].trim())
      .filter(Boolean));
  } catch (_) { return []; }
}

async function returnTo(page, pageUrl) {
  if (keyOf(page.url()) === keyOf(pageUrl)) return;
  try { await page.goBack({ waitUntil: 'domcontentloaded', timeout: 15000 }); await settle(page); } catch (_) { /* fall through */ }
  if (keyOf(page.url()) !== keyOf(pageUrl)) {
    try { await page.goto(pageUrl, { waitUntil: 'domcontentloaded', timeout: 30000 }); await settle(page); } catch (_) { /* ignore */ }
  }
}

async function clickByRole(page, role, name) {
  const exact = page.getByRole(role, { name, exact: true }).first();
  if (await exact.count()) { await exact.click({ timeout: 5000 }); return; }
  await page.getByRole(role, { name }).first().click({ timeout: 5000 });
}

const triedTriggers = new Set();
const triedNav = new Set();
const TRIGGERS = 'button[aria-haspopup="menu"], button[aria-haspopup="true"], [role="button"][aria-haspopup="menu"], nav button[aria-expanded], header button[aria-expanded]';
const NAV_BUTTONS = 'nav button:not([aria-haspopup]):not([aria-expanded]), header button:not([aria-haspopup]):not([aria-expanded]), aside button:not([aria-haspopup]):not([aria-expanded]), [role="navigation"] button:not([aria-haspopup]):not([aria-expanded])';

async function discoverMenus(page, pageUrl, via) {
  for (const name of await visibleNames(page, TRIGGERS)) {
    if (!timeLeft() || seen.size >= maxScreens * 4) return;
    if (triedTriggers.has(name) || RISKY.test(name)) continue;
    triedTriggers.add(name);
    let items = [];
    try {
      await clickByRole(page, 'button', name);
      await page.waitForTimeout(500);
      items = await page.$$eval('[role="menu"] [role="menuitem"], [role="menu"] a[href]', (els) => els
        .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
        .map((el) => ({
          name: (el.getAttribute('aria-label') || el.innerText || '').trim().split('\n')[0].trim(),
          href: el.tagName === 'A' ? el.href : (el.querySelector('a[href]') ? el.querySelector('a[href]').href : null),
        })));
    } catch (_) { await page.keyboard.press('Escape').catch(() => {}); continue; }
    await page.keyboard.press('Escape').catch(() => {});
    if (!items.length) continue;
    result.menus_explored.push({ menu: name, items: items.map((item) => item.name).slice(0, 30) });
    for (const item of items.slice(0, 20)) {
      if (!timeLeft()) return;
      if (!item.name || RISKY.test(item.name)) continue;
      const label = `${via} → menu "${name}" → "${item.name}"`;
      if (item.href) { enqueue(item.href, label); continue; }
      try {
        await returnTo(page, pageUrl);
        await clickByRole(page, 'button', name);
        await page.waitForTimeout(400);
        const before = page.url();
        await clickByRole(page, 'menuitem', item.name);
        await page.waitForTimeout(1200);
        if (page.url() !== before) enqueue(page.url(), label);
        else await page.keyboard.press('Escape').catch(() => {});
      } catch (_) { await page.keyboard.press('Escape').catch(() => {}); }
    }
    await returnTo(page, pageUrl);
  }
}

async function discoverNavButtons(page, pageUrl, via) {
  for (const name of await visibleNames(page, NAV_BUTTONS)) {
    if (!timeLeft() || seen.size >= maxScreens * 4) return;
    if (triedNav.has(name) || RISKY.test(name)) continue;
    triedNav.add(name);
    try {
      const before = page.url();
      await clickByRole(page, 'button', name);
      await page.waitForTimeout(1200);
      if (page.url() !== before) enqueue(page.url(), `${via} → button "${name}"`);
      await page.keyboard.press('Escape').catch(() => {});
      await returnTo(page, pageUrl);
    } catch (_) { await page.keyboard.press('Escape').catch(() => {}); }
  }
}

// ---------- screen checks ----------
function findTypos(text) {
  const found = new Set();
  for (const pattern of TYPO_PATTERNS) {
    for (const match of text.matchAll(pattern)) {
      const word = match[0];
      if (!TYPO_ALLOW.has(word.toLowerCase())) found.add(word);
    }
  }
  return [...found].slice(0, 10);
}

async function open(page, item, previousText) {
  // SPA routers update on popstate; if the content does not change, fall back to a full page load.
  if (previousText && sameSite(page.url())) {
    try {
      await page.evaluate((target) => { history.pushState({}, '', target); dispatchEvent(new PopStateEvent('popstate')); }, item.key);
      const ready = await waitStable(page);
      const text = await bodyText(page);
      if (text && text !== previousText && keyOf(page.url()) === item.key) {
        try { await page.waitForLoadState('networkidle', { timeout: 2000 }); } catch (_) { /* live updates */ }
        return { http: null, spa: true, ready_ms: ready.ms, capped: ready.capped };
      }
    } catch (_) { /* fall back */ }
  }
  const started = Date.now();
  const response = await page.goto(item.url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  const navigated = Date.now() - started;
  const ready = await waitStable(page);
  try { await page.waitForLoadState('networkidle', { timeout: 2000 }); } catch (_) { /* live updates */ }
  return { http: response ? response.status() : null, spa: false, ready_ms: navigated + ready.ms, capped: ready.capped };
}

// ---------- screen analysis ----------
async function collectProfile(page) {
  return page.evaluate(() => {
    const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const scope = document.querySelector('main') || document.body;
    const tables = [...scope.querySelectorAll('table, [role="grid"], [role="table"]')].filter(visible);
    const columns = tables[0] ? [...tables[0].querySelectorAll('th, [role="columnheader"]')].map((th) => th.innerText.trim()).filter(Boolean).slice(0, 15) : [];
    const buttons = [...new Set([...scope.querySelectorAll('button, a[role="button"]')].filter(visible)
      .map((b) => (b.innerText || b.getAttribute('aria-label') || '').trim().split('\n')[0]).filter(Boolean))].slice(0, 40);
    const text = (scope.innerText || '').slice(0, 8000);
    // A label that wraps its control would otherwise include the control's own text (for example every option).
    const ownText = (label) => {
      const copy = label.cloneNode(true);
      copy.querySelectorAll('select, input, textarea, button').forEach((node) => node.remove());
      return copy.textContent.trim();
    };
    const labelOf = (el) => {
      const aria = el.getAttribute('aria-label');
      if (aria) return aria.trim();
      if (el.labels && el.labels[0]) return ownText(el.labels[0]);
      return (el.getAttribute('placeholder') || el.getAttribute('name') || '').trim();
    };
    // Field names and choices on the screen itself (forms inside "New" dialogs are read separately). Never values.
    const fields = [...scope.querySelectorAll('input, select, textarea')].filter((el) => visible(el) && !el.closest('[role="dialog"]')
      && !['hidden', 'submit', 'button', 'search', 'password'].includes((el.getAttribute('type') || '').toLowerCase()))
      .map((el) => ({
        label: labelOf(el).replace(/\s+/g, ' ').replace(/\s*\*\s*$/, '').slice(0, 60),
        tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(),
        required: el.required || el.getAttribute('aria-required') === 'true',
        options: el.tagName === 'SELECT' ? [...el.options].map((o) => o.text.trim()).filter((t) => t && !/^(select|choose|--)/i.test(t)).slice(0, 25) : null,
      })).filter((f) => f.label).slice(0, 25);
    return {
      fields,
      tables: tables.length,
      columns,
      buttons,
      has_search: Boolean(scope.querySelector('input[type="search"], input[placeholder*="search" i], input[placeholder*="find" i]')),
      filters: [...scope.querySelectorAll('select, [role="combobox"]')].filter(visible).length,
      tabs: [...scope.querySelectorAll('[role="tab"]')].filter(visible).map((t) => t.innerText.trim()).filter(Boolean).slice(0, 12),
      has_pagination: /\b(page \d+|rows per page|\d+\s*[–-]\s*\d+\s+of\s+\d+)\b/i.test(text) || Boolean(scope.querySelector('[aria-label*="pagination" i]')),
      has_new: buttons.some((b) => /^\+?\s*(new|add|create)\b/i.test(b)),
      has_import: buttons.some((b) => /import|upload/i.test(b)),
      has_export: buttons.some((b) => /export|download/i.test(b)),
      has_status_toggle: buttons.some((b) => /deactivat|\bactivate|enable|disable|suspend/i.test(b)) || /\b(active|inactive)\b/i.test(text),
    };
  }).catch(() => ({}));
}

function performanceRow(screen, opened, apiTimes) {
  const seconds = (ms) => `${(ms / 1000).toFixed(1)} s`;
  const slowest = apiTimes.sort((a, b) => b.ms - a.ms)[0];
  const apiText = slowest ? `; slowest data request ${seconds(slowest.ms)} (${slowest.path})` : '';
  const actual = opened.capped ? `Still changing after ${seconds(opened.ready_ms)}${apiText}` : `Ready in ${seconds(opened.ready_ms)}${apiText}`;
  const base = { test_type: 'Performance', action: 'Timed how long the screen took to be ready', expected: `Ready within ${PERF_NOTE_MS / 1000} s; no data request slower than ${SLOW_API_MS / 1000} s`, actual };
  screen.ready_ms = opened.ready_ms;
  screen.slowest_api = slowest || null;
  if (opened.ready_ms >= PERF_FAIL_MS) return { ...base, result: 'Fail', severity: 'minor', title: `Screen is slow to load (${seconds(opened.ready_ms)})` };
  if (slowest && slowest.ms >= SLOW_API_MS * 2) return { ...base, result: 'Fail', severity: 'minor', title: `Slow data request (${seconds(slowest.ms)} ${slowest.path})` };
  if (opened.ready_ms >= PERF_NOTE_MS || (slowest && slowest.ms >= SLOW_API_MS)) return { ...base, result: 'Note', severity: 'info' };
  return { ...base, result: 'Pass' };
}

async function accessibilityCheck(page, screen) {
  if (!HAS_AXE) {
    const basic = await page.evaluate(() => {
      const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
      const unnamed = [...document.querySelectorAll('button, a[href]')].filter(visible).filter((el) => !(el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim()).length;
      const unlabeled = [...document.querySelectorAll('input:not([type="hidden"]), select, textarea')].filter(visible)
        .filter((el) => !(el.labels && el.labels.length) && !el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby')).length;
      const noAlt = [...document.querySelectorAll('img')].filter(visible).filter((img) => !img.hasAttribute('alt')).length;
      return { unnamed, unlabeled, noAlt, lang: Boolean(document.documentElement.getAttribute('lang')) };
    }).catch(() => null);
    if (!basic) return;
    const problems = [];
    if (basic.unnamed) problems.push(`${basic.unnamed} buttons/links without a name`);
    if (basic.unlabeled) problems.push(`${basic.unlabeled} fields without a label`);
    if (basic.noAlt) problems.push(`${basic.noAlt} images without alt text`);
    if (!basic.lang) problems.push('page language not set');
    screen.rows.push(problems.length
      ? { test_type: 'Accessibility', action: 'Checked labels for screen readers (basic check)', expected: 'Every control has a name a screen reader can read', actual: problems.join('; '), result: 'Fail', severity: 'minor', title: 'Accessibility: controls without names or labels' }
      : { test_type: 'Accessibility', action: 'Checked labels for screen readers (basic check)', expected: 'Every control has a name a screen reader can read', actual: 'All named', result: 'Pass' });
    return;
  }
  try {
    if (!(await page.evaluate(() => typeof window.axe !== 'undefined'))) await page.addScriptTag({ path: AXE_PATH });
    const violations = await page.evaluate(async () => {
      const run = await window.axe.run(document, { runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] }, resultTypes: ['violations'] });
      return run.violations.map((v) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length, sample: v.nodes[0] && v.nodes[0].target ? String(v.nodes[0].target[0]).slice(0, 80) : '' }));
    });
    screen.accessibility = violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes }));
    const action = 'Ran an automatic accessibility scan (WCAG 2 A/AA, axe-core)';
    const expected = 'No serious or critical accessibility problems';
    if (!violations.length) {
      screen.rows.push({ test_type: 'Accessibility', action, expected, actual: 'No problems found', result: 'Pass' });
      return;
    }
    const repeated = [];
    const minor = [];
    for (const v of violations) {
      if (v.impact === 'critical' || v.impact === 'serious') {
        if (axeSeen.has(v.id)) { repeated.push(`${v.help} (first seen on ${axeSeen.get(v.id)})`); continue; }
        axeSeen.set(v.id, screen.path);
        screen.rows.push({
          test_type: 'Accessibility', action, expected,
          actual: `${v.help} — ${v.nodes} element(s), e.g. ${v.sample}`,
          result: 'Fail', severity: v.impact === 'critical' ? 'major' : 'minor', title: `Accessibility: ${v.help}`,
        });
      } else {
        minor.push(`${v.help} (${v.nodes})`);
      }
    }
    if (repeated.length) screen.rows.push({ test_type: 'Accessibility', action, expected, actual: `Same problems as earlier screens: ${repeated.slice(0, 5).join('; ')}`, result: 'Note', severity: 'info' });
    if (minor.length) screen.rows.push({ test_type: 'Accessibility', action: 'Accessibility scan: moderate and minor problems', expected: 'None', actual: minor.slice(0, 6).join('; '), result: 'Note', severity: 'info' });
  } catch (error) {
    screen.rows.push({ test_type: 'Accessibility', action: 'Ran an automatic accessibility scan', expected: 'Scan completes', actual: `Scan could not run (${error.name})`, result: 'Note', severity: 'info' });
  }
}

async function responsiveCheck(page, screen, index) {
  try {
    await page.setViewportSize(MOBILE);
    await page.waitForTimeout(900);
    const info = await page.evaluate(() => {
      const width = window.innerWidth;
      const overflow = document.documentElement.scrollWidth - width;
      const wide = [];
      const all = document.querySelectorAll('body *');
      for (let i = 0; i < all.length && i < 4000 && wide.length < 3; i += 1) {
        const el = all[i];
        const r = el.getBoundingClientRect();
        if (r.width <= 0 || r.right <= width + 4 || getComputedStyle(el).position === 'fixed') continue;
        let parent = el.parentElement;
        let insideScroller = false;
        while (parent && parent !== document.body) {
          if (/(auto|scroll|hidden)/.test(getComputedStyle(parent).overflowX)) { insideScroller = true; break; }
          parent = parent.parentElement;
        }
        if (!insideScroller) wide.push(`${el.tagName.toLowerCase()} "${(el.innerText || '').trim().split('\n')[0].slice(0, 30)}"`);
      }
      return { overflow, wide };
    });
    const shot = path.join(outDir, `shot-${index}-mobile.png`);
    await page.screenshot({ path: shot }).catch(() => {});
    const action = 'Opened the screen at phone size (390 × 844)';
    const expected = 'Everything fits; no sideways scrolling';
    screen.rows.push(info.overflow > 4
      ? { test_type: 'Responsive', action, expected, actual: `Page is ${info.overflow}px wider than the phone screen${info.wide.length ? `; e.g. ${info.wide.join(', ')}` : ''}`, result: 'Fail', severity: 'minor', title: 'Screen does not fit a phone (scrolls sideways)', screenshot: shot }
      : { test_type: 'Responsive', action, expected, actual: 'Fits the phone width', result: 'Pass', screenshot: shot });
  } catch (_) { /* viewport change not possible */ } finally {
    await page.setViewportSize(DESKTOP).catch(() => {});
    await page.waitForTimeout(400);
  }
}

async function securityChecks(page, item, screen) {
  if (SECRET_IN_URL.test(page.url())) {
    screen.rows.push({ test_type: 'Security', action: 'Read the address bar', expected: 'No tokens or passwords in the URL', actual: 'The URL contains a secret-looking parameter', result: 'Fail', severity: 'major', title: 'Secret value in the page address (URL)' });
  }
  if (!anonPage) return;
  const action = 'Opened the same address in a fresh browser without signing in';
  const expected = 'Redirected to sign-in; no data shown';
  try {
    await anonPage.goto(item.url, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await waitStable(anonPage, 8000);
    const out = await signedOut(anonPage);
    const text = await bodyText(anonPage);
    const leaked = !out && screen.heading && screen.heading.length > 3 && text.includes(screen.heading) && keyOf(anonPage.url()) === item.key;
    screen.rows.push(leaked
      ? { test_type: 'Security', action, expected, actual: `The screen "${screen.heading}" opened without signing in`, result: 'Fail', severity: 'major', title: 'Screen opens without signing in' }
      : { test_type: 'Security', action, expected, actual: out ? 'Sign-in screen shown' : `Screen content not shown (ended on ${keyOf(anonPage.url())})`, result: 'Pass' });
  } catch (error) {
    screen.rows.push({ test_type: 'Security', action, expected, actual: `Could not check (${error.name})`, result: 'Note', severity: 'info' });
  }
}

async function siteSecurity(context, page) {
  const rows = result.site_rows;
  const https = BASE.startsWith('https');
  try {
    const response = await page.request.get(BASE, { timeout: 20000 });
    const h = response.headers();
    const csp = h['content-security-policy'] || '';
    const header = (name, present, expected, severity, title) => rows.push(present
      ? { test_type: 'Security', action: `Checked the ${name} response header`, expected, actual: 'Present', result: 'Pass' }
      : { test_type: 'Security', action: `Checked the ${name} response header`, expected, actual: 'Missing', result: severity === 'info' ? 'Note' : 'Fail', severity, title });
    header('Content-Security-Policy', Boolean(csp), 'Set, to limit which scripts can run', 'minor', 'Missing Content-Security-Policy header');
    header('X-Frame-Options / frame-ancestors', Boolean(h['x-frame-options']) || /frame-ancestors/i.test(csp), 'Set, so other sites cannot embed the app (clickjacking)', 'minor', 'App can be embedded by other sites (no clickjacking protection)');
    if (https) header('Strict-Transport-Security', Boolean(h['strict-transport-security']), 'Set, so browsers always use HTTPS', 'minor', 'Missing Strict-Transport-Security (HSTS) header');
    header('X-Content-Type-Options', /nosniff/i.test(h['x-content-type-options'] || ''), 'nosniff', 'info', null);
    header('Referrer-Policy', Boolean(h['referrer-policy']), 'Set, so full URLs are not leaked to other sites', 'info', null);
  } catch (error) {
    rows.push({ test_type: 'Security', action: 'Checked security response headers', expected: 'Headers can be read', actual: `Could not read (${error.name})`, result: 'Note', severity: 'info' });
  }
  try {
    const cookies = (await context.cookies()).filter((c) => AUTH_NAME.test(c.name));
    for (const c of cookies.slice(0, 5)) {
      const problems = [];
      if (!c.httpOnly) problems.push('readable by scripts (no HttpOnly)');
      if (https && !c.secure) problems.push('sent over plain HTTP (no Secure)');
      if (!c.sameSite || c.sameSite === 'None') problems.push(`SameSite=${c.sameSite || 'not set'}`);
      rows.push(problems.length
        ? { test_type: 'Security', action: `Checked sign-in cookie "${c.name}"`, expected: 'HttpOnly, Secure and SameSite set', actual: problems.join('; '), result: 'Fail', severity: c.httpOnly ? 'minor' : 'major', title: `Sign-in cookie "${c.name}" is not fully protected` }
        : { test_type: 'Security', action: `Checked sign-in cookie "${c.name}"`, expected: 'HttpOnly, Secure and SameSite set', actual: 'All set', result: 'Pass' });
    }
    const stored = await page.evaluate(() => Object.keys(window.localStorage || {}).filter((k) => /token|auth|jwt|session/i.test(k))).catch(() => []);
    if (stored.length) {
      rows.push({ test_type: 'Security', action: 'Looked for sign-in tokens in browser storage', expected: 'Tokens kept in protected cookies', actual: `Stored in localStorage: ${stored.slice(0, 3).join(', ')} (any injected script could read it)`, result: 'Note', severity: 'info' });
    }
  } catch (_) { /* cookies unavailable */ }
}

function usabilityChecks(screen, item) {
  if (!screen.heading) {
    screen.rows.push({ test_type: 'Usability', action: 'Looked for the screen title', expected: 'Each screen has a clear title', actual: 'No title found', result: 'Note', severity: 'info' });
    return;
  }
  const label = (item.via.match(/"([^"]+)"\s*$/) || [])[1];
  if (!label) return;
  const a = label.toLowerCase().replace(/[^a-z0-9 ]/g, '').trim();
  const b = screen.heading.toLowerCase().replace(/[^a-z0-9 ]/g, '').trim();
  if (a && b && !a.includes(b) && !b.includes(a)) {
    screen.rows.push({ test_type: 'Usability', action: `Compared the menu/link label with the screen title`, expected: 'They match, so users know where they are', actual: `Menu says "${label}", screen says "${screen.heading}"`, result: 'Note', severity: 'info' });
  }
}

async function fieldProbes(page, dialog, screen) {
  const fields = (screen.form && screen.form.fields) || [];
  const probes = [];
  const plainText = (f) => (f.tag === 'input' && (!f.type || f.type === 'text')) || f.tag === 'textarea';
  const saveDisabled = async () => {
    const submit = dialog.getByRole('button', { name: SUBMIT }).first();
    return (await submit.count()) ? submit.isDisabled().catch(() => false) : false;
  };
  // Valid values in the required fields (never saved) so a disabled Save button means the probe value was refused.
  const prefilled = [];
  for (const field of fields.filter((f) => f.required && plainText(f))) {
    if (await dialog.locator(field.selector).first().fill('QA-TEST probe', { timeout: 2000 }).then(() => true).catch(() => false)) prefilled.push(field);
  }
  const baselineDisabled = await saveDisabled();
  const checkField = async (field, value, describe) => {
    const locator = dialog.locator(field.selector).first();
    if (!(await locator.count())) return;
    const before = new Set((await dialog.innerText().catch(() => '')).split('\n').map((line) => line.trim()));
    try { await locator.fill(value, { timeout: 3000 }); } catch (_) {
      probes.push({ test_type: 'Data validation', action: `Typed ${describe} into "${field.label}"`, expected: 'Rejected', actual: 'The field does not accept that input', result: 'Pass' });
      return;
    }
    await locator.blur().catch(() => {});
    await page.waitForTimeout(400);
    const invalid = await locator.evaluate((el) => (typeof el.checkValidity === 'function' ? !el.checkValidity() : false) || el.getAttribute('aria-invalid') === 'true').catch(() => false);
    const text = await dialog.innerText().catch(() => '');
    const message = text.split('\n').map((line) => line.trim())
      .find((line) => line && !before.has(line) && (VALIDATION.test(line) || /valid|format|range|between|must/i.test(line)));
    const disabled = (await saveDisabled()) && !baselineDisabled;
    probes.push(invalid || message || disabled
      ? { test_type: 'Data validation', action: `Typed ${describe} into "${field.label}"`, expected: 'The form flags it or blocks saving', actual: message ? `Message: "${firstLine(message)}"` : (invalid ? 'Field marked invalid' : 'Save button disabled'), result: 'Pass' }
      : { test_type: 'Data validation', action: `Typed ${describe} into "${field.label}"`, expected: 'The form flags it or blocks saving', actual: 'No warning shown and saving is still allowed (may only be checked on save)', result: 'Note', severity: 'info' });
    await locator.fill(prefilled.includes(field) ? 'QA-TEST probe' : '', { timeout: 3000 }).catch(() => {});
  };
  const LABEL_PROBES = [
    [/latitude|\blat\b/i, '123.456', 'a latitude outside -90…90'],
    [/longitude|\blng\b|\blon\b/i, '200.5', 'a longitude outside -180…180'],
    [/postal|pin ?code|zip/i, 'AB#12', 'letters and symbols in a postal code'],
    [/\bgst(in)?\b/i, 'GST123', 'a malformed GST number'],
    [/\bpan\b/i, '12345', 'a malformed PAN'],
    [/amount|price|rate|qty|quantity|percent|limit/i, '-5', 'a negative amount'],
  ];
  for (const field of fields) {
    if (!['input', 'textarea'].includes(field.tag) || ['checkbox', 'radio', 'file', 'date', 'time'].includes(field.type)) continue;
    const byLabel = LABEL_PROBES.find(([pattern]) => pattern.test(field.label));
    if (field.type === 'email' || /e-?mail/i.test(field.label)) await checkField(field, 'not-an-email', 'an invalid email address');
    else if (field.type === 'tel' || /phone|mobile/i.test(field.label)) await checkField(field, '12ab!', 'letters in a phone number');
    else if (byLabel) await checkField(field, byLabel[1], byLabel[2]);
    else if (field.type === 'number') await checkField(field, '-1', 'a negative number');
  }
  const text = fields.find(plainText);
  if (text) {
    const locator = dialog.locator(text.selector).first();
    try {
      await locator.fill('A'.repeat(300), { timeout: 3000 });
      const length = await locator.evaluate((el) => el.value.length);
      probes.push(text.maxlength && length <= text.maxlength
        ? { test_type: 'Data validation', action: `Typed 300 characters into "${text.label}"`, expected: 'Length is limited', actual: `Limited to ${length} characters`, result: 'Pass' }
        : { test_type: 'Data validation', action: `Typed 300 characters into "${text.label}"`, expected: 'Length is limited', actual: `All ${length} characters accepted (no limit on the field)`, result: 'Note', severity: 'info' });
      await locator.fill(XSS_PAYLOAD, { timeout: 3000 });
      await page.waitForTimeout(600);
      const fired = await page.evaluate(() => window.__piosXss === 1).catch(() => false);
      probes.push(fired
        ? { test_type: 'Security', action: `Typed an HTML/script snippet into "${text.label}"`, expected: 'Shown as plain text, never run', actual: 'The snippet ran as code in the page', result: 'Fail', severity: 'major', title: `Script injection runs in "${text.label}" (XSS)` }
        : { test_type: 'Security', action: `Typed an HTML/script snippet into "${text.label}"`, expected: 'Shown as plain text, never run', actual: 'Not run', result: 'Pass' });
      await locator.fill('', { timeout: 3000 }).catch(() => {});
    } catch (_) { /* field not editable */ }
  }
  for (const field of prefilled) await dialog.locator(field.selector).first().fill('', { timeout: 2000 }).catch(() => {});
  screen.rows.push(...probes);
}

async function searchProbe(page, screen) {
  const box = page.locator('main input[type="search"], main input[placeholder*="search" i], main input[placeholder*="find" i], main input[aria-label*="search" i], [role="main"] input[placeholder*="search" i]').first();
  if (!(await box.count()) || !(await box.isVisible().catch(() => false))) return;
  const before = await bodyText(page);
  if (NO_RESULTS.test(before)) {
    screen.rows.push({ action: 'Search for text that matches nothing', expected: 'A "no results" message appears', actual: 'Not checked: the list already shows no results', result: 'Note', severity: 'info' });
    return;
  }
  const zeroCounts = (text) => new Set((text.match(/\b0\s+[a-z]+/gi) || []).map((item) => item.toLowerCase()));
  const shown = (text) => {
    if (NO_RESULTS.test(text)) return true;
    const already = zeroCounts(before);
    return [...zeroCounts(text)].some((item) => !already.has(item));
  };
  try {
    await box.fill(SEARCH_PROBE, { timeout: 5000 });
    await page.waitForTimeout(2500);
    let after = await bodyText(page);
    if (!shown(after)) {
      await box.press('Enter').catch(() => {});
      await page.waitForTimeout(2000);
      after = await bodyText(page);
    }
    if (shown(after)) {
      screen.rows.push({ action: `Searched for "${SEARCH_PROBE}" (matches nothing)`, expected: 'A "no results" message appears', actual: 'A "no results" message appeared', result: 'Pass' });
    } else {
      screen.rows.push({
        action: `Searched for "${SEARCH_PROBE}" (matches nothing)`, expected: 'A "no results" message appears',
        actual: 'No "no results" message appeared', result: 'Fail', severity: 'minor', title: 'Search with no matches shows no "no results" message',
      });
    }
    await box.fill('', { timeout: 5000 });
    await page.waitForTimeout(1200);
  } catch (_) { /* search box not usable */ }
}

async function formProbe(page, screen, index) {
  const scope = (await page.locator('main').count()) ? page.locator('main') : page.locator('body');
  let buttonIndex = -1;
  try {
    buttonIndex = await scope.locator('button').evaluateAll((buttons, source) => {
      const pattern = new RegExp(source, 'i');
      return buttons.findIndex((b) => {
        const r = b.getBoundingClientRect();
        const text = (b.innerText || b.getAttribute('aria-label') || '').trim();
        return r.width > 0 && r.height > 0 && !b.disabled && !b.hasAttribute('aria-haspopup') && pattern.test(text);
      });
    }, NEW_BUTTON.source);
  } catch (_) { return; }
  if (buttonIndex < 0) return;
  const button = scope.locator('button').nth(buttonIndex);
  const label = firstLine(await button.innerText().catch(() => 'New'));
  if (RISKY.test(label)) return;
  const startUrl = page.url();
  try {
    await button.click({ timeout: 5000 });
    await page.waitForTimeout(1200);
  } catch (_) { return; }
  const dialog = page.locator('[role="dialog"]').last();
  if (!(await dialog.count()) || !(await dialog.isVisible().catch(() => false))) {
    if (page.url() !== startUrl) await returnTo(page, startUrl);
    return;
  }
  const action = `Opened "${label}" and tried to save the empty form`;
  screen.form = await dialog.evaluate((root, buttonLabel) => {
    const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const labelOf = (el) => {
      const aria = el.getAttribute('aria-label');
      if (aria) return aria.trim();
      const by = el.getAttribute('aria-labelledby');
      if (by) { const ref = document.getElementById(by.split(' ')[0]); if (ref) return ref.innerText.trim(); }
      if (el.labels && el.labels[0]) return el.labels[0].innerText.trim();
      const wrapper = el.closest('label, [class*="field" i], [class*="form-item" i]');
      if (wrapper) { const t = (wrapper.querySelector('label') || wrapper).innerText.trim().split('\n')[0]; if (t) return t; }
      return (el.getAttribute('placeholder') || el.getAttribute('name') || '').trim();
    };
    const fields = [];
    root.querySelectorAll('input, select, textarea, [role="combobox"]').forEach((el, i) => {
      const type = (el.getAttribute('type') || '').toLowerCase();
      if (!visible(el) || ['hidden', 'submit', 'button'].includes(type)) return;
      el.setAttribute('data-pios-field', String(i));
      const raw = labelOf(el).replace(/\s+/g, ' ');
      const label = raw.replace(/\s*[·•(-]?\s*\(?required\)?\s*$/i, '').replace(/\s*\*\s*$/, '').trim().slice(0, 60);
      fields.push({
        selector: `[data-pios-field="${i}"]`,
        label: label || `field ${i + 1}`,
        tag: el.tagName.toLowerCase(),
        role: el.getAttribute('role') || '',
        type,
        required: el.required || el.getAttribute('aria-required') === 'true' || /\*|required/i.test(raw),
        maxlength: el.maxLength > 0 ? el.maxLength : null,
        pattern: el.getAttribute('pattern'),
        options: el.tagName === 'SELECT' ? [...el.options].map((o) => o.text.trim()).filter((t) => t && !/^(select|choose|--)/i.test(t)).slice(0, 15) : null,
      });
    });
    return { button: buttonLabel, title: (root.querySelector('h1, h2, [role="heading"]') || {}).innerText || '', fields: fields.slice(0, 25) };
  }, label).catch(() => null);
  if (screen.form) {
    for (const field of screen.form.fields) {
      if (field.options && field.options.length === 0) {
        screen.rows.push({ test_type: 'Integration', action: `Opened the "${field.label}" choices in "${label}"`, expected: 'Choices from the linked master data are offered', actual: 'The list has no choices', result: 'Note', severity: 'info' });
      }
    }
    if (CHECKS.has('validation')) await fieldProbes(page, dialog, screen);
  }
  try {
    const submit = dialog.getByRole('button', { name: SUBMIT }).first();
    if (!(await submit.count())) {
      screen.rows.push({ action: `Opened "${label}"`, expected: 'The form has a save button', actual: 'No Create/Save button found in the form', result: 'Note', severity: 'info' });
    } else if (await submit.isDisabled()) {
      screen.rows.push({ action, expected: 'An empty form cannot be saved', actual: 'Save button stays disabled on the empty form', result: 'Pass' });
    } else {
      const textBefore = await dialog.innerText().catch(() => '');
      const writesBefore = result.blocked_writes;
      await submit.click({ timeout: 5000 });
      await page.waitForTimeout(1500);
      const textAfter = (await dialog.isVisible().catch(() => false)) ? await dialog.innerText().catch(() => '') : '';
      const newLines = textAfter.split('\n').filter((line) => line.trim() && !textBefore.includes(line.trim()));
      const shot = path.join(outDir, `shot-${index}-form.png`);
      if (result.blocked_writes > writesBefore) {
        await page.screenshot({ path: shot }).catch(() => {});
        screen.rows.push({
          action, expected: 'The form shows what is missing and does not send anything',
          actual: 'The empty form was sent to the server (blocked by the read-only guard); the form does not check required fields itself',
          result: 'Fail', severity: 'major', title: 'Empty form is sent to the server without checking required fields', screenshot: shot,
        });
      } else if (newLines.some((line) => VALIDATION.test(line))) {
        screen.rows.push({ action, expected: 'The form shows what is missing', actual: `Message shown: "${firstLine(newLines.find((line) => VALIDATION.test(line)))}"`, result: 'Pass' });
      } else {
        await page.screenshot({ path: shot }).catch(() => {});
        screen.rows.push({
          action, expected: 'The form shows what is missing', actual: 'Nothing happened and no message explained why (check manually whether any field is required)',
          result: 'Fail', severity: 'minor', title: 'Saving an empty form gives no message', screenshot: shot,
        });
      }
    }
  } catch (_) { /* probe could not finish */ }
  await page.keyboard.press('Escape').catch(() => {});
  await page.waitForTimeout(400);
  if (await dialog.isVisible().catch(() => false)) {
    await dialog.getByRole('button', { name: /cancel|close/i }).first().click({ timeout: 3000 }).catch(() => {});
  }
  if (page.url() !== startUrl) await returnTo(page, startUrl);
}

async function checkScreen(page, item, index, previousText) {
  const screen = { index, path: item.key, via: item.via, heading: '', http_status: null, spa: false, rows: [], screenshot: null, empty_state: null, console_errors: 0 };
  result.screens.push(screen);
  const serverErrors = [];
  const clientErrors = [];
  const onResponse = (response) => {
    const type = response.request().resourceType();
    const status = response.status();
    if (status >= 500 && ['xhr', 'fetch', 'document'].includes(type)) serverErrors.push(`${status} ${shortPath(response.url())}`);
    else if (status >= 400 && ['xhr', 'fetch'].includes(type)) clientErrors.push(`${status} ${shortPath(response.url())}`);
  };
  const onConsole = (message) => { if (message.type() === 'error') { screen.console_errors += 1; result.console_errors += 1; } };
  const apiTimes = [];
  const onFinished = (request) => {
    if (!['xhr', 'fetch'].includes(request.resourceType())) return;
    const timing = request.timing();
    if (timing && timing.responseEnd > 0) apiTimes.push({ ms: Math.round(timing.responseEnd), path: shortPath(request.url()) });
  };
  page.on('response', onResponse);
  page.on('console', onConsole);
  page.on('requestfinished', onFinished);
  let text = '';
  try {
    const opened = await open(page, item, previousText);
    screen.http_status = opened.http;
    screen.spa = opened.spa;
    text = await bodyText(page);
    screen.heading = firstLine(await page.locator('h1').first().innerText({ timeout: 2000 }).catch(() => '')) || firstLine(await page.title());
    const shot = path.join(outDir, `shot-${index}.png`);
    await page.screenshot({ path: shot, fullPage: true }).catch(() => {});
    if (fs.existsSync(shot)) screen.screenshot = shot;

    const httpOk = opened.http === null || opened.http < 400;
    screen.rows.push({
      action: `Opened ${item.key}`, expected: 'The screen loads',
      actual: opened.http === null ? 'Loaded inside the app' : `HTTP ${opened.http}`,
      result: httpOk ? 'Pass' : 'Fail', ...(httpOk ? {} : { severity: 'major', title: `Screen returns HTTP ${opened.http}` }),
    });
    const errorText = ERROR_TEXT.find((phrase) => text.includes(phrase));
    screen.rows.push(errorText
      ? { action: 'Looked for error messages on the screen', expected: 'No error message', actual: `Shows "${errorText}"`, result: 'Fail', severity: 'major', title: `Screen shows an error message ("${errorText}")` }
      : { action: 'Looked for error messages on the screen', expected: 'No error message', actual: 'None shown', result: 'Pass' });
    screen.rows.push(serverErrors.length
      ? { action: 'Watched server responses while the screen loaded', expected: 'No server errors (5xx)', actual: serverErrors.slice(0, 5).join('; '), result: 'Fail', severity: 'major', title: 'Server errors (5xx) while loading the screen' }
      : { action: 'Watched server responses while the screen loaded', expected: 'No server errors (5xx)', actual: 'None', result: 'Pass' });
    if (clientErrors.length) {
      screen.rows.push({ action: 'Watched data requests while the screen loaded', expected: 'All data requests succeed', actual: `Rejected: ${clientErrors.slice(0, 5).join('; ')}`, result: 'Fail', severity: 'minor', title: 'Data requests rejected (4xx) on this screen' });
    }
    const typos = findTypos(text).filter((word) => !reportedTypos.has(word.toLowerCase()));
    for (const word of typos) {
      reportedTypos.add(word.toLowerCase());
      screen.rows.push({ action: 'Read the labels on the screen', expected: 'Labels are spelled correctly', actual: `Shows "${word}"`, result: 'Fail', severity: 'minor', title: `Possible label typo: "${word}"` });
    }
    const empty = text.match(EMPTY_STATE);
    if (empty) {
      screen.empty_state = empty[0];
      screen.rows.push({ action: 'Checked whether the screen has data', expected: 'Demo data is present', actual: `Shows "${empty[0]}"`, result: 'Note', severity: 'info' });
    }
    screen.profile = await collectProfile(page);
    if (CHECKS.has('performance')) screen.rows.push(performanceRow(screen, opened, apiTimes));
    if (CHECKS.has('usability')) usabilityChecks(screen, item);
    if (CHECKS.has('accessibility') && timeLeft()) await accessibilityCheck(page, screen);
    if (CHECKS.has('security') && timeLeft()) await securityChecks(page, item, screen);
    if (CHECKS.has('responsive') && timeLeft()) await responsiveCheck(page, screen, index);
    if (timeLeft()) await searchProbe(page, screen);
    if (timeLeft()) await formProbe(page, screen, index);
  } catch (error) {
    screen.rows.push({ action: `Opened ${item.key}`, expected: 'The screen loads', actual: `${error.name}: ${firstLine(error.message)}`, result: 'Fail', severity: 'major', title: 'Screen did not load' });
  } finally {
    page.removeListener('response', onResponse);
    page.removeListener('console', onConsole);
    page.removeListener('requestfinished', onFinished);
  }
  if (screen.console_errors) {
    screen.rows.push({ action: 'Watched the browser console', expected: 'No script errors', actual: `${screen.console_errors} console error(s)`, result: 'Note', severity: 'info' });
  }
  return text;
}

// ---------- main ----------
(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    // bypassCSP only lets the local accessibility scanner load; the app's real CSP header is still checked.
    const storageState = process.env.QA_OS_STORAGE_STATE && fs.existsSync(process.env.QA_OS_STORAGE_STATE) ? process.env.QA_OS_STORAGE_STATE : undefined;
    const context = await browser.newContext({ viewport: DESKTOP, baseURL: BASE, acceptDownloads: false, bypassCSP: true, ...(storageState ? { storageState } : {}) });
    const page = await context.newPage();
    const readPaths = new Set(cfg.read_requests || []);
    await page.route('**/*', (route) => {
      const method = route.request().method();
      if (method === 'POST' && readPaths.has(shortPath(route.request().url()))) return route.continue();
      if (!allowWrites && method !== 'GET' && method !== 'HEAD') {
        result.blocked_writes += 1;
        const entry = `${method} ${shortPath(route.request().url())}`;
        if (!result.blocked_write_urls.includes(entry) && result.blocked_write_urls.length < 20) result.blocked_write_urls.push(entry);
        return route.abort();
      }
      return route.continue();
    });

    if (cfg.demo_account || cfg.login_role) {
      const ok = cfg.demo_account ? await demoLogin(page, cfg.demo_account) : await credentialLogin(page);
      if (!ok) { emit(); return; }
    } else {
      result.login = { status: 'SKIPPED', detail: 'No sign-in required' };
    }
    if (CHECKS.has('security')) {
      await siteSecurity(context, page);
      if (cfg.demo_account || cfg.login_role) {
        const anonContext = await browser.newContext({ viewport: DESKTOP, baseURL: BASE, acceptDownloads: false });
        anonPage = await anonContext.newPage();
        await anonPage.route('**/*', (route) => {
          const method = route.request().method();
          return method === 'GET' || method === 'HEAD' ? route.continue() : route.abort();
        });
      }
    }

    for (const visited of cfg.already_visited || []) {
      try { seen.add(keyOf(new URL(visited, BASE).href)); } catch (_) { /* ignore */ }
    }
    if (Array.isArray(cfg.resume_queue) && cfg.resume_queue.length) {
      for (const entry of cfg.resume_queue) {
        if (entry && entry.path) enqueue(new URL(entry.path, BASE).href, entry.via || 'Resumed from previous run');
      }
    } else {
      enqueue(new URL(cfg.start_path || '/', BASE).href, 'Start page');
      for (const seed of cfg.seed_paths || []) enqueue(new URL(seed, BASE).href, 'Seed path');
    }

    let previousText = '';
    while (queue.length && result.screens.length < maxScreens) {
      if (stopRequested()) { result.stopped = 'Stopped by user'; break; }
      if (!timeLeft()) { result.stopped = 'Time limit reached'; break; }
      const item = queue.shift();
      previousText = await checkScreen(page, item, result.screens.length + 1, previousText);
      if (stopRequested()) { result.stopped = 'Stopped by user'; break; }
      if (await signedOut(page)) { result.stopped = 'The app signed the session out during exploration'; break; }
      if (timeLeft() && seen.size < maxScreens * 4) {
        const here = page.url();
        await discoverLinks(page, `Screen ${item.key}`);
        await discoverMenus(page, here, `Screen ${item.key}`);
        await discoverNavButtons(page, here, `Screen ${item.key}`);
        previousText = await bodyText(page);
      }
    }
    if (!result.stopped) {
      result.stopped = stopRequested() ? 'Stopped by user' : (queue.length ? `Screen limit reached (${maxScreens})` : 'All discovered screens were checked');
    }
    result.visited_paths = [...new Set([...(cfg.already_visited || []), ...result.screens.map((s) => s.path)])];
    result.remaining_queue = queue.slice(0, 200).map((item) => ({ path: item.key, via: item.via }));
    // Refresh the saved sign-in so the site's idle timer restarts; kept as it was if the site signed PIOS out.
    if (storageState) {
      try {
        if (!/\/(login|sign-?in|signin|auth|otp|verify)(\/|$)/i.test(new URL(page.url()).pathname)) {
          await context.storageState({ path: `${storageState}.tmp` });
          fs.renameSync(`${storageState}.tmp`, storageState);
        }
      } catch (_) { /* keep the previous sign-in */ }
    }
    emit();
  } finally {
    await browser.close();
  }
})().catch((error) => {
  result.fatal = `${error.name}: ${String(error.message).split('\n')[0].slice(0, 300)}`;
  process.stderr.write(result.fatal + '\n');
  emit();
  process.exitCode = 1;
});
