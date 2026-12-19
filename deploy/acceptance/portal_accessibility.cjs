const assert = require('node:assert/strict');
const axe = require('axe-core');
const { chromium } = require('playwright-core');

const { FAHEEM_A11Y_ORIGIN, FAHEEM_A11Y_PHONE, FAHEEM_A11Y_PASSWORD, FAHEEM_A11Y_BROWSER, FAHEEM_A11Y_ZANQA_COURSE } = process.env;
const width = Number(process.env.FAHEEM_A11Y_WIDTH || 320);
const origin = new URL(FAHEEM_A11Y_ORIGIN);
assert.match(origin.protocol, /^https?:$/);
assert.equal(origin.href, origin.origin + '/');
assert.ok(FAHEEM_A11Y_PHONE && FAHEEM_A11Y_PASSWORD && FAHEEM_A11Y_BROWSER,
  'Set the credential of a synthetic student with published results and the Chromium executable path.');
assert.ok([320, 360, 768, 1280].includes(width), 'Use a 320px, 360px, 768px or 1280px viewport.');
assert.ok(!FAHEEM_A11Y_ZANQA_COURSE || /^[1-9]\d{0,18}$/.test(FAHEEM_A11Y_ZANQA_COURSE), 'Use a synthetic Zanqa course ID.');

async function checkPage(page, path, expectedStatus = 200) {
  const response = await page.goto(new URL(path, origin).href);
  assert.equal(response.status(), expectedStatus, path);
  const layout = await page.evaluate(() => {
    const html = document.documentElement;
    return { lang: html.lang, direction: html.dir, horizontalOverflow: html.scrollWidth - html.clientWidth };
  });
  assert.deepEqual(layout, { lang: 'ar-SY', direction: 'rtl', horizontalOverflow: 0 }, path);
  assert.equal(await page.getByRole('main').count(), 1, path);
  await page.evaluate(axe.source);
  const violations = await page.evaluate(async () => (await window.axe.run({
    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] },
  })).violations.map(({ id, nodes }) => ({ id, targets: nodes.map(({ target }) => target) })));
  assert.deepEqual(violations, [], path);
}

async function submitLogin(page) {
  await page.locator('#phone').fill(FAHEEM_A11Y_PHONE);
  await page.locator('#password').fill(FAHEEM_A11Y_PASSWORD);
  const [response] = await Promise.all([
    page.waitForResponse(candidate => new URL(candidate.url()).pathname === '/login' && candidate.request().method() === 'POST'),
    page.locator('#password').press('Enter'),
  ]);
  return response.status();
}

async function run() {
  const browser = await chromium.launch({ executablePath: FAHEEM_A11Y_BROWSER, headless: true });
  try {
    const context = await browser.newContext({ viewport: { width, height: 800 }, isMobile: width <= 768, hasTouch: width <= 768 });
    const page = await context.newPage();
    await checkPage(page, '/');
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.className), 'skip');
    assert.equal(await page.evaluate(() => getComputedStyle(document.activeElement).clipPath), 'none');
    await page.keyboard.press('Enter');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'main');
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'phone');
    await checkPage(page, '/report', 401);

    await page.goto(origin.href);
    const csrf = await page.locator('input[name="csrfmiddlewaretoken"]').first().inputValue();
    const foreignLogin = await context.request.post(new URL('/login', origin).href, {
      headers: { Origin: 'https://cross-origin.invalid' },
      form: { csrfmiddlewaretoken: csrf, phone: FAHEEM_A11Y_PHONE, password: FAHEEM_A11Y_PASSWORD },
      maxRedirects: 0,
    });
    assert.equal(foreignLogin.status(), 403, 'A cross-origin login must be rejected even with a CSRF token.');
    assert.equal(await submitLogin(page), 302, 'Synthetic student login must redirect to the portal.');
    await page.waitForURL(origin.href);
    await checkPage(page, '/');
    const gradeLink = page.locator('.mark').first();
    const grade = await gradeLink.locator('bdi').innerText();
    assert.ok((await gradeLink.ariaSnapshot()).startsWith('- link "' + grade + ' إشعار نتيجة'));
    await page.getByText('تغيير كلمة المرور', { exact: true }).press('Enter');
    assert.ok(await page.locator('#current-password').isVisible());

    await checkPage(page, '/record-search');
    await page.getByRole('button', { name: 'بحث', exact: true }).press('Enter');
    assert.equal(await page.getByRole('link', { name: 'عرض سجلي', exact: true }).count(), 1);
    await checkPage(page, '/library');
    const archive = page.getByRole('checkbox', { name: 'إظهار النسخ المؤرشفة' });
    await archive.press('Space');
    assert.ok(await archive.isChecked());
    await checkPage(page, '/library/software');
    await page.getByRole('button', { name: 'عرض البرامج', exact: true }).press('Enter');
    await page.waitForURL(url => url.pathname === '/library/software' && url.searchParams.has('q'));
    assert.equal(await page.getByLabel('اسم البرنامج').count(), 1);
    if (FAHEEM_A11Y_ZANQA_COURSE) {
      const zanqa = `/zanqa/${FAHEEM_A11Y_ZANQA_COURSE}`;
      await checkPage(page, zanqa);
      const year = page.getByLabel('عام المادة الأكاديمي');
      const firstYear = year.locator('option').nth(1);
      const academicYear = await firstYear.getAttribute('value');
      await year.press('Home');
      await year.press('ArrowDown');
      assert.equal(await year.inputValue(), academicYear);
      await page.getByRole('button', { name: 'عرض الموارد', exact: true }).press('Enter');
      await page.waitForURL(url => url.pathname === zanqa && url.searchParams.get('academic_year_id') === academicYear);
      assert.equal(await year.inputValue(), academicYear);
    }
    await checkPage(page, '/rankings');
    await checkPage(page, '/rankings?scope=study_year&study_year=1');
    await checkPage(page, '/rankings?scope=course');
    const selection = page.getByLabel('المقرر والعام والدورة');
    const publication = await selection.locator('option').nth(1).getAttribute('value');
    await selection.press('Home');
    await selection.press('ArrowDown');
    assert.equal(await selection.inputValue(), publication);
    await page.getByRole('button', { name: 'عرض الترتيب', exact: true }).press('Enter');
    await page.waitForURL(url => url.pathname === '/rankings' && url.searchParams.get('publication_scope') === publication);
    await checkPage(page, '/rankings?scope=course&publication_scope=' + publication);
    assert.ok(await page.getByText('نسخة النشر', { exact: false }).isVisible());
    for (const route of ['/report', '/account/recovery', '/account/telegram/register', '/account/register',
      '/contributions', '/study-tips']) {
      await checkPage(page, route);
    }
    console.log(`Chromium ${browser.version()}, axe ${axe.version} — portal checks passed at ${width}px.`);
  } finally {
    await browser.close();
  }
}

run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
