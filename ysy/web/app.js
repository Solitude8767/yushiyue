import { icon as i, logo, courtArt } from './icons.js'
import { linkDesk } from './intake.js'
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
const localTime = (s) => s.slice(0, 16).replace('T', ' ')
const pad = (n) => String(n).padStart(2, '0')
const total = (xs) => xs.reduce((s, x) => s + x, 0)
const pages = {
  home: '控制中心',
  calendar: '新建预约',
  tasks: '任务管理',
  history: '预约记录',
  templates: '常用方案',
  logs: '运行日志',
  settings: '设置',
}
const filters = {
  tasks: { group: 'all', mode: 'all' },
  history: { mode: 'all', date: '', hall: 'all', status: 'all', page: 0 },
}
const demoLabel = '离线演练'
const token = location.hash.slice(1)
const dlg = $('#dialog')
let meta,
  intake,
  state = { jobs: [], templates: [] },
  page = 'home',
  draft,
  prefs,
  busy = false,
  timeOffset = 0,
  refreshing = false
let timer,
  detailId = '',
  logItems = [],
  logJob = '*',
  logCursor = 0,
  logGeneration = 0,
  logBusy = false
let modalCallback,
  lastConnected = true,
  downloading = false
function toast(text, error = false) {
  const node = $('#toast')
  node.className = error ? 'error show' : 'show'
  node.textContent = text
  clearTimeout(timer)
  timer = setTimeout(() => node.classList.remove('show'), error ? 5800 : 3000)
}
async function api(path, data, raw = false) {
  const headers = { 'X-Yu-Session': token }
  const opts = {
    method: data === undefined ? 'GET' : 'POST',
    headers,
    cache: 'no-store',
    signal: AbortSignal.timeout(path === 'update-download' ? 210000 : 45000),
  }
  if (data !== undefined) {
    headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(data)
  }
  let r
  try {
    r = await fetch('/api/' + path, opts)
  } catch {
    throw Error('本机服务未响应。请先查看任务记录，不要重复提交。')
  }
  if (r.ok && raw) return r
  const result = await r.json()
  if (!r.ok) throw Object.assign(Error(result.error || '操作未完成。'), { status: r.status })
  return result
}
async function download(url, filename) {
  const response = await api(url, undefined, true)
  const blob = new Blob([await response.arrayBuffer()], { type: response.headers.get('Content-Type') })
  const link = Object.assign(document.createElement('a'), {
    href: URL.createObjectURL(blob),
    download: filename,
  })
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(link.href), 30000)
}
function button(text, act, ico = '', cl = 'btn', value = '', more = '') {
  return `<button type="button" class="${cl}" data-act="${act}" data-value="${esc(value)}" ${more}>${ico ? i(ico) : ''}${esc(text)}</button>`
}
const ib = (name, action, title, v = '', cl = 'icon-btn') =>
  button('', action, name, cl, v, `title="${esc(title)}" aria-label="${esc(title)}"`)
const option = (k, v, current) =>
  `<option value="${esc(k)}" ${k === current ? 'selected' : ''}>${esc(v)}</option>`
const choices = (object, cur) =>
  Object.entries(object)
    .map(([k, v]) => option(k, v, cur))
    .join('')
const modePick = (id, current) =>
  `<select id="${id}" aria-label="预约类型">${choices({ all: '所有类型', live: '正式预约', demo: demoLabel }, current)}</select>`
const live = (j) => j.mode === 'live'
const active = (j) => meta.active.includes(j.status)
const ended = (j) => !active(j) && j.status !== 'unknown'
const byId = (id) => state.jobs.find((j) => j.id === id)
const planById = (id) => state.templates.find((t) => t.id === id)
const modeTag = (j) => `<span class="type ${j.mode}">${live(j) ? '正式' : '演练'}</span>`
const status = (j) => `<span class="status ${j.status}"><b></b>${meta.status[j.status]}</span>`
const displayCourts = (j) => j.success.map((n) => n + ' 号').join('、')
const empty = (ico, title, desc, action = '') =>
  `<div class="empty"><span class="empty-icon">${i(ico, 27)}</span><h3>${esc(title)}</h3><p>${esc(desc)}</p>${action}</div>`
const panelTitle = (title, right = '', sub = '') =>
  `<div class="section-title"><div><h2>${title}</h2>${sub ? `<p>${sub}</p>` : ''}</div>${right}</div>`
const label = (name, input, extra = '') =>
  `<label class="field"><span>${name}</span>${input}${extra ? `<small>${extra}</small>` : ''}</label>`
const sumCount = (order) => total(Object.values(order))
const slotsText = (order) =>
  meta.slots
    .filter((s) => order[s])
    .map((s) => s + ' × ' + order[s])
    .join('　')
const hallName = (h) => meta.halls[h]
const httpRisk = '预约密钥通过 HTTP 明文发送，可能被截获或篡改。请只在可信网络上操作。'
const dates = (days = 0) => new Date(Date.now() + timeOffset + 8 * 3600000 + days * 86400000).toISOString()
const day = (days = 0) => dates(days).slice(0, 10)
const nextDay = (clock) => day(dates().slice(11, 16) < clock ? 1 : 2)
function runText(d) {
  if (d.instant) return '立即执行'
  if (!d.date || !d.clock) return '请补全日期和时间'
  return new Date(Date.parse(d.date + 'T12:00Z') - 86400000).toISOString().slice(0, 10) + ' ' + d.clock
}
function modal(title, body, footer = '', kind = '') {
  detailId = ''
  modalCallback = null
  dlg.className = kind
  dlg.innerHTML = `<div class="modal-head"><h2 id="dialog-title">${esc(title)}</h2>${ib('close', 'dismiss', '关闭')}</div><div class="modal-body">${body}</div><div class="dialog-error" role="alert"></div>${footer ? `<div class="modal-actions">${footer}</div>` : ''}`
  if (!dlg.open) dlg.showModal()
  dlg.scrollTop = 0
}
function closeModal() {
  detailId = ''
  dlg.close()
  dlg.innerHTML = ''
  modalCallback = null
}
dlg.addEventListener('cancel', (e) => {
  e.preventDefault()
  closeModal()
})
function confirmBox(title, html, ok, action, danger = false) {
  modal(
    title,
    html,
    button('取消', 'dismiss') + button(ok, 'confirm', '', danger ? 'btn danger' : 'btn primary'),
  )
  modalCallback = action
}
function notice(msg, danger = false) {
  return `<div class="notice ${danger ? 'amber' : ''}">${i(danger ? 'warn' : 'info', 17)}<div>${msg}</div></div>`
}
function countDown(iso) {
  let s = Math.max(0, Math.ceil((Date.parse(iso) - Date.now() - timeOffset) / 1000))
  return [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60].map(pad).join(' : ')
}
function tick() {
  intake?.tick()
  if ($('#local-time')) $('#local-time').textContent = dates().slice(11, 19)
  for (const e of $$('[data-time]')) e.textContent = countDown(e.dataset.time)
}
function nav() {
  const group = (keys) =>
    keys
      .map(
        (k) =>
          `<button type="button" data-act="go" data-value="${k}" class="nav-item ${page === k ? 'selected' : ''}" aria-label="${pages[k]}" title="${pages[k]}" ${page === k ? 'aria-current="page"' : ''}>${i(k, 20)}<span>${pages[k]}</span>${k === 'tasks' ? '<b id="badge" hidden></b>' : ''}</button>`,
      )
      .join('')
  $('#sidebar').innerHTML =
    `<button class="brand" data-act="go" data-value="home" aria-label="羽时约 HTTP版 控制中心">${logo}<span>羽时约<small>HTTP 版</small></span></button>
  <nav><div class="nav-label">工作区</div>${group(['home', 'calendar', 'tasks', 'history', 'templates'])}
  <div class="nav-label">管理</div>${group(['logs', 'settings'])}</nav>
  <div class="side-foot"><div class="side-status"><span class="led"></span><span id="status-line">本机服务已连接</span></div>
  <div class="side-info"><button data-act="about" title="关于羽时约">v${meta.version}</button>${meta.desktop ? ib('tray', 'tray', '最小化到托盘') + ib('exit', 'close-window', '退出羽时约') : ''}</div></div>`
  const dark = state.settings.theme === 'dark'
  $('#header').innerHTML =
    `<div class="heading"><h1>${pages[page]}</h1><span class="date">${day()}　${['周日', '周一', '周二', '周三', '周四', '周五', '周六'][new Date(day()).getUTCDay()]}</span></div>
    <div class="head-actions"><span class="time">${i('clock', 16)}<span id="local-time"></span><small>北京时间</small></span>
    ${ib(dark ? 'sun' : 'moon', 'theme', dark ? '切换浅色' : '切换深色')}
    ${page !== 'calendar' ? button('新建预约', 'go', 'add', 'btn primary', 'calendar') : button('载入方案', 'go', 'templates', 'btn', 'templates')}</div>`
  statusBar()
  tick()
}
function statusBar() {
  const badge = $('#badge'),
    pending = state.jobs.filter((j) => !ended(j)).length
  if (badge) {
    badge.hidden = !pending
    badge.textContent = String(pending)
  }
  if ($('#status-line')) $('#status-line').textContent = lastConnected ? '本机服务已连接' : '正在重新连接'
  document.body.classList.toggle('offline', !lastConnected)
}
function go(name, value = null) {
  if (dlg.open) closeModal()
  if (page === 'calendar') intake?.leave()
  if ($('#key')) $('#key').value = ''
  page = name
  if (name === 'calendar') draft = makeDraft(value)
  if (name === 'settings') prefs = structuredClone(state.settings)
  if (name === 'logs') {
    logGeneration++
    logItems = []
    logCursor = 0
    logJob = '*'
  }
  nav()
  render()
  $('#main').scrollTop = 0
  $('#main').focus({ preventScroll: true })
}
function render() {
  const old = $('#main').scrollTop
  $('#main').innerHTML =
    '<div class="wrap">' +
    { home, calendar, tasks, history: historyPage, templates, logs, settings }[page]() +
    '</div>'
  $('#main').scrollTop = old
  if (page === 'logs') void loadLogs()
  tick()
}
async function refresh(force = false) {
  if (refreshing && !force) return
  if (refreshing) await refreshing
  refreshing = (async () => {
    const snap = await api('state' + (force || !state.revision ? '' : '?revision=' + state.revision))
    timeOffset = Date.parse(snap.now) + 450 - Date.now()
    const before = new Map(state.jobs.map((j) => [j.id, j]))
    state = { ...state, ...snap }
    document.documentElement.dataset.theme = state.settings.theme
    lastConnected = true
    statusBar()
    if (snap.jobs && $('#main .wrap')) {
      if (page === 'home' || page === 'tasks' || page === 'history' || page === 'templates') render()
      if (page === 'logs') void loadLogs()
      if (detailId && dlg.open && byId(detailId)) detailBody(detailId)
      for (const j of state.jobs) {
        const prev = before.get(j.id)
        if (prev && active(prev) && !active(j) && page !== 'tasks') {
          toast(
            (live(j) ? '正式' : '演练') +
              ' · ' +
              j.slot +
              ' ' +
              meta.status[j.status] +
              ' ' +
              j.success.length +
              '/' +
              j.need,
            j.status === 'unknown',
          )
          break
        }
      }
    }
  })()
  try {
    await refreshing
  } catch (e) {
    lastConnected = false
    statusBar()
    if (force) throw e
  } finally {
    refreshing = false
  }
}
function row(j) {
  return `<button class="job-row" data-act="detail" data-value="${j.id}" aria-label="查看 ${hallName(j.hall)} ${j.slot} ${meta.status[j.status]} 详情">
    <span class="hall-mark hall-${j.hall}">${j.hall}</span>
    <span class="job-title"><strong>${hallName(j.hall)} ${modeTag(j)}</strong><small>${j.date}</small></span>
    <span class="slot-label"><strong>${j.slot}</strong><small>${j.status === 'waiting' ? '启动 ' + localTime(j.runtime).slice(5) : displayCourts(j) || '未确认场号'}</small></span>
    <span class="progress-count"><strong>${j.success.length} <em>/ ${j.need}</em></strong><small>已确认</small></span>
    ${status(j)}${i('right', 16)}</button>`
}
function home() {
  const jobs = state.jobs,
    waiting = jobs.filter((j) => j.status === 'waiting').sort((a, b) => a.runtime.localeCompare(b.runtime))
  const running = jobs.filter((j) => active(j) && j.status !== 'waiting'),
    next = running[0] || waiting[0],
    pending = jobs.filter((j) => j.status === 'unknown')
  const ok = total(jobs.filter((j) => live(j) && j.created.startsWith(day())).map((j) => j.success.length))
  const metrics = [
    ['clock', '进行中', waiting.length + running.length, 'tasks', '包含等待启动和演练'],
    ['ok', '今日已确认', ok, 'history', '今日新建的正式任务 · 块'],
    ['warn', '待核对', pending.length, 'unknowns', '核对前不重复提交'],
  ]
  const importCaption = intake?.reusable() ? '复用凭据' : intake?.savedReady() ? '重新导入' : '微信取钥'
  const lead = next
    ? `<div class="eyebrow"><b></b>${live(next) ? '正式预约' : demoLabel}　/　${active(next) && next.status !== 'waiting' ? '当前任务' : '下一项预约'}</div>
     <h2 class="digits">${next.status === 'waiting' ? `<span data-time="${next.runtime}">${countDown(next.runtime)}</span>` : meta.status[next.status]}</h2>
     <p>${next.date}　${hallName(next.hall)}　${next.slot}</p>
     <div class="hero-links">${button('查看任务', 'detail', 'arrow', 'btn lime', next.id)}${button(importCaption, 'wechat', 'key', 'btn ghost')}</div>`
    : `<div class="eyebrow"><b></b>羽毛球　/　场地预约</div>
    <h2>下一场，何时见？</h2><p>选好场馆和时段，定时开始预约。</p>
    <div class="hero-links">${button('选择场地', 'go', 'calendar', 'btn lime', 'calendar')}${button(importCaption, 'wechat', 'key', 'btn ghost')}${button('快速演练', 'quick', 'play', 'btn ghost')}</div>`
  const recent = [...jobs.filter((j) => !ended(j)), ...jobs.filter(ended)].slice(0, 4)
  return `<div class="overview">
    <section class="hero">${courtArt}<div class="hero-text">${lead}</div></section>
    <section class="card metrics">${metrics.map(([iconName, name, value, target, description]) => `<button data-act="metric" data-value="${target}"><span class="metric-icon ${iconName}">${i(iconName, 21)}</span><span class="metric-name"><strong>${name}</strong><small>${description}</small></span><b>${pad(value)}</b>${i('right', 15)}</button>`).join('')}</section>
    </div>
    ${intake?.dashboard(makeDraft().hall) || ''}
    ${pending.length ? notice('有 ' + pending.length + ' 项提交尚无可靠回执。' + button('前往核对', 'metric', '', 'link', 'unknowns'), true) : ''}
    <div class="overview bottom"><section class="card content">${panelTitle('近期任务', button('查看全部', 'go', 'right', 'link', 'tasks'))}
    ${recent.length ? recent.map(row).join('') : empty('tasks', '还没有预约任务', '先用演练熟悉从选场到查看回执的流程，不会访问预约平台。', button('试一次演练', 'quick', 'play', 'btn'))}</section>
    <section class="card content">${panelTitle('常用方案', button('管理', 'go', 'right', 'link', 'templates'))}
    ${
      state.templates.length
        ? state.templates
            .slice(0, 4)
            .map(
              (t) =>
                `<button class="preset-row" data-act="use" data-value="${t.id}"><span class="hall-mark hall-${t.hall}">${t.hall}</span><span><strong>${esc(t.name)}</strong><small>${hallName(t.hall)} · ${Object.keys(t.order).length} 个时段</small></span>${i('right', 16)}</button>`,
            )
            .join('')
        : `<div class="starter"><div class="court-badge">${i('court', 28)}<span>示例方案</span></div><h3>工作日晚场</h3><p>副馆 A · 19:00–20:00 · 1 块</p>${button('使用此方案', 'example', 'arrow', 'btn')}</div>`
    }</section></div>`
}
function makeDraft(t) {
  const def = t || planById(state.settings.default_template)
  const hall = def?.hall || 'A'
  return {
    mode: 'demo',
    instant: true,
    scenario: 'normal',
    date: day(1),
    clock: def?.clock || '08:00',
    hall,
    priority: [...(def?.priority || state.settings.priorities[hall])],
    order: { ...(def?.order || {}) },
    policy: def?.policy || 'allow',
    id: def?.id || '',
    name: def?.name || '',
  }
}
function example() {
  return {
    name: '工作日晚场',
    hall: 'A',
    order: { '19:00-20:00': 1 },
    policy: 'allow',
    clock: '08:00',
    priority: [...state.settings.priorities.A],
  }
}
function courts(values, hall, edit = false) {
  const key = edit ? 'pref-court' : 'court'
  return `<div class="courts">${Array.from({ length: 8 }, (_, n) => n + 1)
    .map(
      (c) =>
        `<button type="button" class="court ${values.includes(c) ? 'on' : ''}" data-act="${key}" data-value="${hall}${c}" aria-label="${hallName(hall)} ${c} 号场" aria-pressed="${values.includes(c)}">${c}</button>`,
    )
    .join('')}</div>
   <div class="prior">尝试顺序　<strong>${values.join(' → ') || '请选择场地'}</strong></div>`
}
function slotGrid() {
  return meta.slots
    .map((s) => {
      const n = draft.order[s] || 0
      return `<div class="cell ${n ? 'chosen' : ''}">
      <button type="button" data-act="slot" data-value="${s}" aria-pressed="${!!n}" aria-label="${s}">${s}</button>
      ${n ? `<div class="step">${ib('minus', 'less', '减少 ' + s, s)}<b>${n}</b>${ib('add', 'more', '增加 ' + s, s)}</div>` : '<span class="slot-add">' + i('add', 14) + '</span>'}</div>`
    })
    .join('')
}
function calendar() {
  const d = draft
  return `<div class="book-layout"><div class="stack">
   <section class="card content">${panelTitle('场馆与时段', button('清空时段', 'clear-slots', '', 'link'))}
   <div class="venues">${Object.entries(meta.halls)
     .map(
       ([k, v]) =>
         `<button data-act="hall" data-value="${k}" class="venue ${k === d.hall ? 'on' : ''}" aria-pressed="${k === d.hall}">${i('pin')}${v}${k === d.hall ? i('ok', 16) : ''}</button>`,
     )
     .join('')}</div>
   <p class="subhead">预约时段 <small>多选，点击时段可取消</small></p><div id="slots" class="slots">${slotGrid()}</div></section>
   <section class="card content">${panelTitle('场地优先级', button('还原场馆设置', 'reset-courts', 'refresh', 'link'))}
   <div id="court-picker">${courts(d.priority, d.hall)}</div>
   <p class="form-hint">按点击顺序加入优先队列。再次点击移除场地。</p>
   ${label('数量策略', `<select id="policy">${choices({ allow: '允许部分成功 · 有几块先订几块', enough: '候选够数再开始 · 不保证同时成交' }, d.policy)}</select>`)}</section>
  </div><div class="stack"><section class="card content form-stack">
    ${panelTitle('执行设置')}
    <div class="seg wide">${[
      ['demo', '离线演练'],
      ['live', '正式预约'],
    ]
      .map(([k, name]) => button(name, 'mode', '', d.mode === k ? 'selected' : '', k))
      .join('')}</div>
    ${
      d.mode === 'demo'
        ? `${label('演练场景', `<select id="scenario">${choices(meta.scenarios, d.scenario)}</select>`)}<div class="form-hint">使用本地模拟数据，不需要凭据，不会产生真实订单。</div>`
        : intake.view()
    }
    <div class="seg wide">${button('立即执行', 'timing', '', d.instant ? 'selected' : '', 'now') + button('定时启动', 'timing', '', !d.instant ? 'selected' : '', 'later')}</div>
    <div class="fields two">${label('预约日期', `<input id="book-date" type="date" min="${day(1)}" max="${day(90)}" value="${d.date}" ${d.instant ? 'disabled' : ''}>`)}
    ${label('启动时刻', `${d.instant ? '<input type="text" value="现在" disabled>' : `<input id="book-clock" type="time" value="${d.clock}">`}`)}</div>
    <div class="summary" id="summary">${summary()}</div>
    <div class="form-actions">${button(d.id ? '更新方案' : '保存方案', 'save-plan', 'templates', 'btn') + button(d.mode === 'demo' ? '开始演练' : '确认预约', 'start', 'arrow', 'btn primary')}</div>
    ${d.id ? button('另存为新方案', 'save-as', '', 'link') : ''}
  </section></div></div>`
}
function summary() {
  const d = draft
  return `<div><span>目标日期</span><b>${d.date || '未选择'} · ${hallName(d.hall)}</b></div><div><span>启动时间</span><b>${esc(runText(d))}</b></div><div><span>已选时段</span><b>${Object.keys(d.order).length} 个时段 / ${sumCount(d.order)} 块</b></div>`
}
function redrawBooking() {
  $('#slots').innerHTML = slotGrid()
  $('#court-picker').innerHTML = courts(draft.priority, draft.hall)
  $('#summary').innerHTML = summary()
}
function preserveBooking() {
  const key = $('#key')?.value
  render()
  if (key && $('#key')) $('#key').value = key
}
function requireSelection(d) {
  if (!d.priority.length) throw Error('请至少选择一块场地。')
  if (!Object.keys(d.order).length) throw Error('请先选择一个时段。')
  if (Object.values(d.order).some((n) => n > d.priority.length)) throw Error('时段数量不能超过已选场地数。')
}
function validateStart() {
  const d = draft
  requireSelection(d)
  if (!d.date || d.date < day(1) || d.date > day(90)) throw Error('请选择有效的未来预约日期。')
  if (!d.instant && (!d.clock || runText(d) <= dates().slice(0, 16).replace('T', ' ')))
    throw Error('启动时间已过，请改期或明确选择立即执行。')
  if (live(d)) intake.field()
}
function summaryTable(p) {
  return `<dl class="definition"><dt>目标</dt><dd>${p.date} · ${hallName(p.hall)}</dd>
    <dt>执行时间</dt><dd>${esc(runText(p))}（北京时间）</dd>
    <dt>时段与数量</dt><dd>${slotsText(p.order)}</dd>
    ${live(p) ? `<dt>任务参数</dt><dd id="review-timing">超时 ${state.settings.timeout} s · 轮询 ${state.settings.interval_ms} ms · 最长等待 ${state.settings.max_wait} s</dd>` : ''}
    <dt>场地顺序</dt><dd>${p.priority.join(' → ')}</dd><dt>策略</dt><dd>${p.policy === 'allow' ? '允许部分成功' : '候选够数再开始，可能部分成交'}</dd></dl>`
}
function reviewStart() {
  validateStart()
  const d = draft,
    isLive = live(d),
    requestID = crypto.randomUUID().replaceAll('-', '')
  const previous = state.jobs.filter(
    (j) => isLive && live(j) && j.hall === d.hall && j.date === d.date && d.order[j.slot] && j.success.length,
  )
  confirmBox(
    isLive ? '确认向正式平台提交？' : '确认离线演练',
    summaryTable(d) +
      (isLive
        ? (previous.length
            ? notice(
                '同一天、同一场馆已有 ' + previous.length + ' 项所选时段的已确认记录，请先核实。',
                true,
              ) +
              '<label class="checkbox"><input type="checkbox" id="confirm-repeat">我确实需要追加预约。</label>'
            : '') +
          (intake.reusable() || intake.recalled()
            ? notice('正在复用上次的凭据，无法识别当前微信账号。如已换号，请取消并重新导入。', true)
            : '') +
          notice(httpRisk + '正式预约可能产生订单或费用。如未收到回执，请先核对官方记录。', true) +
          '<label class="checkbox"><input id="confirm-live" type="checkbox">我已核对账号和计划，同意用 HTTP 明文发送密钥并按规则预约。</label>'
        : notice('场景：' + meta.scenarios[d.scenario] + '。不会连接预约平台。')),
    isLive ? '创建正式任务' : '开始演练',
    async () => {
      if (isLive && !$('#confirm-live').checked) throw Error('请先勾选确认。')
      if (previous.length && !$('#confirm-repeat').checked) throw Error('已有已确认场地，请先核对。')
      const payload = {
        ...d,
        request_id: requestID,
        confirm_repeat: !!$('#confirm-repeat')?.checked,
        confirm_live: isLive,
        confirm_http: isLive,
        ...(isLive ? intake.field() : {}),
      }
      await submit(payload)
    },
    isLive,
  )
}
async function submit(payload) {
  const result = await api('tasks', payload)
  if ($('#key')) $('#key').value = ''
  closeModal()
  filters.tasks = { group: 'all', mode: 'all' }
  draft = null
  go('tasks')
  toast(result.reused ? '已返回原有任务，没有再次提交。' : '已创建 ' + result.ids.length + ' 个时段任务。')
  await refresh(true)
}
function editPlan(asNew = false) {
  requireSelection(draft)
  const d = draft,
    key = asNew ? '' : d.id
  confirmBox(
    key ? '更新常用方案' : '保存常用方案',
    label(
      '方案名称',
      `<input id="template-name" maxlength="24" placeholder="例如：周末双打" value="${esc(asNew ? '' : d.name)}">`,
    ) +
      `<p class="form-hint">${hallName(d.hall)} · ${slotsText(d.order)}</p>${notice('仅保存场馆、时段、数量、场地顺序、策略和启动时刻。不保存日期、正式模式或凭据。')}`,
    '保存',
    async () => {
      const t = await api('templates', {
        id: key,
        name: $('#template-name').value,
        hall: d.hall,
        order: d.order,
        priority: d.priority,
        policy: d.policy,
        clock: d.clock || '08:00',
      })
      d.id = t.id
      d.name = t.name
      closeModal()
      preserveBooking()
      toast('常用方案已保存。')
      await refresh(true)
    },
  )
  $('#template-name').focus()
}
function tasks() {
  const f = filters.tasks
  const list = state.jobs.filter((j) => f.mode === 'all' || f.mode === j.mode)
  const groups = { all: () => true, active: active, unknown: (j) => j.status === 'unknown', ended }
  const labels = { all: '全部', active: '执行中', unknown: '待核对', ended: '已结束' }
  const limited = list.filter(groups[f.group])
  const batches = new Map()
  for (const j of limited) {
    if (!batches.has(j.batch)) batches.set(j.batch, [])
    batches.get(j.batch).push(j)
  }
  const cards = [...batches]
    .slice(0, 30)
    .map(([id, jobs]) => {
      const j = jobs[0],
        all = state.jobs.filter((k) => k.batch === id)
      const actions = all.some(active) ? button('停止批次', 'stop-batch', 'stop', 'btn small', id) : ''
      return `<section class="card content batch">
      <div class="batch-title"><div><b>${modeTag(j)} ${live(j) ? '正式预约' : meta.scenarios[j.scenario]} · ${all.length} 个时段</b>
      <small>${localTime(j.created)} 创建　批次 ${id.slice(0, 6)}</small></div>
      <div class="flex"><span>已确认 <b>${total(all.map((j) => j.success.length))} / ${total(all.map((j) => j.need))}</b></span>${actions}</div></div>
      ${jobs
        .sort((a, b) => meta.slots.indexOf(a.slot) - meta.slots.indexOf(b.slot))
        .map(row)
        .join('')}</section>`
    })
    .join('')
  return `<div class="toolbar"><div class="seg">${Object.keys(labels)
    .map((k) =>
      button(
        labels[k] + ' ' + list.filter(groups[k]).length,
        'filter',
        '',
        f.group === k ? 'selected' : '',
        k,
      ),
    )
    .join('')}</div>
  <div class="flex">${modePick('task-mode', f.mode)}${ib('refresh', 'refresh', '刷新任务')}</div></div>
  ${cards || `<section class="card content">${empty('tasks', '这里还没有任务', '选择其他筛选条件，或创建一次预约。', button('新建预约', 'go', 'add', 'btn primary', 'calendar'))}</section>`}
  ${batches.size > 30 ? button('查看全部预约记录', 'go', 'history', 'link', 'history') : ''}`
}
function detailBody(id) {
  const j = byId(id)
  if (!j || !dlg.open) return
  const results = {
    ok: '已确认',
    no: '明确拒绝',
    unknown: '待核对',
    pending: '等待回执',
    manual_ok: '手动确认成功',
    manual_no: '手动确认未成功',
  }
  $('.modal-body').innerHTML = `<div class="flex-between">${modeTag(j)}${status(j)}</div>
      <div class="detail-head"><h3>${hallName(j.hall)}　${j.slot}</h3><div class="large-number">${j.success.length} <em>/ ${j.need}</em><small> 已确认</small></div></div>
      ${notice(esc(j.note), j.status === 'unknown')}
      <dl class="definition"><dt>预约日期</dt><dd>${j.date}</dd><dt>启动时间</dt><dd>${localTime(j.runtime)} ${j.instant ? '· 立即' : ''}</dd>
      <dt>已确认场地</dt><dd>${displayCourts(j) || '暂无'}</dd><dt>场地顺序</dt><dd>${j.priority.join(' → ')}</dd>
      <dt>查询轮次</dt><dd>${j.queries} 次</dd><dt>任务编号</dt><dd>${j.id}</dd></dl>
      ${j.attempts.length ? '<h3>提交明细</h3>' + j.attempts.map((a) => `<div class="receipt"><span>${a.ts.slice(11, 19)}</span><b>${a.court} 号场</b><span>${results[a.result]}</span></div>`).join('') : ''}
      ${j.status === 'unknown' ? notice((live(j) ? '请先查看官方订单。' : '这是模拟回执，可任选一种结果练习。') + '核对只更新记录，不再次提交。', true) : ''}`
  $('.modal-actions').innerHTML =
    button('任务日志', 'job-logs', 'logs', 'btn', j.id) +
    (j.status === 'unknown'
      ? button('核对未成功', 'resolve-no', '', 'btn', id) +
        button('核对成功', 'resolve-ok', '', 'btn primary', id)
      : active(j)
        ? button('停止任务', 'stop', 'stop', 'btn danger', id, j.status === 'stopping' ? 'disabled' : '')
        : button('再约一次', 'repeat', 'calendar', 'btn primary', id))
}
function detail(id) {
  modal('任务详情', '', ' ')
  detailId = id
  detailBody(id)
}
function filteredHistory() {
  const f = filters.history
  return state.jobs.filter(
    (j) =>
      (!f.today || j.created.startsWith(day())) &&
      (f.mode === 'all' || j.mode === f.mode) &&
      (f.status === 'all' || j.status === f.status) &&
      (!f.date || f.date === j.date) &&
      (f.hall === 'all' || j.hall === f.hall),
  )
}
function analysisDialog() {
  const list = filteredHistory()
  const sections = ['live', 'demo']
    .map((type) => {
      const jobs = list.filter((j) => j.mode === type)
      if (!jobs.length) return ''
      const settled = jobs.filter((j) => ['success', 'partial', 'empty', 'failed'].includes(j.status))
      const requested = total(settled.map((j) => j.need)),
        received = total(settled.map((j) => j.success.length))
      const series = ['success', 'partial', 'empty', 'failed', 'unknown', 'interrupted', 'stopped']
        .map((k) => {
          const n = jobs.filter((j) => j.status === k).length
          return n
            ? `<div class="bar-row"><span>${meta.status[k]}</span><progress value="${n}" max="${jobs.length}" aria-label="${meta.status[k]}"></progress><b>${n}</b></div>`
            : ''
        })
        .join('')
      return `<section class="analysis-panel"><h3>${type === 'demo' ? demoLabel : '正式预约'} · ${jobs.length} 项</h3>
    <div class="large-number">${requested ? Math.round((received * 100) / requested) + '%' : '—'}<small> 已确认 ${received} / ${requested} 块 · 已结算范围</small></div>
    ${series}<p>正在执行或等待：${jobs.filter(active).length} 项</p></section>`
    })
    .join('')
  modal(
    '当前筛选 · 结果分析',
    (sections || '<p>当前筛选没有记录。</p>') +
      notice(
        '确认比例按场地块数计算，仅纳入成功、部分成功、目标无场和明确失败的时段。待核对、停止和中断不计入分母。演练与正式结果分开统计。',
      ),
    button('知道了', 'dismiss', '', 'btn primary'),
  )
}
function historyPage() {
  const f = filters.history,
    list = filteredHistory()
  const pages = Math.max(1, Math.ceil(list.length / 12))
  f.page = Math.min(pages - 1, f.page)
  const confirmed = total(list.map((j) => j.success.length)),
    unknown = list.filter((j) => j.status === 'unknown').length
  return `<section class="card content">${panelTitle('全部记录', `<div class="flex">${button('结果分析', 'analytics', 'chart', 'btn small') + button('导出 CSV', 'history-export', 'download', 'btn small') + button('清理记录', 'clear-history', 'trash', 'btn small')}</div>`)}
    <div class="toolbar"><div class="flex wrap-row">${modePick('history-mode', f.mode)}
    <select id="history-hall" aria-label="场馆">${choices({ all: '全部场馆', ...meta.halls }, f.hall)}</select>
    <select id="history-status" aria-label="任务状态">${choices({ all: '全部状态', ...meta.status }, f.status)}</select>
    <input id="history-date" aria-label="预约日期" type="date" value="${f.date}"><label class="checkbox"><input type="checkbox" id="history-today" ${f.today ? 'checked' : ''}>今日新建</label>${button('重置', 'reset-history', '', 'link')}</div></div>
    <div class="stats-line">筛选到 <b>${list.length}</b> 项　已确认 <b>${confirmed}</b> 块　待核对 <b>${unknown}</b> 项　${f.mode === 'all' ? '（含演练）' : ''}</div>
    ${
      list
        .slice(f.page * 12, f.page * 12 + 12)
        .map(row)
        .join('') || empty('history', '没有符合条件的记录', '尝试切换场馆、日期或预约类型。')
    }
    <div class="pager">${button('上一页', 'prev', '', 'btn small', '', !f.page ? 'disabled' : '')}<span>${f.page + 1} / ${pages}</span>${button('下一页', 'next', '', 'btn small', '', f.page + 1 === pages ? 'disabled' : '')}</div>
    </section>`
}
function templates() {
  const items = state.templates
  return `<div class="toolbar"><span class="quiet">使用时自动更新日期，默认进入离线演练。不保存预约凭据。</span>${button('创建方案', 'go', 'add', 'btn', 'calendar')}</div>
    ${
      items.length
        ? `<div class="template-grid">${items
            .map((t) => {
              const def = state.settings.default_template === t.id
              return `<section class="card content template"><div class="flex-between"><span class="hall-mark hall-${t.hall}">${t.hall}</span>
        <div class="flex">${button(def ? '取消默认' : '设为默认', 'default', 'star', def ? 'link accent' : 'link', t.id) + ib('edit', 'edit', '编辑方案', t.id) + ib('trash', 'delete-plan', '删除方案', t.id)}</div></div>
        <h2>${esc(t.name)}</h2><p>${hallName(t.hall)} · ${t.clock} · 共 ${sumCount(t.order)} 块</p>
        <div class="template-slots">${slotsText(t.order)}</div>
        <small>场地顺序　${t.priority.join(' → ')}</small>
        ${button('使用方案', 'use', 'arrow', 'btn', t.id)}</section>`
            })
            .join('')}</div>`
        : `<section class="card content">${empty('templates', '把每周的习惯存成方案', '新建预约时选择场馆、时段和顺序，点击「保存方案」即可。', button('从晚场示例开始', 'example', 'calendar', 'btn primary'))}</section>`
    }`
}
function logs() {
  return `<section class="card content">${panelTitle('本地事件', `<div class="flex">${button('导出 CSV', 'logs-export', 'download', 'btn small') + button('清空日志', 'logs-clear', 'trash', 'btn small')}</div>`)}
    <div class="toolbar"><select aria-label="日志范围" id="log-job">${option('*', '全部日志', logJob)}${option('', '仅系统日志', logJob)}${state.jobs
      .filter((j, k) => k < 100 || j.id === logJob)
      .map((j) =>
        option(
          j.id,
          `${live(j) ? '正式' : '演练'} · ${j.date} ${hallName(j.hall)} ${j.slot} · ${j.id.slice(0, 6)}`,
          logJob,
        ),
      )
      .join('')}</select>
    <span class="quiet">最近 200 条 · 新记录在前</span></div><div id="events" aria-live="off"></div></section>`
}
function resetLogs(key = logJob) {
  logGeneration++
  logJob = key
  logItems = []
  logCursor = 0
  render()
}
async function loadLogs() {
  if (logBusy || page !== 'logs') return
  const gen = logGeneration
  logBusy = true
  try {
    const res = await api(
      'logs?after=' + logCursor + (logJob === '*' ? '' : '&job=' + encodeURIComponent(logJob)),
    )
    if (gen !== logGeneration || page !== 'logs') return
    logItems = logItems.concat(res.items).slice(-200)
    logCursor = logItems.at(-1)?.seq || 0
    $('#events').innerHTML =
      logItems
        .slice()
        .reverse()
        .map(
          (e) =>
            `<div class="event"><time>${e.ts.slice(5, 19).replace('T', ' ')}</time><span class="type ${e.job ? 'demo' : 'live'}">${e.job ? e.job.slice(0, 6) : '系统'}</span><span>${esc(e.text)}</span></div>`,
        )
        .join('') || empty('logs', '暂无日志', '新事件将自动显示在这里。')
  } catch (e) {
    toast(e.message, true)
  } finally {
    logBusy = false
    if (gen !== logGeneration && page === 'logs') void loadLogs()
  }
}
// Only the poll delay is in milliseconds. The desktop service supplies all bounds and defaults.
const timingFields = [
  ['timeout', 'timeout', '请求超时', 's'],
  ['interval_ms', 'interval', '轮询间隔', 'ms'],
  ['max_wait', 'max_wait', '最长等待', 's'],
]
function timingField(values, [key, id, title, unit]) {
  const [min, max] = meta.timing_limits[key]
  return `<label class="field">
    <span>${title}</span>
    <span class="timing-control">
      <input id="pref-${id}" type="number" required step="1" min="${min}" max="${max}" value="${values[key]}" inputmode="numeric" aria-label="${title}（${unit}）" aria-describedby="range-${id}">
      <b aria-hidden="true">${unit}</b>
    </span>
    <small id="range-${id}">${min}–${max} ${unit}</small>
  </label>`
}
function readTiming() {
  const next = {}
  for (const [key, id, title, unit] of timingFields) {
    const input = $('#pref-' + id)
    if (!input.validity.valid || !Number.isInteger(input.valueAsNumber)) {
      input.setAttribute('aria-invalid', 'true')
      input.focus()
      throw Error(`${title}请填写 ${input.min}–${input.max} ${unit} 之间的整数。`)
    }
    next[key] = input.valueAsNumber
  }
  return next
}
function pollHint(ms) {
  return `${ms} ms = ${ms / 1000} 秒`
}
function settings() {
  const s = prefs
  return `<div class="book-layout"><div class="stack"><section class="card content">
    ${panelTitle('默认场地顺序', button('还原推荐值', 'pref-reset', 'refresh', 'link'), '再次点击取消选择，按选中顺序尝试。')}
    ${Object.entries(meta.halls)
      .map(
        ([k, h]) =>
          `<div class="settings-court"><h3>${h}</h3><div id="venue-${k}">${courts(s.priorities[k], k, true)}</div></div>`,
      )
      .join('')}</section>
    <section class="card content form-stack" id="timing-card">${panelTitle('正式任务参数', button('恢复默认参数', 'timing-reset', 'refresh', 'link'), '保存后对新建任务生效，不改变正在运行或等待的任务。')}
      <div class="fields three">${timingFields.map((spec) => timingField(s, spec)).join('')}</div>
      <div class="timing-hint">${i('clock', 16)}<div><output id="poll-preview" for="pref-interval">${pollHint(s.interval_ms)}</output><span>每轮结束后再等待，遇到平台限流会停止。</span></div></div>
      <label class="checkbox"><input type="checkbox" id="notify" ${s.notify ? 'checked' : ''}>批次结束时发送 Windows 托盘通知</label>
      ${button('保存设置', 'save-prefs', 'check', 'btn primary')}</section></div>
    <div class="stack"><section class="card content form-stack">${panelTitle('偏好与数据')}
      <div class="flex-between"><b>外观模式</b>${button(s.theme === 'dark' ? '深色' : '浅色', 'theme', s.theme === 'dark' ? 'moon' : 'sun', 'btn small')}</div>
      <p>备份包含设置和常用方案，不包含任务、日志或凭据。导入时将替换当前配置。也支持从 v6 的 reserve_settings.json 迁移场地顺序与运行参数。</p>
      <div class="flex">${button('导出配置', 'backup', 'download') + button('导入配置', 'import', 'upload')}</div>
      <div class="path"><small>本地数据目录</small><p>${esc(meta.directory)}</p></div>
      ${meta.desktop ? button('打开数据目录', 'folder', 'folder') : ''}
      </section><section class="card content form-stack">${panelTitle('关于羽时约', button('关于', 'about', 'info', 'link'))}
      <div class="brand-block">${logo}<div><strong>羽时约 HTTP版</strong><small>Windows · v${meta.version}</small></div></div>
      <p>一键取钥复用已保存的场馆密钥，不读取微信账号。手动检查更新只用 GitHub CLI 查询项目仓库的正式版。</p>
      <div class="flex">${button('检查更新', 'updates', 'refresh') + button('发行版本', 'releases', 'arrow', 'link')}</div>
      <div id="version-result" role="status"></div></section>
      </div></div>`
}
function closeWindow() {
  if (!meta?.desktop) return
  const n = state.jobs.filter(active).length
  modal(
    '关闭羽时约',
    `<p>最小化到托盘可让任务在后台继续运行。再次打开程序即可恢复窗口。</p>` +
      notice(
        n ? `当前有 ${n} 项活动任务。退出会停止任务，并保留已发出的提交记录。` : '退出后保留本地历史记录。',
        !!n,
      ),
    button('取消', 'dismiss') +
      button('退出程序', 'quit', 'exit', 'btn danger') +
      button('最小化到托盘', 'tray', 'tray', 'btn primary'),
  )
}
window.yuClose = closeWindow
function showAbout() {
  modal(
    '羽时约 HTTP版 · v' + meta.version,
    `<video controls muted playsinline preload="metadata" src="/ui/brand.mp4" aria-label="羽时约品牌短片"></video>
   <p>一键取钥只复用你自愿记住的密钥，不会从微信后台取新密钥。切换账号前请在控制中心忘记本机密钥。</p>
   <p>${httpRisk} 离线演练不会联系场馆。</p>
   <p>正式预约使用北京时间。电脑休眠、断网或退出程序都会影响定时执行。请以平台实际订单为准。</p>`,
    button('知道了', 'dismiss', '', 'btn primary'),
  )
}
function changeCourt(values, c) {
  if (values.includes(c)) values.splice(values.indexOf(c), 1)
  else values.push(c)
}
async function handle(act, v, el) {
  const d = draft
  switch (act) {
    case 'retry-connect':
      el.disabled = true
      await init()
      break
    case 'go':
      go(v)
      break
    case 'metric':
      if (v === 'history') {
        Object.assign(filters.history, {
          mode: 'live',
          date: '',
          hall: 'all',
          status: 'all',
          page: 0,
          today: true,
        })
        go('history')
      } else {
        filters.tasks = { mode: 'all', group: v === 'unknowns' ? 'unknown' : 'active' }
        go('tasks')
      }
      break
    case 'theme': {
      const theme = state.settings.theme === 'light' ? 'dark' : 'light'
      await api('settings', { ...state.settings, theme })
      await refresh(true)
      if (page === 'settings') {
        prefs.theme = theme
        // Keep any unsaved fields on the settings form intact.
      }
      nav()
      if (page === 'settings')
        $$('[data-act=theme]')
          .filter((x) => x.closest('main'))
          .forEach(
            (x) =>
              (x.innerHTML = i(theme === 'dark' ? 'moon' : 'sun') + (theme === 'dark' ? '深色' : '浅色')),
          )
      break
    }
    case 'about':
      showAbout()
      break
    case 'refresh':
      await refresh(true)
      toast('已刷新。')
      break
    case 'recall':
    case 'wechat':
      if (act === 'wechat' || page !== 'calendar') {
        go('calendar')
        draft.mode = 'live'
        draft.instant = false
        draft.date = nextDay(draft.clock)
        render()
      }
      $('#intake-panel')?.scrollIntoView({ block: 'nearest' })
      if (act === 'recall') await intake.recall(v)
      break
    case 'intake':
      await intake.action(v)
      break
    case 'quick':
      await submit(makeDraft(example()))
      break
    case 'example':
      go('calendar', example())
      break
    case 'mode':
      if (d.mode === v) return
      if (v === 'demo') intake.leave()
      d.mode = v
      d.instant = v === 'demo'
      d.date = d.instant ? day(1) : nextDay(d.clock)
      render()
      break
    case 'timing':
      d.instant = v === 'now'
      d.date = d.instant ? day(1) : nextDay(d.clock || '08:00')
      preserveBooking()
      break
    case 'hall':
      d.hall = v
      intake.onChange()
      d.priority = [...state.settings.priorities[v]]
      preserveBooking()
      break
    case 'clear-slots':
      d.order = {}
      redrawBooking()
      break
    case 'reset-courts':
      d.priority = [...state.settings.priorities[d.hall]]
      redrawBooking()
      break
    case 'court':
      changeCourt(d.priority, +v.slice(1))
      redrawBooking()
      break
    case 'slot':
    case 'more':
    case 'less': {
      const n = act === 'slot' ? (d.order[v] ? 0 : 1) : (d.order[v] || 0) + (act === 'more' ? 1 : -1)
      if (n > d.priority.length && act !== 'less') throw Error('数量不能超过已选场地。')
      if (n > 0) d.order[v] = n
      else delete d.order[v]
      redrawBooking()
      break
    }
    case 'show-key': {
      const key = $('#key')
      key.type = key.type === 'text' ? 'password' : 'text'
      el.innerHTML = i(key.type === 'text' ? 'hide' : 'eye')
      break
    }
    case 'check-key': {
      if (!intake.imported() && !$('#key')?.value.trim()) throw Error('请先输入 wxkey。')
      confirmBox(
        '只读检查 · ' + hallName(d.hall),
        `<p>只查询明天（${day(1)}）的场地，不会提交订单。</p>` + notice(httpRisk, true),
        '确认明文查询',
        async () => {
          if (intake.imported()) {
            closeModal()
            await intake.verify()
            return
          }
          if (intake.supported()) {
            closeModal()
            await intake.manual()
            return
          }
          const res = await api('check', {
            hall: d.hall,
            wxkey: $('#key').value,
            confirm_live: true,
            confirm_http: true,
          })
          closeModal()
          toast(res.message)
        },
      )
      break
    }
    case 'start':
      reviewStart()
      break
    case 'confirm':
      if (modalCallback) await modalCallback()
      break
    case 'dismiss':
      closeModal()
      break
    case 'save-plan':
    case 'save-as':
      editPlan(act === 'save-as')
      break
    case 'use':
    case 'edit': {
      const p = planById(v)
      go('calendar', act === 'edit' ? p : { ...p, id: '' })
      if (act === 'edit') toast('编辑后点击「更新方案」。')
      break
    }
    case 'repeat': {
      const j = byId(v)
      go('calendar', {
        hall: j.hall,
        order: { [j.slot]: j.need },
        priority: j.priority,
        policy: j.policy,
        clock: j.runtime.slice(11, 16),
      })
      break
    }
    case 'default':
      await api('settings', {
        ...state.settings,
        default_template: state.settings.default_template === v ? '' : v,
      })
      await refresh(true)
      break
    case 'delete-plan':
      confirmBox(
        '删除此方案？',
        '<p>' + esc(planById(v).name) + ' · 已创建的任务不受影响。</p>',
        '删除',
        async () => {
          await api('templates/' + v + '/delete', {})
          closeModal()
          await refresh(true)
        },
        true,
      )
      break
    case 'detail':
      detail(v)
      break
    case 'filter':
      filters.tasks.group = v
      render()
      break
    case 'stop':
    case 'stop-batch':
      confirmBox(
        act === 'stop' ? '停止这个时段？' : '停止整批任务？',
        notice('停止不等于取消订单。已提交的请求仍会核对回执，已确认的场地不会被取消。', true),
        '确认停止',
        async () => {
          await api((act === 'stop' ? 'tasks/' : 'batches/') + v + '/stop', {})
          closeModal()
          await refresh(true)
          toast('已发送停止请求。')
        },
        true,
      )
      break
    case 'resolve-ok':
    case 'resolve-no': {
      const yes = act === 'resolve-ok',
        j = byId(v)
      confirmBox(
        yes ? '确认该笔已经成功？' : '确认该笔没有成功？',
        notice(
          esc(j.date + ' ' + hallName(j.hall) + ' ' + j.slot + ' · ' + j.attempts.at(-1).court + ' 号场。') +
            '将更新本地记录，不会向平台再次提交。',
          !yes,
        ),
        '确认记录',
        async () => {
          await api('tasks/' + v + '/resolve', { confirmed: yes })
          closeModal()
          await refresh(true)
          detail(v)
        },
      )
      break
    }
    case 'prev':
      filters.history.page--
      render()
      break
    case 'next':
      filters.history.page++
      render()
      break
    case 'reset-history':
      filters.history = { mode: 'all', date: '', hall: 'all', status: 'all', page: 0 }
      render()
      break
    case 'analytics':
      analysisDialog()
      break
    case 'history-export': {
      const f = filters.history
      await download('history.csv?' + new URLSearchParams(f), '羽时约-记录-' + day() + '.csv')
      break
    }
    case 'clear-history':
      confirmBox(
        '清理已结束的记录',
        label(
          '按类型清理（不受当前日期、场馆或状态筛选限制）',
          '<select id="clear-mode"><option value="demo">仅离线演练</option><option value="live">仅正式预约</option></select>',
        ) +
          notice(
            '同时移除对应任务日志，不可撤销。保留活动任务、待核对记录，以及今天或以后已有确认场地的正式记录。',
            true,
          ),
        '确认清理',
        async () => {
          const res = await api('history/clear', { mode: $('#clear-mode').value })
          closeModal()
          await refresh(true)
          toast('已清理 ' + res.count + ' 条记录。')
        },
        true,
      )
      break
    case 'job-logs':
      go('logs')
      resetLogs(v)
      break
    case 'logs-clear':
      confirmBox(
        '清空全部本地日志？',
        notice('系统及任务日志会同时清空，预约记录不受影响。', true),
        '清空',
        async () => {
          await api('logs/clear', {})
          closeModal()
          resetLogs()
          toast('已清空日志。')
        },
        true,
      )
      break
    case 'logs-export':
      await download('logs.csv', '羽时约-全部日志-' + day() + '.csv')
      break
    case 'pref-court': {
      const h = v[0]
      changeCourt(prefs.priorities[h], +v.slice(1))
      $('#venue-' + h).innerHTML = courts(prefs.priorities[h], h, true)
      break
    }
    case 'pref-reset':
      prefs.priorities = structuredClone(meta.defaults.priorities)
      for (const h of Object.keys(meta.halls))
        $('#venue-' + h).innerHTML = courts(prefs.priorities[h], h, true)
      break
    case 'timing-reset':
      for (const [key, id] of timingFields) {
        const input = $('#pref-' + id)
        input.value = meta.defaults[key]
        input.removeAttribute('aria-invalid')
      }
      $('#poll-preview').textContent = pollHint(meta.defaults.interval_ms)
      toast('已填入默认参数，点击「保存设置」后生效。')
      break
    case 'save-prefs':
      prefs = await api('settings', { ...prefs, ...readTiming(), notify: $('#notify').checked })
      await refresh(true)
      toast('已保存设置，新任务将使用这些参数。')
      break
    case 'backup':
      await download('backup', '羽时约-配置-' + day() + '.json')
      break
    case 'import':
      $('#restore-file').click()
      break
    case 'updates': {
      $('#version-result').textContent = '正在检查…'
      try {
        const info = await api('updates', {})
        if ($('#version-result')) {
          $('#version-result').textContent = info.newer
            ? '发现 ' + info.tag + '，可前往「发行版本」。'
            : '当前已是最新稳定版。'
          if (info.newer && info.asset)
            $('#version-result').insertAdjacentHTML(
              'beforeend',
              button('下载并校验 ZIP', 'download-update', 'download', 'btn', info.tag),
            )
        }
      } catch (e) {
        if ($('#version-result')) $('#version-result').textContent = e.message
      }
      break
    }
    case 'download-update':
      if (downloading) throw Error('更新包正在下载。')
      confirmBox(
        '下载 ' + v + '？',
        notice(
          '将从 GitHub 项目仓库下载到本地数据目录的 updates 文件夹，核对大小和 SHA-256。不会安装、运行或覆盖当前程序。',
        ),
        '下载校验',
        () => {
          closeModal()
          downloading = true
          toast('正在下载更新，请保持程序运行。')
          api('update-download', { tag: v })
            .then((res) => {
              if ($('#version-result')) $('#version-result').textContent = '已校验：' + res.path
              toast('已保存到数据目录的 updates 文件夹。解压后可手动切换版本。')
            })
            .catch((e) => toast(e.message, true))
            .finally(() => {
              downloading = false
            })
        },
      )
      break
    case 'releases':
      if (!meta.desktop) {
        window.open(meta.release, '_blank', 'noopener,noreferrer')
        break
      }
      await api('window/releases', {})
      break
    case 'close-window':
      closeWindow()
      break
    case 'folder':
    case 'tray':
    case 'quit': {
      const res = await api('window/' + act, {})
      closeModal()
      if (res.message) toast(res.message)
      break
    }
  }
}
function showError(error) {
  if (dlg.open && $('.dialog-error')) $('.dialog-error').textContent = error.message
  else toast(error.message, true)
}
document.addEventListener('click', async (e) => {
  const el = e.target.closest('[data-act]')
  if (!el || el.disabled || busy) return
  const { act, value } = el.dataset
  busy = true
  document.body.setAttribute('aria-busy', 'true')
  el.setAttribute('aria-busy', 'true')
  try {
    await handle(act, value || '', el)
  } catch (error) {
    showError(error)
  } finally {
    busy = false
    document.body.removeAttribute('aria-busy')
    el.removeAttribute('aria-busy')
  }
})
document.addEventListener('input', (e) => {
  const input = e.target
  if (!input.matches('#timing-card input[type=number]')) return
  input.removeAttribute('aria-invalid')
  if (input.id === 'pref-interval')
    $('#poll-preview').textContent = input.validity.valid
      ? pollHint(input.valueAsNumber)
      : '请填写有效的毫秒整数'
})
document.addEventListener('change', async (e) => {
  const { id, value } = e.target
  if (id === 'task-mode') {
    filters.tasks.mode = value
    render()
  }
  if (id.startsWith('history-')) {
    filters.history[id.slice(8)] = id === 'history-today' ? e.target.checked : value
    filters.history.page = 0
    render()
  }
  if (id === 'log-job') resetLogs(value)
  if (id === 'scenario') draft.scenario = value
  if (id === 'policy') draft.policy = value
  if (id === 'book-date' || id === 'book-clock') {
    draft[id === 'book-date' ? 'date' : 'clock'] = value
    if (id === 'book-date' && intake.imported()) intake.onChange()
    $('#summary').innerHTML = summary()
  }
  if (id === 'restore-file') {
    const file = e.target.files[0]
    e.target.value = ''
    if (!file) return
    try {
      if (file.size > 240000) throw Error()
      const data = JSON.parse(await file.text())
      if (data?.version === 1 && data.advanced) {
        confirmBox(
          '迁移 v6 设置？',
          notice(
            '仅迁移场地顺序、请求超时、轮询间隔和最长等待。保留原毫秒值，超出允许范围时按边界调整。保留 v7 方案、主题和通知设置。',
            true,
          ),
          '确认迁移',
          async () => {
            await api('import-v6', data)
            closeModal()
            await refresh(true)
            go('settings')
            toast('已迁移旧版配置。')
          },
        )
        return
      }
      confirmBox(
        '恢复配置备份？',
        notice('将替换设置和全部常用方案。旧版秒数会自动换算为毫秒。不改变已有任务或预约记录。', true),
        '恢复',
        async () => {
          await api('restore', data)
          closeModal()
          await refresh(true)
          go('settings')
          toast('已恢复配置。')
        },
      )
    } catch {
      toast('配置文件不是有效的小型 JSON 文件。', true)
    }
  }
})
async function init() {
  try {
    meta = await api('meta')
    if (meta.venue_scheme !== 'http') throw Error('场馆连接方式与当前界面不匹配。')
    await api('links/forget', { reset: true })
    intake ??= linkDesk({
      api,
      meta,
      day,
      draft: () => draft,
      button,
      ib,
      esc,
      modal,
      toast,
      token,
      confirmBox,
      closeModal,
      render,
    })
    await refresh(true)
    go('home')
    document.body.dataset.ready = 'true'
    setInterval(tick, 1000)
    setInterval(() => void refresh(), 1200)
    setInterval(() => {
      if (page === 'logs') void loadLogs()
    }, 3200)
  } catch {
    $('#main').innerHTML =
      '<div class="empty"><h2>无法连接本机服务</h2><p>可以重试连接，或重新启动羽时约。请勿分享本机地址。</p>' +
      button('重新连接', 'retry-connect', 'refresh', 'btn primary') +
      '</div>'
  }
}
void init()
