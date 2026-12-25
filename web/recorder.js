export function recorder(env) {
  const {
    $,
    on,
    el,
    add,
    t,
    api,
    ctx,
    btn,
    ask,
    notice,
    fail,
    duration,
    visit,
    loadConfig,
    updateSettings,
    options,
    stage,
  } = env
  let rid = null,
    stream,
    ac,
    node,
    source,
    pending = Promise.resolve(),
    counter = 0,
    broken = false,
    paused = false,
    drained,
    finishing = false,
    beat
  const id = () => rid
  const stopTracks = () => stream?.getTracks().forEach((track) => track.stop())
  function translate() {
    const first = $('device').options[0]
    if (first) first.text = t('Default microphone', '預設麥克風')
    $('recPause').textContent = paused ? t('Continue', '繼續') : t('Pause', '暫停')
    recovery(ctx.config.recover)
  }
  async function devices(askPermission = false) {
    if (!navigator.mediaDevices) return
    if (askPermission) {
      const preview = await navigator.mediaDevices.getUserMedia({ audio: true })
      preview.getTracks().forEach((track) => track.stop())
    }
    const previous = $('device').value
    const devices = await navigator.mediaDevices.enumerateDevices()
    $('device').replaceChildren(new Option(t('Default microphone', '預設麥克風'), ''))
    devices
      .filter((d) => d.kind === 'audioinput' && d.deviceId && d.deviceId !== 'default')
      .forEach((d, i) =>
        $('device').add(new Option(d.label || t('Microphone ', '麥克風 ') + (i + 1), d.deviceId))
      )
    $('device').value = previous
    if ($('device').selectedIndex < 0) $('device').selectedIndex = 0
  }
  function micError(e) {
    if (e?.name === 'NotAllowedError')
      return Error(
        t(
          'Microphone permission denied. Check browser and system permissions.',
          '未獲麥克風權限。請檢查瀏覽器與系統設定。'
        )
      )
    if (e?.name === 'NotFoundError')
      return Error(t('Connect a microphone and try again.', '請連接麥克風後重試。'))
    return e
  }
  function setBusy(busy) {
    for (const n of ['recStart', 'device', 'listDevices']) $(n).disabled = busy
    $('recStart').hidden = busy
    for (const n of ['recPause', 'recStop', 'recDiscard', 'draftPanel', 'recDot']) $(n).hidden = !busy
    updateSettings()
  }
  async function send(seq, data) {
    if (broken) return
    for (let i = 0; i < 3; i++) {
      try {
        const ack = await api('record/' + rid + '/' + seq, data)
        if (ack.next !== seq + 1) throw Error(t('Unexpected audio order.', '錄音封包次序錯誤。'))
        return
      } catch (e) {
        if (i === 2) {
          lost(e)
          return
        }
        await new Promise((r) => setTimeout(r, 200 * (i + 1)))
      }
    }
  }
  function lost(e) {
    if (!rid || broken) return
    broken = true
    stopTracks()
    fail(
      t('Capture interrupted. Only acknowledged audio is available. ', '錄音中斷，只能保留已確認的音訊。') +
        (e?.message || '')
    )
    $('recPause').disabled = true
    $('captureState').textContent = t('Interrupted', '已中斷')
  }
  async function start() {
    if (rid || finishing || ctx.requestingMic) return
    ctx.requestingMic = true
    $('recStart').disabled = true
    try {
      if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode)
        throw Error(t('Open this app in a current desktop browser.', '請使用新版桌面瀏覽器開啟。'))
      const data = options(),
        dev = $('device').value
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          deviceId: dev ? { exact: dev } : undefined,
          channelCount: 1,
          autoGainControl: false,
          echoCancellation: false,
          noiseSuppression: false,
        },
        video: false,
      })
      ac = new AudioContext()
      await ac.resume()
      await ac.audioWorklet.addModule('/workspace/pcm.js')
      source = ac.createMediaStreamSource(stream)
      node = new AudioWorkletNode(ac, 'local-pcm', {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        channelCount: 1,
        channelCountMode: 'explicit',
      })
      const silence = ac.createGain()
      silence.gain.value = 0
      node.connect(silence).connect(ac.destination)
      counter = 0
      broken = false
      paused = false
      pending = Promise.resolve()
      rid = (await api('record', { action: 'start', options: data, rate: ac.sampleRate })).id
      $('timer').textContent = '00:00:00'
      $('liveDraft').textContent = ''
      $('recPause').disabled = false
      node.port.onmessage = (e) => {
        if (e.data.drained) {
          drained?.()
          return
        }
        if (!rid || broken) return
        $('meter').value = Math.min(1, e.data.peak * 2)
        const seq = counter++
        pending = pending.then(() => send(seq, e.data.pcm))
      }
      stream.getAudioTracks()[0].onended = () => lost()
      node.onprocessorerror = () => lost()
      source.connect(node)
      node.port.postMessage('record')
      setBusy(true)
      translate()
      beat = setInterval(() => api('record', { action: 'heartbeat', id: rid, paused }).catch(() => {}), 5000)
      await devices()
    } catch (e) {
      if (!rid) {
        stopTracks()
        await ac?.close().catch(() => {})
        $('recStart').disabled = false
      }
      throw micError(e)
    } finally {
      ctx.requestingMic = false
      updateSettings()
    }
  }
  async function drain() {
    if (!broken && node) {
      await new Promise((resolve) => {
        const timeout = setTimeout(() => {
          broken = true
          resolve()
        }, 1500)
        drained = () => {
          clearTimeout(timeout)
          resolve()
        }
        node.port.postMessage('pause')
      })
    }
    await pending
  }
  async function suspend() {
    if (!rid) return
    clearInterval(beat)
    await drain()
    stopTracks()
    await ac?.close().catch(() => {})
    node = null
    source = null
  }
  async function finish(discard) {
    if (!rid || finishing) return
    if (
      discard &&
      !(await ask(
        t('Discard recording?', '捨棄錄音？'),
        t('All captured audio will be removed.', '將刪除這次錄音的所有音訊。'),
        t('Discard', '捨棄'),
        null,
        true
      ))
    )
      return
    finishing = true
    for (const k of ['recPause', 'recStop', 'recDiscard']) $(k).disabled = true
    try {
      await suspend()
      const response = await api('record', { action: discard ? 'discard' : 'finish', id: rid, gaps: broken })
      if (response.id) ctx.follow = response.id
      if (broken && !discard)
        notice(t('Some audio may be missing. Review before sharing.', '錄音可能不完整，分享前請先核對。'))
      if (!discard) {
        rid = null
        await visit('queue')
      }
    } finally {
      rid = null
      finishing = false
      paused = false
      $('meter').value = 0
      $('captureState').textContent = ''
      for (const k of ['recPause', 'recStop', 'recDiscard']) $(k).disabled = false
      setBusy(false)
      await loadConfig()
    }
  }
  function status(s) {
    if (!rid) return
    const d = s.recording
    if (d?.id !== rid) return
    $('timer').textContent = duration(d.duration)
    if (!broken) $('captureState').textContent = paused ? t('Paused', '暫停中') : t('Recording', '錄音中')
    const ready = s.model.state === 'ready'
    $('delay').textContent = ready
      ? t('Draft delay ', '草稿延遲 ') + d.delay.toFixed(1) + ' s'
      : stage(s.model.state)
    const draft =
      d.draft ||
      (s.model.state === 'failed'
        ? t('Draft unavailable. Audio is still being recorded.', '未能提供草稿，仍在錄音。')
        : t('Listening for speech…', '正在聆聽…'))
    if ($('liveDraft').textContent !== draft) {
      $('liveDraft').textContent = draft
      $('liveDraft').scrollTop = $('liveDraft').scrollHeight
    }
  }
  function recovery(list) {
    const container = $('recover')
    container.replaceChildren()
    for (const item of list) {
      const recover = async (discard) => {
        if (
          discard &&
          !(await ask(
            t('Discard recovered audio?', '捨棄已復原錄音？'),
            duration(item.seconds),
            t('Discard', '捨棄'),
            null,
            true
          ))
        )
          return
        const r = await api('record', { action: discard ? 'discard' : 'finish', id: item.id, gaps: true })
        await loadConfig()
        if (r.id) {
          ctx.follow = r.id
          await visit('queue')
        }
      }
      const text = t('Interrupted recording. The end may be missing.', '中斷的錄音，末段可能不完整。')
      const row = add(
        el('div', 'item'),
        add(
          el('div', 'space'),
          el('strong', '', text),
          el(
            'small',
            '',
            new Date(item.created * 1000).toLocaleString(ctx.locale) + ' · ' + duration(item.seconds)
          )
        )
      )
      if (item.seconds > 0) row.append(btn(t('Recover and transcribe', '復原並轉寫'), () => recover(false)))
      row.append(btn(t('Discard', '捨棄'), () => recover(true), 'quiet danger'))
      container.append(row)
    }
  }
  on('recStart', start)
  on('recStop', () => finish(false))
  on('recDiscard', () => finish(true))
  on('recPause', async () => {
    paused = !paused
    if (paused) {
      await drain()
      $('meter').value = 0
    } else node.port.postMessage('record')
    translate()
    await api('record', { action: 'heartbeat', id: rid, paused })
  })
  on('listDevices', async () => {
    try {
      await devices(true)
    } catch (e) {
      throw micError(e)
    }
  })
  window.addEventListener('beforeunload', (e) => {
    if (rid && !ctx.closed) {
      e.preventDefault()
      e.returnValue = ''
    }
  })
  window.addEventListener('pagehide', () => {
    clearInterval(beat)
    if (rid) stopTracks()
  })
  devices().catch(() => {})
  return { id, status, suspend, translate, recovery }
}
