// Gate 5. Use the development stack and synthetic accounts only.
const { chromium } = require('playwright')
const { account, create, upload, email, url } = require('./workspaces.cjs')
const assert = require('node:assert/strict')
const path = require('node:path')
const os = require('node:os')

const question = 'How many days of annual leave do I get?'

async function policy(browser, page, days) {
  const writer = await browser.newPage()
  await writer.setContent('<h1>Employee handbook</h1><p style="break-before: page">Annual leave is ' + days + ' days per year.</p>')
  const buffer = await writer.pdf()
  await writer.close()
  const files = page.locator('.documents')
  await files.locator('input[type=file]').setInputFiles({name:'Leave Policy.pdf', mimeType:'application/pdf', buffer})
  await files.locator('select').selectOption('members')
  await files.locator('button.action').click()
  await files.locator('.document-row').filter({hasText:'Leave Policy.pdf'}).filter({hasText:'indexed'}).waitFor()
}

async function ask(page, text, expected) {
  await page.getByLabel('Ask a question').fill(text)
  await page.locator('.composer button').click()
  await page.locator('.answer').filter({hasText:expected}).last().waitFor()
  await page.locator('.composer button', {hasText:'Ask'}).waitFor()
}

async function checkSource(page, expected, location) {
  const ref = page.locator('.source').last()
  await ref.waitFor()
  assert((await ref.innerText()).includes(location))
  await ref.click()
  await page.locator('dialog mark', {hasText:expected}).waitFor()
  await page.waitForTimeout(1300)
  await page.locator('dialog button').click()
}

async function run(browser) {
  const alice = await account(browser, 'alice')
  const bob = await account(browser, 'bob')
  const nova = await create(alice, 'NovaTech')
  await policy(browser, alice, 24)
  await upload(alice, 'Board.txt', 'Board acquisition codename is Cobalt.', 'admins')
  const edge = await create(bob, 'FinEdge')
  await policy(browser, bob, 18)
  await upload(bob, 'Restricted.txt', 'Board acquisition codename is Amber.', 'admins')
  await bob.fill('.invite input', email('alice'))
  await bob.click('.invite button')
  await alice.click('a[href="/join"]')
  await alice.fill('[name=code]', await bob.locator('.notice code').textContent())
  await alice.click('form button.action')
  await alice.locator('.badge', {hasText:'employee'}).waitFor()
  await ask(alice, 'What is the board acquisition codename?', 'enough evidence')
  assert(!/Amber|Restricted.txt/.test(await alice.locator('.desk').innerText()))
  const size = {width:1280,height:900}
  const context = await browser.newContext({
    storageState:await alice.context().storageState(), viewport:size,
    recordVideo: process.env.NOVA_RECORD ? {dir:os.tmpdir(),size} : undefined,
  })
  const page = await context.newPage()
  page.setDefaultTimeout(15000)
  page.on('pageerror', error => { throw error })
  await page.goto(url + '/personal')
  await upload(page, 'Workshop.md', '# Planning workshop\nThe planning workshop starts at noon.', undefined)
  await page.evaluate(() => window.scrollTo(0,0))
  await ask(page, 'When does the planning workshop start?', 'noon')
  await checkSource(page,'noon','Planning workshop')
  await page.waitForTimeout(800)
  for (const [workspace,expected] of [[nova,'24 days'],[edge,'18 days']]) {
    await page.locator('nav a[href="' + new URL(workspace).pathname + '"]').click()
    await page.waitForURL(workspace)
    await page.waitForTimeout(650)
    await ask(page, question, expected)
    await page.waitForTimeout(1000)
    await checkSource(page, expected, 'v1 · Page 2')
    await page.waitForTimeout(900)
  }
  await page.locator('.chat-head button').click()
  await page.getByLabel('Chat history').selectOption({label:question})
  await page.locator('.answer', {hasText:'18 days'}).waitFor()
  assert(!/24 days|Amber/.test(await page.locator('.chat').innerText()))
  await page.waitForTimeout(1000)
  const video = page.video()
  await context.close()
  if (video) {
    await video.saveAs(path.resolve('sources','Phase_5_Demo.webm'))
    await video.delete()
  }
  await alice.reload()
  await alice.getByLabel('Chat history').locator('option', {hasText:question}).waitFor({state:'attached'})
  await alice.getByLabel('Chat history').selectOption({label:question})
  await alice.locator('.source').waitFor()
  for (const width of [1280,390,320]) {
    await alice.setViewportSize({width,height:850})
    assert(await alice.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
    await alice.screenshot({path:path.join(os.tmpdir(),'nova-chat-' + width + '.png'),fullPage:true})
  }
  // Deliver an old stream only after the browser has switched companies.
  let release
  const hold = new Promise(resolve => { release = resolve })
  const intercepted = new Promise(resolve => alice.route('**/chat', async route => {
    const response = await route.fetch()
    resolve()
    await hold
    await route.fulfill({response}).catch(() => {})
  }, {times:1}))
  await alice.getByLabel('Ask a question').fill(question)
  await alice.locator('.composer button').click()
  await Promise.race([intercepted, new Promise((_, reject) =>
    setTimeout(() => reject(Error('Missing chat request')), 10000))])
  await alice.locator('nav a', {hasText:'NovaTech'}).click()
  await alice.locator('h1', {hasText:'NovaTech'}).waitFor()
  release()
  await alice.getByLabel('Chat history').selectOption({label:question})
  await alice.locator('.answer', {hasText:'24 days'}).waitFor()
  assert(!/18 days/.test(await alice.locator('.chat').innerText()))
  await bob.reload()
  await bob.locator('h2',{hasText:'Members (2)'}).waitFor()
  const removal = bob.waitForResponse(r => r.url().endsWith('/remove'))
  await bob.locator('.person', {hasText:email('alice')}).locator('.danger').click()
  assert.equal((await removal).status(), 204)
  await bob.locator('h2',{hasText:'Members (1)'}).waitFor()
  await alice.goto(edge)
  await alice.locator('[role=alert]', {hasText:'unavailable'}).waitFor()
  assert.equal(await alice.locator('.answer').count(),0)
  await alice.goto(url+'/guest')
  await alice.locator('.questions button', {hasText:'citation'}).click()
  await alice.locator('.source', {hasText:'NovaKnowledge guide'}).waitFor()
  await alice.locator('.quota').waitFor()
  console.log('PASS public chat, personal citation, two company PDFs, history, audience, revocation and layout')
}

async function main() {
  const browser = await chromium.launch({channel:'chrome',headless:true})
  try { await run(browser) } finally { await browser.close() }
}
main().catch(e => { console.error(e); process.exitCode = 1 })
