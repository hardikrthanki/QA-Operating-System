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

const result = { login: null, sign_in_writes: 0, allowed_writes: 0, allowed_write_urls: [], blocked_writes: 0, blocked_write_urls: [], blocked_unmarked: 0, blocked_unmarked_urls: [], blocked_offsite: 0, blocked_offsite_urls: [], read_posts: 0, read_post_urls: [], ignored_posts: 0, console_errors: 0, steps: [], changes: [], values: { ...(plan.values || {}), ...(plan.inputs || {}) }, fatal: null };
// UAT Testing rounds carry records and values from earlier checks and may switch roles between steps.
const ROUND = plan.round === true;
const ROLES = plan.roles || {};
const ROLE_SECRETS = process.env.QA_OS_ROLE_SECRETS ? JSON.parse(process.env.QA_OS_ROLE_SECRETS) : {};
let currentRole = plan.role || null;
const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;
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
const createdIds = new Set(ROUND ? (plan.created_ids || []).map(String) : []);
const readingIds = new Set();
let allowWrites = false;
let signInWindow = false;
let stepUnmarked = [];
// Requests blocked during the current screen that nobody has classified yet ("METHOD /path").
let stepBlocked = [];
// Saves the website accepted or refused during the current step, for the "Must ..." checks.
let stepAccepted = [];
let stepRefused = [];
let emitted = false;
// The app keeps its token in the browser, so data checks reuse the Authorization header of its own latest request.
let lastAuthorization = null;

function emit() {
  if (emitted) return;
  emitted = true;
  if (ROUND) result.created_ids = [...createdIds];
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
  if (segments.some((segment) => createdIds.has(segment))) return true;
  // A new record whose every referenced id was created by this round, for example an order for a QA-TEST dealer.
  if (ROUND && plan.linked_creates && request.method() === 'POST' && !segments.some((s) => new RegExp(UUID.source, 'i').test(s))) {
    let body = '';
    try { body = request.postData() || ''; } catch (_) { body = ''; }
    const ids = body.match(UUID) || [];
    if (ids.length && ids.every((id) => createdIds.has(id))) return true;
  }
  return false;
}

// An exception a person approved for this check: one method, one exact path and one role.
function approvedException(request) {
  if (!ROUND) return false;
  const pathname = shortPath(request.url());
  return (plan.write_exceptions || []).some((item) => item.method === request.method() && item.path === pathname
    && item.role === currentRole);
}

// Ids of records created by an allowed write. In rounds, records made under a test record are test records too.
function rememberCreated(parsed, marked, request) {
  const id = typeof parsed === 'string' ? parsed : (parsed && (parsed.id || (ROUND && parsed.data && parsed.data.id))) || null;
  if (!ROUND) {
    if (id && marked) createdIds.add(String(id));
    return id;
  }
  if (request.method() !== 'POST') return id;
  const parentOwned = shortPath(request.url()).split('/').some((segment) => createdIds.has(segment));
  // A record made through an approved exception is not tracked: the exception covers that one request only.
  if (!(marked || parentOwned || targetsTestRecord(request))) return id;
  if (id) createdIds.add(String(id));
  if (parsed && typeof parsed === 'object') {
    for (const key of ['fileAssetId', 'documentId', 'storageFileId', 'batchId', 'workflowInstanceId', 'instanceId']) {
      if (typeof parsed[key] === 'string' && parsed[key]) createdIds.add(parsed[key]);
    }
  }
  return id;
}

async function login(page, user = LOGIN_USER, pass = LOGIN_PASS) {
  if (!user || !pass) {
    result.login = { status: 'BLOCKED', detail: 'No login credentials were provided' };
    return false;
  }
  signInWindow = true;
  try {
    await page.goto('/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.getByLabel(/user ?name|email|login|mobile/i).first().fill(user, { timeout: 20000 });
    await page.getByLabel(/password/i).first().fill(pass, { timeout: 20000 });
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
  if (ROUND) {
    const open = page.locator('[role="dialog"]:visible, [role="alertdialog"]:visible').last();
    return (await open.count()) ? open : page;
  }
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
async function findControl(page, target, action = {}) {
  const rx = new RegExp(action.exact ? `^\\s*${escapeRegExp(target)}\\s*$` : escapeRegExp(target), 'i');
  const pick = (locator) => locator.nth((action.nth || 1) - 1);
  const scope = await activeScope(page);
  const scopes = scope === page ? [page] : [scope, page];
  for (const where of scopes) {
    for (const role of ['button', 'combobox', 'tab', 'checkbox', 'switch']) {
      const found = pick(where.getByRole(role, { name: rx }));
      if (await found.count()) return found;
    }
    for (const role of ['button', 'combobox']) {
      const found = pick(where.getByRole(role).filter({ hasText: rx }));
      if (await found.count()) return found;
    }
  }
  for (const role of ['option', 'menuitemradio', 'menuitemcheckbox', 'menuitem']) {
    const found = pick(page.getByRole(role, { name: rx }));
    if (await found.count()) return found;
  }
  if (ROUND) {
    for (const where of scopes) {
      for (const role of ['link', 'radio', 'treeitem']) {
        const found = pick(where.getByRole(role, { name: rx }));
        if (await found.count()) return found;
      }
    }
  }
  return null;
}

// "${name}" inside a value, target or path is replaced by a value saved earlier.
function fillIn(text) {
  if (typeof text !== 'string' || !text.includes('${')) return text;
  return text.replace(/\$\{([a-z][a-z0-9_]{0,39})\}/g, (_all, name) => {
    const value = savedValue(name);
    if (value === null || value === undefined) throw new Error(`Saved value "${name}" is empty`);
    return String(value);
  });
}

function resolveAction(action) {
  const out = { ...action };
  for (const key of ['target', 'label', 'value', 'path']) {
    if (key === 'value' && action.type === 'upload') continue;
    out[key] = fillIn(action[key]);
  }
  if (action.type === 'pick') out.key = fillIn(action.key);
  if (out.path && (!out.path.startsWith('/') || out.path.startsWith('//') || out.path.includes('://'))) {
    throw new Error('A saved value made the data path leave this site');
  }
  return out;
}

function resolvePath(text) {
  const value = fillIn(text);
  if (!value.startsWith('/') || value.startsWith('//') || value.includes('://') || value.includes('\\')) {
    throw new Error('A saved value made the page path leave this site');
  }
  return value;
}

async function findField(page, label, action = {}) {
  const rx = new RegExp(action.exact ? `^\\s*${escapeRegExp(label)}\\s*\\*?\\s*$` : `^${escapeRegExp(label)}${/\w$/.test(label) ? '\\b' : ''}`, 'i');
  const pick = (locator) => locator.nth((action.nth || 1) - 1);
  const scope = await activeScope(page);
  let field = pick(scope.getByLabel(rx));
  if (!(await field.count())) field = pick(scope.getByPlaceholder(rx));
  if (!(await field.count())) field = pick(scope.locator(`input[name="${label.replace(/["\\]/g, '\\$&')}"], textarea[name="${label.replace(/["\\]/g, '\\$&')}"]`));
  if (await field.count()) return field;
  if (!ROUND) return null;
  // A label that is not tied to its field: use the field in the same small group, as the site map does.
  const found = await (scope === page ? page.locator('body') : scope).evaluate((root, arg) => {
    const want = new RegExp(arg.source, 'i');
    document.querySelectorAll('[data-pios-field]').forEach((el) => el.removeAttribute('data-pios-field'));
    const labels = [...root.querySelectorAll('label')].filter((l) => l.getClientRects().length && want.test((l.innerText || '').trim()));
    const l = labels[arg.nth - 1];
    let box = l && l.parentElement;
    for (let i = 0; i < 3 && box; i += 1, box = box.parentElement) {
      const inside = [...box.querySelectorAll('input:not([type=hidden]), select, textarea, [role="combobox"]')];
      if (inside.length > 2) return false;
      if (inside.length) { inside[0].setAttribute('data-pios-field', '1'); return true; }
    }
    return false;
  }, { source: rx.source, nth: action.nth || 1 }).catch(() => false);
  return found ? page.locator('[data-pios-field="1"]').first() : null;
}

const OPTIONS = '[role=option]:visible,[cmdk-item]:visible,[role=menuitemradio]:visible,[role=menuitemcheckbox]:visible,[role=menuitem]:visible,[role=listbox] li:visible';

async function pickOption(page, action, entry) {
  const scope = await activeScope(page);
  let control = await findField(page, action.label, action);
  if (!control) control = await findControl(page, action.label, action);
  if (!control) {
    const near = scope.getByText(new RegExp(`^${escapeRegExp(action.label)}`, 'i')).first();
    if (await near.count()) {
      const beside = near.locator('xpath=following-sibling::*[self::button or @role="combobox" or self::select or self::input][1] | following-sibling::*//*[self::button or @role="combobox" or self::select]').first();
      if (await beside.count()) control = beside;
    }
  }
  if (!control) throw new Error(`No field labelled "${action.label}" was found`);
  const tag = await control.evaluate((el) => el.tagName.toLowerCase());
  const anyOption = ROUND && /^first option$/i.test(action.value);
  if (tag === 'select') {
    let choice = action.value;
    if (anyOption) {
      choice = await control.evaluate((el) => {
        const o = [...el.options].find((x) => !x.disabled && x.value !== '' && !/^(select|choose|--|—)/i.test(x.text.trim()));
        return o ? o.label : null;
      });
      if (!choice) throw new Error(`"${action.label}" offers no options to pick`);
    }
    await control.selectOption({ label: choice }, { timeout: 10000 });
    entry.checks.push({ label: `Pick "${action.label}"`, passed: true, detail: `picked "${choice}"` });
    return;
  }
  await control.click({ timeout: 10000 });
  await page.waitForTimeout(500);
  const want = new RegExp(action.exact ? `^\\s*${escapeRegExp(action.value)}\\s*$` : escapeRegExp(action.value), 'i');
  const options = page.locator(OPTIONS);
  await options.first().waitFor({ timeout: 4000 }).catch(() => {});
  if (anyOption) {
    const names = (await options.allInnerTexts()).map((t) => t.trim());
    const at = names.findIndex((t) => t && !/^(select|choose|none|no |loading|\+|add |create |new )/i.test(t));
    if (at < 0) {
      await page.keyboard.press('Escape').catch(() => {});
      throw new Error(`"${action.label}" offers no options to pick`);
    }
    await options.nth(at).click({ timeout: 10000 });
    await page.waitForTimeout(400);
    entry.checks.push({ label: `Pick "${action.label}"`, passed: true, detail: `picked "${names[at].slice(0, 60)}"` });
    return;
  }
  let option = options.filter({ hasText: want }).first();
  if (action.key || !(await option.count())) {
    const search = page.locator('[cmdk-input]:visible, [role=listbox] input:visible, [data-radix-popper-content-wrapper] input:visible, input[role=combobox]:focus').first();
    if (await search.count()) {
      await search.fill(action.key || action.value, { timeout: 5000 });
      await page.waitForTimeout(1200);
      option = options.filter({ hasText: want }).first();
    }
  }
  await option.waitFor({ timeout: 5000 }).catch(() => {});
  if (!(await option.count())) {
    const seen = (await options.allInnerTexts()).slice(0, 12).map((t) => t.trim().slice(0, 40)).join(', ');
    await page.keyboard.press('Escape').catch(() => {});
    throw new Error(`Option "${action.value}" was not offered by "${action.label}"${seen ? `. Offered: ${seen}` : ''}`);
  }
  await option.click({ timeout: 10000 });
  await page.waitForTimeout(400);
  entry.checks.push({ label: `Pick "${action.label}"`, passed: true, detail: `picked "${action.value}"` });
}

const MESSAGES = '[data-sonner-toast],[role=status],[role=alert],[aria-live],.Toastify__toast,.toast,[class*="toast" i],[class*="error" i],[class*="invalid" i]';

async function readMessages(page) {
  return page.evaluate((selector) => {
    const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const texts = [...document.querySelectorAll(selector)].filter(shown).map((el) => (el.innerText || '').trim().replace(/\s+/g, ' ')).filter((t) => t && t.length < 400);
    const invalid = [...document.querySelectorAll('input, select, textarea')].filter((el) => shown(el) && el.validity && !el.validity.valid && el.validationMessage).map((el) => el.validationMessage);
    return [...new Set([...texts, ...invalid])].slice(0, 20);
  }, MESSAGES).catch(() => []);
}

async function menuItems(page, wide = false) {
  return page.evaluate((all) => {
    const places = `nav, aside, [role=navigation], [role=menu]${all ? ', header, [role=banner], [role=menubar]' : ''}`;
    const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const roots = [...document.querySelectorAll(places)].filter(shown);
    const items = [];
    for (const root of roots) {
      if (root.parentElement && root.parentElement.closest(places)) continue;
      for (const el of root.querySelectorAll('a[href], button, [role=menuitem], [role=link], [role=treeitem]')) {
        if (!shown(el)) continue;
        const name = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim().split('\n')[0].trim();
        if (name) items.push(name.slice(0, 60));
      }
    }
    return items.slice(0, 120);
  }, wide).catch(() => []);
}

async function captureScreen(page) {
  const text = await page.evaluate(() => {
    const root = [...document.querySelectorAll('[role=dialog],[role=alertdialog]')].filter((e) => e.getClientRects().length).pop()
      || document.querySelector('main') || document.body;
    return (root ? root.innerText : '').replace(/\n{2,}/g, '\n').slice(0, 2500);
  }).catch(() => '');
  const controls = await visibleControls(page);
  return { text, buttons: controls.buttons, fields: controls.fields, messages: await readMessages(page), menu: await menuItems(page) };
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
  for (const raw of actions) {
    const action = resolveAction(raw);
    if (action.optional) {
      try {
        await runAction(page, action, entry);
      } catch (error) {
        entry.checks.push({ label: `Optional ${action.type.replace('_', ' ')} "${action.target || action.label || ''}"`, passed: null, result: 'INFO',
          detail: `skipped: ${String(error.message).split('\n')[0].slice(0, 160)}` });
      }
      continue;
    }
    await runAction(page, action, entry);
    if (ROUND && ['click', 'confirm', 'row_click', 'press', 'upload'].includes(action.type)) {
      entry.messages = [...new Set([...(entry.messages || []), ...(await readMessages(page))])].slice(-20);
    }
  }
}

const NEED = 'NEEDS_EXPECTATION';
const REFUSED_ACCESS = /\b(access denied|not authori[sz]ed|unauthori[sz]ed|forbidden|you (do not|don't) have (permission|access)|no access|not permitted|403)\b/i;

async function settleSaves() {
  if (readingIds.size) await Promise.race([Promise.allSettled([...readingIds]), new Promise((resolve) => setTimeout(resolve, 4000))]);
}

const accepted = () => stepAccepted.filter((item) => !item.refused);
const refusedLines = () => [...stepRefused, ...stepAccepted.filter((item) => item.refused).map((item) => `${item.line} (the reply says it failed)`)];

async function findRow(page, text) {
  const deadline = Date.now() + 10000;
  for (;;) {
    const cells = await page.evaluate((want) => {
      const rows = [...document.querySelectorAll('tr, [role=row], li, article, [class*="card" i]')].filter((r) => r.getClientRects().length && (r.innerText || '').toLowerCase().includes(want));
      rows.sort((a, b) => a.innerText.length - b.innerText.length);
      return rows.length ? rows[0].innerText.replace(/\s+/g, ' ').trim().slice(0, 600) : null;
    }, text.toLowerCase()).catch(() => null);
    if (cells !== null || Date.now() > deadline) return cells;
    await page.waitForTimeout(400);
  }
}

const plainText = (value) => String(value ?? '').toLowerCase().replace(/[\s,]+/g, '');
const asNumber = (value) => { const t = String(value ?? '').replace(/[,\s]/g, '').replace(/^(-?)[^\d.-]+/, '$1'); return /^-?\d+(\.\d+)?$/.test(t) ? Number(t) : null; };

function sameValue(actual, wanted) {
  const a = asNumber(actual);
  const b = asNumber(wanted);
  return a !== null && b !== null ? Math.abs(a - b) < 0.005 : plainText(actual).includes(plainText(wanted));
}

async function mustShow(page, action) {
  const label = action.label ? `Shows "${action.value}" beside "${action.label}"` : `Shows "${action.value}"`;
  const deadline = Date.now() + 8000;
  let actual = null;
  for (;;) {
    if (action.label) {
      const field = await findField(page, action.label);
      actual = field ? await field.inputValue({ timeout: 2000 }).catch(() => null) : null;
      if (actual === null || actual === '') {
        const text = await page.evaluate(() => (document.body ? document.body.innerText : ''));
        const match = new RegExp(`${escapeRegExp(action.label)}\\s*[:=]?\\s*([^\\n]{1,80})`, 'i').exec(text);
        if (match) actual = match[1].trim();
      }
      if (actual !== null && sameValue(actual, action.value)) return { label, passed: true, expected: action.value, actual, detail: `shown: ${actual}` };
    } else {
      const all = await page.evaluate(() => `${document.body ? document.body.innerText : ''}\n${[...document.querySelectorAll('input:not([type=password]), textarea, select')].filter((el) => el.getClientRects().length)
        .map((el) => (el.selectedOptions ? [...el.selectedOptions].map((o) => o.text).join(' ') : el.value)).join('\n')}`).catch(() => '');
      if (plainText(all).includes(plainText(action.value))) return { label, passed: true, expected: action.value, actual: action.value, detail: 'found on the screen' };
    }
    if (Date.now() > deadline) break;
    await page.waitForTimeout(400);
  }
  if (action.label && actual === null) return { label, passed: null, result: NEED, expected: action.value, actual, detail: `"${action.label}" was not found on this screen, so the value could not be read` };
  return { label, passed: false, expected: action.value, actual, detail: action.label ? `the screen shows "${String(actual).slice(0, 80)}"` : 'not found on the screen or in its fields' };
}

function orderOf(values) {
  const filled = values.filter((v) => v !== '');
  const numbers = filled.map(asNumber);
  const dates = filled.map((v) => Date.parse(v));
  const keys = numbers.every((n) => n !== null) ? numbers : dates.every((d) => !Number.isNaN(d)) ? dates : filled.map((v) => v.toLowerCase());
  if (new Set(keys).size < 2) return 'same';
  const cmp = (a, b) => (typeof a === 'string' ? a.localeCompare(b, undefined, { numeric: true }) : a - b);
  if (keys.every((k, i) => !i || cmp(keys[i - 1], k) <= 0)) return 'ascending';
  if (keys.every((k, i) => !i || cmp(keys[i - 1], k) >= 0)) return 'descending';
  return 'mixed';
}

async function mustSort(page, action) {
  const label = `Sorts by "${action.label}"`;
  await waitForLists(page, 8000);
  const header = page.locator('th, [role="columnheader"]').filter({ hasText: new RegExp(`^\\s*${escapeRegExp(action.label)}`, 'i') }).first();
  if (!(await header.count())) return { label, passed: null, result: NEED, detail: 'The list was empty or has no such column' };
  const offers = await header.evaluate((th) => th.hasAttribute('aria-sort') || Boolean(th.querySelector('button, a, [class*="sort" i], svg')) || /sort/i.test(th.className) || getComputedStyle(th).cursor === 'pointer');
  if (!offers) return { label, passed: null, result: 'INFO', detail: 'This column does not offer sorting' };
  const seen = [];
  for (let i = 0; i < 2; i += 1) {
    const inner = header.locator('button, a').first();
    await ((await inner.count()) ? inner : header).click({ timeout: 5000 });
    await page.waitForTimeout(700);
    await waitForLists(page, 8000);
    const list = await readList(page);
    const at = list ? findColumn(list, action.label) : -1;
    if (at < 0) return { label, passed: null, result: NEED, detail: 'The list could not be read after sorting' };
    seen.push(orderOf(list.rows.map((row) => row[at] || '')));
  }
  if (seen.every((s) => s === 'same')) return { label, passed: null, result: 'INFO', detail: 'Every row shows the same value, so the order cannot be told' };
  const passed = seen.some((s) => s === 'ascending' || s === 'descending') && !seen.includes('mixed');
  return passed ? { label, passed: true, detail: `order after each click: ${seen.join(', then ')}` }
    : { label, passed: null, result: NEED, detail: `order after each click: ${seen.join(', then ')}. Check whether this order is intended.` };
}

async function mustPage(page) {
  const label = 'Moves to the next page of the list';
  await waitForLists(page, 8000);
  const before = await readList(page);
  const next = page.getByRole('button', { name: /^(go to )?next( page)?$|^[›»>→]$/i }).or(page.getByRole('link', { name: /^(go to )?next( page)?$|^[›»>→]$/i })).last();
  if (!before || !(await next.count()) || await next.isDisabled().catch(() => true)) return { label, passed: null, result: 'INFO', detail: 'The list has only one page of data' };
  await next.click({ timeout: 5000 });
  await page.waitForTimeout(700);
  await waitForLists(page, 8000);
  const after = await readList(page);
  const passed = Boolean(after) && JSON.stringify(after.rows) !== JSON.stringify(before.rows);
  return { label, passed, detail: passed ? 'the rows changed' : 'the same rows are still shown' };
}

async function mustDeny(page, entry) {
  const label = 'Access is refused';
  let detail = '';
  const deadline = Date.now() + 6000;
  for (;;) {
    const here = new URL(page.url());
    const asked = new URL(entry.asked || entry.path, page.url());
    const text = await page.evaluate(() => ((document.querySelector('main') || document.body || {}).innerText || '').slice(0, 1500)).catch(() => '');
    if (entry.http_status === 401 || entry.http_status === 403 || entry.http_status === 404) detail = `the server answered HTTP ${entry.http_status}`;
    else if (here.pathname.replace(/\/+$/, '') !== asked.pathname.replace(/\/+$/, '')) detail = `the website sent this role to ${here.pathname}`;
    else if (REFUSED_ACCESS.test(text)) detail = `the screen says "${text.match(REFUSED_ACCESS)[0]}"`;
    else if (/\b(page not found|not found|404)\b/i.test(text)) detail = 'the screen says it was not found';
    if (detail) return { label, passed: true, detail };
    if (Date.now() > deadline) break;
    await page.waitForTimeout(500);
  }
  const reads = entry.reads_refused();
  if (reads.length) return { label, passed: null, result: NEED, detail: `The screen opened, but its data was refused (${reads.slice(0, 3).join(', ')}). Check that nothing private is shown.` };
  return { label, passed: false, detail: `the screen opened at ${new URL(page.url()).pathname}` };
}

async function mustFitPhone(page, entry) {
  const label = 'Fits a phone screen';
  const size = page.viewportSize();
  try {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(700);
    const wide = await page.evaluate(() => {
      const width = document.documentElement.clientWidth;
      const over = document.documentElement.scrollWidth - width;
      const names = over > 2 ? [...document.querySelectorAll('body *')].filter((el) => el.getClientRects().length && el.getBoundingClientRect().right > width + 2)
        .slice(0, 40).map((el) => el.getAttribute('aria-label') || el.id || el.tagName.toLowerCase()) : [];
      return { over, names: [...new Set(names)].slice(0, 5) };
    });
    entry.extra_shots = entry.extra_shots || [];
    if (entry.extra_shots.length < 6) {
      const file = path.join(outDir, `step-${entry.index}-${entry.extra_shots.length + 1}.png`);
      await page.screenshot({ path: file });
      entry.extra_shots.push({ label: 'Phone size', file });
    }
    return wide.over <= 2 ? { label, passed: true, detail: 'no sideways scrolling at 390 pixels wide' }
      : { label, passed: null, result: NEED, detail: `the page is ${wide.over} pixels too wide for a phone (${wide.names.join(', ')})` };
  } finally {
    if (size) await page.setViewportSize(size);
  }
}

async function mustNameControls(page) {
  const label = 'Controls and pictures have names for screen readers';
  const found = await page.evaluate(() => {
    const shown = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
    const named = (el) => Boolean((el.innerText || '').trim() || el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || el.getAttribute('title') || el.querySelector('img[alt]:not([alt=""]), svg title'));
    const buttons = [...document.querySelectorAll('button, a[href], [role=button]')].filter((el) => shown(el) && !named(el) && el.getAttribute('aria-hidden') !== 'true');
    const fields = [...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea')]
      .filter((el) => shown(el) && !(el.labels && el.labels.length) && !el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby') && !el.getAttribute('title'));
    const images = [...document.querySelectorAll('img')].filter((el) => shown(el) && !el.hasAttribute('alt'));
    return { buttons: buttons.length, fields: fields.map((el) => el.getAttribute('placeholder') || el.getAttribute('name') || 'field').slice(0, 5), fieldCount: fields.length, images: images.length };
  });
  const parts = [found.buttons && `${found.buttons} buttons or links without a name`, found.fieldCount && `${found.fieldCount} fields without a label (${found.fields.join(', ')})`,
    found.images && `${found.images} pictures without a description`].filter(Boolean);
  return parts.length ? { label, passed: null, result: NEED, detail: parts.join('; ') } : { label, passed: true, detail: 'none missing' };
}

async function mustRefuse(page, action, entry) {
  const label = `"${action.target}" does not save`;
  const button = await findControl(page, action.target, action);
  if (!button) throw new Error(`No button named "${action.target}" was found`);
  if (await button.isDisabled({ timeout: 3000 })) return { label, passed: true, detail: 'the button is not available until the form is corrected' };
  const unmarked = stepUnmarked.length;
  const before = new Set(await readMessages(page));
  await button.click({ timeout: 10000 });
  const started = Date.now();
  let messages = [];
  for (;;) {
    await page.waitForTimeout(300);
    messages = [...new Set([...messages, ...(await readMessages(page))])];
    const marked = await page.locator('[aria-invalid="true"]:visible').count().catch(() => 0);
    const elapsed = Date.now() - started;
    if (accepted().length || stepUnmarked.length > unmarked) break;
    if (elapsed > 1500 && (refusedLines().length || messages.some((m) => !before.has(m)) || marked)) break;
    if (elapsed > 5000) break;
  }
  await settleSaves();
  entry.messages = [...new Set([...(entry.messages || []), ...messages])].slice(-20);
  const marked = await page.locator('[aria-invalid="true"]:visible').count().catch(() => 0);
  const saved = accepted();
  if (saved.length) return { label, passed: false, expected: 'not saved', actual: 'saved', detail: `the website saved it: ${saved.map((s) => s.line).slice(0, 3).join('; ')}` };
  if (stepUnmarked.length > unmarked) {
    const sent = stepUnmarked.splice(unmarked);
    return { label, passed: null, result: NEED, detail: `The form sent ${sent[0]} without stopping it. PIOS blocked the request because it has no QA-TEST name, so whether the server refuses it is not known.` };
  }
  const why = [...refusedLines(), ...messages].slice(0, 3).join(' | ');
  if (why || marked) return { label, passed: true, expected: 'not saved', actual: 'not saved', detail: why || 'the field is marked as not valid' };
  return { label, passed: null, result: NEED, detail: 'Nothing was saved, but the screen gave no message explaining why' };
}

async function mustSave(entry, page) {
  const deadline = Date.now() + 10000;
  while (!accepted().length && !stepUnmarked.length && Date.now() < deadline) await page.waitForTimeout(300);
  await settleSaves();
  const saved = accepted();
  if (saved.length) return { label: 'The website saved it', passed: true, detail: saved.map((s) => s.line).slice(0, 3).join('; ') };
  const messages = [...new Set([...(entry.messages || []), ...(await readMessages(page))])];
  const why = [...refusedLines(), ...stepUnmarked.map((s) => `${s} was blocked because it has no QA-TEST name`), ...messages].slice(0, 4).join(' | ');
  return { label: 'The website saved it', passed: false, detail: `no save was accepted${why ? `: ${why}` : '. The form sent nothing and gave no message.'}` };
}

async function mustSaveOnce(page, action) {
  const label = `Double-clicking "${action.target}" saves once`;
  const button = await findControl(page, action.target, action);
  if (!button) throw new Error(`No button named "${action.target}" was found`);
  await button.dblclick({ timeout: 10000 });
  await page.waitForTimeout(3000);
  await settleSaves();
  const counts = {};
  for (const item of accepted()) counts[item.request] = (counts[item.request] || 0) + 1;
  const most = Math.max(0, ...Object.values(counts));
  if (!most) return { label, passed: false, detail: `no save was accepted${refusedLines().length ? `: ${refusedLines().slice(0, 3).join('; ')}` : ''}` };
  return { label, passed: most === 1, expected: 'one save', actual: `${most} saves`, detail: Object.entries(counts).map(([k, n]) => `${k} x${n}`).join('; ') };
}

async function mustAction(page, action, entry) {
  switch (action.type) {
    case 'must_save': return mustSave(entry, page);
    case 'must_refuse': return mustRefuse(page, action, entry);
    case 'must_save_once': return mustSaveOnce(page, action);
    case 'must_show': return mustShow(page, action);
    case 'must_list':
    case 'must_not_list': {
      const want = action.type === 'must_list';
      const label = `"${action.label}" ${want ? 'is' : 'is not'} listed with "${action.value}"`;
      const row = await findRow(page, action.label);
      if (row === null) return want ? { label, passed: false, detail: `no row shows "${action.label}"` } : { label, passed: true, detail: 'the record is not in this list' };
      const has = row.toLowerCase().includes(action.value.toLowerCase());
      return { label, passed: has === want, expected: `${want ? '' : 'not '}${action.value}`, actual: row.slice(0, 200), detail: `the row shows: ${row.slice(0, 200)}` };
    }
    case 'must_be_empty': {
      await page.waitForTimeout(1000);
      await waitForLists(page, 10000);
      const list = await readList(page);
      const rows = list ? list.rows.length : 0;
      return { label: 'The list shows no rows', passed: rows === 0, actual: `${rows} rows`, detail: rows ? `${rows} rows are still shown` : 'no rows' };
    }
    case 'must_sort': return mustSort(page, action);
    case 'must_page': return mustPage(page);
    case 'must_deny': return mustDeny(page, entry);
    case 'must_load': {
      const limit = action.ms || 8000;
      const label = `Opens within ${limit / 1000} seconds`;
      if (entry.never_quiet()) return { label, passed: null, result: 'INFO', detail: 'The screen keeps sending requests, so its load time could not be measured' };
      return entry.load_ms <= limit ? { label, passed: true, detail: `${(entry.load_ms / 1000).toFixed(1)} s` }
        : { label, passed: null, result: NEED, detail: `it took ${(entry.load_ms / 1000).toFixed(1)} s` };
    }
    case 'must_fit_phone': return mustFitPhone(page, entry);
    case 'must_name_controls': return mustNameControls(page);
    default: throw new Error(`Unknown check "${action.type}"`);
  }
}

async function runAction(page, action, entry) {
  if (action.type.startsWith('must_')) {
    entry.checks.push(await mustAction(page, action, entry));
    return;
  }
  {
    if (action.type === 'click' && action.target) {
      const btn = await findControl(page, action.target, action);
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
      if (fromEnv && !/^env:QA_OS_TEST_[A-Z0-9_]{1,50}$/.test(action.value)) throw new Error('Only QA_OS_TEST_ environment variables can be typed');
      const value = fromEnv ? process.env[action.value.slice(4)] : (action.value || '');
      if (fromEnv && !value) throw new Error(`Environment variable ${action.value.slice(4)} is not set on the PIOS core`);
      const field = await findField(page, action.label, action);
      if (!field) throw new Error(`No field labelled "${action.label}" was found`);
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
      const btn = await findControl(page, action.target, action);
      if (!btn) throw new Error(`No control named "${action.target}" was found`);
      const disabled = await btn.isDisabled({ timeout: 10000 });
      const passed = action.type === 'expect_disabled' ? disabled : !disabled;
      entry.checks.push({
        label: `Button "${action.target}" is ${action.type === 'expect_disabled' ? 'disabled' : 'enabled'}`,
        passed,
        detail: disabled ? 'button is disabled' : 'button is enabled',
      });
    } else if (action.type === 'upload' && action.value) {
      // Only a file from the QA upload folder (resolved by the server before the run).
      const scope = await activeScope(page);
      const input = scope.locator('input[type="file"]').nth((action.nth || 1) - 1);
      if (action.target) {
        const opener = await findControl(page, action.target);
        if (!opener) throw new Error(`No button named "${action.target}" was found`);
        const waiting = page.waitForEvent('filechooser', { timeout: 10000 });
        waiting.catch(() => {});
        await opener.click({ timeout: 10000 });
        const chooser = await waiting;
        await chooser.setFiles(action.value);
      } else {
        if (!(await input.count())) throw new Error('No file upload control was found on this screen');
        await input.setInputFiles(action.value, { timeout: 10000 });
      }
      entry.checks.push({ label: 'Upload file', passed: true, detail: `selected ${path.basename(action.value)}` });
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
    } else if (action.type === 'pick') {
      await pickOption(page, action, entry);
    } else if (action.type === 'confirm') {
      const dialog = page.locator('[role="alertdialog"]:visible, [role="dialog"]:visible').last();
      await dialog.waitFor({ timeout: 8000 }).catch(() => {});
      if (!(await dialog.count())) throw new Error('No confirmation dialog opened');
      const words = ROUND ? action.target.split('|').map((t) => t.trim()).filter(Boolean) : [action.target];
      let btn = null;
      for (const word of words) {
        const rx = new RegExp(action.exact ? `^\\s*${escapeRegExp(word)}\\s*$` : escapeRegExp(word), 'i');
        btn = dialog.getByRole('button', { name: rx }).last();
        if (await btn.count()) break;
      }
      if (!(await btn.count())) throw new Error(`No button named "${action.target}" was found in the dialog`);
      await btn.click({ timeout: 10000 });
      await page.waitForTimeout(600);
      entry.checks.push({ label: `Confirm "${action.target}"`, passed: true, detail: 'confirmed' });
    } else if (action.type === 'row_click') {
      await waitForLists(page, 8000);
      const scope = await activeScope(page);
      const row = scope.locator('tr, [role=row]').filter({ hasText: new RegExp(escapeRegExp(action.label), 'i') }).nth((action.nth || 1) - 1);
      if (!(await row.count())) throw new Error(`No row containing "${action.label}" was found`);
      if (action.target) {
        const rx = new RegExp(action.exact ? `^\\s*${escapeRegExp(action.target)}\\s*$` : escapeRegExp(action.target), 'i');
        let control = row.getByRole('button', { name: rx }).or(row.getByRole('link', { name: rx })).or(row.getByRole('checkbox', { name: rx })).first();
        const more = row.locator('button[aria-haspopup="menu"]').first();
        if (ROUND && !(await control.count()) && (await more.count())) {
          await more.click({ timeout: 5000 });
          await page.waitForTimeout(400);
          control = page.getByRole('menuitem', { name: rx }).first();
        }
        if (!(await control.count())) throw new Error(`No control named "${action.target}" was found in that row`);
        await control.click({ timeout: 10000 });
      } else {
        const link = row.locator('a[href]').first();
        await ((await link.count()) ? link : row).click({ timeout: 10000 });
      }
      await page.waitForTimeout(600);
      entry.checks.push({ label: `Row "${action.label}"${action.target ? `: ${action.target}` : ''}`, passed: true, detail: 'clicked' });
    } else if (action.type === 'expect_message') {
      const want = action.value.toLowerCase();
      const deadline = Date.now() + 8000;
      let seen = [];
      for (;;) {
        seen = [...new Set([...(entry.messages || []), ...(await readMessages(page))])];
        if (seen.some((t) => t.toLowerCase().includes(want)) || Date.now() > deadline) break;
        await page.waitForTimeout(300);
      }
      const hit = seen.find((t) => t.toLowerCase().includes(want));
      entry.checks.push({ label: `Message "${action.value}"`, passed: Boolean(hit), expected: action.value,
        actual: hit || seen.slice(0, 3).join(' | ') || 'no message', detail: hit ? `shown: ${hit}` : `messages seen: ${seen.slice(0, 3).join(' | ') || 'none'}` });
    } else if (action.type === 'expect_visible' || action.type === 'expect_hidden') {
      const control = await findControl(page, action.target, action);
      const visible = Boolean(control) && await control.isVisible().catch(() => false);
      const want = action.type === 'expect_visible';
      entry.checks.push({ label: `"${action.target}" is ${want ? 'available' : 'not available'}`, passed: visible === want,
        expected: want ? 'available' : 'not available', actual: visible ? 'available' : 'not available',
        detail: visible ? 'shown on screen' : 'not shown on screen' });
    } else if (action.type === 'menu_items') {
      const items = [...new Set([...(await menuItems(page)), ...(await menuItems(page, true))])];
      const wanted = action.value.split(',').map((t) => t.trim()).filter(Boolean);
      const lower = items.map((t) => t.toLowerCase());
      const missing = wanted.filter((w) => !lower.some((t) => t.includes(w.toLowerCase())));
      entry.checks.push({ label: `Menu shows ${action.value}`, passed: !missing.length, expected: action.value,
        actual: items.slice(0, 40).join(', '), detail: missing.length ? `missing: ${missing.join(', ')}` : 'all shown' });
    } else if (action.type === 'remember_page') {
      const url = new URL(page.url());
      result.values[action.save_as] = url.pathname + url.search;
      entry.checks.push({ label: `Remembered this page as ${action.save_as}`, passed: true, detail: result.values[action.save_as] });
    } else if (action.type === 'reload') {
      await page.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
      try { await page.waitForLoadState('networkidle', { timeout: 8000 }); } catch (_) { /* busy pages are fine */ }
      entry.checks.push({ label: 'Reload page', passed: true, detail: 'reloaded' });
    } else if (action.type === 'download') {
      const control = await findControl(page, action.target, action);
      if (!control) throw new Error(`No button named "${action.target}" was found`);
      const waiting = page.waitForEvent('download', { timeout: 20000 });
      waiting.catch(() => {});
      await control.click({ timeout: 10000 });
      const file = await waiting;
      const name = file.suggestedFilename();
      const saved = path.join(outDir, `download-${entry.index}.tmp`);
      await file.saveAs(saved);
      const size = fs.statSync(saved).size;
      fs.rmSync(saved, { force: true });
      const named = !action.value || name.toLowerCase().includes(action.value.toLowerCase());
      entry.checks.push({ label: `Download from "${action.target}"`, passed: size > 0 && named, expected: action.value || 'a file',
        actual: `${name} (${size} bytes)`, detail: `${name}, ${size} bytes` });
      await file.delete().catch(() => {});
    } else if (action.type === 'screenshot') {
      entry.extra_shots = entry.extra_shots || [];
      if (entry.extra_shots.length < 6) {
        const file = path.join(outDir, `step-${entry.index}-${entry.extra_shots.length + 1}.png`);
        await page.screenshot({ path: file });
        entry.extra_shots.push({ label: action.label || 'Screenshot', file });
      }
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
  const failedReads = [];
  if (ROUND && currentRole) entry.role = currentRole;
  // Used by the "Must ..." checks while the step runs. Functions are left out of the saved result.
  let neverQuiet = false;
  entry.never_quiet = () => neverQuiet;
  entry.reads_refused = () => failedReads.filter((line) => /^40[13] /.test(line));
  const denying = (step.actions || []).some((action) => action.type === 'must_deny');
  const onResponse = (response) => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${shortPath(response.url())}`);
    else if (ROUND && response.status() >= 400 && READ_METHODS.has(response.request().method())
      && ['xhr', 'fetch'].includes(response.request().resourceType()) && failedReads.length < 8) {
      failedReads.push(`${response.status()} ${shortPath(response.url())}`);
    }
    const method = response.request().method();
    if (READ_METHODS.has(method)) return;
    if (method === 'POST' && READ_PATHS.has(shortPath(response.url()))) return;
    const line = `${method} ${shortPath(response.url())} -> HTTP ${response.status()}`;
    if (response.status() >= 400) {
      refusedWrites.push(line);
      stepRefused.push(line);
      return;
    }
    const outcome = { line, request: `${method} ${shortPath(response.url())}`, refused: false };
    stepAccepted.push(outcome);
    const marked = bodyCarriesMark(response.request());
    const reading = response.text().then((body) => {
      let id = null;
      try {
        const parsed = JSON.parse(body);
        // Some websites answer 200 and say in the reply that the save failed.
        if (parsed && typeof parsed === 'object' && (parsed.success === false || parsed.ok === false || (Array.isArray(parsed.errors) && parsed.errors.length))) outcome.refused = true;
        id = rememberCreated(parsed, marked, response.request());
      } catch (_) { /* not JSON */ }
      result.changes.push({ step: index, change: id ? `${line} (id ${id})` : line, ...(ROUND && id && createdIds.has(String(id)) ? { id: String(id) } : {}) });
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
  stepAccepted = [];
  stepRefused = [];
  try {
    if (!step.stay) {
      entry.asked = resolvePath(step.path);
      const response = await page.goto(entry.asked, { waitUntil: 'domcontentloaded', timeout: 30000 });
      entry.http_status = response ? response.status() : null;
      try { await page.waitForLoadState('networkidle', { timeout: 10000 }); } catch (_) { neverQuiet = true; }
    }
    entry.load_ms = Date.now() - startedAt;
    try { const opened = new URL(page.url()); entry.opened_path = opened.pathname + opened.search; } catch (_) { entry.opened_path = null; }
    const usingSession = SESSION_FILE || (ROUND && currentRole && ROLES[currentRole] && ROLES[currentRole].kind === 'session');
    if (usingSession && LOGIN_PATH.test(entry.opened_path || '') && !LOGIN_PATH.test(step.path)) {
      sessionExpired = true;
      entry.blocked = true;
      throw new Error(`The saved sign-in has expired: the site opened ${entry.opened_path} instead of ${step.path}. Sign in again in Settings, then run again.`);
    }
    await runActions(page, step, entry);

    const expected = (step.expect_text || []).map(fillIn);
    const deadline = Date.now() + 15000;
    let bodyText = '';
    for (;;) {
      bodyText = await page.evaluate(() => (document.body ? document.body.innerText : ''));
      if (expected.every((text) => bodyText.includes(text)) || Date.now() > deadline) break;
      await page.waitForTimeout(500);
    }

    if (!step.stay && !denying) {
      const httpOk = entry.http_status !== null && entry.http_status < 400;
      entry.checks.push({ label: 'HTTP status below 400', passed: httpOk, detail: `HTTP ${entry.http_status}` });
    }
    for (const text of expected) {
      const found = bodyText.includes(text);
      entry.checks.push({ label: `Shows "${text}"`, passed: found, detail: found ? 'found on screen' : 'not found on screen' });
    }
    const defaults = [...DEFAULT_FORBID, ...(plan.error_texts || [])].filter((text) => !expected.includes(text));
    for (const text of new Set([...defaults, ...(step.forbid_text || []).map(fillIn)])) {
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

  if (ROUND) {
    entry.capture = await captureScreen(page);
    entry.capture.messages = [...new Set([...(entry.messages || []), ...entry.capture.messages])].slice(0, 20);
    entry.capture.failed_reads = failedReads;
    // Where the step ended, which can differ from where it opened.
    try { const ended = new URL(page.url()); entry.capture.path = ended.pathname + ended.search; } catch (_) { /* no address */ }
  }
  delete entry.messages;
  delete entry.asked;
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
  // A browser kept open between checks saves start-up time. Each check still gets its own clean browser session.
  let browser = null;
  if (process.env.QA_OS_BROWSER_WS) browser = await chromium.connect(process.env.QA_OS_BROWSER_WS, { timeout: 10000 }).catch(() => null);
  if (!browser) browser = await chromium.launch({ headless: true });
  try {
    const openContext = async (state) => {
    const viewport = ROUND && plan.viewport ? { width: plan.viewport[0], height: plan.viewport[1] } : { width: 1440, height: 900 };
    const geo = ROUND && plan.location ? { geolocation: { latitude: plan.location[0], longitude: plan.location[1], accuracy: 10 }, permissions: ['geolocation'] } : {};
    const context = await browser.newContext({ viewport, baseURL: process.env.QA_OS_TARGET_URL, ...geo, ...(state ? { storageState: state } : {}) });
    const page = await context.newPage();
    lastAuthorization = null;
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
      if (SANDBOX_ORIGINS.has(origin) || targetsTestRecord(request) || approvedException(request)) {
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
    return { context, page };
    };

    const saveRole = async (context, name) => {
      const role = name && ROLES[name];
      const file = role && (role.reuse || (role.kind === 'session' && !sessionExpired ? role.session : null));
      if (!file) return;
      try {
        const temp = `${file}.tmp`;
        await context.storageState({ path: temp });
        fs.renameSync(temp, file);
      } catch (_) { /* the next check signs in again */ }
    };

    const openRole = async (name) => {
      const role = ROLES[name];
      currentRole = name;
      if (role.kind === 'session') {
        const opened = await openContext(role.session);
        result.login = { status: 'PASS', detail: 'Using the saved browser sign-in' };
        return { ...opened, ok: true };
      }
      if (role.kind === 'none') {
        const opened = await openContext(null);
        result.login = { status: 'SKIPPED', detail: 'No sign-in required' };
        return { ...opened, ok: true };
      }
      if (role.reuse && fs.existsSync(role.reuse)) {
        const opened = await openContext(role.reuse);
        try {
          await opened.page.goto('/', { waitUntil: 'domcontentloaded', timeout: 30000 });
          try { await opened.page.waitForLoadState('networkidle', { timeout: 8000 }); } catch (_) { /* busy pages are fine */ }
          const signedOut = LOGIN_PATH.test(new URL(opened.page.url()).pathname)
            || (await opened.page.getByLabel(/password/i).count()) > 0
            || (plan.demo_sign_in_button && (await opened.page.getByRole('button', { name: new RegExp(escapeRegExp(plan.demo_sign_in_button), 'i') }).count()) > 0);
          if (!signedOut) {
            result.login = { status: 'PASS', detail: 'Reused the sign-in from an earlier check' };
            return { ...opened, ok: true };
          }
        } catch (_) { /* sign in again */ }
        await opened.context.close();
      }
      const opened = await openContext(null);
      const secret = ROLE_SECRETS[name] || {};
      const ok = role.kind === 'demo' ? await demoLogin(opened.page, role.account) : await login(opened.page, secret.user, secret.pass);
      return { ...opened, ok };
    };

    let context;
    let page;
    let roundSignedIn = null;
    if (ROUND && plan.role) {
      const opened = await openRole(plan.role);
      ({ context, page } = opened);
      roundSignedIn = opened.ok;
    } else {
      ({ context, page } = await openContext(SESSION_FILE));
    }

    const needsSignIn = roundSignedIn !== null || Boolean(plan.demo_account || plan.login_role);
    if (needsSignIn) {
      const signedIn = roundSignedIn !== null ? roundSignedIn : plan.demo_account ? await demoLogin(page, plan.demo_account) : await login(page);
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
      if (ROUND && step.as_role && step.as_role !== currentRole) {
        const firstLogin = result.login;
        await saveRole(context, currentRole);
        await context.close();
        const opened = await openRole(step.as_role);
        ({ context, page } = opened);
        const switched = result.login;
        result.login = firstLogin;
        if (!opened.ok) {
          for (const [j, rest] of plan.steps.entries()) {
            if (j < i) continue;
            result.steps.push({ index: j + 1, name: rest.name, path: rest.path, status: 'BLOCKED', http_status: null, checks: [], error: `Not run: could not sign in as ${step.as_role} (${switched.detail})`, screenshot: null });
          }
          currentRole = null;
          break;
        }
      }
      await runStep(page, step, i + 1);
    }
    if (ROUND) await saveRole(context, currentRole);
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
