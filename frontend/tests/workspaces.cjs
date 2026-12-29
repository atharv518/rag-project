// Optional local smoke test. Requires Playwright, a Chrome installation and the local dev stack.
// Creates two synthetic accounts and organizations in the local development database.
const { chromium } = require('playwright')
const { randomUUID } = require('node:crypto')
const assert = require('node:assert/strict')
const url = 'http://127.0.0.1:5173'
const suffix = randomUUID().slice(0, 8)
const password = randomUUID()
const email = name => name + '-' + suffix + '@example.com'

async function account(browser, name) {
  const page = await browser.newPage()
  page.setDefaultTimeout(10000)
  page.on('dialog', dialog => dialog.accept())
  page.on('pageerror', error => { throw error })
  await page.goto(url + '/register')
  await page.fill('[name=email]', email(name))
  await page.fill('[name=password]', password)
  await page.click('form button.action')
  await page.waitForURL(url + '/login')
  await page.fill('[name=password]', password)
  await page.click('form button.action')
  await page.waitForURL(url + '/personal')
  return page
}

async function create(page, name) {
  await page.click('a[href="/create"]')
  await page.fill('[name=name]', name)
  await page.fill('[name=slug]', name.toLowerCase() + '-' + suffix)
  await page.click('form button.action')
  await page.locator('.company .badge', {hasText:'admin'}).waitFor()
  assert.equal(await page.locator('h1').textContent(), name)
  return page.url()
}

async function upload(page, name, text, audience) {
  const panel = page.locator('.documents')
  await panel.locator('input[type=file]').setInputFiles({
    name, mimeType: 'text/plain', buffer: Buffer.from(text),
  })
  if (audience) await panel.locator('select').selectOption(audience)
  await panel.locator('button.action').click()
  await panel.locator('.document-row').filter({hasText:name}).filter({hasText:'indexed'}).waitFor()
}

async function test(browser) {
  const a = await account(browser, 'admin')
  const b = await account(browser, 'teammate')
  await a.fill('[name=effective]', '2025-01-01')
  await upload(a, 'Personal.txt', 'Synthetic personal example')
  await a.getByText('Active · Effective 2025-01-01', { exact: false }).waitFor()
  await a.locator('.documents').getByText('Replace', {exact:true}).click()
  await upload(a, 'Revised.txt', 'Updated synthetic personal example')
  await a.locator('.document-row', {hasText:'v2'}).waitFor()
  await a.getByText('Version history').click()
  await a.getByText('Replaced · Effective 2025-01-01', { exact: false }).waitFor()
  assert.equal(await a.locator('.document-row details > div').count(), 2)
  await a.locator('.documents .danger').click()
  await a.locator('.document-row').waitFor({state:'detached'})
  const first = await create(a, 'NovaTech')
  await upload(a, 'Internal.txt', 'Synthetic admin example', 'admins')
  await upload(a, 'Shared.txt', 'Synthetic team example', 'members')
  const second = await create(b, 'FinEdge')
  await a.fill('.invite input', email('teammate'))
  await a.click('.invite button')
  const code = await a.locator('.notice code').textContent()
  await b.click('a[href="/join"]')
  await b.fill('[name=code]', code)
  await b.click('form button.action')
  await b.locator('.badge', {hasText:'employee'}).waitFor()
  assert.equal(b.url(), first)
  assert.equal(await b.locator('.invite').count(), 0)
  await b.locator('.document-row', {hasText:'Shared.txt'}).waitFor()
  assert.equal(await b.locator('.document-row').count(), 1)
  assert.equal(await b.locator('.documents form, .documents button').count(), 0)
  console.log('PASS personal upload, replace, delete, organization audience and member controls')
  await a.reload()
  await a.locator('h2', {hasText:'Members (2)'}).waitFor()
  assert.equal(await a.locator('.notice code').count(), 0)
  await a.locator('.person select:enabled').selectOption('manager')
  await a.waitForFunction(() => document.querySelector('.person select:enabled')?.value === 'manager')
  await b.reload()
  await b.locator('.badge', {hasText:'manager'}).waitFor()
  for (const width of [1280, 390, 320]) {
    await a.setViewportSize({width, height:850})
    assert(await a.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
    if (process.env.NOVA_SHOTS) await a.screenshot({path:process.env.NOVA_SHOTS + '/workspace-' + width + '.png', fullPage:true})
  }
  console.log('PASS admin, invitation, independent roles, desktop and mobile')
  await b.click('a[href="/personal"]')
  let finish
  const delayed = new Promise(resolve => { finish = resolve })
  const started = new Promise(resolve => b.route('**/api/v1/org/' + first.split('/').pop(), async route => {
    const response = await route.fetch()
    resolve()
    await delayed
    await route.fulfill({response}).catch(() => {})
  }, {times:1}))
  await b.locator('nav a', {hasText:'NovaTech'}).click()
  await Promise.race([started, new Promise((_, reject) => setTimeout(() => reject(Error('No org request')), 8000))])
  await b.locator('nav a', {hasText:'FinEdge'}).click()
  await b.locator('h1', {hasText:'FinEdge'}).waitFor()
  finish()
  await b.waitForTimeout(350)
  assert.equal(b.url(), second)
  assert.equal(await b.locator('h1').textContent(), 'FinEdge')
  await b.click('a[href="/guest"]')
  await b.locator('.questions').waitFor()
  await b.click('a[href="/personal"]')
  await b.locator('.profile').waitFor()
  await a.click('.person .danger:enabled')
  await a.locator('h2', {hasText:'Members (1)'}).waitFor()
  await b.goto(first)
  await b.locator('[role=alert]', {hasText:'unavailable'}).waitFor()
  assert.equal(await b.locator('.company').count(), 0)
  await b.click('a[href="/personal"]')
  await b.locator('.profile').waitFor()
  await b.locator('.account button').click()
  await b.waitForURL(url + '/login')
  console.log('PASS late response, public and personal switch, removal, saved URL, logout')
}

async function main() {
  const browser = await chromium.launch({channel:'chrome',headless:true})
  try { await test(browser) } finally { await browser.close() }
}
module.exports = { account, create, upload, email, url }
if (require.main === module) main().catch(e => { console.error(e); process.exitCode = 1 })
