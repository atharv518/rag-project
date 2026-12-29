// Check the published dashboard offline, without an account or a backend.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const { pathToFileURL } = require('node:url')

async function run() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  try {
    const page = await browser.newPage()
    page.on('pageerror', error => { throw error })
    await page.goto(pathToFileURL(path.resolve(__dirname, '../public/evaluation.html')).href)
    assert.equal(await page.locator('tbody tr').count(), 12)
    const values = () => page.locator('#cards b').allTextContents()
    assert.deepEqual(await values(), ['64', '47 / 49', '95.9%', '15 / 15'])
    await page.selectOption('#split', 'true')
    assert.equal((await values())[0], '12')
    await page.selectOption('#actor', 'employee')
    await page.selectOption('#kind', 'long')
    assert.equal((await values())[1], '1 / 1')
    await page.click('[type=reset]')
    assert.equal((await values())[0], '64')
    for (const width of [1400, 390, 320]) {
      await page.setViewportSize({ width, height: 860 })
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    }
    console.log('PASS dashboard metrics, held-out cases, workspace, type, reset and responsive layout')
  } finally {
    await browser.close()
  }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
