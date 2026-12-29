// Deliberately fixed, data-only smoke runner. AI supplied code is never loaded.
const { chromium } = require(require('path').join(process.env.QA_OS_NODE_MODULES, 'playwright'));

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const response = await page.goto(process.env.QA_OS_TARGET_URL, {
      waitUntil: 'domcontentloaded', timeout: 20000,
    });
    if (!response || response.status() >= 400) {
      throw new Error(`Page returned HTTP ${response ? response.status() : 'no response'}`);
    }
    const title = (await page.title()).trim();
    if (!title) throw new Error('Page title was empty');
    await page.screenshot({ path: process.env.QA_OS_SCREENSHOT_PATH, fullPage: true });
    process.stdout.write(JSON.stringify({ status: 'PASS', http_status: response.status(), title }) + '\n');
  } finally {
    await browser.close();
  }
})().catch((error) => {
  process.stderr.write(`${error.name}: ${error.message}\n`);
  process.exitCode = 1;
});
