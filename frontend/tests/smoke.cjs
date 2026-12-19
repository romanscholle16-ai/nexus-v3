// Playwright smoke test: node tests/smoke.cjs  (API must be serving http://127.0.0.1:8765/)
const { chromium } = require('playwright')
const path = require('path')
const fs = require('fs')

const BASE = process.env.NEXUS_URL || 'http://127.0.0.1:8765/'
const OUT = process.env.SCREEN_DIR || path.join(__dirname, 'screens')
fs.mkdirSync(OUT, { recursive: true })

const TABS = [
  ['Overview', 'Overview', 'overview'],
  ['Crypto Markets', 'Crypto Markets', 'crypto'],
  ['Index Markets', 'Index Markets', 'indices'],
  ['Live Market Monitor', 'Live Market Monitor', 'monitor'],
  ['Strategy Research Lab', 'Strategy Research Lab', 'lab'],
  ['Strategy Performance', 'Strategy Performance', 'performance'],
  ['Experiment History', 'Experiment History', 'experiments'],
  ['Strategy Graveyard', 'Strategy Graveyard', 'graveyard'],
  ['Portfolio', 'Portfolio', 'portfolio'],
  ['Paper Trading', 'Paper Trading', 'paper'],
  ['Risk Management', 'Risk Management', 'risk'],
  ['Data Health', 'Data Health', 'data'],
  ['System Health', 'System Health', 'health'],
  ['Agent Activity', 'Agent Activity', 'agents'],
  ['BTCC Specifications', 'BTCC Specifications', 'specs'],
  ['Settings', 'Settings', 'settings'],
]

;(async () => {
  const browser = await chromium.launch()
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
  const page = await ctx.newPage()
  const errors = []
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()) })
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message))
  page.on('response', (r) => { if (r.url().includes('/api/') && r.status() >= 400) errors.push(`http ${r.status()} ${r.url()}`) })

  let failed = 0
  const check = (ok, msg) => { console.log((ok ? 'PASS ' : 'FAIL ') + msg); if (!ok) failed++ }

  await page.goto(BASE, { waitUntil: 'networkidle' })
  check(await page.locator('[data-testid=live-badge]').innerText() === 'LIVE TRADING: DISABLED', 'LIVE TRADING: DISABLED badge visible')
  check(await page.locator('[data-testid=pause-btn]').isVisible(), 'pause/resume button visible')

  for (const [label, heading, id] of TABS) {
    await page.getByRole('button', { name: label, exact: true }).click()
    await page.getByRole('heading', { level: 2, name: heading, exact: true }).waitFor({ timeout: 8000 })
    await page.waitForLoadState('networkidle')
    await page.waitForFunction(() => !document.querySelector('main').innerText.includes('Loading…'), null, { timeout: 15000 }).catch(() => {})
    await page.waitForTimeout(400)
    const body = await page.locator('main').innerText()
    check(!/Failed to load|Loading…/.test(body), `${label}: rendered without load errors`)
    await page.screenshot({ path: path.join(OUT, `${id}.png`), fullPage: true })
  }

  // Hash routing for every tab
  for (const [, heading, id] of TABS) {
    await page.goto(BASE + '#' + id)
    await page.reload({ waitUntil: 'networkidle' })
    await page.getByRole('heading', { level: 2, name: heading, exact: true }).waitFor({ timeout: 8000 })
  }
  check(true, 'all 16 hash routes render their heading')

  // Specs: invalid verification shows the server 400 error (never succeeds)
  await page.getByRole('button', { name: 'BTCC Specifications', exact: true }).click()
  await page.locator('[data-testid=verify-form]').waitFor()
  check(/BLOCKED/.test(await page.locator('[data-testid=spec-blocked]').innerText()), 'specs: qualification BLOCKED note visible')
  await page.fill('[data-testid=vf-value]', '0.1')
  await page.fill('[data-testid=vf-url]', 'https://example.com/not-btcc')
  await page.fill('[data-testid=vf-quote]', 'x')
  await page.fill('[data-testid=vf-by]', 'smoke-test')
  await page.click('[data-testid=vf-submit]')
  await page.locator('[data-testid=vf-error]').waitFor({ timeout: 8000 })
  check(/HTTP 400/.test(await page.locator('[data-testid=vf-error]').innerText()), 'specs: invalid verify shows HTTP 400 detail')

  // Strategy Performance: open the strategy drawer
  await page.getByRole('button', { name: 'Strategy Performance', exact: true }).click()
  await page.waitForLoadState('networkidle')
  await page.waitForFunction(() => !document.querySelector('main').innerText.includes('Loading…'), null, { timeout: 15000 }).catch(() => {})
  const link = page.locator('table.clickable tbody tr td a').first()
  if (await link.count()) {
    await link.click()
    await page.locator('[data-testid=strategy-drawer]').waitFor({ timeout: 8000 })
    await page.waitForTimeout(500)
    const txt = await page.locator('[data-testid=strategy-drawer]').innerText()
    check(/stage 1/i.test(txt) && /stage 4/i.test(txt), 'strategy drawer shows stage reports')
    await page.screenshot({ path: path.join(OUT, 'lab-drawer.png'), fullPage: false })
    await page.getByRole('button', { name: 'Close' }).click()
  } else {
    console.log('INFO no strategies to open in drawer')
  }

  // Portfolio selector
  await page.getByRole('button', { name: 'Portfolio', exact: true }).click()
  for (const n of ['crypto', 'index', 'combined']) {
    await page.locator(`[data-testid=pf-${n}]`).click()
    await page.waitForTimeout(500)
    await page.waitForLoadState('networkidle')
    const t = await page.locator('main').innerText()
    check(!/Failed to load/.test(t), `Portfolio ${n} loads`)
  }

  // Pause / resume round trip (restores original state)
  const btn = page.locator('[data-testid=pause-btn]')
  const before = (await btn.innerText()).trim()
  await btn.click()
  await page.waitForFunction((b) => document.querySelector('[data-testid=pause-btn]').innerText.trim() !== b, before, { timeout: 8000 }).catch(() => {})
  const mid = (await btn.innerText()).trim()
  check(mid !== before, `pause toggle changes state (${before} -> ${mid})`)
  await btn.click()
  await page.waitForFunction((b) => document.querySelector('[data-testid=pause-btn]').innerText.trim() === b, before, { timeout: 8000 }).catch(() => {})
  check((await btn.innerText()).trim() === before, 'state restored')

  errors.splice(0, errors.length, ...errors.filter((e) => !/status of 400|\/verify/.test(e)))
  check(errors.length === 0, 'no console errors / uncaught exceptions / HTTP errors' + (errors.length ? ': ' + errors.join(' | ') : ''))
  await browser.close()
  console.log(failed ? `\n${failed} FAILED` : '\nALL PASSED')
  process.exit(failed ? 1 : 0)
})().catch((e) => { console.error(e); process.exit(1) })
