const { test, expect } = require('playwright/test');
const site = require('./site.json');
const flow = require('node:fs').existsSync(__dirname + '/journey.cjs') ? require('./journey.cjs') : null;
if (flow && (!flow.dependency || !['success', 'unavailable'].every(k => typeof flow[k] === 'function'))) {
  throw Error('journey.cjs requires dependency, success and unavailable');
}

function monitor(page, expected = new WeakSet()) {
  const problems = [];
  const own = r => new URL(r.url()).origin === new URL(site.url).origin;
  page.on('pageerror', e => problems.push('Uncaught: ' + e.message.slice(0, 160)));
  page.on('response', r => {
    if (own(r) && r.status() >= 400) problems.push(r.status() + ' ' + new URL(r.url()).pathname);
  });
  page.on('requestfailed', r => {
    if (!expected.has(r) && own(r)) problems.push('Request failed: ' + new URL(r.url()).pathname);
  });
  return problems;
}

async function capture(page, info, label) {
  await page.evaluate(() => document.fonts.ready);
  await info.attach(label, { body: await page.screenshot({ animations: 'disabled', fullPage: true }),
    contentType: 'image/png' });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, 'Horizontal page overflow in pixels').toBeLessThanOrEqual(1);
}

async function ready(page) {
  await expect(page.locator(site.ready).first()).toBeVisible({ timeout: 15000 });
  if (flow?.ready) await flow.ready(page, expect);
}

test(flow ? 'main action, result and reload' : 'smoke only: page, layout and reload', async ({ page }, info) => {
  const problems = monitor(page);
  await page.goto(site.url);
  await ready(page);
  await capture(page, info, 'start');
  if (flow) {
    await flow.success(page, expect);
    await capture(page, info, 'result');
  }
  await page.reload();
  if (flow?.reloaded) await flow.reloaded(page, expect);
  else await ready(page);
  expect(problems).toEqual([]);
});

if (flow) test('dependency failure and recovery', async ({ page }, info) => {
  const expected = new WeakSet();
  const problems = monitor(page, expected);
  await page.goto(site.url);
  await ready(page);
  const offline = async route => {
    expected.add(route.request());
    await route.abort('failed');
  };
  await page.route(flow.dependency, offline);
  const failure = page.waitForEvent('requestfailed', { predicate: req => expected.has(req), timeout: 10000 });
  await Promise.all([failure, flow.unavailable(page, expect)]);
  await capture(page, info, 'unavailable');
  await page.unroute(flow.dependency, offline);
  await (flow.recover || flow.success)(page, expect);
  await capture(page, info, 'recovered');
  expect(problems).toEqual([]);
});
