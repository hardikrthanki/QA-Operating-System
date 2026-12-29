// Opens a visible browser on an allowlisted non-production test site so a person can complete
// OTP, SSO or multi-step sign-in manually, then saves Playwright storageState (cookies + localStorage)
// to QA_OS_STORAGE_STATE for Explorer, Record it, and End-to-End Flows to reuse.
// Secrets are never printed to stdout or logs.
const fs = require('fs');
const path = require('path');
const { chromium } = require(path.join(process.env.QA_OS_NODE_MODULES, 'playwright'));

const MARK = 'PIOS_SESSION_RESULT ';
const TARGET_URL = process.env.QA_OS_TARGET_URL;
const SESSION_PATH = process.env.QA_OS_STORAGE_STATE;
const STOP_FLAG = process.env.QA_OS_STOP_FLAG || '';
const HEADLESS = process.env.QA_OS_SESSION_HEADLESS === '1';
const MAX_MS = Number(process.env.QA_OS_SESSION_MAX_MS || 600000);

let emitted = false;
function emit(payload) {
  if (emitted) return;
  emitted = true;
  process.stdout.write('\n' + MARK + JSON.stringify(payload) + '\n');
}

async function saveState(context) {
  try {
    const state = await context.storageState();
    const cookies = Array.isArray(state.cookies) ? state.cookies.length : 0;
    const origins = Array.isArray(state.origins) ? state.origins.length : 0;
    if (cookies > 0 || origins > 0) {
      fs.mkdirSync(path.dirname(SESSION_PATH), { recursive: true });
      fs.writeFileSync(SESSION_PATH, JSON.stringify(state, null, 2), 'utf-8');
    }
    return { cookies, origins };
  } catch (_) {
    return null;
  }
}

(async () => {
  const browser = await chromium.launch({ headless: HEADLESS });
  let last = { cookies: 0, origins: 0 };
  let ended = 'finished';
  try {
    const context = await browser.newContext({ viewport: { width: 1366, height: 860 }, baseURL: TARGET_URL });
    const page = await context.newPage();
    page.on('framenavigated', (frame) => {
      if (frame === page.mainFrame()) void saveState(context).then(s => { if (s) last = s; });
    });
    await page.goto('/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    const init = await saveState(context);
    if (init) last = init;

    const closed = new Promise((resolve) => {
      page.on('close', () => resolve('window_closed'));
      browser.on('disconnected', () => resolve('window_closed'));
    });
    const stopped = new Promise((resolve) => {
      const deadline = Date.now() + MAX_MS;
      const timer = setInterval(async () => {
        const snap = await saveState(context);
        if (snap) last = snap;
        if (STOP_FLAG && fs.existsSync(STOP_FLAG)) { clearInterval(timer); resolve('stopped'); }
        else if (Date.now() > deadline) { clearInterval(timer); resolve('timeout'); }
      }, 1500);
      closed.finally(() => clearInterval(timer));
    });
    ended = await Promise.race([closed, stopped]);
    const finalSnap = await saveState(context);
    if (finalSnap) last = finalSnap;
    const saved = fs.existsSync(SESSION_PATH) && (last.cookies > 0 || last.origins > 0);
    emit({ status: saved ? 'SAVED' : 'EMPTY', cookies: last.cookies, origins: last.origins, ended });
  } catch (error) {
    emit({ status: 'BLOCKED', cookies: last.cookies, origins: last.origins, ended: 'error', fatal: String(error && error.message || error) });
  } finally {
    await browser.close().catch(() => {});
  }
})();
