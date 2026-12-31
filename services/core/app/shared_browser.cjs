// Keeps one browser open for a UAT Testing round. Checks connect to it on this computer and each opens its own
// clean session. It ends when PIOS closes its input or ends the process.
const path = require('path');
const { chromium } = require(path.join(process.env.QA_OS_NODE_MODULES, 'playwright'));

(async () => {
  const server = await chromium.launchServer({ headless: true, host: '127.0.0.1' });
  process.stdout.write(`${server.wsEndpoint()}\n`);
  const end = () => server.close().catch(() => {}).finally(() => process.exit(0));
  process.stdin.on('end', end);
  process.stdin.on('close', end);
  process.stdin.resume();
})().catch((error) => { process.stderr.write(`${error.name}\n`); process.exit(1); });
