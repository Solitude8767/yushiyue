// The desktop holds the imported value. The page only gets a single-use local handle.
// There is no clipboard access on startup, on focus, or when a task is executed.
import { icon as i } from './icons.js'

const $ = (query) => document.querySelector(query)
const clock = (seconds) =>
  [Math.floor(seconds / 60), seconds % 60].map((v) => String(v).padStart(2, '0')).join(':')

export function linkDesk({
  api,
  meta,
  day,
  draft,
  button,
  ib,
  esc,
  modal,
  toast,
  token,
  confirmBox,
  closeModal,
  render,
}) {
  let saved = meta.saved_key || { state: 'disabled' }
  let recalling = false
  let receipt = null
  let revision = 0
  let pollTimer = 0
  let expires = 0
  let feedback = ''
  let autoHall = ''
  let loading = false
  let reuseBusy = false
  let releaseQueue = Promise.resolve()

  const hall = (h) => meta.halls[h]
  const current = () => draft()?.hall
  const visible = () => !!$('#intake-panel')
  const checked = () =>
    !!(
      receipt?.verified &&
      receipt.state === 'verified' &&
      receipt.verified.hall === current() &&
      receipt.verified.date === day(1)
    )
  const control = (name, text, icon = '', cl = 'link') => button(text, 'intake', icon, cl, name)
  const supported = () => saved.state !== 'disabled'
  const savedReady = () => saved.state === 'ready'
  const forgetButton = () => control('erase', '忘记本机密钥', 'close')
  const quickButton = (h, small = false) =>
    button('一键取钥', 'recall', 'key', small ? 'btn primary small' : 'btn primary', h)
  function dashboard(h) {
    if (!supported()) return ''
    let title = '一键取钥',
      copy = '首次导入自己的场馆链接或已有密钥，检查通过后可选择记住。有效期内无需再复制。'
    let action = button('首次设置', 'wechat', 'arrow', 'btn')
    if (saved.state === 'unreadable') {
      title = '本机保存记录不可用'
      copy = '请先忘记这条记录，再重新导入。不会尝试其他来源。'
      action = forgetButton()
    } else if (receipt?.keep) {
      title = '本次凭据仍在使用'
      copy = '切换过微信账号？请先清除本次凭据和已保存的密钥。'
      action = (savedReady() ? forgetButton() : '') + button('继续使用', 'wechat', 'arrow', 'btn')
    } else if (savedReady()) {
      title = '已记住场馆密钥'
      copy = `仅复用上次的密钥，不识别当前微信账号。本机保留至 ${esc(saved.until)}。`
      action = forgetButton() + quickButton(h)
    } else if (saved.expired) {
      title = '本机保存已到期'
      copy = '请重新导入并检查。保存期限和场馆有效期是两回事。'
    }
    const risk =
      savedReady() && !receipt?.keep
        ? `<p class="one-risk">${i('warn', 14)}点击即用 HTTP 明文发送密钥，可能被截获。只查${esc(hall(h))}明天的场地，不下单。</p>`
        : ''
    return `<section id="quick-key" class="card one-card" aria-label="一键取钥">
      <span class="one-icon">${i('key', 21)}</span>
      <div class="one-copy"><h3>${title}</h3><p>${copy}</p>${risk}</div>
      <div class="one-actions">${action}</div></section>`
  }
  function oneStart() {
    if (!supported()) return ''
    if (saved.state === 'unreadable')
      return `<div class="one-slot"><p>本机记录不可用，请先忘记再重新导入。</p>${forgetButton()}</div>`
    if (!savedReady())
      return `<p class="one-setup">${saved.expired ? '上次保存已到期。' : ''}已有有效密钥可直接输入，无需打开公众号。检查通过后可选择「在本机记住」。</p>`
    return `<div class="one-slot">
      <strong>复用本机密钥 · 至 ${esc(saved.until)}</strong>
      <p>不会识别当前微信账号。点击后用 HTTP 明文查${esc(hall(current()))}明天的场地，不下单。</p>
      <div>${quickButton(current(), true)}${forgetButton()}</div>
    </div>`
  }
  function oneEnd(valid) {
    if (!supported()) return ''
    if (receipt.remembered && savedReady())
      return `<div class="one-slot">
      <strong>已记住 · 至 ${esc(saved.until)}</strong>
      <p>换号前请先忘记。清除本次不会删除已保存的密钥。</p>${forgetButton()}</div>`
    if (saved.state === 'unreadable') return forgetButton()
    if (!valid) return savedReady() ? forgetButton() : ''
    return `<div class="one-slot">
      <strong>${savedReady() ? '本机已有另一条保存记录' : '密钥有效时，下次可一键复用'}</strong>
      <p>${savedReady() ? '未替换上次的密钥。切换账号后请替换或忘记。' : '只保存在当前 Windows 账户下，最多 7 天。'}</p>
      <div>${control('remember', savedReady() ? '替换本机密钥' : '在本机记住', 'key', 'btn small')}${savedReady() ? forgetButton() : ''}</div>
    </div>`
  }
  function remember() {
    if (!checked() || !supported() || receipt.remembered) throw Error('请先完成新的只读检查。')
    const ticket = receipt.ticket
    const selected = current()
    const prior = saved.id
    confirmBox(
      prior ? '替换本机密钥？' : '在这台电脑上记住密钥？',
      `<div class="one-dialog">
        <p>下次点「一键取钥」会用这把密钥做一次只读检查。它不会向微信申请新密钥，也不能判断你是否换了账号。</p>
        <label class="field"><span>本机保存上限</span><select id="remember-days"><option value="1">1 天</option><option value="7">7 天</option></select></label>
        <p class="form-hint">只记住一条。使用同一 Windows 账户的人也能复用，请勿在共用电脑上保存。场馆可能提前让密钥失效。查询仍用 HTTP 明文，不会自动下单。</p>
        <label class="checkbox"><input type="checkbox" id="remember-permission">我独自使用此 Windows 账户，同意${prior ? '替换' : '保存'}这把预约密钥。</label>
      </div>`,
      prior ? '确认替换' : '确认记住',
      async () => {
        if (!$('#remember-permission').checked) throw Error('请先确认是否在本机保存。')
        if (receipt?.ticket !== ticket || !checked() || current() !== selected)
          throw Error('接收状态已变化，请重新检查。')
        const r = await api('links/remember', {
          ticket,
          hall: selected,
          days: Number($('#remember-days').value),
          replace_id: prior,
          confirm_save: true,
        })
        saved = r.saved
        closeModal()
        if (receipt?.ticket === ticket) set(r.intake)
        toast('已记住。下次在控制中心点「一键取钥」。')
      },
    )
  }
  function erase() {
    const id = saved.id
    confirmBox(
      '忘记本机密钥？',
      '<p>删除这台电脑上保存的密钥，同时清除与它关联的本次凭据。不会退出微信，也不会中止已创建的任务或取消订单。</p>',
      '确认忘记',
      async () => {
        const r = await api('links/forget-saved', { saved_id: id, confirm_forget: true })
        saved = r.saved
        closeModal()
        if (r.cleared) await clear()
        else if ($('#quick-key')) render()
        else if (visible()) {
          const input = $('#key')?.value
          redraw()
          if (input && $('#key')) $('#key').value = input
        }
        toast('已忘记本机密钥。')
      },
      true,
    )
  }
  async function recall(expectedHall) {
    if (!visible() || current() !== expectedHall) throw Error('当前场馆已变化，请重新选择。')
    if (loading || receipt || recalling) throw Error('请先处理当前接收。')
    if ($('#key')?.value.trim()) throw Error('请先清空手动输入，避免使用错误的账号。')
    if (!savedReady()) throw Error('没有可复用的密钥，请先导入。')
    const id = ++revision
    const savedId = saved.id
    feedback = ''
    recalling = true
    redraw()
    try {
      await releaseQueue
      if (revision !== id) return
      const reply = await api('links/recall', {
        saved_id: savedId,
        hall: expectedHall,
        confirm_recall: true,
        confirm_live: true,
        confirm_http: true,
      })
      if (revision !== id) {
        await release(reply.intake.ticket)
        return
      }
      recalling = false
      set(reply.intake)
      toast('已取回本机密钥。' + reply.message)
    } catch (err) {
      if (revision !== id) return
      // A response may have been lost after the desktop created a temporary handle.
      // Drop only this view's handoff; never retry a venue query automatically.
      if (!err.status) await api('links/forget', { reset: true }).catch(() => {})
      if (revision !== id) return
      const snapshot = await api('links/saved').catch(() => null)
      if (revision !== id) return
      if (snapshot) saved = snapshot
      const reason = err.status ? err.message : '本机未收到完整的检查结果，请重试。'
      feedback = reason + ' 未创建预约。失效时请重新导入，换号请先忘记。'
    } finally {
      if (revision === id) {
        recalling = false
        redraw()
      }
    }
  }
  const help = () =>
    modal(
      '在微信里复制哪一页？',
      `<ol class="copy-guide">
       <li><b>同一台电脑，登录自己的微信</b><p>打开「中国石油大学体育馆」公众号。</p></li>
       <li><b>场地预定 → 场地预定</b><p>点击右下角菜单，再点弹出的同名选项。</p></li>
       <li><b>副馆羽毛球 → 较晚的日期 → 预定</b><p>选择第二个日期。在打开的页面即可停止，无需选择场地或提交订单。</p></li>
       <li><b>标签页 ··· → 复制链接</b><p>若已在羽时约点「等我复制」，就不需要再粘贴。已复制好时，点「已复制」即可。</p></li>
     </ol>
     <p class="intake-tip">也可以先试场馆介绍页。只有链接本身含 wxkey 且通过只读检查，才可省略后面的点选；否则请按上面完整路径重新复制。</p>
     <p class="form-hint">只识别预约平台的原始链接，不读取微信登录数据。请勿把链接发给他人。接收不会改写系统剪贴板。</p>`,
      button('知道了', 'dismiss', '', 'btn primary'),
    )

  function view() {
    return `<section id="intake-panel" aria-label="微信预约凭据">${body()}</section>`
  }
  const hint = () => (feedback ? `<p class="intake-error" role="alert">${esc(feedback)}</p>` : '')
  function body() {
    const head = `<div class="intake-heading"><b>${i('key', 17)} 微信取钥</b>${control('guide', '复制步骤', 'info')}</div>
      <p class="http-warning">${i('warn', 15)}<span>HTTP 明文发送密钥，可能被截获。请使用可信网络。</span></p>`
    if (recalling)
      return `${head}<div class="intake-status listening" role="status">正在取回本机密钥并只读检查${esc(hall(current()))}…</div>`
    if (!receipt) {
      return `${head}
        ${oneStart()}
        ${
          meta.receive_link
            ? `<div class="intake-actions">
          ${control('next', '等我复制', 'link', 'btn primary small')}
          ${control('current', '已复制', 'clipboard', 'btn small')}
        </div>
        <p class="intake-fine">「等我复制」仅接收 ${meta.receive_seconds} 秒内的下一次复制；「已复制」只读取当前链接一次。</p>`
            : ''
        }
        <label class="intake-check"><input type="checkbox" id="intake-auto"><span>同意接收后用 HTTP 明文做一次只读检查<br><small>仅查${hall(current())}明天的场地，不下单。</small></span></label>
        ${hint()}
        <div class="key-group"><input id="key" type="password" aria-label="手动输入 wxkey 或场馆链接" autocomplete="off" maxlength="8192" spellcheck="false" placeholder="也可在此粘贴链接或输入 wxkey">${ib('eye', 'show-key', '显示或隐藏手动输入的凭据')}</div>
        <div class="intake-bottom"><small>不保存到设置或历史</small>${button('只读检查', 'check-key', 'ok', 'link')}</div>`
    }
    if (receipt.state === 'waiting') {
      return `${head}
        <div class="intake-status listening" role="status"><b><span></span>等你在微信复制</b><strong id="receive-clock">${clock(receipt.remaining)}</strong></div>
        <p class="intake-route">中国石油大学体育馆 → 场地预定 × 2 → 副馆羽毛球 → 第二个日期 → 预定 → ··· → 复制链接</p>
        <small>${autoHall ? `接收后用 HTTP 只读检查 ${hall(autoHall)}，不会下单。` : '仅在本机识别，不会联网或下单。'}复制一次后停止。</small>
        ${hint()}
        ${control('forget', '取消接收', 'close', 'btn small')}`
    }
    const valid = checked()
    const checking = receipt.state === 'checking'
    const caption = checking
      ? '正在只读检查'
      : valid
        ? '只读检查通过'
        : receipt.verified
          ? '需要重新检查'
          : '已识别 · 待检查'
    const from =
      [hall(receipt.hall), receipt.date].filter(Boolean).join(' · ') ||
      (receipt.order_page ? '场馆预定页' : '场馆链接')
    const mismatch =
      (receipt.hall && receipt.hall !== current()) || (receipt.date && receipt.date !== draft()?.date)
    return `${head}
      <div class="intake-status ${valid ? 'verified' : 'imported'}" role="status"><b>${i(valid ? 'ok' : 'link', 17)}${caption}</b>${control('forget', '清除本次', 'close')}</div>
      <div class="intake-proof"><p>${receipt.recalled ? '来源：本机已保存的密钥（未获取新密钥）' : receipt.manual ? '来源：手动输入' : '链接来源：' + esc(from)}</p>
      <p>${
        valid
          ? `已读到 ${esc(hall(receipt.verified.hall))} · ${esc(receipt.verified.date)} 的 ${receipt.verified.slots} 个时段。`
          : checking
            ? '只查询明天的场地，不提交预约。'
            : '已提取 wxkey。只读检查通过后才可用于预约。'
      }</p>
      ${mismatch ? `<p class="intake-amber">当前计划：${esc(hall(current()))} · ${esc(draft()?.date || '未选日期')}。<br>只取密钥，不更改预约场馆和日期。</p>` : ''}
      </div>${hint()}
      ${!checking ? button(valid ? '重新检查' : '只读检查 · ' + hall(current()), 'check-key', valid ? 'refresh' : 'ok', valid ? 'link' : 'btn primary small') : ''}
      ${valid || receipt.keep ? `<label class="intake-check"><input id="intake-keep" type="checkbox" ${receipt.keep ? 'checked' : ''}>本次打开内复用，最长 30 分钟</label>` : ''}
      ${receipt.keep || receipt.recalled ? '<p class="intake-amber">若切换过微信账号，请勿使用之前的密钥。</p>' : ''}
      ${oneEnd(valid)}
      <small class="intake-fine">${receipt.keep ? '本次复用在退出或到期后结束。' : '本次凭据离开或建任务后清除。'}<span id="receive-clock">${clock(receipt.remaining)}</span></small>`
  }
  function redraw() {
    const el = $('#intake-panel')
    if (el) el.innerHTML = body()
  }
  function tick() {
    if (savedReady() && saved.expires * 1000 <= Date.now()) {
      saved = { state: 'empty', expired: true }
      if ($('#quick-key')) render()
      if (visible() && !$('#key')?.value && !loading && !recalling) redraw()
      const expired = saved
      void api('links/saved')
        .then((r) => {
          if (saved !== expired || r.state !== 'unreadable') return
          saved = r
          if ($('#quick-key')) render()
          if (visible() && !$('#key')?.value && !loading && !recalling) redraw()
        })
        .catch(() => {})
    }
    if (!receipt) return
    const value = Math.max(0, Math.ceil((expires - Date.now()) / 1000))
    if ($('#receive-clock')) $('#receive-clock').textContent = clock(value)
    if (receipt.verified && receipt.verified.date !== day(1)) {
      receipt.verified = null
      receipt.keep = false
      receipt.state = 'ready'
      feedback = '日期已变化，请重新只读检查。'
      if ($('#quick-key')) render()
      redraw()
    }
    if (!value && receipt.state !== 'waiting') void clear('本次接收已过期，请重新获取。')
  }
  function set(r) {
    receipt = r
    expires = Date.now() + r.remaining * 1000
    redraw()
  }
  async function release(ticket) {
    if (ticket) {
      releaseQueue = api('links/forget', { ticket }).catch(() => {})
      await releaseQueue
    }
  }
  async function clear(message = '') {
    const ticket = receipt?.ticket
    revision++
    clearTimeout(pollTimer)
    receipt = null
    expires = 0
    feedback = message
    autoHall = ''
    recalling = false
    loading = false
    reuseBusy = false
    if ($('.hero [data-act=wechat]')) render()
    redraw()
    await release(ticket)
  }
  function leave() {
    if (!receipt?.keep) void clear()
    else autoHall = ''
  }
  window.addEventListener('pagehide', () => {
    if (!receipt?.ticket) return
    fetch('/api/links/forget', {
      method: 'POST',
      keepalive: true,
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-Yu-Session': token },
      body: JSON.stringify({ ticket: receipt.ticket }),
    }).catch(() => {})
  })
  async function verify() {
    if (!receipt || receipt.state === 'waiting' || receipt.state === 'checking') return
    const id = revision
    const selected = current()
    const ticket = receipt.ticket
    feedback = ''
    receipt.state = 'checking'
    receipt.verified = null
    redraw()
    try {
      const reply = await api('check', {
        link_ticket: ticket,
        hall: selected,
        confirm_live: true,
        confirm_http: true,
      })
      if (id !== revision) return
      set(reply.intake)
      toast(reply.message)
    } catch (error) {
      if (id !== revision) return
      if (error.status === 410) {
        await clear(error.message)
        return
      }
      receipt.state = 'ready'
      receipt.keep = false
      receipt.verified = null
      feedback = error.message
      redraw()
    }
  }
  async function receive(r, id) {
    if (id !== revision) {
      await release(r.ticket)
      return
    }
    if (r.state === 'error') {
      await clear(r.reason)
      return
    }
    if (r.state === 'waiting') {
      if (!receipt) set(r)
      else {
        receipt.remaining = r.remaining
        expires = Date.now() + r.remaining * 1000
      }
      pollTimer = setTimeout(async () => {
        if (id !== revision) return
        try {
          await receive(await api('links/status', { ticket: r.ticket }), id)
        } catch (err) {
          if (id === revision)
            await clear(err.status === 410 ? '接收已超时，没有读取旧内容。可点「已复制」重试。' : err.message)
        }
      }, 440)
      return
    }
    const stale = r.date && r.date < day()
    if (stale) feedback = '链接日期已过，已暂停自动检查。建议清除后在微信重新复制。'
    set(r)
    const consent = !stale && autoHall && autoHall === current() && visible()
    autoHall = ''
    if (consent) await verify()
    else if (stale) toast('链接日期已过，请确认是否复制了旧链接。', true)
    else toast('已识别场馆链接。只读检查后即可用于预约。')
  }
  async function begin(action, text) {
    if (loading || receipt || !visible()) return
    if (!['paste', 'manual'].includes(action) && $('#key')?.value.trim())
      throw Error('请先清空手动输入，再接收新链接。')
    loading = true
    const id = ++revision
    feedback = ''
    autoHall = action === 'manual' || $('#intake-auto')?.checked ? current() : ''
    try {
      await releaseQueue
      if (id !== revision) return
      const result = await api('links/open', { action, confirm_import: true, link: text })
      await receive(result, id)
    } catch (err) {
      if (id === revision) {
        feedback = err.message
        autoHall = ''
        redraw()
      }
    } finally {
      if (id === revision) loading = false
    }
  }
  async function action(name) {
    if (name === 'guide') help()
    else if (name === 'remember') remember()
    else if (name === 'erase') erase()
    else if (name === 'forget') await clear()
    else if (name === 'current' || name === 'next') await begin(name)
  }
  function field() {
    if (receipt) {
      if (!checked())
        throw Error(receipt.state === 'waiting' ? '请先在微信复制预约链接。' : '请先对当前场馆进行只读检查。')
      return { link_ticket: receipt.ticket }
    }
    const value = $('#key')?.value.trim()
    if (!value) throw Error('请先接收微信链接或输入 wxkey。')
    return { wxkey: value }
  }
  function onChange() {
    autoHall = ''
    if (receipt) redraw()
  }
  document.addEventListener('paste', (e) => {
    if (e.target.id !== 'key' || !visible() || receipt || loading) return
    const text = e.clipboardData?.getData('text/plain')?.trim()
    if (!text?.includes('://')) return
    e.preventDefault()
    e.target.value = ''
    void begin('paste', text)
  })
  document.addEventListener('change', async (e) => {
    if (e.target.id !== 'intake-keep' || !receipt || reuseBusy) return
    reuseBusy = true
    e.target.disabled = true
    const id = revision
    try {
      const r = await api('links/reuse', { ticket: receipt.ticket, keep: e.target.checked })
      if (id === revision) set(r)
    } catch (err) {
      if (id === revision) {
        feedback = err.message
        redraw()
      }
    } finally {
      if (id === revision) reuseBusy = false
    }
  })
  return {
    view,
    dashboard,
    savedReady,
    recall,
    manual: () => begin('manual', $('#key').value),
    supported,
    recalled: () => !!receipt?.recalled,
    tick,
    action,
    field,
    verify,
    leave,
    onChange,
    imported: () => !!receipt,
    reusable: () => !!receipt?.keep,
  }
}
