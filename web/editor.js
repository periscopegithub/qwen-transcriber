export function editor(env) {
  const {
    $,
    root,
    all,
    el,
    add,
    t,
    api,
    upload,
    ctx,
    btn,
    check,
    ask,
    modal,
    close,
    icon,
    opt,
    on,
    fail,
    notice,
    duration,
    stage,
    pref,
    langName,
  } = env
  const audio = $('audio'),
    wave = $('wave'),
    timeKeys = ['begin', 'end']
  const pageSize = 50,
    tab = crypto.randomUUID()
  let p,
    rows = [],
    names = {},
    plain = '',
    index = 0,
    base = '',
    undo = [],
    redo = [],
    lastEdit = null,
    typing = 0,
    dirty = false,
    locked = false
  let saving = false,
    checkingStatus = false
  let draftTimer,
    peaks = [],
    zoom = 1,
    playUntil = null,
    drag = null,
    active = -1,
    highlight = -1,
    frame = 0,
    view = [0, 1],
    matches = [],
    hit = -1
  const round = (v) => Math.round(v * 1000) / 1000
  const clock = (v) => duration(round(v)) + '.' + String(Math.round(v * 1000) % 1000).padStart(3, '0')
  const id = (prefix) => prefix + '_' + crypto.randomUUID().replaceAll('-', '')
  const parse = (v) => {
    const f = v.trim().split(':')
    if (f.length === 1 && /^\d+(\.\d+)?$/.test(f[0])) return round(Number(f[0]))
    if (
      f.length !== 3 ||
      (!f.every((x) => /^\d+$/.test(x)) &&
        !(/^\d+$/.test(f[0]) && /^\d+$/.test(f[1]) && /^\d+(\.\d+)?$/.test(f[2]))) ||
      +f[1] >= 60 ||
      +f[2] >= 60
    )
      return NaN
    return round(+f[0] * 3600 + +f[1] * 60 + +f[2])
  }
  function problem(i) {
    const r = rows[i]
    if (!r) return ''
    if (
      !Number.isFinite(r.start) ||
      !Number.isFinite(r.end) ||
      r.start < 0 ||
      r.end <= r.start ||
      r.end > p.duration_seconds + 0.000001
    )
      return t('Use start < end, within the recording.', '開始時間須早於結束時間，並在錄音範圍內。')
    if (r.end - r.start > 180.000001)
      return t('Keep each section within 180 seconds.', '每段不可超過 180 秒。')
    if ((i && r.start < rows[i - 1].end) || (i < rows.length - 1 && r.end > rows[i + 1].start))
      return t('Section overlaps the adjacent section.', '時間與相鄰段落重疊。')
    return ''
  }
  function serialize() {
    return JSON.stringify({ rows, names, plain })
  }
  function restore(value) {
    const x = JSON.parse(value)
    rows = x.rows
    names = x.names
    plain = x.plain
    index = Math.min(index, Math.max(0, rows.length - 1))
    render()
    changed()
  }
  function remember(key) {
    const now = Date.now()
    if (!key || key !== lastEdit || now - typing > 800) {
      undo.push(serialize())
      if (undo.length > 60) undo.shift()
    }
    redo = []
    lastEdit = key
    typing = now
  }
  function action(fn) {
    remember(null)
    fn()
    render()
    changed()
  }
  function rewind(back) {
    const from = back ? undo : redo,
      to = back ? redo : undo
    if (locked || !from.length) return
    to.push(serialize())
    lastEdit = null
    restore(from.pop())
  }
  function draftKey(pid) {
    return 'qt2.draft.' + pid + '.'
  }
  function clearDraft(pid, own = false) {
    for (const k of Object.keys(localStorage))
      if (k.startsWith(draftKey(pid)) && (!own || k.endsWith(tab))) localStorage.removeItem(k)
  }
  function persist() {
    clearTimeout(draftTimer)
    if (!p || !dirty || !$('drafts').checked) return
    try {
      localStorage.setItem(
        draftKey(p.project_id) + tab,
        JSON.stringify({ revision: p.revision, time: Date.now(), data: serialize() })
      )
    } catch {
      fail(t('Could not retain a recovery draft. Save your edits.', '未能儲存復原草稿，請儲存修改。'))
    }
  }
  async function recover() {
    if (!$('drafts').checked) return
    const drafts = Object.keys(localStorage)
      .filter((k) => k.startsWith(draftKey(p.project_id)))
      .map((k) => ({ ...JSON.parse(localStorage.getItem(k)), key: k }))
      .filter((x) => x.revision === p.revision && x.data !== base)
      .sort((a, b) => b.time - a.time)
    if (drafts.length) {
      const d = drafts[0]
      if (
        await ask(
          t('Recover unsaved edits?', '復原未儲存的修改？'),
          new Date(d.time).toLocaleString(ctx.locale),
          t('Recover', '復原')
        )
      ) {
        remember()
        restore(d.data)
        persist()
        if (!d.key.endsWith(tab)) localStorage.removeItem(d.key)
      }
    }
  }
  function updateButtons() {
    $('undo').disabled = locked || !undo.length
    $('redo').disabled = locked || !redo.length
    $('save').disabled = locked || !dirty
    $('export').disabled = locked
    $('realign').disabled =
      locked ||
      !p.media ||
      !rows.some((r) => ctx.config.languages.slice(0, 11).includes(r.language)) ||
      !(dirty || p.needs_realign.length || p.alignment_status === 'approximate')
    for (const k of [
      'begin',
      'end',
      'speaker',
      'words',
      'plain',
      'speakers',
      'history',
      'suggest',
      'replaceAll',
      'replaceOne',
    ])
      $(k).disabled = locked
    $('speakers').disabled = locked || !rows.length
    $('history').disabled = locked || !p.history.length
    $('split').disabled = locked || !rows.length
    $('merge').disabled = locked || index >= rows.length - 1
    for (const k of ['setStart', 'setEnd']) $(k).disabled = locked || !p.media
    $('preview').disabled = !p.media
    $('rowProblem').textContent = problem(index)
    const status = saving
      ? t('Saving edits…', '正在儲存修改…')
      : locked
        ? t('Updating timestamps…', '正在更新時間…')
        : dirty
          ? t('Unsaved edits', '修改未儲存')
          : stage(p.alignment_status)
    const model = p.models?.[0]?.split('/').pop() || ''
    $('projectInfo').textContent = [
      model,
      (p.languages || []).map(langName).join(', '),
      duration(p.duration_seconds),
      t('Revision ', '版本 ') + p.revision,
      status,
    ]
      .filter(Boolean)
      .join(' · ')
    const messages = []
    if (p.capture_interrupted)
      messages.push(t('Recording was interrupted. Check the end.', '錄音曾中斷，請檢查結尾。'))
    if (p.alignment_status === 'approximate') {
      const unsupported = [
        ...new Set(
          rows
            .filter((r) => !ctx.config.languages.slice(0, 11).includes(r.language))
            .map((r) => r.language || 'Unknown')
        ),
      ]
      if (unsupported.length) {
        const langs = unsupported.map(langName).join(', ')
        messages.push(
          t(
            'The aligner does not support ' +
              langs +
              '. The text is saved with approximate times. If detection was incorrect, start a new transcription and choose the spoken language.',
            '對齊模型不支援以下語言 ' +
              langs +
              '。已保留文字與約略時間。如偵測有誤，請指定錄音語言後重新轉寫。'
          )
        )
      } else
        messages.push(
          t(
            'Some times are approximate. Install or verify the word aligner in Models, then update word timestamps to enable subtitles.',
            '部分時間為約數。請在「模型」安裝或驗證對齊模型，再更新字詞時間以匯出字幕。'
          )
        )
    } else if (p.needs_realign.length)
      messages.push(
        t(
          'Saved edits are current. Update timestamps to restore word-level timing.',
          '已儲存修改。請更新字詞時間以恢復字詞同步。'
        )
      )
    $('timingNote').textContent = messages.join(' ')
    $('timingNote').hidden = !messages.length
  }
  function changed() {
    dirty = serialize() !== base
    if (!dirty) clearDraft(p.project_id, true)
    clearTimeout(draftTimer)
    draftTimer = setTimeout(persist, 350)
    updateButtons()
    draw()
    if (!$('searchBox').hidden) search(false)
    if (dirty) $('wordLine').hidden = true
  }
  function displaySpeaker(key) {
    const value = names[key]
    if (value !== key || ctx.locale === 'en') return value
    return key === 'Unlabeled' ? '未標註' : key.replace(/^Speaker (\d+)$/, '講者 $1')
  }
  function rowLabel(r) {
    return (r.timing === 'approximate' ? '≈ ' : '') + duration(r.start)
  }
  function table() {
    const page = Math.floor(index / pageSize),
      start = page * pageSize
    const list = $('rows')
    $('pageNum').textContent = page + 1 + ' / ' + Math.max(1, Math.ceil(rows.length / pageSize))
    $('prev').disabled = !page
    $('next').disabled = start + pageSize >= rows.length
    list.replaceChildren()
    rows.slice(start, start + pageSize).forEach((r, j) => {
      const i = start + j
      const title = add(
        el('span'),
        el('span', 'rowName', displaySpeaker(r.speaker)),
        el('span', 'rowTime', rowLabel(r))
      )
      const b = btn('', () => select(i, true))
      b.dataset.n = i
      b.classList.toggle('active', i === index)
      b.classList.toggle('playing', i === active)
      b.setAttribute('aria-pressed', String(i === index))
      b.append(title, el('span', 'rowCopy', r.text || '—'))
      list.append(b)
    })
  }
  function detail() {
    const r = rows[index]
    $('suggestions').replaceChildren()
    if (!r) {
      $('plain').value = plain
      return
    }
    $('rowTitle').textContent = t('Section ', '段落 ') + (index + 1)
    $('begin').value = clock(r.start)
    $('end').value = clock(r.end)
    $('speaker').replaceChildren()
    for (const key of Object.keys(names)) opt($('speaker'), key, displaySpeaker(key))
    $('speaker').value = r.speaker
    $('words').value = r.text
    $('words').setSelectionRange(0, 0)
  }
  function render() {
    $('plainEditor').hidden = !!rows.length
    root.querySelector('.reviewGrid').hidden = !rows.length
    table()
    detail()
    updateButtons()
    draw()
  }
  function checkTime() {
    const r = rows[index]
    if (!r) return true
    const [a, b] = timeKeys.map((k) => parse($(k).value))
    if (!Number.isFinite(a) || !Number.isFinite(b)) {
      $('rowProblem').textContent = t('Use seconds or HH:MM:SS.mmm.', '請輸入秒數或 HH:MM:SS.mmm。')
      return false
    }
    if (a !== r.start || b !== r.end) {
      remember('times' + r.id)
      r.start = a
      r.end = b
      changed()
      table()
    }
    return !problem(index)
  }
  function select(i, seek = false) {
    if (i < 0 || i >= rows.length || !checkTime()) return false
    lastEdit = null
    index = i
    playUntil = null
    if (seek && p.media) audio.currentTime = rows[i].start
    render()
    const b = $('rows').querySelector('.active')
    if (b) {
      const rect = b.getBoundingClientRect(),
        box = $('rows').getBoundingClientRect()
      if (rect.top < box.top || rect.bottom > box.bottom) $('rows').scrollTop += rect.top - box.top - 10
    }
    return true
  }
  function bind(data) {
    p = data
    rows = structuredClone(data.segments || [])
    names = { ...data.speaker_names }
    plain = rows.length ? '' : data.text
    index = Math.min(index, Math.max(0, rows.length - 1))
    dirty = false
    locked = saving || ['realigning', 'queued', 'running'].includes(data.status)
    undo = []
    redo = []
    base = serialize()
    lastEdit = null
    $('projectTitle').textContent = data.name
    $('player').hidden = !p.media
    $('noMedia').hidden = p.media
    $('relinkButton').hidden = !p.can_relink
    $('wordLine').hidden = true
    active = highlight = -1
    render()
    translate()
  }
  async function open(data) {
    index = 0
    peaks = []
    zoom = 1
    active = -1
    playUntil = null
    const savedTerms = data.options?.glossary || ''
    $('termChoice').hidden = !savedTerms || savedTerms === ctx.config.glossary
    $('reviewTerms').value = $('termChoice').hidden ? 'local' : 'saved'
    $('searchBox').hidden = true
    $('needle').value = ''
    $('replacement').value = ''
    audio.pause()
    audio.removeAttribute('src')
    audio.load()
    if (data.media) audio.src = '/api/audio/' + data.project_id
    bind(data)
    if (data.media) {
      const pid = data.project_id
      api('peaks/' + pid)
        .then((values) => {
          if (p?.project_id === pid) {
            peaks = values
            draw()
          }
        })
        .catch(fail)
    }
    await recover()
  }
  async function leave() {
    if (saving) {
      notice(t('Saving your changes…', '正在儲存修改…'))
      return false
    }
    if (p && dirty) {
      const msg = $('drafts').checked
        ? t('Your recovery draft will stay in this browser.', '復原草稿將保留在此瀏覽器。')
        : t('Your unsaved edits will be discarded.', '未儲存的修改會被捨棄。')
      if (!(await ask(t('Leave without saving?', '不儲存便離開？'), msg, t('Leave', '離開')))) return false
      persist()
    }
    audio.pause()
    p = null
    return true
  }
  function translate() {
    if (!p) return
    $('needle').placeholder = t('Find text', '搜尋文字')
    $('replacement').placeholder = t('Replace with', '取代為')
    $('rowTitle').textContent = t('Section ', '段落 ') + (index + 1)
    if (rows.length) {
      for (const option of $('speaker').options) option.text = displaySpeaker(option.value)
      table()
    }
    playButton()
    if (!$('searchBox').hidden) search(false)
    updateButtons()
    draw()
  }
  const post = (action, body = {}) =>
    api('project/' + p.project_id, { action, revision: p.revision, ...body })
  async function save(realign = false) {
    if (locked) return false
    if (!checkTime()) throw Error($('rowProblem').textContent)
    const invalid = rows.findIndex((r, i) => problem(i))
    if (invalid >= 0) throw Error(t('Section ', '段落 ') + (invalid + 1) + ' · ' + problem(invalid))
    saving = locked = true
    updateButtons()
    try {
      const data = await post('save', { segments: rows, names, plain })
      clearDraft(p.project_id, true)
      bind(data)
      if (realign) {
        const result = await post('realign', { segments: rows, names, plain })
        locked = result.started
        if (!locked) notice(t('No changed sections require alignment.', '沒有需要對齊的已修改段落。'))
        else notice(t('Updating word timestamps. Open Queue to stop.', '正在更新字詞時間，可在佇列停止。'))
      } else {
        locked = false
        notice(t('Edits saved.', '修改已儲存。'))
      }
      return true
    } catch (e) {
      locked = false
      persist()
      throw e
    } finally {
      saving = false
      updateButtons()
    }
  }
  async function status(s) {
    if (!p || !locked || saving || checkingStatus || s.active?.project_id === p.project_id) return
    checkingStatus = true
    try {
      const doc = await api('project/' + p.project_id)
      if (!p || doc.project_id !== p.project_id || !locked || saving) return
      bind(doc)
      if (!locked && doc.status === 'completed') notice(t('Word timestamps updated.', '字詞時間已更新。'))
      if (!locked && doc.status === 'cancelled')
        notice(t('Stopped. Saved corrections are intact.', '已停止，已儲存的修改仍然保留。'))
    } finally {
      checkingStatus = false
    }
  }
  on('save', () => save())
  on('realign', () => save(true))
  on('undo', () => rewind(true))
  on('redo', () => rewind(false))
  on('prev', () => select(Math.max(0, index - pageSize)))
  on('next', () => select((Math.floor(index / pageSize) + 1) * pageSize))
  on(
    'words',
    () => {
      const r = rows[index]
      remember(r.id)
      r.text = $('words').value
      const cell = $('rows').querySelector('.active .rowCopy')
      if (cell) cell.textContent = r.text || '—'
      $('suggestions').replaceChildren()
      changed()
    },
    'input'
  )
  on(
    'plain',
    () => {
      remember('plain')
      plain = $('plain').value
      changed()
    },
    'input'
  )
  on(
    'speaker',
    () => {
      remember(null)
      rows[index].speaker = $('speaker').value
      table()
      changed()
    },
    'change'
  )
  timeKeys.forEach((k) => on(k, checkTime, 'change'))
  for (const [key, field] of [
    ['setStart', 'start'],
    ['setEnd', 'end'],
  ])
    on(key, () => {
      const r = rows[index],
        before = r[field]
      r[field] = round(audio.currentTime)
      const error = problem(index)
      r[field] = before
      if (error) {
        $('rowProblem').textContent = error
        return
      }
      action(() => {
        r[field] = round(audio.currentTime)
      })
    })
  const parents = (r) => r.parents || [r.id]
  on('split', () => {
    if (!checkTime()) return
    const r = rows[index],
      caret = $('words').selectionStart
    let pos = caret
    const within = p.media && audio.currentTime > r.start && audio.currentTime < r.end
    if (!pos || pos === r.text.length)
      pos = within ? Math.round((r.text.length * (audio.currentTime - r.start)) / (r.end - r.start)) : 0
    if (pos > 0 && /[\uD800-\uDBFF]/.test(r.text[pos - 1])) pos++
    if (!pos || pos >= r.text.length)
      throw Error(
        t(
          'Place the cursor inside the text or move the playhead inside this section.',
          '請將游標放在文字中間，或把播放位置移至段落中間。'
        )
      )
    const boundary = round(within ? audio.currentTime : r.start + ((r.end - r.start) * pos) / r.text.length)
    if (boundary <= r.start || boundary >= r.end)
      throw Error(t('Choose a different split point.', '請選擇其他分割位置。'))
    action(() =>
      rows.splice(
        index,
        1,
        { ...r, id: id('s'), parents: parents(r), end: boundary, text: r.text.slice(0, pos) },
        { ...r, id: id('s'), parents: parents(r), start: boundary, text: r.text.slice(pos) }
      )
    )
  })
  function chooseSpeaker(title, current, fn) {
    const select = el('select')
    select.setAttribute('aria-label', title)
    for (const [k, v] of Object.entries(names)) opt(select, k, v)
    select.value = current
    modal(
      title,
      [select],
      [
        btn(t('Cancel', '取消'), close),
        btn(
          t('Apply', '套用'),
          () => {
            close()
            fn(select.value)
          },
          'primary'
        ),
      ]
    )
  }
  on('merge', () => {
    if (!checkTime()) return
    const a = rows[index],
      b = rows[index + 1]
    if (!b) return
    if (b.end - a.start > 180 || a.language !== b.language)
      throw Error(
        t(
          'Choose adjacent sections in one language within 180 seconds.',
          '僅可合併語言相同、總長不超過 180 秒的相鄰段落。'
        )
      )
    const join = (speaker) =>
      action(() => {
        const space = /[a-z0-9]$/i.test(a.text) && /^[a-z0-9]/i.test(b.text) ? ' ' : ''
        rows.splice(index, 2, {
          ...a,
          id: id('s'),
          parents: [...new Set([...parents(a), ...parents(b)])],
          speaker,
          end: b.end,
          text: a.text + space + b.text,
          timing: [a, b].some((r) => r.timing === 'approximate') ? 'approximate' : 'aligned',
        })
      })
    if (a.speaker === b.speaker) join(a.speaker)
    else chooseSpeaker(t('Speaker for merged section', '合併後的講者'), a.speaker, join)
  })
  on('speakers', () => {
    const draft = { ...names },
      items = rows.map((r) => r.speaker)
    const panel = el('div', 'stack')
    const redraw = () => {
      panel.replaceChildren()
      for (const [key, name] of Object.entries(draft)) {
        const input = el('input', 'space')
        input.value = name
        input.setAttribute('aria-label', t('Speaker name', '講者名稱'))
        input.oninput = () => {
          draft[key] = input.value
        }
        const count = items.filter((k) => k === key).length
        const line = add(el('div', 'tools'), input, el('small', '', count + t(' sections', ' 段')))
        if (count && Object.keys(draft).length > 1) {
          const select = el('select', 'space')
          select.setAttribute('aria-label', t('Merge into', '合併至'))
          opt(select, '', t('Merge into…', '合併至…'))
          for (const [target, label] of Object.entries(draft)) if (target !== key) opt(select, target, label)
          select.onchange = () => {
            if (!select.value) return
            items.forEach((v, i) => {
              if (v === key) items[i] = select.value
            })
            delete draft[key]
            redraw()
          }
          line.append(select)
        } else if (!count)
          line.append(
            btn(
              t('Remove', '移除'),
              () => {
                delete draft[key]
                redraw()
              },
              'quiet'
            )
          )
        panel.append(line)
      }
    }
    redraw()
    modal(
      t('Manage speakers', '管理講者'),
      [panel],
      [
        btn(t('Add speaker', '加入講者'), () => {
          draft[id('spk')] = t('New speaker', '新講者') + ' ' + (Object.keys(draft).length + 1)
          redraw()
        }),
        btn(
          t('Apply changes', '套用修改'),
          () => {
            if (Object.values(draft).some((v) => !v.trim()))
              throw Error(t('Enter every speaker name.', '所有講者名稱均不可留空。'))
            close()
            action(() => {
              names = draft
              rows.forEach((r, i) => (r.speaker = items[i]))
            })
          },
          'primary'
        ),
      ],
      true
    )
  })
  on('reviewTerms', () => $('suggestions').replaceChildren(), 'change')
  on('suggest', async () => {
    const r = rows[index],
      text = r.text,
      source = $('reviewTerms').value
    const suggestions = await api('suggestions', {
      text,
      language: r.language,
      glossary: source === 'saved' ? p.options.glossary : ctx.config.glossary,
    })
    if (!p || locked || r !== rows[index] || text !== r.text || $('reviewTerms').value !== source) return
    const panel = $('suggestions')
    panel.replaceChildren()
    const translated = (node, en, zh) => {
      node.dataset.en = en
      node.dataset.z = zh
      node.textContent = t(en, zh)
      return node
    }
    const reasons = {
      spoken: ['Spoken wording', '口語用詞'],
      spelling: ['Spelling', '字詞'],
      homophone: ['Matching Jyutping', '相同粵拼'],
      pronunciation: ['Similar pronunciation', '近似讀音'],
      glossary: ['Glossary', '詞彙表'],
    }
    if (!suggestions.length)
      panel.append(translated(el('small'), 'No suggestions for this section.', '此段落沒有建議。'))
    for (const s of suggestions) {
      const card = add(
        el('div', 'stack'),
        el('strong', '', s.before + ' → ' + s.after),
        translated(el('small'), ...reasons[s.reason])
      )
      if (s.jyutping)
        card.append(
          el(
            'small',
            '',
            s.jyutping === s.preferred_jyutping ? s.jyutping : s.jyutping + ' → ' + s.preferred_jyutping
          )
        )
      const yes = btn('', () => {
        if (locked || r !== rows[index] || r.text !== text) return
        const chars = Array.from(text)
        chars.splice(s.index, Array.from(s.before).length, s.after)
        action(() => {
          r.text = chars.join('')
        })
      })
      const play = translated(btn('', preview, 'quiet'), 'Listen', '試聽')
      play.disabled = !p.media
      card.append(
        add(
          el('div', 'tools'),
          play,
          translated(yes, 'Accept', '接受'),
          translated(
            btn('', () => card.remove(), 'quiet'),
            'Reject',
            '略過'
          )
        )
      )
      panel.append(card)
    }
  })
  on('info', () => {
    const options = p.options || {},
      info = p.provenance || {},
      models = p.models || []
    const grouped = el('div', 'stack')
    const row = (label, value) => add(el('div'), el('small', '', label), el('strong', '', value || '—'))
    const detected = (p.languages || []).map(langName).join(', ')
    grouped.append(
      row(t('Recognition model', '辨識模型'), info.model || models[0]),
      row(t('Model revision', '模型版本'), info.revision),
      row(
        t('Engine and precision', '引擎和精度'),
        [info.backend, info.quantization].filter(Boolean).join(' · ')
      ),
      row(t('Spoken language', '錄音語言'), langName(options.language)),
      row(t('Recognized languages', '辨識語言'), detected),
      row(
        t('Speaker separation', '區分講者'),
        options.separate_speakers
          ? String(options.speakers || t('Auto-detect', '自動偵測'))
          : t('Off', '關閉')
      ),
      row(t('Other models used', '其他使用的模型'), models.slice(1).join(' · '))
    )
    if (options.context)
      grouped.append(
        el('small', '', t('Recognition hints', '辨識提示')),
        el('div', 'textBlock', options.context)
      )
    if (options.glossary)
      grouped.append(
        el('small', '', t('Saved glossary', '已儲存詞彙表')),
        el('div', 'textBlock', options.glossary)
      )
    const actions = [
      btn(t('Copy text', '複製文字'), async () => {
        await navigator.clipboard.writeText(
          dirty ? (rows.length ? rows.map((r) => r.text).join('\n') : plain) : p.text
        )
        close()
        notice(t('Transcript copied.', '已複製逐字稿。'))
      }),
    ]
    if (p.media && !locked)
      actions.push(
        btn(
          t('Transcribe again', '重新轉寫'),
          async () => {
            const { project_id, revision } = p
            close()
            // Let the details dialog close before an unsaved-changes confirmation.
            await new Promise((resolve) => requestAnimationFrame(resolve))
            await env.reuse(project_id, revision)
          },
          'primary'
        )
      )
    modal(t('Project details', '專案詳情'), [grouped], actions)
  })
  on('original', () => {
    const panel = el('div', 'two')
    for (const [title, txt] of [
      [t('Original recognition', '原始辨識'), p.raw_text],
      [t('After script conversion', '字體轉換後'), p.normalized_text],
    ])
      panel.append(add(el('div', 'stack'), el('strong', '', title), el('div', 'textBlock', txt || '—')))
    const text = dirty ? (rows.length ? rows.map((r) => r.text).join('\n') : plain) : p.text
    modal(
      t('Compare wording', '對照文字'),
      [panel, el('strong', '', t('Current transcript', '目前逐字稿')), el('div', 'textBlock', text)],
      [
        btn(t('Copy original', '複製原文'), () => navigator.clipboard.writeText(p.raw_text)),
        btn(t('Copy current', '複製目前文字'), () => navigator.clipboard.writeText(text)),
      ],
      true
    )
  })
  on('history', () => {
    const s = el('select')
    s.setAttribute('aria-label', t('Saved revision', '已儲存版本'))
    p.history.forEach((n) => opt(s, n, t('Revision ', '版本 ') + n))
    modal(
      t('Restore revision', '還原修訂版本'),
      [
        s,
        el(
          'p',
          '',
          t(
            'Restore as a new revision. Unsaved changes will be discarded.',
            '會建立新版本，尚未儲存的修改將被捨棄。'
          )
        ),
      ],
      [
        btn(t('Cancel', '取消'), close),
        btn(
          t('Restore', '還原'),
          async () => {
            const data = await post('restore', { previous: +s.value })
            clearDraft(p.project_id, true)
            close()
            bind(data)
          },
          'primary'
        ),
      ]
    )
  })
  on('relinkButton', () => $('relink').click())
  on(
    'relink',
    async () => {
      const file = $('relink').files[0]
      if (!file) return
      $('relink').value = ''
      if (dirty) throw Error(t('Save edits before relinking.', '連結錄音前請先儲存修改。'))
      await upload(file, 'relink', { pid: p.project_id, revision: p.revision })
      await open(await api('project/' + p.project_id))
      notice(t('Audio linked.', '已連結錄音。'))
    },
    'change'
  )
  const texts = () => (rows.length ? rows.map((r) => r.text) : [plain])
  function search(reset = true) {
    const value = $('needle').value
    matches = []
    if (value)
      texts().forEach((text, i) => {
        let start = 0,
          pos
        while ((pos = text.indexOf(value, start)) >= 0) {
          matches.push([i, pos])
          start = pos + value.length
        }
      })
    if (reset) hit = -1
    $('matches').textContent = matches.length + t(' matches', ' 項相符')
  }
  function next() {
    if (!matches.length) return
    hit = (hit + 1) % matches.length
    const [i, at] = matches[hit]
    if (rows.length && !select(i, true)) return
    const field = rows.length ? $('words') : $('plain')
    field.focus()
    field.setSelectionRange(at, at + $('needle').value.length)
    $('matches').textContent = hit + 1 + ' / ' + matches.length
  }
  on('find', () => {
    $('searchBox').hidden = !$('searchBox').hidden
    if (!$('searchBox').hidden) {
      search()
      $('needle').focus()
    }
  })
  on('needle', () => search(), 'input')
  on('nextMatch', next)
  on('replaceOne', () => {
    if (!matches.length) return
    if (hit < 0) next()
    if (!matches[hit]) return
    const [i, at] = matches[hit],
      orig = texts()[i]
    const value = orig.slice(0, at) + $('replacement').value + orig.slice(at + $('needle').value.length)
    action(() => {
      if (rows.length) rows[i].text = value
      else plain = value
    })
    search()
  })
  on('replaceAll', async () => {
    const n = matches.length,
      query = $('needle').value,
      repl = $('replacement').value
    if (
      !n ||
      !(await ask(
        t('Replace all ' + n + ' matches?', '取代全部 ' + n + ' 項？'),
        query + ' → ' + repl,
        t('Replace', '取代')
      ))
    )
      return
    action(() => {
      const replace = (v) => v.split(query).join(repl)
      if (rows.length) rows.forEach((r) => (r.text = replace(r.text)))
      else plain = replace(plain)
    })
    search()
  })
  on('export', async () => {
    const valid = checkTime() && !rows.some((r, i) => problem(i))
    const file = el('input'),
      title = el('input'),
      locale = el('select')
    file.value = title.value = p.name
    opt(locale, 'en', 'English')
    opt(locale, 'zh-Hant', '繁體中文')
    locale.value = ctx.locale
    const label = (title, field) => add(el('label'), el('span', '', title), field)
    const formats = {},
      fields = el('div', 'gridOptions')
    for (const [key, name] of Object.entries({
      txt: t('Plain text', '純文字') + ' · TXT',
      speakers: t('Speakers', '講者') + ' · TXT',
      docx: 'Word · DOCX',
      pdf: 'PDF',
      xlsx: 'Excel · XLSX',
      srt: 'SRT',
      vtt: 'WebVTT',
      json: 'JSON',
      qwenproj: t('Portable project', '可攜式專案'),
    })) {
      const [box, c] = check(name, key === 'docx')
      formats[key] = c
      if (['srt', 'vtt'].includes(key) && (!rows.length || rows.some((r) => r.timing === 'approximate')))
        c.disabled = true
      fields.append(box)
    }
    const [showSpeaker, speakers] = check(t('Speaker names', '講者名稱'), true)
    const [showTime, times] = check(t('Timestamps', '時間標記'), true)
    const [showAudio, media] = check(t('Include audio in project', '專案包含音訊'))
    const [showHints, hints] = check(t('Include hints in project / JSON', '專案或 JSON 包含提示'))
    const [showGloss, glossary] = check(t('Include glossary in project / JSON', '專案或 JSON 包含詞彙表'))
    function refresh() {
      media.disabled = !p.media || !formats.qwenproj.checked
      hints.disabled = glossary.disabled = !(formats.qwenproj.checked || formats.json.checked)
      speakers.disabled = times.disabled = !rows.length
    }
    fields.onchange = refresh
    refresh()
    const saved = el('select')
    opt(saved, 'save', t('Save edits and export', '儲存修改並匯出'))
    opt(saved, 'last', t('Export last saved revision', '匯出上次儲存的版本'))
    const lines = [
      add(
        el('div', 'two'),
        label(t('Document title', '文件標題'), title),
        label(t('Filename', '檔案名稱'), file)
      ),
      label(t('Heading language', '標題語言'), locale),
      fields,
      add(el('div', 'gridOptions'), showSpeaker, showTime),
      el('hr'),
      showAudio,
      showHints,
      showGloss,
      el(
        'small',
        '',
        t(
          'Multiple formats download as a ZIP. JSON and portable projects contain speaker names and the original text. Review sensitive content before sharing.',
          '多個格式將以 ZIP 下載。JSON 及可攜式專案包含講者姓名及原始文字，分享前請先核對敏感資料。'
        )
      ),
    ]
    if (!valid) {
      saved.value = 'last'
      saved.disabled = true
      lines.unshift(
        el(
          'p',
          'note',
          t(
            'Invalid edits will stay in the editor. Only the last saved revision can be exported.',
            '時間資料無效。仍會保留修改，只可匯出上次儲存的版本。'
          )
        )
      )
    } else if (dirty) lines.unshift(label(t('Unsaved edits', '未儲存的修改'), saved))
    const buttonRow = [btn(t('Cancel', '取消'), close)]
    const download = btn(t('Download', '下載'), () => create(false), 'primary')
    if ('showSaveFilePicker' in window) buttonRow.push(btn(t('Save as…', '另存新檔…'), () => create(true)))
    buttonRow.push(download)
    async function create(choosePath) {
      const chosen = Object.keys(formats).filter((k) => formats[k].checked)
      if (!chosen.length) throw Error(t('Choose a format.', '請選擇格式。'))
      let handle
      if (choosePath) {
        const ext = chosen.length > 1 ? 'zip' : chosen[0] === 'speakers' ? 'txt' : chosen[0]
        const stem = (file.value || p.name).replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').slice(0, 80)
        try {
          handle = await window.showSaveFilePicker({ suggestedName: stem + '.' + ext })
        } catch (e) {
          if (e.name === 'AbortError') return
          throw e
        }
      }
      const controls = all('#modal input,#modal select,#modal button')
      const old = controls.map((n) => n.disabled)
      controls.forEach((n) => (n.disabled = true))
      const prevent = (e) => e.preventDefault()
      $('modal').addEventListener('cancel', prevent)
      $('modalError').textContent = ''
      download.textContent = t('Preparing…', '準備中…')
      try {
        if (dirty && saved.value === 'save') await save()
        const out = await post('export', {
          title: title.value,
          filename: file.value,
          locale: locale.value,
          formats: chosen,
          speakers: speakers.checked,
          times: times.checked,
          audio: media.checked && chosen.includes('qwenproj') && p.media,
          hints: hints.checked,
          glossary: glossary.checked,
        })
        if (handle) {
          const response = await fetch(out.url)
          if (!response.ok)
            throw Error(t('Export unavailable. Download again.', '找不到匯出檔案，請重新下載。'))
          await response.body.pipeTo(await handle.createWritable())
        } else {
          const a = el('a')
          a.download = out.filename
          a.href = out.url
          $('actions').append(a)
          a.click()
          a.remove()
        }
        close()
        notice(t('Export ready · ', '已匯出 · ') + (handle?.name || out.filename))
      } finally {
        controls.forEach((n, i) => (n.disabled = old[i]))
        $('modal').removeEventListener('cancel', prevent)
        download.textContent = t('Download', '下載')
      }
    }
    modal(t('Export transcript', '匯出逐字稿'), lines, buttonRow)
  })
  function draw() {
    if (ctx.closed || !p?.media || ctx.page !== 'review') return
    const rect = wave.getBoundingClientRect(),
      width = Math.round(rect.width),
      height = rect.height
    if (!width || !height) return
    const scale = window.devicePixelRatio || 1
    if (wave.width !== Math.round(width * scale) || wave.height !== Math.round(height * scale)) {
      wave.width = Math.round(width * scale)
      wave.height = Math.round(height * scale)
    }
    const g = wave.getContext('2d'),
      css = getComputedStyle(wave)
    g.setTransform(scale, 0, 0, scale, 0, 0)
    g.clearRect(0, 0, width, height)
    const color = (name) => css.getPropertyValue('--' + name).trim()
    const tme = audio.currentTime || 0,
      total = Math.max(p.duration_seconds, 0.001),
      span = total / zoom
    const r = rows[index]
    let start = Math.max(0, Math.min(tme - span * 0.42, total - span))
    if (drag) start = drag.start
    view = [start, span]
    const x = (s) => ((s - start) * width) / span
    if (r) {
      g.fillStyle = color('wash')
      g.fillRect(x(r.start), 0, x(r.end) - x(r.start), height)
    }
    const caret = x(tme)
    for (let i = 0; i < width; i += 3) {
      const idx = Math.floor(((start + (i * span) / width) * peaks.length) / total)
      const last = Math.min(
        peaks.length,
        Math.max(idx + 1, Math.floor(((start + ((i + 3) * span) / width) * peaks.length) / total))
      )
      let value = 0
      for (let j = idx; j < last; j++) value = Math.max(value, peaks[j] || 0)
      const len = Math.max(2, Math.sqrt(value) * height * 0.87)
      g.fillStyle = i <= caret ? color('blue') : color('muted')
      g.fillRect(i, (height - len) / 2, 1.8, len)
    }
    if (r)
      for (const edge of [r.start, r.end]) {
        const left = x(edge)
        g.fillStyle = color('blue')
        g.fillRect(left, 0, 2, height)
        g.fillRect(left - 3, 0, 8, 12)
        g.fillRect(left - 3, height - 12, 8, 12)
      }
    g.fillStyle = color('ink')
    g.fillRect(caret, 0, 2, height)
    wave.setAttribute('aria-valuemax', total)
    wave.setAttribute('aria-valuenow', tme)
    wave.setAttribute('aria-valuetext', clock(tme))
    $('clock').textContent = duration(tme) + ' / ' + duration(total)
  }
  const clamp = (v) => Math.max(0, Math.min(v, p.duration_seconds))
  function tick() {
    if (!p?.media) return
    let time = audio.currentTime
    const r = rows[index]
    if (playUntil !== null && time >= playUntil) {
      audio.pause()
      playUntil = null
    } else if ($('loop').checked && r && !audio.paused && time >= r.end) {
      audio.currentTime = r.start
      time = r.start
    }
    const locate = (items) => {
      let a = 0,
        b = items.length - 1
      while (a <= b) {
        const i = (a + b) >> 1,
          r = items[i]
        if (time < r.start) b = i - 1
        else if (time >= r.end) a = i + 1
        else return i
      }
      return -1
    }
    const next = locate(rows)
    if (next !== active) {
      $('rows').querySelector('.playing')?.classList.remove('playing')
      active = next
      let b = $('rows').querySelector('[data-n="' + active + '"]')
      if (
        !audio.paused &&
        active >= 0 &&
        active !== index &&
        !dirty &&
        !drag &&
        !$('loop').checked &&
        !['INPUT', 'TEXTAREA', 'SELECT'].includes(root.activeElement?.tagName)
      ) {
        index = active
        if (!b) table()
        b = $('rows').querySelector('[data-n="' + active + '"]')
        const prior = $('rows').querySelector('.active')
        prior?.classList.remove('active')
        prior?.setAttribute('aria-pressed', 'false')
        b?.classList.add('active')
        b?.setAttribute('aria-pressed', 'true')
        detail()
        updateButtons()
        if (b) {
          const area = $('rows'),
            bounds = area.getBoundingClientRect(),
            rect = b.getBoundingClientRect()
          if (rect.bottom > bounds.bottom || rect.top < bounds.top)
            area.scrollTop += rect.top - bounds.top - 20
        }
      }
      b?.classList.add('playing')
    }
    if (!dirty && p.words?.length) {
      const i = locate(p.words)
      if (i !== highlight) {
        highlight = i
        const line = $('wordLine')
        line.hidden = i < 0
        line.replaceChildren()
        if (i >= 0)
          for (let j = Math.max(0, i - 12); j < Math.min(p.words.length, i + 13); j++) {
            line.append(el(j === i ? 'mark' : 'span', '', p.words[j].text), ' ')
          }
      }
    }
    draw()
  }
  function animate() {
    tick()
    if (!audio.paused) frame = requestAnimationFrame(animate)
  }
  function playButton() {
    $('play').replaceChildren(icon(audio.paused ? 'play' : 'pause'))
    $('play').setAttribute('aria-label', audio.paused ? t('Play', '播放') : t('Pause', '暫停'))
  }
  on(
    'audio',
    () => {
      playButton()
      cancelAnimationFrame(frame)
      animate()
    },
    'play'
  )
  on(
    'audio',
    () => {
      playButton()
      cancelAnimationFrame(frame)
      tick()
    },
    'pause'
  )
  on('audio', tick, 'seeked')
  on(
    'audio',
    () => {
      audio.playbackRate = parseFloat($('speed').value)
      draw()
    },
    'loadedmetadata'
  )
  function preview() {
    if (!p.media || !checkTime()) return
    const row = rows[index]
    audio.currentTime = row.start
    playUntil = row.end
    return audio.play()
  }
  function play() {
    if (!p.media) return
    if (!audio.paused) {
      audio.pause()
      return
    }
    const r = rows[index]
    if ($('loop').checked && r && (audio.currentTime < r.start || audio.currentTime >= r.end))
      audio.currentTime = r.start
    return audio.play()
  }
  function skip(dir) {
    if (!p.media) return
    playUntil = null
    audio.currentTime = clamp(audio.currentTime + dir * Number(pref('skip', '5')))
    draw()
  }
  on('play', play)
  on('preview', preview)
  on('rewind', () => skip(-1))
  on('forward', () => skip(1))
  on('zoomIn', () => {
    zoom = Math.min(zoom * 2, Math.max(1, p.duration_seconds / 2))
    draw()
  })
  on('zoomOut', () => {
    zoom = Math.max(1, zoom / 2)
    draw()
  })
  on('speed', () => (audio.playbackRate = parseFloat($('speed').value)), 'change')
  on(
    'loop',
    () => {
      if ($('loop').checked && rows[index]) {
        playUntil = null
        audio.currentTime = rows[index].start
      }
    },
    'change'
  )
  const xOf = (e) => e.clientX - wave.getBoundingClientRect().left
  const timeOf = (e) => clamp(view[0] + (xOf(e) * view[1]) / wave.getBoundingClientRect().width)
  on(
    'wave',
    (e) => {
      if (!checkTime()) return
      const r = rows[index],
        time = timeOf(e),
        threshold = (view[1] * 9) / wave.clientWidth
      let edge = null
      if (r && !locked) {
        const side = Math.abs(time - r.start) <= Math.abs(time - r.end) ? 'start' : 'end'
        if (Math.abs(time - r[side]) < threshold) edge = side
      }
      if (!edge) {
        playUntil = null
        audio.currentTime = time
        tick()
        return
      }
      audio.pause()
      wave.setPointerCapture(e.pointerId)
      drag = { edge, start: view[0], value: r[edge], initialX: e.clientX }
    },
    'pointerdown'
  )
  on(
    'wave',
    (e) => {
      if (!drag) return
      const r = rows[index],
        v = round(timeOf(e))
      r[drag.edge] = v
      $(drag.edge === 'start' ? 'begin' : 'end').value = clock(v)
      $('rowProblem').textContent = problem(index)
      draw()
    },
    'pointermove'
  )
  function endDrag(e) {
    if (!drag) return
    const r = rows[index],
      { edge, value, initialX } = drag,
      current = r[edge]
    drag = null
    r[edge] = value
    if (e.type === 'pointercancel' || Math.abs(initialX - e.clientX) < 2) {
      detail()
      draw()
      return
    }
    action(() => {
      r[edge] = current
    })
  }
  on('wave', endDrag, 'pointerup')
  on('wave', endDrag, 'pointercancel')
  on(
    'wave',
    (e) => {
      if (['ArrowRight', 'ArrowLeft'].includes(e.key)) {
        e.preventDefault()
        skip(e.key === 'ArrowRight' ? 1 : -1)
      }
    },
    'keydown'
  )
  new ResizeObserver(draw).observe(wave)
  root.addEventListener('keydown', (e) => {
    if (ctx.closed || !p || ctx.page !== 'review' || $('modal').open || e.isComposing || e.keyCode === 229)
      return
    if (e.ctrlKey || e.metaKey) {
      const k = e.key.toLowerCase()
      if (k === 's') {
        e.preventDefault()
        save().catch(fail)
      }
      if (k === 'z' && !['INPUT', 'TEXTAREA'].includes(e.target.tagName)) {
        e.preventDefault()
        rewind(!e.shiftKey)
      }
    }
    if (e.altKey && !['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) {
      if (e.code === 'Space') {
        e.preventDefault()
        Promise.resolve(play()).catch(fail)
      }
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault()
        skip(e.key === 'ArrowLeft' ? -1 : 1)
      }
    }
  })
  window.addEventListener('beforeunload', (e) => {
    if (dirty && p && !ctx.closed) {
      persist()
      e.preventDefault()
      e.returnValue = ''
    }
  })
  return { open, leave, clearDraft, persist, draw, status, translate }
}
