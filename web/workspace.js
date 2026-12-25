import { icon, zhLang, errors, stages } from './labels.js'
import { editor } from './editor.js'
import { recorder } from './recorder.js'

export async function start(host) {
  const root = host.attachShadow({ mode: 'open' })
  const $ = (id) => root.getElementById(id),
    all = (sel) => [...root.querySelectorAll(sel)]
  const el = (tag, cls = '', text = '') => {
    const node = document.createElement(tag)
    node.className = cls
    node.textContent = text
    return node
  }
  const add = (parent, ...nodes) => {
    parent.append(...nodes)
    return parent
  }
  const tpl = document.createElement('template')
  tpl.innerHTML = await (await fetch('/workspace/workspace.html')).text()
  const sheet = document.createElement('link')
  sheet.rel = 'stylesheet'
  sheet.href = '/workspace/workspace.css'
  root.append(sheet, tpl.content.cloneNode(true))
  all('[data-ic]').forEach((n) => n.prepend(icon(n.dataset.ic)))
  all('[data-z]').forEach((n) => (n.dataset.en = n.textContent))
  const pref = (name, fallback) =>
    localStorage.getItem('qt2.' + name) ??
    (['theme', 'locale'].includes(name) ? localStorage.getItem('qwen-meeting-' + name) : null) ??
    fallback
  const remember = (name, value) => localStorage.setItem('qt2.' + name, value)
  const ctx = {
    page: 'new',
    config: null,
    status: { queue: [] },
    projects: [],
    locale: pref('locale', 'en'),
    theme: pref('theme', 'system'),
    follow: null,
  }
  const t = (en, zh) => (ctx.locale === 'zh-Hant' ? zh : en)
  const stage = (s) => (stages[s] ? t(...stages[s]) : s || '')
  const last = (node, value) => {
    if (node.textContent !== String(value)) node.textContent = value
  }
  const duration = (secs) => {
    let v = Math.max(0, Math.floor(secs || 0))
    return [Math.floor(v / 3600), Math.floor(v / 60) % 60, v % 60]
      .map((i) => String(i).padStart(2, '0'))
      .join(':')
  }
  const size = (n) => (n > 1e9 ? (n / 1e9).toFixed(1) + ' GB' : (n / 1e6).toFixed(1) + ' MB')
  const opt = (s, v, text) => s.add(new Option(text, v))
  const modelTitle = (key) => ctx.config?.models.find((x) => x.key === key)?.name || key
  const langName = (lang) =>
    lang === 'auto'
      ? t('Auto-detect', '自動偵測')
      : t(lang === 'Chinese' ? 'Mandarin Chinese' : lang, zhLang[ctx.config.languages.indexOf(lang)] || lang)
  const getLang = () => ctx.locale
  const localize = () => all('[data-z]').forEach((n) => last(n, t(n.dataset.en, n.dataset.z)))
  let notification
  function notice(message) {
    clearTimeout(notification)
    $('notices').textContent = message
    notification = setTimeout(() => ($('notices').textContent = ''), 4700)
  }
  function fail(e) {
    const msg = String(e?.message || e)
    if ($('modal').open) {
      $('modalError').textContent = msg
      return
    }
    $('error').querySelector('span').textContent = msg
    $('error').hidden = false
  }
  $('error').querySelector('button').onclick = () => ($('error').hidden = true)
  function safe(fn) {
    return async function (e) {
      try {
        await fn.call(this, e)
      } catch (err) {
        fail(err)
      }
    }
  }
  function on(id, fn, what = 'click') {
    $(id).addEventListener(what, safe(fn))
  }
  function btn(text, fn, cls = '') {
    const b = el('button', cls, text)
    b.onclick = safe(fn)
    return b
  }
  function check(text, value = false) {
    const c = el('input')
    c.type = 'checkbox'
    c.checked = value
    return [add(el('label', 'check'), c, el('span', '', text)), c]
  }
  function modal(title, content, actions = [], wide = false) {
    const d = $('modal')
    $('modalHeading').textContent = title
    $('modalBody').replaceChildren(...content)
    $('modalError').textContent = ''
    $('actions').replaceChildren(...actions)
    d.classList.toggle('wide', wide)
    if (!d.open) d.showModal()
    d.scrollTop = 0
  }
  const close = () => $('modal').close()
  $('modalClose').onclick = close
  function ask(title, body, ok = t('Confirm', '確認'), initial = null, danger = false) {
    return new Promise((resolve) => {
      const items = [el('p', '', body)],
        field = el('input')
      if (initial !== null) {
        field.value = initial
        field.setAttribute('aria-label', title)
        items.push(field)
      }
      let value = null
      const accept = () => {
        if (initial !== null && !field.value.trim()) {
          field.focus()
          return
        }
        value = initial === null ? true : field.value.trim()
        close()
      }
      modal(title, items, [btn(t('Cancel', '取消'), close), btn(ok, accept, danger ? 'stop' : 'primary')])
      $('modal').addEventListener('close', () => resolve(value), { once: true })
      if (initial !== null) {
        field.onkeydown = (e) => {
          if (e.key === 'Enter' && !e.isComposing) accept()
        }
        field.select()
      }
    })
  }
  async function api(route, body) {
    const raw = body instanceof Blob || body instanceof ArrayBuffer
    const response = await fetch(
      '/api/' + route,
      body === undefined
        ? { cache: 'no-store' }
        : {
            method: 'POST',
            headers: {
              'X-Transcriber': '2',
              'Content-Type': raw ? 'application/octet-stream' : 'application/json',
            },
            body: raw ? body : JSON.stringify(body),
          }
    )
    let data
    try {
      data = await response.json()
    } catch {
      throw Error(t('Local server unavailable. Reopen the launcher.', '無法連接本機伺服器，請重新啟動。'))
    }
    if (!response.ok) {
      const fallback = data.error || t('Could not complete the request.', '未能完成操作。')
      const zh = errors[data.code]
      const err = Error(
        t(
          fallback,
          zh ? (data.code === 'operation_failed' ? zh + ' ' + fallback : zh) : '操作失敗。' + fallback
        )
      )
      err.code = data.code
      throw err
    }
    return data
  }
  async function upload(f, mode = 'media', more = {}) {
    return api('upload?' + new URLSearchParams({ name: f.name, mode, ...more }), f)
  }
  const env = {
    root,
    $,
    all,
    el,
    add,
    t,
    stage,
    icon,
    ctx,
    notice,
    fail,
    api,
    upload,
    size,
    duration,
    safe,
    on,
    btn,
    check,
    modal,
    close,
    ask,
    opt,
    modelTitle,
    langName,
    pref,
    remember,
    options,
    visit,
    loadConfig,
    loadProjects,
    setOptions,
    updateSettings,
    openProject,
    reuse,
  }
  const review = editor(env),
    record = recorder(env)
  let selected = [],
    actual = -1,
    uploading = false
  const settings = ['language', 'model', 'separate', 'count', 'hints', 'script']
  function options() {
    const speakers = $('count').value
    if ($('separate').checked && speakers && (!Number.isInteger(+speakers) || +speakers < 1))
      throw Error(t('Use a positive whole number.', '請輸入正整數。'))
    return {
      language: $('language').value,
      model: $('model').value,
      context: $('hints').value,
      separate_speakers: $('separate').checked,
      speakers: $('separate').checked && speakers ? +speakers : null,
      script: $('script').value,
      glossary: ctx.config.glossary,
    }
  }
  function activeKey(opt) {
    return opt.model !== 'auto' ? opt.model : opt.language === 'Cantonese' ? 'cantonese-hk' : 'qwen'
  }
  function modelOptions(choice) {
    const select = $('model'),
      lang = $('language').value
    select.replaceChildren()
    opt(select, 'auto', t('Automatic', '自動選擇'))
    for (const entry of ctx.config.models) {
      if (
        ['pyannote', 'aligner'].includes(entry.key) ||
        (entry.key === 'cantonese-hk' && lang !== 'Cantonese')
      )
        continue
      opt(select, entry.key, entry.name)
    }
    select.value = choice || 'auto'
    if (!select.value) select.value = 'auto'
  }
  function setOptions(o) {
    $('language').value = o.language || 'Cantonese'
    modelOptions(o.model)
    $('hints').value = o.context || ''
    $('separate').checked = o.separate_speakers !== false
    $('count').value = o.speakers ?? ''
    $('script').value = o.script || 'hk'
    updateSettings()
  }
  function rememberOptions() {
    if (ctx.page === 'new' && selected[actual]) {
      selected[actual].options = options()
      estimate()
    }
  }
  function issue(o) {
    const installed = (k) => ctx.config.models.find((m) => m.key === k)?.installed
    const key = activeKey(o)
    if (!installed(key))
      return t('Download ' + modelTitle(key) + ' in Models.', '請在「模型」下載 ' + modelTitle(key) + '。')
    if (o.separate_speakers && !installed('pyannote'))
      return t(
        'Install Community-1 in Models or disable speaker separation.',
        '請安裝 Community-1 或關閉「區分講者」。'
      )
    if (Array.from(o.context).length > (key === 'whisper-large-v3' ? 220 : 4096))
      return t('Shorten the recognition hints.', '請縮短辨識提示。')
    return ''
  }
  function updateSettings() {
    const locked = !!record.id()
    settings.forEach((s) => ($(s).disabled = locked))
    $('count').disabled = locked || !$('separate').checked
    $('script').disabled = locked || !['auto', 'Cantonese'].includes($('language').value)
    let o,
      msg = '',
      info = ''
    try {
      o = options()
      const key = activeKey(o),
        n = ctx.config.languages.indexOf(o.language)
      info = t('Using ', '使用 ') + modelTitle(key)
      if (n > 10 || !ctx.config.models.find((m) => m.key === 'aligner')?.installed)
        info += t(
          ' · Approximate sections only, no word timestamps.',
          ' · 僅提供約略段落時間，不含字詞時間。'
        )
      else info += t(' · Word timestamps', ' · 字詞時間')
      msg = issue(o)
      $('hintSize').textContent =
        Array.from(o.context).length + ' / ' + (key === 'whisper-large-v3' ? 220 : 4096)
    } catch (e) {
      msg = e.message
    }
    $('modelInfo').textContent = info
    $('setupIssue').hidden = !msg
    $('setupIssue').textContent = msg
    $('start').disabled = uploading || !selected.length || !!msg || !!ctx.status.recording
    $('recStart').disabled =
      !!msg || !!ctx.status.active || !!ctx.status.recording || locked || !!ctx.requestingMic
    $('applyAll').hidden = selected.length < 2
    $('renamePreset').disabled = $('deletePreset').disabled = !$('preset').value || locked
    $('preset').disabled = $('addGlossary').disabled = $('savePreset').disabled = locked
  }
  function presets(keep = $('preset').value) {
    $('preset').replaceChildren()
    opt($('preset'), '', t('Choose a saved preset', '選擇預設組合'))
    ctx.config.presets.forEach((item) => opt($('preset'), item.id, item.name))
    $('preset').value = keep || ''
    if (!$('preset').value) $('preset').value = ''
  }
  async function loadConfig() {
    ctx.config = await api('config')
    const config = ctx.config
    $('build').textContent =
      '2.0  ·  ' +
      (config.platform === 'mac' ? t('Apple Silicon preview', 'Apple Silicon 預覽版') : 'Windows')
    $('files').accept = $('relink').accept = config.extensions.map((x) => '.' + x).join(',')
    presets()
    if (!ctx.glossaryEdited) $('glossary').value = config.glossary
    $('spaceInfo').textContent = t('Disk space available · ', '可用磁碟空間 · ') + size(config.free_disk)
    record.recovery(config.recover)
    if (ctx.page === 'models') models()
    if ($('language').value) updateSettings()
  }
  function fields() {
    const language = $('language').value || 'Cantonese',
      model = $('model').value || 'auto'
    $('language').replaceChildren()
    for (const key of ['auto', ...ctx.config.languages]) opt($('language'), key, langName(key))
    $('language').value = language
    modelOptions(model)
    $('hints').placeholder = t('Example: Alice Chan, HKEX, annual results', '例如：陳美玲、港交所、全年業績')
    $('count').placeholder = t('Auto-detect', '自動偵測')
    $('filter').placeholder = t('Search projects', '搜尋專案')
    presets()
    updateSettings()
  }
  function estimate() {
    const parts = selected.reduce(
      (sum, f) => sum + Math.ceil(f.seconds / (activeKey(f.options) === 'whisper-large-v3' ? 25 : 30)),
      0
    )
    const disk = selected.reduce((sum, f) => sum + f.bytes + Math.ceil(f.seconds * 32000), 0)
    $('estimate').textContent = !parts
      ? ''
      : t(
          'Approx. ' + parts + ' recognition parts · ' + size(disk) + ' for project audio',
          '預計分成約 ' + parts + ' 部分辨識 · 專案音訊需要約 ' + size(disk)
        )
  }
  function renderFiles() {
    $('drop').hidden = selected.length > 0
    $('selected').hidden = !selected.length
    const count = selected.length,
      total = selected.reduce((sum, row) => sum + row.seconds, 0)
    $('summary').textContent =
      count + t(count === 1 ? ' file' : ' files', ' 個檔案') + '  ·  ' + duration(total)
    $('batchHelp').textContent =
      count > 1
        ? t(
            'Select a file to adjust its settings. Each will become a separate project.',
            '選擇檔案即可調整設定。每個檔案各自建立專案。'
          )
        : t('Ready to transcribe', '可以開始轉寫')
    $('start').querySelector('span').textContent =
      count > 1
        ? t('Queue ' + count + ' files', '將 ' + count + ' 個檔案加入佇列')
        : t('Start transcription', '開始轉寫')
    estimate()
    const list = $('fileList')
    list.replaceChildren()
    selected.forEach((f, i) => {
      const choose = btn(
        f.name,
        () => {
          rememberOptions()
          chooseFile(i)
        },
        'file'
      )
      choose.setAttribute('aria-pressed', String(i === actual))
      const remove = btn(
        '',
        async () => {
          await api('queue', { action: 'discard', id: f.id })
          selected.splice(i, 1)
          if (i < actual) actual--
          chooseFile(Math.min(actual, selected.length - 1))
        },
        'icon quiet'
      )
      remove.append(icon('close'))
      remove.setAttribute('aria-label', t('Remove ', '移除 ') + f.name)
      list.append(
        add(
          el('div', 'item' + (actual === i ? ' active' : '')),
          choose,
          el(
            'small',
            '',
            f.name.split('.').pop().toUpperCase() + ' · ' + duration(f.seconds) + ' · ' + size(f.bytes)
          ),
          remove
        )
      )
    })
    updateSettings()
  }
  function chooseFile(i) {
    actual = i
    const f = selected[i]
    if (f) {
      setOptions(f.options)
      $('listen').src = '/api/listen/' + f.id
      $('preset').value = ''
    } else $('listen').removeAttribute('src')
    renderFiles()
  }
  async function files(items) {
    if (uploading || !items.length) return
    const initial = options(),
      n = selected.length,
      errors = []
    uploading = true
    $('uploading').hidden = false
    updateSettings()
    try {
      for (const [i, f] of [...items].entries()) {
        $('uploading').querySelector('span').textContent =
          t('Preparing ', '準備中 ') + (i + 1) + ' / ' + items.length
        try {
          selected.push({ ...(await upload(f)), options: { ...initial } })
        } catch (e) {
          errors.push(f.name + ' · ' + e.message)
        }
      }
      if (!n && selected.length) chooseFile(0)
      else renderFiles()
      if (errors.length) fail(errors.join(' · '))
    } finally {
      uploading = false
      $('uploading').hidden = true
      $('files').value = ''
      updateSettings()
    }
  }
  for (const id of ['browse', 'addFiles']) on(id, () => $('files').click())
  on('files', (e) => files(e.target.files), 'change')
  const target = root.querySelector('.source')
  target.ondragover = (e) => {
    e.preventDefault()
    target.classList.add('over')
  }
  target.ondragleave = () => target.classList.remove('over')
  target.ondrop = safe((e) => {
    e.preventDefault()
    target.classList.remove('over')
    return files(e.dataTransfer.files)
  })
  on('applyAll', () => {
    selected.forEach((f) => (f.options = { ...options() }))
    estimate()
    notice(t('Settings applied to all files.', '已套用至所有檔案。'))
  })
  on('start', async () => {
    if ($('start').disabled) return
    rememberOptions()
    for (const f of selected) if (issue(f.options)) throw Error(f.name + ' · ' + issue(f.options))
    uploading = true
    updateSettings()
    try {
      const r = await api('queue', {
        action: 'add',
        items: selected.map((f) => ({ id: f.id, options: f.options })),
      })
      ctx.follow = r.ids.length === 1 ? r.ids[0] : null
      selected = []
      chooseFile(-1)
      await visit('queue')
    } finally {
      uploading = false
      updateSettings()
    }
  })
  settings.forEach((id) =>
    on(
      id,
      () => {
        if (id === 'language') modelOptions($('model').value)
        $('preset').value = ''
        updateSettings()
        try {
          rememberOptions()
        } catch {
          /* The inline validation message is already visible. */
        }
      },
      ['hints', 'count'].includes(id) ? 'input' : 'change'
    )
  )
  on(
    'preset',
    () => {
      const preset = ctx.config.presets.find((p) => p.id === $('preset').value)
      if (preset) {
        setOptions(preset.options)
        rememberOptions()
      }
      updateSettings()
    },
    'change'
  )
  on('addGlossary', () => {
    const words = ctx.config.glossary
      .split('\n')
      .map((s) => s.split('=>').at(-1).trim())
      .filter(Boolean)
    if (!words.length) return notice(t('Add terms in Glossary first.', '請先儲存詞彙表。'))
    $('hints').value = [$('hints').value, words.join(', ')].filter(Boolean).join('\n')
    $('hints').dispatchEvent(new Event('input'))
  })
  on(
    'glossary',
    () => {
      ctx.glossaryEdited = true
    },
    'input'
  )
  on('saveGlossary', async () => {
    await api('glossary', { text: $('glossary').value })
    ctx.glossaryEdited = false
    await loadConfig()
    notice(t('Glossary saved.', '詞彙表已儲存。'))
  })
  for (const action of ['save', 'rename', 'delete'])
    on(action + 'Preset', async () => {
      const current = ctx.config.presets.find((p) => p.id === $('preset').value)
      const name =
        action === 'delete'
          ? await ask(t('Delete preset?', '刪除預設？'), current.name, t('Delete', '刪除'), null, true)
          : await ask(
              t('Preset name', '預設名稱'),
              t('Save the recognition settings and hints locally.', '在本機儲存辨識設定與提示。'),
              t('Save', '儲存'),
              current?.name || ''
            )
      if (!name) return
      const response = await api('preset', {
        action,
        name,
        id: action === 'save' && current?.name !== name ? null : current?.id,
        options: options(),
      })
      await loadConfig()
      presets(response.id || current?.id)
      updateSettings()
      notice(t('Presets updated.', '預設組合已更新。'))
    })
  const displayModel = (p) => {
    const repo = p.models?.[0]
    if (repo) return ctx.config.models.find((m) => m.repo === repo)?.name || repo.split('/').pop()
    return p.options.model ? modelTitle(activeKey(p.options)) : modelTitle('qwen')
  }
  const selectedForCompare = new Set()
  function projectItem(p, waiting = false) {
    const item = el('div', 'item')
    const info = [
      p.duration_seconds ? duration(p.duration_seconds) : '',
      displayModel(p),
      langName(p.options.language),
      stage(waiting ? 'queued' : p.status),
    ]
      .filter(Boolean)
      .join(' · ')
    if (ctx.page === 'projects' && p.has_result) {
      const [label, box] = check('', selectedForCompare.has(p.id))
      box.setAttribute('aria-label', t('Compare ', '比較 ') + p.name)
      box.onchange = () => {
        if (box.checked && selectedForCompare.size >= 2) {
          box.checked = false
          notice(t('Select only two projects.', '請只選擇兩個專案。'))
          return
        }
        if (box.checked) selectedForCompare.add(p.id)
        else selectedForCompare.delete(p.id)
        $('compare').disabled = selectedForCompare.size !== 2
      }
      item.append(label)
    }
    item.append(
      add(
        el('div', 'space'),
        el('strong', '', p.name),
        el('small', '', info),
        el('small', '', new Date(p.created_at).toLocaleString(getLang()))
      )
    )
    const tools = el('div', 'tools')
    if (waiting) {
      for (const [a, title] of [
        ['up', t('Up', '上移')],
        ['down', t('Down', '下移')],
        ['remove', t('Remove', '移除')],
      ])
        tools.append(btn(title, () => queueAction(a, p.id), 'quiet'))
    } else if (p.id !== ctx.status.active?.project_id) {
      if (p.has_result) tools.append(btn(t('Open', '開啟'), () => openProject(p.id), 'outline'))
      else if (!ctx.status.queue.includes(p.id))
        tools.append(
          btn(t('Resume', '繼續'), async () => {
            ctx.follow = p.id
            await queueAction('retry', p.id)
            await visit('queue')
          })
        )
      if (ctx.page === 'projects') {
        tools.append(
          btn(
            t('Rename', '重新命名'),
            async () => {
              const name = await ask(
                t('Rename project', '重新命名專案'),
                t('The original file is unchanged.', '不會更改原有檔案。'),
                t('Save', '儲存'),
                p.name
              )
              if (name) {
                await api('project/' + p.id, { action: 'rename', name, revision: p.revision })
                await loadProjects()
              }
            },
            'quiet'
          )
        )
        tools.append(
          btn(
            t('Delete', '刪除'),
            async () => {
              if (
                await ask(
                  t('Delete this project?', '刪除這個專案？'),
                  p.name +
                    ' · ' +
                    t(
                      'The local copy, transcript and revisions will be removed.',
                      '將刪除本機副本、逐字稿和所有修訂版本。'
                    ),
                  t('Delete', '刪除'),
                  null,
                  true
                )
              ) {
                await api('project/' + p.id, { action: 'delete', confirm: true, revision: p.revision })
                selectedForCompare.delete(p.id)
                review.clearDraft(p.id)
                await loadProjects()
              }
            },
            'quiet danger'
          )
        )
      }
      if (['failed', 'cancelled', 'interrupted'].includes(p.status)) {
        tools.append(
          btn(
            t('Details', '詳情'),
            async () => {
              const log = await api('log/' + p.id)
              modal(t('Diagnostics', '診斷記錄'), [
                el('pre', '', log.error || stage(p.status)),
                el('pre', '', log.log_tail),
              ])
            },
            'quiet'
          )
        )
      }
    }
    return add(item, tools)
  }
  const empty = () => el('div', 'empty', t('No projects here yet.', '暫時沒有專案。'))
  function library() {
    const q = $('filter').value.toLowerCase()
    const projects = ctx.projects.filter((p) => (p.name + ' ' + displayModel(p)).toLowerCase().includes(q))
    $('library').replaceChildren(...(projects.length ? projects.map((p) => projectItem(p)) : [empty()]))
    $('compare').disabled = selectedForCompare.size !== 2
  }
  async function loadProjects() {
    ctx.projects = await api('projects')
    if (ctx.page === 'projects') library()
    if (ctx.page === 'queue') {
      const waiting = ctx.status.queue
      $('waiting').replaceChildren(
        ...waiting
          .map((id) => ctx.projects.find((p) => p.id === id))
          .filter(Boolean)
          .map((p) => projectItem(p, true))
      )
      const recent = ctx.projects
        .filter((p) => !waiting.includes(p.id) && p.id !== ctx.status.active?.project_id)
        .slice(0, 8)
      $('recent').replaceChildren(...(recent.length ? recent.map((p) => projectItem(p)) : [empty()]))
    }
  }
  on('filter', library, 'input')
  on('refresh', loadProjects)
  on('compare', async () => {
    const [a, b] = await Promise.all([...selectedForCompare].map((k) => api('project/' + k)))
    const container = el('div', 'two')
    for (const p of [a, b]) {
      const audio = el('audio')
      audio.controls = true
      audio.preload = 'metadata'
      const col = add(
        el('div', 'stack'),
        el('strong', '', p.name),
        el('small', '', displayModel(p) + ' · ' + duration(p.duration_seconds))
      )
      if (p.media) {
        audio.src = '/api/audio/' + p.project_id
        col.append(audio)
      }
      col.append(
        el('div', 'textBlock', p.text),
        btn(t('Open', '開啟'), () => {
          close()
          return openProject(p.project_id)
        })
      )
      container.append(col)
    }
    modal(t('Compare saved transcripts', '比較已儲存的逐字稿'), [container], [], true)
  })
  $('modal').addEventListener('close', () => all('dialog audio').forEach((a) => a.pause()))
  on('import', () => $('bundle').click())
  on(
    'bundle',
    async () => {
      const f = $('bundle').files[0]
      if (!f) return
      $('bundle').value = ''
      const p = await upload(f, 'import')
      await openProject(p.id)
    },
    'change'
  )
  async function reuse(pid, revision) {
    if (uploading) throw Error(t('Wait for file preparation to finish.', '請等候檔案準備完成。'))
    if (!(await visit('new'))) return
    uploading = true
    $('uploading').hidden = false
    updateSettings()
    $('uploading').querySelector('span').textContent = t('Preparing a new copy…', '正在準備新副本…')
    try {
      const f = await api('project/' + pid, { action: 'reuse', revision })
      selected.push(f)
      chooseFile(selected.length - 1)
      notice(t('Choose a model. Starting creates a separate project.', '請選擇模型。開始後會建立獨立專案。'))
    } finally {
      uploading = false
      $('uploading').hidden = true
      updateSettings()
    }
  }
  async function openProject(pid) {
    const p = await api('project/' + pid)
    if (!(await visit('review'))) return
    await review.open(p)
  }
  async function queueAction(action, id) {
    ctx.status = await api('queue', { action, id })
    await loadProjects()
    progress()
  }
  on('pauseQueue', () => queueAction(ctx.status.paused ? 'continue' : 'pause'))
  on('stop', async () => {
    const pid = ctx.status.active?.project_id
    if (!pid) return
    if (
      await ask(
        t('Stop the current job?', '停止目前工作？'),
        t(
          'Completed parts and saved edits will be kept. Other queued jobs can continue.',
          '已完成的部分及已儲存修改會保留，其他排隊工作仍會繼續。'
        ),
        t('Stop job', '停止工作'),
        null,
        true
      )
    ) {
      await queueAction('stop', pid)
      notice(t('Stopped. Saved progress was kept.', '已停止，進度已保留。'))
    }
  })
  function progress() {
    const s = ctx.status,
      a = s.active
    last($('qcount'), s.queue.length + Number(!!a))
    $('now').hidden = !a
    $('inProgress').hidden = !a
    last($('pauseQueue'), s.paused ? t('Resume queue', '繼續佇列') : t('Pause queue', '暫停佇列'))
    if (!a) return
    const name = ctx.projects.find((p) => p.id === a.project_id)?.name || t('Current recording', '目前錄音')
    const label = stage(a.stage) + (a.total ? ' · ' + a.current + ' / ' + a.total : '')
    last($('jobTitle'), name)
    last($('stage'), label)
    last($('now'), label)
    if (a.total) {
      $('progress').max = a.total
      $('progress').value = a.current || 0
    } else $('progress').removeAttribute('value')
    last(
      $('jobTime'),
      [
        duration(a.elapsed),
        a.asr_model?.split('/').pop(),
        a.device_mode,
        a.gpu_free_mib ? t('Free GPU memory ', '可用顯示記憶體 ') + a.gpu_free_mib + ' MiB' : '',
      ]
        .filter(Boolean)
        .join(' · ')
    )
  }
  function models() {
    const c = ctx.config,
      m = ctx.status.model || {}
    $('deviceInfo').textContent =
      (c.platform === 'mac'
        ? t('Apple Silicon · MLX preview', 'Apple Silicon · MLX 預覽版')
        : 'Windows · NVIDIA CUDA') +
      '    /    ' +
      t('Free memory ', '可用記憶體 ') +
      size(c.free_ram) +
      '    /    ' +
      t('Free disk ', '可用磁碟 ') +
      size(c.free_disk)
    const panel = $('modelTask')
    panel.replaceChildren()
    const run = async (action, key) => {
      if (['repair', 'download'].includes(action)) {
        const item = c.models.find((m) => m.key === key)
        if (
          !(await ask(
            modelTitle(key),
            t('Download the pinned files from Hugging Face? ', '從 Hugging Face 下載已指定版本的檔案？ ') +
              size(item.bytes),
            t('Download', '下載')
          ))
        )
          return
      }
      ctx.status.model = await api('model', { action, key })
      models()
    }
    if (m.state && m.state !== 'idle') {
      const status = [
        modelTitle(m.key),
        stage(m.state),
        m.device,
        m.repo,
        m.free_mib ? m.free_mib + ' MiB ' + t('available', '可用') : '',
        m.error,
      ].filter(Boolean)
      panel.append(el('span', m.state === 'failed' ? 'danger' : '', status.join(' · ')))
      if (m.busy)
        panel.append(
          btn(m.action === 'load' ? t('Unload', '卸載') : t('Stop', '停止'), () => run('unload', m.key))
        )
    }
    const rows = c.models.map((item) => {
      const title =
        item.key === 'aligner'
          ? t('Word aligner', '字詞時間對齊')
          : item.key === 'pyannote'
            ? t('Speaker separation', '講者分離')
            : item.name
      const card = add(
        el('div', 'item'),
        add(
          el('div', 'space'),
          el('strong', '', title),
          el('small', '', item.repo + ' · ' + item.revision.slice(0, 7)),
          el(
            'small',
            '',
            size(item.bytes) +
              ' · ' +
              (item.verified
                ? t('Verified', '已驗證')
                : item.installed
                  ? t('Installed', '已安裝')
                  : t('Not installed', '未安裝'))
          )
        )
      )
      const buttons = el('div', 'tools')
      if (item.installed) {
        if (!['aligner', 'pyannote'].includes(item.key))
          buttons.append(btn(t('Load', '載入'), () => run('load', item.key)))
        buttons.append(
          btn(t('Verify', '驗證'), () => run('verify', item.key)),
          btn(t('Repair', '修復'), () => run('repair', item.key), 'quiet')
        )
      } else buttons.append(btn(t('Download', '下載'), () => run('download', item.key), 'outline'))
      for (const b of buttons.children) b.disabled = m.busy || !!ctx.status.active || !!ctx.status.recording
      return add(card, buttons)
    })
    $('catalog').replaceChildren(...rows)
  }
  const system = matchMedia('(prefers-color-scheme: dark)')
  function appearance() {
    host.dataset.theme = ctx.theme === 'system' ? (system.matches ? 'dark' : 'light') : ctx.theme
    $('theme').value = $('prefTheme').value = ctx.theme
    if (ctx.page === 'review') review.draw()
  }
  system.addEventListener('change', appearance)
  function translate() {
    $('app').lang = ctx.locale
    document.documentElement.lang = ctx.locale
    localize()
    fields()
    renderFiles()
    progress()
    $('build').textContent =
      '2.0  ·  ' +
      (ctx.config.platform === 'mac' ? t('Apple Silicon preview', 'Apple Silicon 預覽版') : 'Windows')
    $('spaceInfo').textContent = t('Disk space available · ', '可用磁碟空間 · ') + size(ctx.config.free_disk)
    $('locale').value = $('prefLocale').value = ctx.locale
    if (ctx.page === 'models') models()
    if (ctx.page === 'review') review.translate()
    if (['queue', 'projects'].includes(ctx.page)) loadProjects().catch(fail)
    record.translate()
  }
  async function visit(page) {
    if (ctx.page === 'review' && page !== 'review') {
      if (!(await review.leave())) return false
    }
    if ((record.id() || ctx.requestingMic) && page !== 'record') {
      fail(t('Finish or discard this recording before leaving.', '請先完成或捨棄錄音。'))
      return false
    }
    if (ctx.page === 'new' && page !== 'new') {
      rememberOptions()
      $('listen').pause()
    }
    if (page === 'new' && ctx.page === 'record' && selected[actual]) setOptions(selected[actual].options)
    ctx.page = page
    $('error').hidden = true
    all('[data-page]').forEach((n) => (n.hidden = n.dataset.page !== page))
    all('nav button').forEach((b) => {
      const active = b.dataset.go === (page === 'review' ? 'projects' : page)
      b.classList.toggle('active', active)
      if (active) b.setAttribute('aria-current', 'page')
      else b.removeAttribute('aria-current')
    })
    $('rail').classList.remove('open')
    $('menu').setAttribute('aria-expanded', 'false')
    if (page === 'new' || page === 'record')
      $(page === 'new' ? 'settingsMount' : 'recSettings').append($('recognition'))
    host.scrollTop = 0
    if (['projects', 'queue'].includes(page)) await loadProjects()
    if (['new', 'record', 'models', 'settings'].includes(page)) await loadConfig()
    progress()
    return true
  }
  all('[data-go]').forEach((b) => (b.onclick = safe(() => visit(b.dataset.go))))
  on('menu', () => $('menu').setAttribute('aria-expanded', String($('rail').classList.toggle('open'))))
  $('body').addEventListener('click', (e) => {
    if (!e.target.closest('#menu')) {
      $('rail').classList.remove('open')
      $('menu').setAttribute('aria-expanded', 'false')
    }
  })
  root.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      $('rail').classList.remove('open')
      $('menu').setAttribute('aria-expanded', 'false')
    }
  })
  $('prefLocale').innerHTML = $('locale').innerHTML
  $('prefTheme').innerHTML = $('theme').innerHTML
  $('prefSkip').value = pref('skip', '5')
  $('drafts').checked = pref('drafts', '1') === '1'
  on('prefSkip', () => remember('skip', $('prefSkip').value), 'change')
  on('drafts', () => remember('drafts', Number($('drafts').checked)), 'change')
  on('clearDrafts', async () => {
    if (
      !(await ask(
        t('Clear recovery drafts?', '清除復原草稿？'),
        t('Saved transcript revisions stay available.', '已儲存的修訂版本會保留。')
      ))
    )
      return
    Object.keys(localStorage)
      .filter((k) => k.startsWith('qt2.draft.'))
      .forEach((k) => localStorage.removeItem(k))
    notice(t('Recovery drafts cleared.', '復原草稿已清除。'))
  })
  for (const id of ['locale', 'prefLocale'])
    on(
      id,
      () => {
        ctx.locale = $(id).value
        remember('locale', ctx.locale)
        translate()
      },
      'change'
    )
  for (const id of ['theme', 'prefTheme'])
    on(
      id,
      () => {
        ctx.theme = $(id).value
        remember('theme', ctx.theme)
        appearance()
      },
      'change'
    )
  on('quit', async () => {
    if (
      !(await ask(
        t('Quit Qwen Transcriber?', '結束 Qwen Transcriber？'),
        t(
          'This stops this app and its workers. Save edits first. Unfinished audio and checkpoints will be available for recovery.',
          '將停止本機程式和背景工作。請先儲存修改。未完成的錄音及進度可在下次開啟時復原。'
        ),
        t('Quit', '結束'),
        null,
        true
      ))
    )
      return
    if (record.id()) await record.suspend()
    review.persist()
    $('listen').pause()
    $('audio').pause()
    ctx.closed = true
    try {
      await api('quit', { confirm: true })
    } catch (e) {
      ctx.closed = false
      throw e
    }
    clearTimeout(notification)
    $('app').classList.add('closed')
    $('app').append(
      add(
        el('main', 'card closing'),
        el('h1', '', t('Qwen Transcriber closed', '已結束 Qwen Transcriber')),
        el('p', '', t('You can close this tab.', '可以關閉此分頁。'))
      )
    )
  })
  let lastLog = 0,
    misses = 0
  async function poll() {
    if (ctx.closed) return
    try {
      const s = await api('state'),
        old = ctx.status
      if (ctx.closed) return
      ctx.status = s
      const changed =
        old.active?.project_id !== s.active?.project_id ||
        old.last?.id !== s.last?.id ||
        old.last?.state !== s.last?.state ||
        String(old.queue) !== String(s.queue)
      progress()
      record.status(s)
      if (changed || !!s.recording !== !!old.recording) {
        updateSettings()
        if (['queue', 'projects'].includes(ctx.page)) await loadProjects()
        if (old.recording && !s.recording && ctx.page === 'record') await loadConfig()
      }
      if (ctx.page === 'review') await review.status(s)
      if (ctx.page === 'queue' && s.active && $('diagnostics').open && Date.now() - lastLog > 1700) {
        lastLog = Date.now()
        $('log').textContent = (await api('log/' + s.active.project_id)).log_tail
      }
      if (s.error && s.error !== old.error) fail(s.error)
      if (s.last && changed) {
        if (s.last.state === 'failed') fail(t('Job failed. ', '工作失敗。') + s.last.error)
        if (ctx.page === 'queue' && ctx.follow === s.last.id && s.last.state === 'completed') {
          ctx.follow = null
          await openProject(s.last.id)
        }
      }
      if (
        (s.model?.state !== old.model?.state || s.model?.busy !== old.model?.busy || changed) &&
        ctx.page === 'models'
      )
        await loadConfig()
      misses = 0
    } catch (e) {
      if (++misses >= 3) fail(e)
    }
    if (!ctx.closed)
      setTimeout(poll, record.id() || ctx.status.active || ctx.status.queue.length ? 680 : 1500)
  }
  await loadConfig()
  ctx.status = await api('state')
  ctx.follow = ctx.status.active?.project_id
  appearance()
  translate()
  await visit(
    ctx.status.active || ctx.status.queue.length ? 'queue' : ctx.config.recover.length ? 'record' : 'new'
  )
  poll()
}
