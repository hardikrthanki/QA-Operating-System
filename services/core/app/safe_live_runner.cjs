// Fixed, data-only live checker. It reads a plan (JSON data) and performs only these actions:
// open a path, perform listed UI actions, check that text is shown or hidden, check for server errors, read saved
// data back through the app's API (GET only, same site) and compare it with fixed operations, take a screenshot.
// AI-written code is never loaded. Write requests (POST/PUT/PATCH/DELETE) are aborted except during sign-in and,
// in full mode, inside a step marked writes_data. Inside that step a write must also carry the record prefix
// (QA-TEST) in its body or URL, or address a record this run created with that prefix; other writes are aborted
// and fail the step. Writes to any origin other than the target, its approved same-site API origin and the sandbox
// hosts approved in the project's test profile are always aborted.
// Same-site POST paths a person marked "only reads data" in the test profile are let through in every mode; paths
// marked "not needed" stay blocked silently. Any other blocked request leaves its screen Not verified, because the
// screen may not have shown its data.
const fs = require('fs');
const path = require('path');
const { chromium } = require(path.join(process.env.QA_OS_NODE_MODULES, 'playwright'));

const MARK = 'PIOS_LIVE_RESULT ';
const DEFAULT_FORBID = ['Something went wrong'];
const READ_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);
const TARGET_ORIGIN = (() => {
  try { return new URL(process.env.QA_OS_TARGET_URL).origin; } catch (_) { return null; }
})();
const plan = JSON.parse(fs.readFileSync(process.env.QA_OS_LIVE_PLAN, 'utf8'));
const outDir = process.env.QA_OS_LIVE_OUT_DIR;
const LOGIN_USER = process.env.QA_OS_LOGIN_USER || '';
const LOGIN_PASS = process.env.QA_OS_LOGIN_PASS || '';

const result = { login: null, sign_in_writes: 0, allowed_writes: 0, allowed_write_urls: [], blocked_writes: 0, blocked_write_urls: [], blocked_unmarked: 0, blocked_unmarked_urls: [], blocked_offsite: 0, blocked_offsite_urls: [], read_posts: 0, read_post_urls: [], ignored_posts: 0, console_errors: 0, steps: [], changes: [], values: { ...(plan.inputs || {}) }, fatal: null };
// A saved browser sign-in (OTP / SSO). It is refreshed after the run so the site's idle timer restarts.
const SESSION_FILE = process.env.QA_OS_STORAGE_STATE && fs.existsSync(process.env.QA_OS_STORAGE_STATE) ? process.env.QA_OS_STORAGE_STATE : null;
const LOGIN_PATH = /\/(login|sign-?in|signin|auth|otp|verify)(\/|$)/i;
let sessionExpired = false;
const READ_PATHS = new Set(plan.read_requests || []);
const IGNORED_PATHS = new Set(plan.ignored_requests || []);
const mode = plan.mode === 'full' ? 'full' : 'read_only';
// The server checked that api_origin is on the same site as the target before starting this runner.
const API_ORIGIN = plan.api_origin || TARGET_ORIGIN;
const SANDBOX_ORIGINS = new Set(plan.sandbox_origins || []);
const WRITE_ORIGINS = new Set([TARGET_ORIGIN, API_ORIGIN, ...SANDBOX_ORIGINS].filter(Boolean));
const RECORD_MARK = String(plan.record_prefix || 'QA-TEST').toLowerCase();
// Ids returned by writes that carried the record prefix. Later updates or deletes may address these by id only.
const createdIds = new Set();
const readingIds = new Set();
let allowWrites = false;
let signInWindow = false;
let stepUnmarked = [];
// Requests blocked during the current screen that nobody has classified yet ("METHOD /path").
let stepBlocked = [];
let emitted = false;
// The app keeps its token in the browser, so data checks reuse the Authorization header of its own latest request.
let lastAuthorization = null;

function emit() {
  if (emitted) return;
  emitted = true;
  process.stdout.write('\n' + MARK + JSON.stringify(result) + '\n');
}

function shortPath(url) {
  try { return new URL(url).pathname; } catch (_) { return '(unknown)'; }
}

function bodyCarriesMark(request) {
  let body = '';
  try { body = request.postData() || ''; } catch (_) { body = ''; }
  return body.toLowerCase().includes(RECORD_MARK);
}

// A write is a test-record write when its body or URL carries the prefix, or its URL addresses a record this run
// created with the prefix (for example PUT /api/orders/ord-17 after POST /api/orders returned id ord-17).
function targetsTestRecord(request) {
  if (bodyCarriesMark(request)) return true;
  let url = request.url();
  try { url = decodeURIComponent(url); } catch (_) { /* keep raw */ }
  if (url.toLowerCase().includes(RECORD_MARK)) return true;
  let segments = [];
  try { segments = new URL(request.url()).pathname.split('/').filter(Boolean).map(decodeURIComponent); } catch (_) { segments = []; }
  return segments.some((segment) => createdIds.has(segment));
}

async function login(page) {
  if (!LOGIN_USER || !LOGIN_PASS) {
    result.login = { status: 'BLOCKED', detail: 'No login credentials were provided' };
    return false;
  }
  signInWindow = true;
  try {
    await page.goto('/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.getByLabel(/user ?name|email|login|mobile/i).first().fill(LOGIN_USER, { timeout: 20000 });
    await page.getByLabel(/password/i).first().fill(LOGIN_PASS, { timeout: 20000 });
    await page.getByRole('button', { name: /log ?in|sign ?in|continue/i }).first().click({ timeout: 20000 });
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
      if ((await page.getByLabel(/password/i).count()) === 0) break;
      await page.waitForTimeout(500);
    }
    if ((await page.getByLabel(/password/i).count()) > 0) {
      result.login = { status: 'BLOCKED', detail: 'Still on the sign-in screen after submitting' };
      return false;
    }
    result.login = { status: 'PASS', detail: 'Signed in' };
    return true;
  } catch (error) {
    result.login = { status: 'BLOCKED', detail: `Sign-in did not complete (${error.name})` };
    return false;
  } finally {
    signInWindow = false;
  }
}

function escapeRegExp(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

// Clicks the project's demo sign-in button, then the account row that contains the given text (for example a mobile number).
async function demoLogin(page, account) {
  signInWindow = true;
  const label = new RegExp(escapeRegExp(plan.demo_sign_in_button || ''), 'i');
  const signInButton = () => page.getByRole('button', { name: label });
  try {
    await page.goto('/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await signInButton().first().click({ timeout: 20000 });
    await page.getByRole('button', { name: new RegExp(escapeRegExp(account), 'i') }).first().click({ timeout: 20000 });
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
      if ((await signInButton().count()) === 0) break;
      await page.waitForTimeout(500);
    }
    if ((await signInButton().count()) > 0) {
      result.login = { status: 'BLOCKED', detail: 'Still on the sign-in screen after choosing the demo account' };
      return false;
    }
    result.login = { status: 'PASS', detail: `Signed in with demo account ${account}` };
    return true;
  } catch (error) {
    result.login = { status: 'BLOCKED', detail: `Demo sign-in did not complete (${error.name})` };
    return false;
  } finally {
    signInWindow = false;
  }
}

// Actions run inside the open dialog when one is showing, so labels behind it cannot be matched by mistake.
// Labels match from the start of the label text ("CODE" does not match "POSTAL CODE").
async function activeScope(page) {
  const dialog = page.locator('[role="dialog"]:visible').first();
  return (await dialog.count()) ? dialog : page;
}

async function visibleControls(page) {
  const scope = await activeScope(page);
  return scope.evaluate((root) => {
    const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const name = (el) => (el.getAttribute('aria-label') || el.innerText || el.value || '').trim().split('\n')[0].slice(0, 60);
    const ownText = (label) => {
      const copy = label.cloneNode(true);
      copy.querySelectorAll('select, input, textarea, button').forEach((node) => node.remove());
      return copy.textContent;
    };
    const labelOf = (el) => (el.getAttribute('aria-label') || (el.labels && el.labels[0] ? ownText(el.labels[0]) : '')
      || el.getAttribute('placeholder') || '').trim().split('\n')[0].slice(0, 60);
    const unique = (items) => [...new Set(items.filter(Boolean))].slice(0, 40);
    const base = root && root.querySelectorAll ? root : document;
    return {
      buttons: unique([...base.querySelectorAll('button, [role="button"], [role="tab"], a[href], input[type="submit"]')].filter(visible).map(name)),
      fields: unique([...base.querySelectorAll('input:not([type="hidden"]):not([type="submit"]):not([type="button"]), select, textarea, [role="combobox"]')]
        .filter(visible).map(labelOf)),
    };
  }).catch(() => ({ buttons: [], fields: [] }));
}

// Pickers and tabs are not buttons: look in the open dialog first, then the page, then any open list.
async function findControl(page, target) {
  const rx = new RegExp(escapeRegExp(target), 'i');
  const scope = await activeScope(page);
  const scopes = scope === page ? [page] : [scope, page];
  for (const where of scopes) {
    for (const role of ['button', 'combobox', 'tab', 'checkbox', 'switch']) {
      const found = where.getByRole(role, { name: rx }).first();
      if (await found.count()) return found;
    }
    for (const role of ['button', 'combobox']) {
      const found = where.getByRole(role).filter({ hasText: rx }).first();
      if (await found.count()) return found;
    }
  }
  for (const role of ['option', 'menuitemradio', 'menuitemcheckbox', 'menuitem']) {
    const found = page.getByRole(role, { name: rx }).first();
    if (await found.count()) return found;
  }
  return null;
}

function fieldValue(data, fieldPath) {
  let current = data;
  for (const part of fieldPath.split('.')) {
    if (current === null || current === undefined) return undefined;
    current = Array.isArray(current) && /^\d+$/.test(part) ? current[Number(part)] : current[part];
  }
  return current;
}

function savedValue(name) {
  if (!(name in result.values)) throw new Error(`No saved value named "${name}"; capture it in an earlier action`);
  return result.values[name];
}

function expectedValue(value) {
  return typeof value === 'string' && value.startsWith('$') ? savedValue(value.slice(1)) : value;
}

function isEmpty(value) {
  return value === null || value === undefined || value === '' || (Array.isArray(value) && value.length === 0);
}

// Fixed comparisons only. The expected side comes from the plan or from values saved earlier in this run.
function evaluateCheck(check, actual) {
  const show = (value) => JSON.stringify(value === undefined ? null : value);
  const expected = check.value === undefined || check.value === null ? check.value : expectedValue(check.value);
  switch (check.op) {
    case 'equals':
      return { passed: String(actual) === String(expected), expected, label: `${check.field} equals ${show(expected)}` };
    case 'not_equals':
      return { passed: String(actual) !== String(expected), expected: `not ${show(expected)}`, label: `${check.field} is not ${show(expected)}` };
    case 'empty':
      return { passed: isEmpty(actual), expected: 'empty', label: `${check.field} is empty` };
    case 'not_empty':
      return { passed: !isEmpty(actual), expected: 'filled in', label: `${check.field} is filled in` };
    case 'contains': {
      const passed = Array.isArray(actual) ? actual.map(String).includes(String(expected)) : String(actual ?? '').includes(String(expected));
      return { passed, expected: `contains ${show(expected)}`, label: `${check.field} contains ${show(expected)}` };
    }
    case 'increased_by': {
      const before = savedValue(check.base);
      const target = before === null || before === undefined ? null : Number(before) + Number(expected);
      const passed = target !== null && Number(actual) === target;
      return { passed, expected: target, label: `${check.field} increased by ${expected} from ${check.base} (${show(before)})` };
    }
    case 'unchanged': {
      const before = savedValue(check.base);
      return { passed: !isEmpty(before) && String(actual) === String(before), expected: before, label: `${check.field} unchanged from ${check.base} (${show(before)})` };
    }
    case 'matches_rule':
      // The server computes the expected value from the project's rule after the run, using the values known now.
      return { passed: null, rule: check.value, label: `${check.field} matches rule ${check.value}` };
    default:
      throw new Error(`Unknown data check "${check.op}"`);
  }
}

function runChecks(entry, prefix, checks, read) {
  for (const check of checks) {
    const raw = read(check.field);
    const actual = raw === undefined ? null : raw;
    let outcome;
    try {
      outcome = evaluateCheck(check, actual);
    } catch (error) {
      outcome = { passed: false, label: `${check.field} ${check.op}`, error: error.message };
    }
    const item = {
      label: `${prefix}: ${outcome.label}`,
      passed: outcome.passed,
      actual,
      detail: outcome.error || `actual ${JSON.stringify(actual)}`,
    };
    if (outcome.expected !== undefined) item.expected = outcome.expected;
    if (outcome.rule) Object.assign(item, { rule: outcome.rule, values: { ...result.values } });
    entry.checks.push(item);
  }
}

async function apiCheck(page, action, entry) {
  const headers = lastAuthorization ? { authorization: lastAuthorization } : {};
  const response = await page.context().request.get(new URL(action.path, API_ORIGIN).toString(), { headers, timeout: 15000 });
  const ok = response.status() < 400;
  entry.checks.push({ label: `Data read GET ${action.path}`, passed: ok, detail: `HTTP ${response.status()}` });
  if (!ok) return;
  let data;
  try {
    data = await response.json();
  } catch (_) {
    entry.checks.push({ label: `Data read GET ${action.path} returns JSON`, passed: false, detail: 'response is not JSON' });
    return;
  }
  for (const [name, field] of Object.entries(action.save || {})) {
    const value = fieldValue(data, field);
    result.values[name] = value === undefined ? null : value;
    entry.checks.push({ label: `Saved ${name} from ${field}`, passed: value !== undefined, detail: JSON.stringify(result.values[name]) });
  }
  runChecks(entry, 'Data', action.checks || [], (field) => fieldValue(data, field));
}

// Waits until lists on screen stop showing a loading row or a processing overlay. False when still busy at the end.
async function waitForLists(page, ms = 15000) {
  try { await page.waitForLoadState('networkidle', { timeout: Math.min(ms, 10000) }); } catch (_) { /* busy pages are fine */ }
  const deadline = Date.now() + (stepBlocked.length ? 2000 : ms);
  let quiet = 0;
  for (;;) {
    // Busy: a "Loading/Processing" row, a DataTables processing box, a spinner over the first list, or a greyed-out list.
    const busy = await page.evaluate(() => {
      const shown = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.height > 0 && r.width > 0 && s.display !== 'none' && s.visibility !== 'hidden' && Number(s.opacity) > 0.05; };
      const loadingRow = [...document.querySelectorAll('table tbody tr')].some((tr) => tr.cells.length === 1 && /^(loading|processing)\b/i.test(tr.innerText.trim()));
      if (loadingRow || [...document.querySelectorAll('.dataTables_processing, .dt-processing')].some(shown)) return true;
      const table = [...document.querySelectorAll('table')].find((t) => t.tHead && shown(t));
      if (!table) return false;
      const box = table.getBoundingClientRect();
      const over = (el) => { const r = el.getBoundingClientRect(); return r.left < box.right && r.right > box.left && r.top < box.bottom && r.bottom > box.top; };
      const spinner = [...document.querySelectorAll('.spinner-border, .spinner-grow, [class*="spinner"], [class*="loader"], [class*="loading"]')]
        .some((el) => shown(el) && over(el) && el.getBoundingClientRect().width < 200);
      let greyed = false;
      for (let el = table, i = 0; el && i < 5; el = el.parentElement, i += 1) {
        if (Number(getComputedStyle(el).opacity) < 0.9) greyed = true;
      }
      return spinner || greyed;
    }).catch(() => false);
    quiet = busy ? 0 : quiet + 1;
    if (quiet >= 2) return true;
    if (Date.now() > deadline) return !busy;
    await page.waitForTimeout(400);
  }
}

// The first data list on screen: column names (bottom header row wins; spans honoured, so grouped headers line up),
// the visible rows' cell texts, and the totals from an "of N entries" line when the list shows one.
async function readList(page) {
  const scope = await activeScope(page);
  return scope.evaluate((root) => {
    const base = root && root.querySelectorAll ? root : document;
    const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const tables = [...base.querySelectorAll('table')].filter((t) => visible(t) && t.tHead && t.tHead.rows.length);
    const head = tables.find((t) => [...t.tHead.rows].some((tr) => tr.innerText.trim()));
    if (!head) return null;
    const body = head.tBodies.length && head.tBodies[0].rows.length ? head
      : tables.slice(tables.indexOf(head) + 1).find((t) => t.tBodies.length && t.tBodies[0].rows.length) || head;
    const grid = [];
    [...head.tHead.rows].forEach((tr, r) => {
      grid[r] = grid[r] || [];
      let c = 0;
      for (const cell of tr.cells) {
        while (grid[r][c] !== undefined) c += 1;
        for (let dr = 0; dr < cell.rowSpan; dr += 1) {
          for (let dc = 0; dc < cell.colSpan; dc += 1) {
            grid[r + dr] = grid[r + dr] || [];
            grid[r + dr][c + dc] = cell.innerText.trim();
          }
        }
        c += cell.colSpan;
      }
    });
    const width = Math.max(0, ...grid.map((row) => row.length));
    const columns = [];
    for (let c = 0; c < width; c += 1) {
      const texts = grid.map((row) => row[c] || '').filter(Boolean);
      columns.push({ name: texts[texts.length - 1] || '', full: [...new Set(texts)].join(' ') });
    }
    const rawRows = body.tBodies.length ? [...body.tBodies[0].rows] : [];
    const loading = rawRows.some((tr) => tr.cells.length === 1 && /^(loading|processing)\b/i.test(tr.innerText.trim()));
    const rows = rawRows.filter((tr) => tr.cells.length > 1).slice(0, 200).map((tr) => [...tr.cells].map((td) => td.innerText.trim().slice(0, 200)));
    const text = (base === document ? document.body : base).innerText || '';
    const of = /\bof\s+([\d,]+)\s+(?:entries|results|records|items|rows)\b/i.exec(text);
    const from = /filtered from\s+([\d,]+)/i.exec(text);
    const num = (m) => (m ? Number(m[1].replace(/,/g, '')) : null);
    return { columns, rows, loading, total: num(of), unfiltered: num(from) };
  }).catch(() => null);
}

function findColumn(list, name) {
  const want = name.trim().toLowerCase().replace(/\s+/g, ' ');
  if (!want) return -1;
  const cols = list.columns.map((col) => ({ name: col.name.toLowerCase(), full: col.full.toLowerCase() }));
  let index = cols.findIndex((col) => col.name === want);
  if (index < 0) index = cols.findIndex((col) => col.full === want || col.full.endsWith(` ${want}`) && col.full.startsWith(want.split(' ')[0]));
  if (index < 0) index = cols.findIndex((col) => col.name.startsWith(want));
  return index;
}

function listSize(list) {
  return list.total !== null ? list.total : list.rows.length;
}

// Every visible row must show value in column. Only the rows on the current page of the list can be read.
function rowsCheck(list, column, value, match, label) {
  const index = findColumn(list, column);
  if (index < 0) {
    const names = list.columns.map((col) => col.name).filter(Boolean).slice(0, 25).join(', ');
    return { label, passed: false, detail: `The list has no column named "${column}". Columns: ${names || 'none'}` };
  }
  if (!list.rows.length) {
    return { label, passed: null, result: 'NEEDS_EXPECTATION', detail: 'The list is empty, so there were no rows to check' };
  }
  const want = value.trim().toLowerCase();
  const misses = [];
  list.rows.forEach((row, i) => {
    const cell = (row[index] || '').toLowerCase();
    if (match === 'equals' ? cell !== want : !cell.includes(want)) misses.push(`row ${i + 1} shows "${(row[index] || '').slice(0, 40)}"`);
  });
  const shown = list.rows.length;
  const partial = list.total !== null && list.total > shown ? ` (the ${shown} rows on this page of ${list.total})` : '';
  return {
    label,
    passed: misses.length === 0,
    expected: `every row ${match === 'equals' ? 'is' : 'contains'} "${value}"`,
    actual: `${shown - misses.length} of ${shown} rows`,
    detail: misses.length ? `${misses.length} of ${shown} rows do not match${partial}: ${misses.slice(0, 5).join('; ')}`
      : `all ${shown} rows match${partial}`,
  };
}

// After a filter is chosen: the list must finish loading, and when it has a column for the filter, every row must
// match the chosen option. Without such a column PIOS says so instead of claiming the filter worked.
async function autoFilterCheck(page, entry, action, control) {
  const meta = await control.evaluate((el) => ({
    name: el.getAttribute('name') || '',
    first: el.options && el.options[0] ? el.options[0].text.trim() : '',
    aria: el.getAttribute('aria-label') || '',
  }), null, { timeout: 3000 }).catch(() => ({ name: '', first: '', aria: '' }));
  const settled = await waitForLists(page);
  const list = await readList(page);
  if (!list) return;
  const label = `Filter ${action.label} = "${action.value}"`;
  if (!settled || list.loading) {
    entry.checks.push(stepBlocked.length
      ? { label: `${label}: list loaded`, passed: null, result: 'NEEDS_EXPECTATION', detail: 'The list did not load because PIOS blocked a request it sent (see Blocked requests)' }
      : { label: `${label}: list loaded`, passed: false, detail: 'The list was still loading 15 s after the filter was chosen' });
    return;
  }
  const names = [action.label, meta.name.replace(/\[\]$/, '').replace(/_?id$/i, '').replace(/^master_/i, '').replace(/_/g, ' '), meta.aria];
  if (meta.first && meta.first.toLowerCase() !== String(action.value || '').toLowerCase()) names.push(meta.first);
  const column = names.map((name) => (name || '').trim()).find((name) => name && findColumn(list, name) >= 0);
  const size = listSize(list);
  const sizeText = list.unfiltered !== null ? `${size} of ${list.unfiltered} entries` : `${size} entries`;
  if (!column) {
    entry.checks.push({
      label: `${label}: list shows ${sizeText} (rows not checked)`, passed: null, result: 'INFO', actual: sizeText,
      detail: `The list now shows ${sizeText}. It has no column for "${action.label}", so PIOS cannot confirm each row matches; check a few rows in the screenshot.`,
    });
    return;
  }
  entry.checks.push(rowsCheck(list, column, String(action.value || ''), 'contains', `${label}: rows match`));
}

async function runActions(page, step, entry) {
  const actions = step.actions || [];
  if (!actions.length) return;
  for (const action of actions) {
    if (action.type === 'click' && action.target) {
      const btn = await findControl(page, action.target);
      if (btn) {
        if (await btn.isDisabled({ timeout: 3000 })) {
          throw new Error(`Button "${action.target}" is disabled, so it could not be clicked`);
        }
        await btn.click({ timeout: 10000 });
      } else {
        throw new Error(`No button named "${action.target}" was found`);
      }
      entry.checks.push({ label: `Click "${action.target}"`, passed: true, detail: 'clicked' });
      await page.waitForTimeout(400);
    } else if (action.type === 'fill' && action.label) {
      // "env:NAME" means the value comes from the environment variable NAME (secrets). It is never logged.
      const fromEnv = (action.value || '').startsWith('env:');
      const value = fromEnv ? process.env[action.value.slice(4)] : (action.value || '');
      if (fromEnv && !value) throw new Error(`Environment variable ${action.value.slice(4)} is not set on the PIOS core`);
      const rx = new RegExp(`^${escapeRegExp(action.label)}\\b`, 'i');
      const scope = await activeScope(page);
      let field = scope.getByLabel(rx).first();
      if (!(await field.count())) field = scope.getByPlaceholder(rx).first();
      if (!(await field.count())) field = scope.locator(`input[name="${action.label.replace(/["\\]/g, '\\$&')}"], textarea[name="${action.label.replace(/["\\]/g, '\\$&')}"]`).first();
      if (!(await field.count())) throw new Error(`No field labelled "${action.label}" was found`);
      // What the field held before typing: shows whether the app carried the value over (usability review).
      const previous = fromEnv ? null : await field.inputValue({ timeout: 3000 }).catch(() => null);
      await field.fill(value || '', { timeout: 10000 });
      entry.checks.push({
        label: `Fill "${action.label}"`, passed: true, previous,
        detail: fromEnv ? 'entered value from an environment variable (not shown)' : `entered "${(action.value || '').slice(0, 60)}"`,
      });
    } else if (action.type === 'select' && action.label) {
      const rx = new RegExp(`^${escapeRegExp(action.label)}\\b`, 'i');
      const scope = await activeScope(page);
      let control = scope.getByLabel(rx).first();
      if (!(await control.count())) control = scope.locator(`select[name="${action.label.replace(/["\\]/g, '\\$&')}"]`).first();
      if (!(await control.count())) throw new Error(`No field labelled "${action.label}" was found`);
      const previous = await control.evaluate((el) => (el.selectedOptions && el.selectedOptions[0] ? el.selectedOptions[0].label : null), null, { timeout: 3000 }).catch(() => null);
      // A filter usually reloads the list with a request; wait for it before reading the list, or 6 s if none comes.
      const reload = page.waitForResponse((response) => ['xhr', 'fetch'].includes(response.request().resourceType()), { timeout: 6000 }).catch(() => null);
      await control.selectOption({ label: action.value || '' }, { timeout: 10000 });
      await reload;
      entry.checks.push({ label: `Select "${action.label}"`, passed: true, previous, detail: `selected "${action.value || ''}"` });
      await autoFilterCheck(page, entry, action, control);
    } else if ((action.type === 'expect_disabled' || action.type === 'expect_enabled') && action.target) {
      const btn = await findControl(page, action.target);
      if (!btn) throw new Error(`No control named "${action.target}" was found`);
      const disabled = await btn.isDisabled({ timeout: 10000 });
      const passed = action.type === 'expect_disabled' ? disabled : !disabled;
      entry.checks.push({
        label: `Button "${action.target}" is ${action.type === 'expect_disabled' ? 'disabled' : 'enabled'}`,
        passed,
        detail: disabled ? 'button is disabled' : 'button is enabled',
      });
    } else if (action.type === 'upload' && action.value) {
      // Only a CSV file from the QA upload folder (validated by the server before the run).
      const scope = await activeScope(page);
      const input = scope.locator('input[type="file"]').first();
      if (!(await input.count())) throw new Error('No file upload control was found on this screen');
      await input.setInputFiles(action.value, { timeout: 10000 });
      entry.checks.push({ label: 'Upload CSV file', passed: true, detail: `selected ${path.basename(action.value)}` });
      await page.waitForTimeout(1200);
    } else if (action.type === 'press' && action.key) {
      await page.keyboard.press(action.key);
      await page.waitForTimeout(300);
    } else if (action.type === 'wait') {
      await page.waitForTimeout(action.ms || 1000);
      entry.wait_ms += action.ms || 1000;
    } else if (action.type === 'api_check') {
      await apiCheck(page, action, entry);
    } else if (action.type === 'capture_text') {
      const text = await page.evaluate(() => (document.body ? document.body.innerText : ''));
      const match = new RegExp(action.pattern, 'i').exec(text);
      if (!match) throw new Error(`Text matching /${action.pattern}/ was not found on screen`);
      const raw = match[1].trim();
      // "1,234.50", "$ 12.5" and "-₹40" are stored as numbers; anything else stays text.
      const numeric = raw.replace(/[,\s]/g, '').replace(/^(-?)[^\d.-]+/, '$1');
      result.values[action.save_as] = /^-?\d+(\.\d+)?$/.test(numeric) ? Number(numeric) : raw;
      entry.checks.push({ label: `Saved ${action.save_as} from screen`, passed: true, detail: `"${match[0].trim()}" -> ${JSON.stringify(result.values[action.save_as])}` });
    } else if (action.type === 'compare') {
      runChecks(entry, 'Compare', action.checks || [], (field) => result.values[field]);
    } else if (action.type === 'rows_check') {
      const label = `Every row: ${action.label} ${action.match === 'equals' ? 'is' : 'contains'} "${action.value}"`;
      const settled = await waitForLists(page);
      const list = await readList(page);
      if (!list) entry.checks.push({ label, passed: false, detail: 'No list (table) was found on this screen' });
      else if (!settled || list.loading) {
        entry.checks.push(stepBlocked.length
          ? { label, passed: null, result: 'NEEDS_EXPECTATION', detail: 'The list did not load because PIOS blocked a request it sent (see Blocked requests)' }
          : { label, passed: false, detail: 'The list was still loading after 15 s' });
      } else entry.checks.push(rowsCheck(list, action.label, action.value, action.match || 'contains', label));
    } else if (action.type === 'count_rows') {
      const settled = await waitForLists(page);
      const list = await readList(page);
      if (!list) throw new Error('No list (table) was found on this screen to count');
      if (!settled || list.loading) throw new Error(stepBlocked.length ? 'The list did not load because PIOS blocked a request it sent' : 'The list was still loading after 15 s');
      result.values[action.save_as] = listSize(list);
      entry.checks.push({
        label: `Saved ${action.save_as} from list`, passed: true,
        detail: `${listSize(list)} ${list.total !== null ? 'entries (from the list\'s "of N entries" line)' : 'rows shown'}${list.unfiltered !== null ? `, filtered from ${list.unfiltered}` : ''}`,
      });
    }
  }
}

async function runStep(page, step, index) {
  const entry = { index, name: step.name, path: step.path, test_type: step.test_type || 'Functional', status: 'PASS', http_status: null, checks: [], error: null, screenshot: null, wait_ms: 0 };
  result.steps.push(entry);
  const startedAt = Date.now();
  const serverErrors = [];
  const refusedWrites = [];
  const pendingChanges = [];
  const onResponse = (response) => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${shortPath(response.url())}`);
    const method = response.request().method();
    if (READ_METHODS.has(method)) return;
    if (method === 'POST' && READ_PATHS.has(shortPath(response.url()))) return;
    const line = `${method} ${shortPath(response.url())} -> HTTP ${response.status()}`;
    if (response.status() >= 400) {
      refusedWrites.push(line);
      return;
    }
    const marked = bodyCarriesMark(response.request());
    const reading = response.text().then((body) => {
      let id = null;
      try {
        const parsed = JSON.parse(body);
        id = typeof parsed === 'string' ? parsed : (parsed && parsed.id) || null;
      } catch (_) { /* not JSON */ }
      if (id && marked) createdIds.add(String(id));
      result.changes.push({ step: index, change: id ? `${line} (id ${id})` : line });
    }).catch(() => result.changes.push({ step: index, change: line }));
    pendingChanges.push(reading);
    readingIds.add(reading);
    reading.finally(() => readingIds.delete(reading));
  };
  const onConsole = (message) => { if (message.type() === 'error') result.console_errors += 1; };
  page.on('response', onResponse);
  page.on('console', onConsole);
  // The write window belongs to this step only; it is closed again in the finally below.
  allowWrites = mode === 'full' && step.writes_data === true;
  stepUnmarked = [];
  stepBlocked = [];
  try {
    const response = await page.goto(step.path, { waitUntil: 'domcontentloaded', timeout: 30000 });
    entry.http_status = response ? response.status() : null;
    try { await page.waitForLoadState('networkidle', { timeout: 10000 }); } catch (_) { /* busy pages are fine */ }
    entry.load_ms = Date.now() - startedAt;
    try { const opened = new URL(page.url()); entry.opened_path = opened.pathname + opened.search; } catch (_) { entry.opened_path = null; }
    if (SESSION_FILE && LOGIN_PATH.test(entry.opened_path || '') && !LOGIN_PATH.test(step.path)) {
      sessionExpired = true;
      entry.blocked = true;
      throw new Error(`The saved sign-in has expired: the site opened ${entry.opened_path} instead of ${step.path}. Sign in again in Settings, then run again.`);
    }
    await runActions(page, step, entry);

    const expected = step.expect_text || [];
    const deadline = Date.now() + 15000;
    let bodyText = '';
    for (;;) {
      bodyText = await page.evaluate(() => (document.body ? document.body.innerText : ''));
      if (expected.every((text) => bodyText.includes(text)) || Date.now() > deadline) break;
      await page.waitForTimeout(500);
    }

    const httpOk = entry.http_status !== null && entry.http_status < 400;
    entry.checks.push({ label: 'HTTP status below 400', passed: httpOk, detail: `HTTP ${entry.http_status}` });
    for (const text of expected) {
      const found = bodyText.includes(text);
      entry.checks.push({ label: `Shows "${text}"`, passed: found, detail: found ? 'found on screen' : 'not found on screen' });
    }
    const defaults = [...DEFAULT_FORBID, ...(plan.error_texts || [])].filter((text) => !expected.includes(text));
    for (const text of new Set([...defaults, ...(step.forbid_text || [])])) {
      const hidden = !bodyText.includes(text);
      entry.checks.push({ label: `Does not show "${text}"`, passed: hidden, detail: hidden ? 'not on screen' : 'text is on screen' });
    }
    entry.checks.push({
      label: 'No server errors (5xx) during this screen',
      passed: serverErrors.length === 0,
      detail: serverErrors.length === 0 ? 'none' : serverErrors.slice(0, 5).join('; '),
    });
    if (allowWrites) {
      entry.checks.push({
        label: `Every write targets a ${plan.record_prefix || 'QA-TEST'} record`,
        passed: stepUnmarked.length === 0,
        detail: stepUnmarked.length === 0 ? 'none blocked'
          : `blocked writes with no ${plan.record_prefix || 'QA-TEST'} marker: ${stepUnmarked.slice(0, 5).join('; ')}`,
      });
    }
    if (stepBlocked.length) {
      entry.checks.push({
        label: 'Blocked requests: this screen may not have shown its data',
        passed: null,
        result: 'NEEDS_EXPECTATION',
        blocked: stepBlocked.slice(0, 10),
        detail: `PIOS blocked ${stepBlocked.slice(0, 5).join('; ')} as a possible save. If a request only loads data, mark it "Only reads data" and run again.`,
      });
    }
    const allowRefusal = step.allow_write_errors === true;
    entry.checks.push({
      label: 'No save request was refused (HTTP 4xx/5xx)',
      passed: allowRefusal || refusedWrites.length === 0,
      detail: refusedWrites.length === 0 ? 'none'
        : `${refusedWrites.slice(0, 5).join('; ')}${allowRefusal ? ' (expected by this step)' : ''}`,
    });
  } catch (error) {
    entry.error = `${error.name}: ${String(error.message).split('\n')[0].slice(0, 300)}`;
    entry.checks.push({ label: 'Screen loads', passed: false, detail: entry.error });
    // What the screen offered instead, so PIOS can propose a fix for a renamed control. Names only, never values.
    if (/^No (button|field|control) (named|labelled) /.test(String(error.message))) entry.available = await visibleControls(page);
  } finally {
    allowWrites = false;
    await Promise.allSettled(pendingChanges);
    page.removeListener('response', onResponse);
    page.removeListener('console', onConsole);
    entry.duration_ms = Date.now() - startedAt;
  }

  const shot = path.join(outDir, `step-${index}.png`);
  try {
    await page.screenshot({ path: shot, fullPage: true });
    entry.screenshot = shot;
  } catch (_) {
    entry.error = entry.error || 'Could not take a screenshot';
  }
  // passed === null is a rule check the server resolves after the run.
  entry.status = entry.blocked ? 'BLOCKED' : entry.error || entry.checks.some((check) => check.passed === false) ? 'FAIL' : 'PASS';
  delete entry.blocked;
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, baseURL: process.env.QA_OS_TARGET_URL, ...(SESSION_FILE ? { storageState: SESSION_FILE } : {}) });
    const page = await context.newPage();
    context.on('request', (request) => {
      try {
        const auth = request.headers().authorization;
        if (auth && WRITE_ORIGINS.has(new URL(request.url()).origin)) lastAuthorization = auth;
      } catch (_) { /* ignore unparsable URLs */ }
    });
    await page.route('**/*', async (route) => {
      const request = route.request();
      const method = request.method();
      const url = request.url();
      // Local-only URLs never leave the browser. Everything else must stay on an approved origin, for reads too.
      if (/^(data|blob|about):/i.test(url)) return route.continue();
      let origin = null;
      try { origin = new URL(url).origin; } catch (_) { /* unparsable URL is treated as off-site */ }
      const sameOrigin = origin !== null && WRITE_ORIGINS.has(origin);
      if (!sameOrigin) {
        result.blocked_offsite += 1;
        const entry = `${method} ${origin || '(unknown origin)'} ${shortPath(url)}`;
        if (!result.blocked_offsite_urls.includes(entry) && result.blocked_offsite_urls.length < 20) {
          result.blocked_offsite_urls.push(entry);
        }
        return route.abort();
      }
      if (READ_METHODS.has(method)) return route.continue();
      if (signInWindow) { result.sign_in_writes += 1; return route.continue(); }
      const pathname = shortPath(url);
      if (method === 'POST' && READ_PATHS.has(pathname)) {
        result.read_posts += 1;
        if (!result.read_post_urls.includes(pathname) && result.read_post_urls.length < 20) result.read_post_urls.push(pathname);
        return route.continue();
      }
      if (IGNORED_PATHS.has(pathname)) {
        result.ignored_posts += 1;
        return route.abort();
      }
      if (!allowWrites) {
        result.blocked_writes += 1;
        const entry = `${method} ${pathname}`;
        if (!result.blocked_write_urls.includes(entry) && result.blocked_write_urls.length < 20) {
          result.blocked_write_urls.push(entry);
        }
        if (!stepBlocked.includes(entry)) stepBlocked.push(entry);
        return route.abort();
      }
      // A page can use a new record's id before PIOS has read the response that created it, so finish those reads first.
      if (!SANDBOX_ORIGINS.has(origin) && !targetsTestRecord(request) && readingIds.size) {
        await Promise.race([Promise.allSettled([...readingIds]), new Promise((resolve) => setTimeout(resolve, 5000))]);
      }
      // Approved payment or broker sandboxes hold no real records, so they need no prefix.
      if (SANDBOX_ORIGINS.has(origin) || targetsTestRecord(request)) {
        result.allowed_writes += 1;
        const entry = `${method} ${shortPath(url)}`;
        if (!result.allowed_write_urls.includes(entry) && result.allowed_write_urls.length < 20) result.allowed_write_urls.push(entry);
        return route.continue();
      }
      result.blocked_unmarked += 1;
      const entry = `${method} ${shortPath(request.url())}`;
      stepUnmarked.push(entry);
      if (!result.blocked_unmarked_urls.includes(entry) && result.blocked_unmarked_urls.length < 20) {
        result.blocked_unmarked_urls.push(entry);
      }
      return route.abort();
    });

    const needsSignIn = Boolean(plan.demo_account || plan.login_role);
    if (needsSignIn) {
      const signedIn = plan.demo_account ? await demoLogin(page, plan.demo_account) : await login(page);
      if (!signedIn) {
        for (const [i, step] of plan.steps.entries()) {
          result.steps.push({ index: i + 1, name: step.name, path: step.path, status: 'BLOCKED', http_status: null, checks: [], error: 'Not run: sign-in did not complete', screenshot: null });
        }
        emit();
        return;
      }
    } else {
      result.login = { status: 'SKIPPED', detail: 'No sign-in required' };
    }

    // A stop request is honoured between steps, so a write step is never cut off half-way.
    const stopFile = path.join(path.dirname(process.env.QA_OS_LIVE_PLAN), 'stop.flag');
    for (const [i, step] of plan.steps.entries()) {
      if (fs.existsSync(stopFile)) {
        result.stopped = 'Stopped by user';
        result.steps.push({ index: i + 1, name: step.name, path: step.path, status: 'BLOCKED', http_status: null, checks: [], error: 'Not run: stopped by user', screenshot: null });
        continue;
      }
      if (sessionExpired) {
        result.steps.push({ index: i + 1, name: step.name, path: step.path, status: 'BLOCKED', http_status: null, checks: [], error: 'Not run: the saved sign-in has expired', screenshot: null });
        continue;
      }
      await runStep(page, step, i + 1);
    }
    result.session_expired = sessionExpired;
    if (SESSION_FILE && !sessionExpired) {
      try {
        const temp = `${SESSION_FILE}.tmp`;
        await context.storageState({ path: temp });
        fs.renameSync(temp, SESSION_FILE);
        result.session_refreshed = true;
      } catch (_) { result.session_refreshed = false; }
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
