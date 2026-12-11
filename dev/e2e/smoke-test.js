// End-to-end smoke test against the local docker compose stack.
//
// Starting from a fresh `docker compose up`, this drives a browser through:
//   1. admin registers edurandom in Moodle (Dynamic Registration) and activates it,
//   2. the teacher adds an edurandom activity with "Select content" (Deep Linking),
//   3. two students open it and download their data.csv,
//   4. the teacher opens it and sees the class table with answer keys.
// Screenshots go to dev/e2e/screenshots/.
//
// Run:  cd dev/e2e && npm install playwright && npx playwright install chromium && node smoke-test.js

const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const MOODLE = process.env.MOODLE_URL || 'http://localhost:8080';
const TOOL = process.env.TOOL_URL || 'http://localhost:8000';
const OUT = path.join(__dirname, 'screenshots');
fs.mkdirSync(OUT, { recursive: true });

async function login(browser, user, pass) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, acceptDownloads: true });
  const page = await ctx.newPage();
  for (let i = 0; i < 3; i++) {
    await page.goto(`${MOODLE}/login/index.php`);
    await page.waitForLoadState('networkidle');
    await page.fill('#username', user);
    await page.fill('#password', pass);
    await Promise.all([page.waitForNavigation(), page.click('#loginbtn')]);
    await page.waitForLoadState('networkidle');
    if (!page.url().includes('/login/')) return page;
  }
  throw new Error(`Could not log in as ${user}`);
}

function toolFrame(page, part) {
  return page.frames().find((f) => f.url().startsWith(`${TOOL}${part}`));
}

async function registerTool(browser) {
  const page = await login(browser, 'admin', 'Admin1234!');
  await page.goto(`${MOODLE}/mod/lti/toolconfigure.php`);
  await page.fill('#tool-url', `${TOOL}/lti/register/`);
  await page.click('#tool-create-button');
  await page.waitForTimeout(6000);
  await page.goto(`${MOODLE}/mod/lti/toolconfigure.php`);
  await page.screenshot({ path: `${OUT}/1-admin-registered.png` });
  await page.click('text=Activate');
  await page.waitForTimeout(1500);

  // Show the tool in the activity chooser so teachers can add it.
  const typeId = await page.locator('.tool-card[data-type-id]').first().getAttribute('data-type-id');
  const sesskey = await page.evaluate(() => M.cfg.sesskey);
  await page.goto(`${MOODLE}/mod/lti/typessettings.php?action=update&id=${typeId}&returnto=toolconfigure&sesskey=${sesskey}`);
  await page.selectOption('select[name="lti_coursevisible"]', { label: 'Show in activity chooser and as a preconfigured tool' });
  await page.click('#id_submitbutton');
  await page.waitForLoadState('networkidle');
  return typeId;
}

async function addActivity(browser, typeId) {
  const page = await login(browser, 'teacher', 'moodle');
  await page.goto(`${MOODLE}/course/modedit.php?add=lti&typeid=${typeId}&course=2&section=1&return=0`);
  await page.waitForLoadState('networkidle');
  await page.click('#id_selectcontent');
  await page.waitForTimeout(4000);
  await page.screenshot({ path: `${OUT}/2-teacher-select-content.png` });
  await toolFrame(page, '/lti/launch/').click('text=Use this');
  await page.waitForTimeout(4000);
  await page.click('#id_submitbutton2');
  await page.waitForLoadState('networkidle');
}

async function openActivity(page) {
  await page.goto(`${MOODLE}/course/view.php?id=2`);
  await page.waitForLoadState('networkidle');
  const href = await page.locator('a[href*="/mod/lti/view.php"]').first().getAttribute('href');
  await page.goto(href);
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(4000);
}

async function studentDownloads(browser, user, n) {
  const page = await login(browser, user, 'moodle');
  await openActivity(page);
  await page.screenshot({ path: `${OUT}/${n}-${user}-page.png` });
  const frame = toolFrame(page, '/view/');
  if (!frame) throw new Error(`${user}: edurandom page did not load`);
  const [download] = await Promise.all([page.waitForEvent('download'), frame.click('text=Download data.csv')]);
  const file = `${OUT}/${user}-data.csv`;
  await download.saveAs(file);
  const csv = fs.readFileSync(file, 'utf8');
  console.log(`${user} downloaded data.csv: ${csv.trim().split('\n').length - 1} rows, first row ${csv.split('\n')[1]}`);
  return csv;
}

(async () => {
  const browser = await chromium.launch();
  try {
    const typeId = await registerTool(browser);
    console.log(`Registered and activated edurandom (tool type ${typeId}).`);
    await addActivity(browser, typeId);
    console.log('Teacher added the activity with Select content.');
    const a = await studentDownloads(browser, 'student1', 3);
    const b = await studentDownloads(browser, 'student2', 4);
    const again = await studentDownloads(browser, 'student1', 5);
    if (a === b) throw new Error('student1 and student2 got the same data');
    if (a !== again) throw new Error('student1 got different data on the second launch');
    console.log('Students get different data, and the same student gets the same data again.');

    const page = await login(browser, 'teacher', 'moodle');
    await openActivity(page);
    await toolFrame(page, '/view/').click('text=See the whole class');
    await page.waitForTimeout(3000);
    await page.screenshot({ path: `${OUT}/6-teacher-class.png` });
    console.log(`PASS. Screenshots in ${OUT}`);
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error('FAIL:', err.message);
  process.exit(1);
});
