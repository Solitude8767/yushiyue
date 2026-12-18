// Synthetic local window only. No user browser profile, no live reservation calls.
const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const dir = path.resolve(process.argv[2] || 'test-results')
fs.mkdirSync(dir, { recursive: true })
let browser, page
const errors = [],
  report = []
const ok = (k, v = true) => {
  report.push({ check: k, observed: v })
  console.log('OK ' + k + ' ', v)
}
const app = spawn(process.env.YU_PYTHON || 'python', [path.join(__dirname, 'ui_host.py')], {
  stdio: ['pipe', 'pipe', 'pipe'],
  windowsHide: true,
})
const stopped = once(app, 'exit')
app.stderr.on('data', (d) => errors.push(String(d)))
const url = Promise.race([
  once(createInterface({ input: app.stdout }), 'line').then(([v]) => v),
  stopped.then(() => {
    throw Error('Host failed')
  }),
])
const idle = () => page.waitForFunction(() => !document.querySelector('[aria-busy=true]'))
const click = async (act, v) => {
  await idle()
  await page
    .locator('[data-act="' + act + '"]' + (v ? '[data-value="' + v + '"]' : '') + ':visible')
    .first()
    .click()
  await idle()
}
const go = async (p) => {
  await click('go', p)
  await page.waitForSelector('[data-act=go][aria-current=page][data-value="' + p + '"]', {
    state: 'attached',
  })
  await page.waitForSelector('#main .wrap')
}
const shot = async (selector, name) =>
  page
    .locator(selector)
    .first()
    .screenshot({ path: path.join(dir, name + '.png'), animations: 'disabled' })
const modalOK = () => click('confirm')
async function download(act, file) {
  const [d] = await Promise.all([page.waitForEvent('download'), click(act)])
  await d.saveAs(path.join(dir, file))
  return fs.readFileSync(path.join(dir, file), 'utf8')
}
async function inspect(tag) {
  const overflow = await page.evaluate(() =>
    [
      ...document.querySelectorAll(
        'main, aside, header,.card, .cell>button,.nav-item,.batch-title,.btn,.wrap,.one-slot,.one-copy,.one-dialog,.timing-hint,.timing-control',
      ),
    ]
      .filter((e) => e.clientWidth && e.scrollWidth - e.clientWidth > 3)
      .map((e) => [e.tagName, e.className, e.scrollWidth - e.clientWidth]),
  )
  if (overflow.length) errors.push([tag, overflow])
}
;(async () => {
  const base = await url
  browser = await chromium.launch({
    headless: true,
    ...(process.env.YU_CHROMIUM ? { executablePath: process.env.YU_CHROMIUM } : { channel: 'msedge' }),
  })
  const context = await browser.newContext({
    viewport: { width: 1360, height: 820 },
    acceptDownloads: true,
    timezoneId: 'Asia/Shanghai',
    locale: 'zh-CN',
  })
  await context.route('**/*', (r) =>
    r
      .request()
      .url()
      .startsWith(new URL(base).origin + '/') || r.request().url().startsWith('blob:')
      ? r.continue()
      : r.abort(),
  )
  page = await context.newPage()
  page.setDefaultTimeout(7500)
  page.on('pageerror', (ex) => errors.push(ex.message))
  let expectedDenial = false
  page.on('console', (msg) => {
    if (msg.type() !== 'error') return
    if (
      expectedDenial &&
      ['/api/check', '/api/links/recall'].some((p) => msg.location().url === new URL(p, base).href) &&
      msg.text().includes('422')
    )
      return
    errors.push(msg.text())
  })
  // A bad first response must not leave the desktop at an unrecoverable loading screen.
  await page.route(
    '**/api/meta',
    (r) => r.fulfill({ status: 200, contentType: 'application/json', body: '{' }),
    { times: 1 },
  )
  await page.goto(base)
  await click('retry-connect')
  await page.waitForSelector('body[data-ready=true]')
  ok('retry after initial service interruption')
  await shot('.overview', 'overview')
  await shot('.hero', 'hero')
  await shot('.metrics', 'metrics')
  await shot('#sidebar', 'nav')
  assert.match(await page.title(), /羽时约 HTTP版/)
  assert.match(await page.textContent('.brand small'), /HTTP 版/)
  assert.match(await page.textContent('.side-info'), /7\.3\.0/)
  ok('initial dashboard with distinct HTTP edition and version')
  if (!process.env.YU_CHROMIUM) {
    await click('about')
    await page.locator('dialog video').evaluate(async (v) => {
      v.muted = true
      await v.play()
    })
    await page.waitForFunction(() => document.querySelector('video')?.currentTime > 0.1)
    const dimensions = await page
      .locator('dialog video')
      .evaluate((v) => [v.videoWidth, v.videoHeight, v.duration])
    assert.ok(dimensions[0] > 0 && dimensions[1] > 0 && dimensions[2] > 0)
    ok('Edge local video playback', dimensions)
    await click('dismiss')
  }
  for (const width of [1360, 1120, 980, 940, 820, 700, 480, 390]) {
    await page.setViewportSize({ width, height: width >= 1100 ? 820 : 680 })
    for (const p of ['home', 'calendar', 'tasks', 'templates', 'history', 'settings', 'logs']) {
      await go(p)
      await inspect(p + width)
    }
  }
  ok('7 pages x 8 viewport sizes')
  await page.setViewportSize({ width: 1360, height: 850 })
  await go('calendar')
  assert.equal(await page.locator('.cell').count(), 15)
  await click('slot', '19:00-20:00')
  await click('more', '19:00-20:00')
  await click('slot', '20:00-21:00')
  await click('court', 'A3')
  await shot('.book-layout', 'booking')
  await shot('.book-layout .content', 'slots')
  await shot('.book-layout>.stack:last-child .content', 'execution')
  await click('save-plan')
  await page.fill('#template-name', '晚间训练')
  await modalOK()
  await page.waitForSelector('dialog', { state: 'hidden' })
  await go('templates')
  await click('default')
  await page.waitForSelector('.link.accent')
  await click('use')
  assert.equal(await page.locator('.chosen').count(), 2)
  ok('template + default + apply')
  await page.selectOption('#scenario', 'partial')
  await click('start')
  await modalOK()
  await page.waitForSelector('.job-row .partial')
  await page.waitForSelector('.job-row .success')
  await shot('.batch', 'batch')
  for (const width of [940, 1120, 1360]) {
    await page.setViewportSize({ width, height: 800 })
    await inspect('task-list-' + width)
  }
  await page.locator('.job-row').first().click()
  await page.waitForSelector('.receipt')
  await shot('dialog', 'receipt')
  await click('job-logs')
  await page.waitForSelector('.event')
  ok('two slots, distinct success and partial receipts')
  await go('calendar')
  await click('clear-slots')
  await click('slot', '17:00-18:00')
  await page.selectOption('#scenario', 'unknown')
  await click('start')
  await modalOK()
  await page.waitForSelector('.job-row .unknown')
  await page.locator('.job-row:has(.unknown)').first().click()
  await click('resolve-ok')
  await modalOK()
  await page.waitForSelector('dialog .success')
  await click('dismiss')
  ok('manual receipt reconciliation')
  await go('calendar')
  await click('mode', 'live')
  assert.equal(await page.inputValue('#key'), '')
  await page.fill('#key', 'SYNTHETIC_MARKER')
  await click('check-key')
  assert.match(await page.textContent('dialog'), /HTTP 明文/)
  assert.match(await page.textContent('dialog'), /不会提交订单/)
  const checkManual = page.waitForRequest((r) => new URL(r.url()).pathname === '/api/check')
  await modalOK()
  const manual = (await checkManual).postDataJSON()
  assert.ok(
    manual.confirm_http === true &&
      manual.confirm_live === true &&
      (process.platform === 'win32'
        ? manual.link_ticket && !manual.wxkey
        : manual.wxkey === 'SYNTHETIC_MARKER'),
  )
  await page.waitForSelector('dialog', { state: 'hidden' })
  ok('manual check needs explicit HTTP permission and sends only one local validation request')
  await click('timing', 'now')
  await click('start')
  assert.equal(await page.locator('#confirm-live').count(), 1)
  assert.match(await page.textContent('dialog'), /HTTP 明文/)
  assert.equal(await page.isChecked('#confirm-live'), false)
  await modalOK()
  assert.match(await page.textContent('.dialog-error'), /确认/)
  await click('dismiss')
  await click('mode', 'demo')
  assert.equal(await page.locator('#key').count(), 0)
  ok('real-mode confirmation barrier; NO real submission')
  await click('timing', 'later')
  await click('start')
  await modalOK()
  await page.waitForSelector('.job-row .waiting')
  await click('stop-batch')
  await modalOK()
  await page.waitForSelector('.job-row .stopped')
  ok('scheduled batch cancellation')
  await go('history')
  await page.selectOption('#history-status', 'partial')
  assert.equal(await page.locator('.job-row').count(), 1)
  const csv = await download('history-export', 'history.csv')
  assert.ok(csv.includes('部分成功') && !csv.includes('SYNTHETIC_MARKER') && !csv.includes('已停止'))
  await click('analytics')
  assert.match(await page.locator('.analysis-panel .large-number').textContent(), /50%/)
  await click('dismiss')
  ok('filtered CSV and counts')
  await go('settings')
  const readTiming = () =>
    page.locator('#timing-card input[type=number]').evaluateAll((xs) => xs.map((x) => x.valueAsNumber))
  assert.deepEqual(await readTiming(), [3, 150, 30])
  assert.deepEqual(await page.locator('.timing-control b').allTextContents(), ['s', 'ms', 's'])
  assert.equal(await page.locator('#poll-preview').textContent(), '150 ms = 0.15 秒')
  assert.equal(await page.getAttribute('#pref-interval', 'step'), '1')
  await page.waitForSelector('#toast.show', { state: 'hidden' })
  await shot('#timing-card', 'timing-default')
  for (const width of [1360, 1120, 980, 940, 820, 700, 480, 390]) {
    await page.setViewportSize({ width, height: 760 })
    await page.fill('#pref-interval', '60000')
    await inspect('timing-max-' + width)
    if (width === 940) await shot('#timing-card', 'timing-940')
    if (width === 390) await shot('#timing-card', 'timing-narrow')
  }
  await page.setViewportSize({ width: 1360, height: 840 })
  ok('formal defaults 3 s / 150 ms / 30 s with ms conversion in 8 widths')
  const savedParams = []
  page.on('request', (r) => {
    if (new URL(r.url()).pathname === '/api/settings') savedParams.push(r.postDataJSON())
  })
  for (const bad of ['', '99', '150.5', '60001']) {
    await page.fill('#pref-interval', bad)
    await click('save-prefs')
    await page.waitForFunction(() => document.querySelector('#toast.show')?.textContent.includes('轮询间隔'))
    assert.equal(await page.getAttribute('#pref-interval', 'aria-invalid'), 'true')
    assert.equal(savedParams.length, 0)
  }
  await click('pref-court', 'Y3')
  await page.uncheck('#notify')
  await page.fill('#pref-timeout', '11')
  await page.fill('#pref-max_wait', '58')
  await click('timing-reset')
  assert.deepEqual(await readTiming(), [3, 150, 30])
  assert.equal(await page.isChecked('#notify'), false)
  assert.equal(savedParams.length, 0)
  await page.check('#notify')
  ok('invalid timing never submitted, reset only changes the three pending fields')
  await page.fill('#pref-interval', '397')
  assert.equal(await page.textContent('#poll-preview'), '397 ms = 0.397 秒')
  await page.fill('#pref-timeout', '8')
  await click('save-prefs')
  await page.waitForFunction(() => document.querySelector('#toast.show')?.textContent.includes('已保存设置'))
  await click('theme')
  await page.waitForSelector('html[data-theme=dark]')
  const backup = await download('backup', 'settings.json')
  const obj = JSON.parse(backup)
  assert.ok(!backup.includes('SYNTHETIC_MARKER'))
  assert.deepEqual(obj.settings.priorities.Y, [4, 5, 3])
  assert.equal(obj.settings.timeout, 8)
  assert.equal(obj.settings.interval_ms, 397)
  assert.equal(obj.settings.interval, 1)
  assert.equal(savedParams[0].interval_ms, 397)
  assert.ok(!('interval' in savedParams[0]))
  await page.waitForSelector('#toast.show', { state: 'hidden' })
  await shot('#timing-card', 'timing-saved-dark')
  await go('templates')
  await click('delete-plan')
  await modalOK()
  await page.waitForSelector('.empty')
  await go('settings')
  await page.setInputFiles('#restore-file', path.join(dir, 'settings.json'))
  await modalOK()
  await page.waitForSelector('dialog', { state: 'hidden' })
  await page.reload()
  await page.waitForSelector('body[data-ready=true]')
  await page.waitForSelector('.preset-row')
  await page.waitForSelector('html[data-theme=dark]')
  await shot('.overview.bottom .content', 'recent-dark')
  for (const width of [940, 1120, 1360]) {
    await page.setViewportSize({ width, height: 800 })
    await inspect('record-rows-' + width)
  }
  ok('durable settings, dark mode and backup restore')
  await go('settings')
  assert.deepEqual(await readTiming(), [8, 397, 30])
  const old7 = structuredClone(obj)
  delete old7.settings.interval_ms
  old7.settings.interval = 2
  await page.setInputFiles('#restore-file', {
    name: 'ys-1-legacy.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(old7)),
  })
  await modalOK()
  await page.waitForSelector('dialog', { state: 'hidden' })
  assert.deepEqual(await readTiming(), [8, 2000, 30])
  await page.waitForSelector('#toast.show', { state: 'hidden' })
  await shot('#timing-card', 'timing-legacy-seconds')
  ok('exact ms retained on restore and reload; previous whole seconds multiplied by 1000')
  const old = {
    version: 1,
    advanced: {
      by_hall: Object.fromEntries(
        ['A', 'G', 'Y'].map((h) => [h, { selected_places: [2, 3], priority: [3, 2] }]),
      ),
      request_timeout: 3,
      poll_interval_ms: 275,
      max_wait_available_seconds: 30,
    },
  }
  await page.setInputFiles('#restore-file', {
    name: 'reserve_settings.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(old)),
  })
  await modalOK()
  await page.waitForSelector('dialog', { state: 'hidden' })
  assert.deepEqual(await readTiming(), [3, 275, 30])
  await click('timing-reset')
  assert.deepEqual(await readTiming(), [3, 150, 30])
  await click('save-prefs')
  await page.waitForFunction(() => document.querySelector('#toast.show')?.textContent.includes('已保存设置'))
  await page.reload()
  await page.waitForSelector('body[data-ready=true]')
  await go('settings')
  assert.deepEqual(await readTiming(), [3, 150, 30])
  await shot('#timing-card', 'timing-default-dark')
  assert.ok((await page.locator('#venue-A .prior').textContent()).includes('3 → 2'))
  ok('v6 275 ms stays 275 ms; restoring the defaults survives restart')
  await go('logs')
  await page.waitForSelector('.event')
  const log = await download('logs-export', 'logs.csv')
  assert.ok(!log.includes('SYNTHETIC_MARKER'))
  await click('logs-clear')
  await modalOK()
  await page.waitForSelector('#events .event:only-child')
  await go('history')
  await click('clear-history')
  await modalOK()
  await page.waitForSelector('.empty')
  ok('clear local logs & demo history')
  await click('theme')
  await page.waitForSelector('html[data-theme=light]')
  const linkButton = async (v) => {
    await click('intake', v)
    if (v === 'next') await page.waitForSelector('.intake-status.listening')
    if (v === 'forget') await page.waitForSelector('#key')
  }
  const waitForText = async (text) => {
    try {
      await page.waitForFunction(
        (str) => document.querySelector('#intake-panel')?.textContent.includes(str),
        text,
      )
    } catch {
      throw Error(
        'Missing receipt state: ' +
          text +
          '; observed: ' +
          (await page.locator('#intake-panel').textContent())?.replace(/\s+/g, ' ').slice(0, 220),
      )
    }
  }
  const copy = (kind) => app.stdin.write(kind + '\n')
  const checks = [],
    recalls = [],
    opens = []
  let newTasks = 0
  page.on('request', (r) => {
    const path = new URL(r.url()).pathname
    if (path === '/api/tasks') newTasks++
    if (path === '/api/check') checks.push(r.postDataJSON())
    if (path === '/api/links/recall') recalls.push(r.postDataJSON())
    if (path === '/api/links/open') opens.push(r.postDataJSON().action)
    if ((r.postData() || '').includes('OFFLINE_SAMPLE'))
      errors.push('raw value unexpectedly left the desktop adapter')
  })
  await go('home')
  await click('wechat')
  await page.waitForSelector('#intake-panel [data-value=next]')
  assert.equal(await page.locator('#intake-auto').isChecked(), false)
  assert.match(await page.textContent('.http-warning'), /HTTP 明文.*截获/)
  assert.match(await page.textContent('.intake-check'), /同意.*HTTP 明文.*不下单/)
  await shot('#intake-panel', 'link-start')
  await linkButton('guide')
  assert.match(await page.textContent('dialog'), /副馆羽毛球/)
  await shot('dialog', 'link-guide')
  await click('dismiss')
  await linkButton('next')
  await page.waitForSelector('.intake-status.listening')
  await shot('#intake-panel', 'link-wait')
  copy('link')
  await waitForText('已识别')
  await shot('#intake-panel', 'link-recognized')
  assert.ok(!(await page.content()).includes('OFFLINE_SAMPLE'))
  assert.ok(!(await page.content()).includes('unrelated clipboard text'))
  assert.equal(checks.length, 0)
  await click('slot', '17:00-18:00')
  await click('start')
  await page.waitForFunction(() => document.querySelector('#toast')?.textContent.includes('只读检查'))
  assert.equal(await page.locator('#confirm-live').count(), 0)
  await click('check-key')
  assert.match(await page.textContent('dialog'), /HTTP 明文.*篡改/)
  assert.match(await page.textContent('dialog [data-act=confirm]'), /确认明文查询/)
  await shot('dialog', 'http-check')
  await click('dismiss')
  assert.equal(checks.length, 0)
  await click('check-key')
  await modalOK()
  await waitForText('只读检查通过')
  assert.equal(checks.length, 1)
  assert.ok(checks[0].link_ticket && !checks[0].wxkey)
  assert.match(await page.textContent('.intake-proof'), /15 个时段/)
  await shot('#intake-panel', 'link-verified')
  await click('start')
  await page.waitForSelector('#confirm-live')
  assert.equal(await page.isChecked('#confirm-live'), false)
  assert.match(await page.textContent('dialog .checkbox'), /HTTP 明文/)
  assert.equal(await page.textContent('#review-timing'), '超时 3 s · 轮询 150 ms · 最长等待 30 s')
  await shot('dialog', 'http-confirm')
  ok('final live confirmation shows exact timing values and does not submit')
  await click('dismiss')
  ok('one-shot copy, no raw link, independent verification and booking consent')
  await page.check('#intake-keep')
  await page.waitForFunction(
    () =>
      document.querySelector('#intake-keep')?.checked && !document.querySelector('#intake-keep')?.disabled,
  )
  await go('home')
  await click('wechat')
  await waitForText('只读检查通过')
  await click('hall', 'Y')
  await waitForText('需要重新检查')
  await waitForText('不更改预约')
  assert.match(await page.textContent('.intake-amber'), /当前计划：主馆 Y/)
  await shot('#intake-panel', 'link-mismatch')
  await click('check-key')
  await modalOK()
  await waitForText('只读检查通过')
  assert.equal(checks[1].hall, 'Y')
  await linkButton('forget')
  await page.waitForSelector('#key')
  ok('explicit session reuse, change of hall requires new check, immediate clear')
  await linkButton('next')
  copy('missing')
  await waitForText('此页没有 wxkey')
  await shot('#intake-panel', 'link-missing')
  copy('link')
  await page.waitForTimeout(650)
  assert.equal(await page.locator('#key').count(), 1)
  await linkButton('current')
  await waitForText('已识别')
  await linkButton('forget')
  await linkButton('next')
  await linkButton('forget')
  copy('other')
  await page.waitForTimeout(550)
  assert.equal(await page.locator('.intake-error').count(), 0)
  ok('missing-key guidance, manual current copy, cancellation')
  await page.check('#intake-auto')
  await linkButton('next')
  expectedDenial = true
  const refusal = page.waitForResponse((r) => r.url() === new URL('/api/check', base).href)
  copy('denied')
  await waitForText('平台拒绝查询')
  assert.equal((await refusal).status(), 422)
  expectedDenial = false
  assert.equal(await page.locator('#intake-keep').count(), 0)
  await linkButton('forget')
  await page.check('#intake-auto')
  await linkButton('next')
  copy('intro')
  await waitForText('只读检查通过')
  assert.equal(checks.length, 4)
  assert.equal(newTasks, 0)
  assert.ok(
    checks.every((x) => x.confirm_live === true && x.confirm_http === true && x.link_ticket && !x.wxkey),
  )
  ok('opt-in read-only query, error is not success, early link and no orders')
  for (const width of [1360, 1120, 980, 940, 820, 700, 480, 390]) {
    await page.setViewportSize({ width, height: 760 })
    await inspect('intake-' + width)
  }
  await page.setViewportSize({ width: 1360, height: 840 })
  await click('mode', 'demo')
  await click('mode', 'live')
  await page.waitForSelector('#key')
  await click('theme')
  await page.waitForSelector('html[data-theme=dark]')
  await shot('#intake-panel', 'link-dark')
  await page.locator('#key').evaluate((el) => {
    const transfer = new DataTransfer()
    transfer.setData(
      'text/plain',
      'https://26501.koksoft.com/weixinordernewv7.aspx?lxbh=G&wxkey=USER_PASTE_TEST',
    )
    el.dispatchEvent(
      new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: transfer }),
    )
  })
  await waitForText('已识别')
  assert.ok(!(await page.content()).includes('USER_PASTE_TEST'))
  assert.equal(checks.length, 4)
  assert.match(await page.textContent('.intake-proof'), /古镇口 G/)
  await linkButton('forget')
  ok('user paste fallback in a synthetic clipboard event, no network')
  await page.check('#intake-auto')
  await linkButton('next')
  copy('stale')
  await waitForText('链接日期已过')
  await page.waitForTimeout(350)
  assert.equal(checks.length, 4)
  await page.reload()
  await page.waitForSelector('body[data-ready=true]')
  await click('wechat')
  await page.waitForSelector('#key')
  await linkButton('next')
  copy('link')
  await waitForText('已识别')
  await linkButton('forget')
  assert.equal(newTasks, 0)
  ok('stale link does not auto-check; refresh discards handle and can receive anew')
  await click('theme')
  await page.waitForSelector('html[data-theme=light]')
  await go('home')
  ok('reset on mode change, layout in 8 widths, dark and light modes')
  // Inspect the final consent flag before the local API. Never send this task to the host.
  await click('wechat')
  await page.check('#intake-auto')
  await linkButton('next')
  copy('link')
  await waitForText('只读检查通过')
  await click('slot', '17:00-18:00')
  await click('start')
  await page.waitForSelector('#confirm-live')
  assert.equal(newTasks, 0)
  let submitted
  await page.route(
    '**/api/tasks',
    async (route) => {
      submitted = route.request().postDataJSON()
      await route.fulfill({ json: { ids: ['UI_ONLY'] } })
    },
    { times: 1 },
  )
  await page.check('#confirm-live')
  await modalOK()
  await page.waitForSelector('dialog', { state: 'hidden' })
  assert.equal(newTasks, 1)
  assert.ok(submitted.confirm_http === true && submitted.confirm_live === true)
  assert.ok(submitted.mode === 'live' && submitted.link_ticket && !submitted.wxkey)
  ok('HTTP booking opt-in payload intercepted by UI fixture before local task creation')
  if (process.platform === 'win32') {
    // Only the synthetic host owns a slot, and it lives under a new temporary directory.
    await page.reload()
    await page.waitForSelector('body[data-ready=true]')
    await page.waitForSelector('#quick-key')
    await shot('#quick-key', 'one-setup')
    assert.equal(await page.locator('[data-act=recall]').count(), 0)
    await page.locator('#quick-key [data-act=wechat]').click()
    await idle()
    await page.waitForSelector('#key')
    assert.equal(await page.locator('[data-value=remember]').count(), 0)
    await page.check('#intake-auto')
    await linkButton('next')
    copy('link')
    await waitForText('只读检查通过')
    await linkButton('remember')
    assert.equal(await page.inputValue('#remember-days'), '1')
    assert.equal(await page.isChecked('#remember-permission'), false)
    await shot('dialog', 'one-save')
    await modalOK()
    assert.match(await page.textContent('.dialog-error'), /请先确认/)
    await click('dismiss')
    await page.reload()
    await page.waitForSelector('body[data-ready=true]')
    assert.equal(await page.locator('[data-act=recall]').count(), 0)
    ok('no durable key by default, refusal and cancelling save do not persist')
    await click('wechat')
    await page.waitForSelector('#key')
    await page.check('#intake-auto')
    await linkButton('current')
    await waitForText('只读检查通过')
    await linkButton('remember')
    await page.selectOption('#remember-days', '7')
    await page.check('#remember-permission')
    await modalOK()
    await waitForText('已记住 · 至')
    await shot('#intake-panel', 'one-saved')
    const before = { tasks: newTasks, checks: checks.length, opens: opens.length }
    copy('missing')
    await page.reload()
    await page.waitForSelector('#quick-key [data-act=recall]')
    await shot('#quick-key', 'one-home')
    await shot('#main', 'one-dashboard')
    assert.match(await page.textContent('#quick-key'), /不识别当前微信账号/)
    assert.match(await page.textContent('#quick-key'), /HTTP 明文.*不下单/)
    assert.deepEqual(recalls, [])
    for (const width of [1360, 1120, 980, 940, 820, 700, 480, 390]) {
      await page.setViewportSize({ width, height: 760 })
      await inspect('remembered-' + width)
    }
    await shot('#quick-key', 'one-narrow')
    await page.setViewportSize({ width: 1360, height: 840 })
    await click('theme')
    await page.waitForSelector('html[data-theme=dark]')
    await shot('#quick-key', 'one-dark')
    assert.equal(checks.length, before.checks)
    assert.equal(opens.length, before.opens)
    assert.equal(recalls.length, 0)
    await click('recall')
    await waitForText('只读检查通过')
    await waitForText('未获取新密钥')
    await shot('#intake-panel', 'one-verified')
    assert.equal(recalls.length, 1)
    assert.equal(checks.length, before.checks)
    assert.equal(opens.length, before.opens)
    assert.ok(
      recalls[0].confirm_http &&
        recalls[0].confirm_live &&
        recalls[0].confirm_recall &&
        recalls[0].saved_id &&
        !recalls[0].wxkey,
    )
    assert.equal(await page.isChecked('#intake-keep'), false)
    assert.equal(newTasks, before.tasks)
    assert.ok(!(await page.content()).includes('OFFLINE_SAMPLE'))
    assert.equal(await page.locator('[data-value=remember]').count(), 0)
    ok('one click after reload: 1 recheck via saved slot, no clipboard, raw key, duplicate check or task')
    await click('slot', '17:00-18:00')
    await click('start')
    await page.waitForSelector('#confirm-live')
    assert.match(await page.textContent('dialog'), /无法识别当前微信账号/)
    assert.equal(await page.isChecked('#confirm-live'), false)
    await click('dismiss')
    await click('hall', 'Y')
    await waitForText('需要重新检查')
    await linkButton('forget')
    await page.waitForSelector('#intake-panel [data-act=recall]')
    await shot('#intake-panel', 'one-panel')
    await click('recall')
    await waitForText('只读检查通过')
    assert.equal(recalls[1].hall, 'Y')
    assert.match(await page.textContent('.intake-proof'), /主馆 Y/)
    assert.equal(newTasks, before.tasks)
    ok('recalled key has separate order consent, can recheck a different hall without overriding plan')
    await go('settings')
    const afterBackup = await download('backup', 'one-settings.json')
    assert.ok(!afterBackup.includes('OFFLINE_SAMPLE') && !afterBackup.includes(recalls[0].saved_id))
    await go('home')
    await page.route(
      '**/api/links/recall',
      (r) => r.fulfill({ status: 422, json: { error: '演练：凭据已失效。' } }),
      { times: 1 },
    )
    expectedDenial = true
    await click('recall')
    await waitForText('未创建预约')
    await shot('#intake-panel', 'one-denied')
    expectedDenial = false
    assert.equal(await page.locator('.intake-status.verified').count(), 0)
    assert.equal(opens.length, before.opens)
    assert.equal(newTasks, before.tasks)
    assert.equal(recalls.length, 3)
    ok('refused recall does not silently fall back; backup excludes record')
    await click('recall')
    await waitForText('只读检查通过')
    await linkButton('erase')
    await click('dismiss')
    await waitForText('已记住 · 至')
    await linkButton('erase')
    await modalOK()
    await page.waitForSelector('#key')
    assert.equal(await page.locator('[data-act=recall]').count(), 0)
    await page.reload()
    await page.waitForSelector('body[data-ready=true]')
    assert.equal(await page.locator('[data-act=recall]').count(), 0)
    assert.equal(newTasks, before.tasks)
    assert.equal(opens.length, before.opens)
    assert.equal(recalls.length, 4)
    ok('forget clears the restored handle and durable record and survives reload')
    await click('wechat')
    await page.waitForSelector('#key')
    await page.fill('#key', 'SYNTHETIC_MARKER')
    await click('check-key')
    await modalOK()
    await waitForText('来源：手动输入')
    await waitForText('只读检查通过')
    assert.ok(!(await page.content()).includes('SYNTHETIC_MARKER'))
    await linkButton('remember')
    await page.check('#remember-permission')
    await modalOK()
    await waitForText('已记住 · 至')
    await linkButton('forget')
    await page.waitForSelector('#intake-panel [data-act=recall]')
    await page.fill('#key', 'SYNTHETIC_MARKER')
    await click('recall')
    await page.waitForFunction(() =>
      document.querySelector('#toast.show')?.textContent.includes('清空手动输入'),
    )
    assert.equal(recalls.length, 4)
    assert.equal(await page.inputValue('#key'), 'SYNTHETIC_MARKER')
    await page.fill('#key', '')
    await page.check('#intake-auto')
    await linkButton('next')
    copy('link')
    await waitForText('只读检查通过')
    await waitForText('替换本机密钥')
    await linkButton('remember')
    assert.match(await page.textContent('dialog'), /替换本机密钥/)
    assert.equal(await page.isChecked('#remember-permission'), false)
    await page.check('#remember-permission')
    await modalOK()
    await waitForText('已记住 · 至')
    await go('home')
    await click('recall')
    await waitForText('只读检查通过')
    await page.check('#intake-keep')
    await page.waitForFunction(
      () =>
        document.querySelector('#intake-keep')?.checked && !document.querySelector('#intake-keep')?.disabled,
    )
    await go('home')
    assert.match(await page.textContent('#quick-key'), /继续使用/)
    await linkButton('erase')
    await modalOK()
    assert.equal(await page.locator('[data-act=recall]').count(), 0)
    assert.match(await page.textContent('#quick-key'), /首次设置/)
    await click('wechat')
    await page.waitForSelector('#key')
    assert.equal(await page.inputValue('#key'), '')
    assert.equal(recalls.length, 5)
    assert.equal(newTasks, before.tasks)
    ok('manual onboarding, conflicting input, explicit replacement and dashboard forget')
    await page.check('#intake-auto')
    await linkButton('current')
    await waitForText('只读检查通过')
    await linkButton('remember')
    await page.check('#remember-permission')
    await modalOK()
    await waitForText('已记住 · 至')
    await go('home')
    await page.route(
      '**/api/links/recall',
      async (r) => {
        const res = await r.fetch()
        assert.equal(res.status(), 200)
        await r.fulfill({ status: 200, contentType: 'application/json', body: '{' })
      },
      { times: 1 },
    )
    await click('recall')
    await waitForText('未收到完整的检查结果')
    assert.equal(recalls.length, 6)
    assert.equal(await page.locator('.intake-status.verified').count(), 0)
    await click('recall')
    await waitForText('只读检查通过')
    assert.equal(recalls.length, 7)
    await linkButton('erase')
    await modalOK()
    assert.equal(newTasks, before.tasks)
    ok('lost response: orphan handle cleared, never auto-retried, next explicit check works')
  }
  assert.deepEqual(errors, [])
})()
  .catch((e) => {
    console.error(e.message)
    process.exitCode = 1
  })
  .finally(async () => {
    if (browser) await browser.close()
    app.stdin.end('stop\n')
    await stopped
    fs.writeFileSync(
      path.join(dir, 'ui-check.json'),
      JSON.stringify({ report, errors, ok: !process.exitCode && !errors.length }, null, 2),
    )
    if (errors.length) {
      console.error(JSON.stringify(errors).slice(0, 2000))
      process.exitCode = 1
    }
  })
