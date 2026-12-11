// Educator flow against the local stack: sign up with email, upload the
// example Python script, create an activity, preview two seeds, and check the
// GitHub sign-in button (if GITHUB_CLIENT_ID is set for the web service).
// Screenshots go to dev/e2e/screenshots/.
//
// Run:  cd dev/e2e && node educator-test.js

const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const TOOL = process.env.TOOL_URL || 'http://localhost:8000';
const OUT = path.join(__dirname, 'screenshots');
const SCRIPT = path.join(__dirname, '..', '..', 'examples', 'linear-regression-python', 'generate.py');
fs.mkdirSync(OUT, { recursive: true });

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const email = `educator${Date.now()}@example.com`;
  try {
    await page.goto(`${TOOL}/`);
    await page.screenshot({ path: `${OUT}/e1-home.png` });
    await page.click('text=Sign up');
    await page.fill('input[name="email"]', email);
    await page.fill('input[name="password1"]', 'correct-horse-42');
    await page.fill('input[name="password2"]', 'correct-horse-42');
    await page.screenshot({ path: `${OUT}/e2-signup.png` });
    await Promise.all([page.waitForNavigation(), page.click('form button[type="submit"]')]);
    if (!page.url().includes('/dashboard/')) throw new Error(`After sign-up, expected the dashboard, got ${page.url()}`);
    console.log(`Signed up as ${email}.`);

    await page.click('a.button:has-text("Upload a script")');
    await page.fill('input[name="name"]', 'Regression (Python)');
    await page.selectOption('select[name="language"]', 'python');
    await page.setInputFiles('input[name="source"]', SCRIPT);
    await Promise.all([page.waitForNavigation(), page.click('form button[type="submit"]:has-text("Upload")')]);
    await page.screenshot({ path: `${OUT}/e3-script.png`, fullPage: true });
    console.log('Uploaded the Python script.');

    await page.click('text=Create an activity with this script');
    await page.fill('input[name="title"]', 'Week 3 regression data');
    await page.fill('textarea[name="params"]', '{"n": 30}');
    await Promise.all([page.waitForNavigation(), page.click('form button[type="submit"]:has-text("Create activity")')]);
    console.log('Created the activity.');

    const heads = [];
    for (const seed of ['1', '2']) {
      await page.fill('input[name="seed"]', seed);
      await Promise.all([page.waitForNavigation(), page.click('button:has-text("Run preview")')]);
      const head = await page.locator('pre').first().innerText();
      heads.push(head);
      console.log(`Preview seed ${seed}: ${head.split('\n').slice(0, 2).join(' | ')}`);
    }
    await page.screenshot({ path: `${OUT}/e4-preview.png`, fullPage: true });
    if (heads[0] === heads[1]) throw new Error('Seeds 1 and 2 gave the same preview');
    if (!(await page.locator('text=Answer key:').count())) throw new Error('Preview did not show the answer key');

    await page.goto(`${TOOL}/dashboard/`);
    await page.screenshot({ path: `${OUT}/e5-dashboard.png`, fullPage: true });

    await page.click('button:has-text("Sign out")');
    await page.goto(`${TOOL}/accounts/login/`);
    await page.screenshot({ path: `${OUT}/e6-login.png`, fullPage: true });
    const github = page.locator('a:has-text("GitHub"), button:has-text("GitHub")');
    if (await github.count()) {
      await github.first().click();
      await page.waitForTimeout(1500);
      const form = page.locator('form button[type="submit"]');
      if (page.url().includes('/accounts/github/login/') && (await form.count())) await form.first().click();
      await page.waitForTimeout(2000);
      console.log(`GitHub sign-in goes to: ${page.url().split('?')[0]}`);
    } else {
      console.log('No GitHub button (GITHUB_CLIENT_ID not set), as expected.');
    }
    console.log(`PASS. Screenshots in ${OUT}`);
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error('FAIL:', err.message);
  process.exit(1);
});
