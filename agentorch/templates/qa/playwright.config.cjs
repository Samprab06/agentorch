const { defineConfig } = require('playwright/test');
const { start, url } = require('./site.json');

module.exports = defineConfig({
  testMatch: '**/gate.spec.cjs',
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 45000,
  reporter: [[process.env.GITHUB_ACTIONS ? 'github' : 'list'], ['html', { open: 'never' }]],
  use: {
    baseURL: url,
    browserName: 'chromium',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    serviceWorkers: 'block'
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'laptop', use: { viewport: { width: 1366, height: 768 } } },
    { name: 'phone', use: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } }
  ],
  webServer: {
    command: start, cwd: require('node:path').resolve(__dirname, '..'),
    url, timeout: 120000, reuseExistingServer: false
  }
});
