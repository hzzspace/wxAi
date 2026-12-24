/* wxAi aiBot 控制台前端（无框架，轮询 + 增量日志） */
(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const enc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  let logSeq = 0;
  let logs = [];
  let levelFilter = 'all';
  let moduleFilter = 'all';
  let searchText = '';
  let modules = new Set();
  let lastStatus = null;
  let previewOn = false;
  let pollTimer = null;
  let toastTimer = null;

  // ------------------------------------------------------------ 工具
  function toast(msg, isErr) {
    const el = $('toast');
    el.textContent = msg;
    el.className = 'toast' + (isErr ? ' err' : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.className = 'toast hidden'; }, 2600);
  }

  async function post(url, body, method = 'POST') {
    const opt = { method, headers: { 'Content-Type': 'application/json' } };
    if (body !== undefined) opt.body = JSON.stringify(body);
    try {
      const r = await fetch(url, opt);
      return await r.json();
    } catch (e) {
      return { code: 1, data: { error: '请求失败：' + e } };
    }
  }

  function openModal(id) { $(id).classList.remove('hidden'); }
  function closeModal(id) { $(id).classList.add('hidden'); }

  // ------------------------------------------------------------ 日志
  function passes(it) {
    if (levelFilter !== 'all' && it.level !== levelFilter) return false;
    if (moduleFilter !== 'all' && it.module !== moduleFilter) return false;
    if (searchText) {
      const s = searchText.toLowerCase();
      if (!((it.text || '').toLowerCase().includes(s) || (it.module || '').toLowerCase().includes(s))) return false;
    }
    return true;
  }

  function lineHtml(it) {
    return `<div class="ln lv-${enc(it.level)}"><span class="t">${enc(it.time)}</span><span class="m">[${enc(it.module)}]</span><span class="x">${enc(it.text)}</span></div>`;
  }

  function renderLogsFull() {
    const term = $('terminal');
    term.innerHTML = logs.filter(passes).map(lineHtml).join('');
    if ($('autoScroll').checked) term.scrollTop = term.scrollHeight;
  }

  function syncModules() {
    const sel = $('moduleFilter');
    let changed = false;
    for (const m of modules) {
      if (![...sel.options].some((o) => o.value === m)) {
        const o = document.createElement('option');
        o.value = m; o.textContent = m;
        sel.appendChild(o);
        changed = true;
      }
    }
    if (changed && moduleFilter !== 'all' && !modules.has(moduleFilter)) {
      moduleFilter = 'all';
      sel.value = 'all';
      renderLogsFull();
    }
  }

  function appendLogs(items) {
    if (!items || !items.length) return;
    const term = $('terminal');
    const stick = $('autoScroll').checked;
    const frag = [];
    for (const it of items) {
      logs.push(it);
      modules.add(it.module);
      if (passes(it)) frag.push(lineHtml(it));
    }
    if (logs.length > 2000) logs = logs.slice(-2000);
    syncModules();
    if (frag.length) {
      term.insertAdjacentHTML('beforeend', frag.join(''));
      while (term.childElementCount > 1600) term.removeChild(term.firstElementChild);
      if (stick) term.scrollTop = term.scrollHeight;
    }
  }

  // ------------------------------------------------------------ 状态渲染
  function pill(cls, text, title) {
    return `<span class="pill ${cls}" title="${enc(title || '')}"><span class="dot"></span>${enc(text)}</span>`;
  }

  function renderPills(st) {
    const out = [];
    const cap = st.capture || {};
    const capOk = !!cap.connected;
    out.push(pill(capOk ? 'ok' : 'err',
      capOk ? `画面 ${cap.width || '?'}×${cap.height || '?'} · ${cap.fps || 0}fps` : '画面未就绪',
      cap.error || `窗口：${cap.title || 'Mirrorfox'}${cap.crop ? ' · 裁剪 ' + cap.crop.join(',') : ''}`));
    const esp = st.esp32 || {};
    if (esp.connected && esp.mounted === false) {
      out.push(pill('warn', `ESP32 ${esp.port || ''} · 蓝牙未连`, 'iPhone 设置→蓝牙 里连接 wxAi HID'));
    } else {
      out.push(pill(esp.connected ? 'ok' : 'err',
        esp.connected ? `ESP32 ${esp.port || ''}${esp.mounted ? ' · BLE✓' : ''}` : 'ESP32 未连接',
        esp.error || ''));
    }
    const kb = (st.keyboard || {}).clients || 0;
    out.push(pill(kb > 0 ? 'ok' : 'warn', kb > 0 ? `键盘 ×${kb}` : '键盘未连', 'wxAi Keyboard 扩展：微信输入框弹出时自动连接'));
    const pt = st.patrol || {};
    let pcls = 'warn', ptxt = '巡检未开始';
    if (pt.running && !pt.paused) { pcls = 'ok'; ptxt = `巡检中 · ${pt.detail || pt.state || ''}`; }
    else if (pt.paused) { pcls = 'warn'; ptxt = '巡检已暂停'; }
    else if (pt.autoPending) { pcls = 'warn'; ptxt = '等待画面/ESP32 就绪…'; }
    out.push(pill(pcls, ptxt, ''));
    const q = (st.queue || {}).summary || {};
    const busy = (q.pending || 0) + (q.running || 0) > 0;
    out.push(pill(busy ? 'warn' : '', `队列 待${q.pending || 0} 跑${q.running || 0} 完${q.done || 0} 败${q.failed || 0}`, ''));
    const cal = st.calib || {};
    out.push(pill(cal.ready ? 'ok' : 'warn', cal.ready ? `校准 ${cal.points}点` : '未校准', cal.ready ? `${cal.width}×${cal.height} 基准` : '首次巡检会自动校准'));
    out.push(pill('ok', 'LIVE', '直接执行真实操作与发送（无 dry-run）'));
    $('pills').innerHTML = out.join('');
  }

  function renderQueue(st) {
    const q = st.queue || {};
    const sum = q.summary || {};
    $('queueStats').textContent = `待 ${sum.pending || 0} · 跑 ${sum.running || 0} · 完 ${sum.done || 0} · 跳过 ${sum.skipped || 0} · 失败 ${sum.failed || 0}`;
    const pt = st.patrol || {};
    if (pt.current) {
      $('currentTask').textContent = `当前任务：${pt.current.id} ${pt.current.group} ← ${pt.current.sender || '?'}「${(pt.current.preview || '').slice(0, 40)}」`;
    } else {
      $('currentTask').textContent = `巡检：${pt.detail || pt.state || '—'} · 全量 ${pt.sweeps || 0} 次 · 回复成功 ${pt.replied || 0} / 失败 ${pt.failed || 0}`;
    }
    const labels = { pending: '待处理', running: '执行中', done: '完成', skipped: '跳过', failed: '失败' };
    const items = (q.items || []).slice(0, 12);
    $('queueList').innerHTML = items.length ? items.map((it) => {
      const detail = it.status === 'done' ? (it.reply || '') : (it.error || it.trigger || '');
      const tip = (it.steps || []).map((s) => s.name + (s.note ? ': ' + s.note : '')).join(' → ');
      return `<div class="q-item ${enc(it.status)}" title="${enc(tip)}">
        <span class="q-id">${enc(it.id)}</span>
        <span class="q-main"><b>${enc(it.group)}</b> ← ${enc(it.sender || '?')}「${enc((it.preview || '').slice(0, 60))}」</span>
        <span class="q-res">${enc(labels[it.status] || it.status)}${detail ? ' · ' + enc(detail) : ''}</span>
      </div>`;
    }).join('') : '<div class="dim">暂无任务</div>';

    const cap = st.capture || {};
    $('previewInfo').textContent = cap.connected ? `${cap.width}×${cap.height} ${cap.fps}fps` : '无画面';
    $('groupNames').innerHTML = (st.groups || []).map((g) => `<option value="${enc(g.name)}">`).join('');

    $('btnStart').disabled = !!(pt.running && !pt.paused);
    $('btnPause').disabled = !(pt.running && !pt.paused);
    $('btnResume').disabled = !(pt.running && pt.paused);
  }

  // ------------------------------------------------------------ 轮询
  async function poll() {
    clearTimeout(pollTimer);
    try {
      const r = await fetch(`/api/console/poll?since=${logSeq}`, { cache: 'no-store' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const j = await r.json();
      const d = j.data || {};
      lastStatus = d.status || {};
      if (d.logSeq !== undefined) logSeq = d.logSeq;
      appendLogs(d.logs || []);
      renderPills(lastStatus);
      renderQueue(lastStatus);
      $('connState').textContent = '● 在线';
      $('connState').className = 'conn ok';
    } catch (e) {
      $('connState').textContent = '● 连接断开';
      $('connState').className = 'conn err';
    }
    pollTimer = setTimeout(poll, 650);
  }

  function pollNow() { poll(); }

  // ------------------------------------------------------------ 设置
  function groupRowHtml(g = {}) {
    const trig = Array.isArray(g.triggers) ? g.triggers.join(', ') : (g.triggers || '');
    return `<tr>
      <td><input type="checkbox" class="g-enabled" ${g.enabled !== false ? 'checked' : ''}></td>
      <td><input type="text" class="g-name" value="${enc(g.name || '')}" placeholder="群名（与微信会话标题一致）"></td>
      <td><input type="text" class="g-triggers" value="${enc(trig)}" placeholder="留空 = 通用触发词"></td>
      <td><input type="checkbox" class="g-requireAt" ${g.requireAt !== false ? 'checked' : ''}></td>
      <td><select class="g-style">
        <option value="quote" ${g.replyStyle !== 'at' ? 'selected' : ''}>引用+@</option>
        <option value="at" ${g.replyStyle === 'at' ? 'selected' : ''}>仅@</option>
      </select></td>
      <td><button class="rm" type="button">删除</button></td>
    </tr>`;
  }

  function fillSettings(st) {
    const c = st.config || {};
    $('cfgUniversal').value = (c.universal_triggers || []).join(', ');
    $('cfgAck').value = c.ack_template || '{time} 收到';
    $('cfgReplyStyle').value = c.reply_style || 'quote';
    $('cfgEntryMode').value = c.group_entry_mode || 'auto';
    $('cfgSweepSec').value = c.full_sweep_sec ?? 20;
    $('cfgTopSec').value = c.top_scan_interval_sec ?? 2;
    $('cfgMaxPages').value = c.max_sweep_pages ?? 14;
    $('cfgPerMin').value = c.per_minute ?? 30;
    $('cfgPerGroup').value = c.per_group_seconds ?? 2;
    $('cfgFailStreak').value = c.max_fail_streak ?? 3;
    $('cfgWindowTitle').value = c.window_title || 'Mirrorfox';
    $('cfgSerialPort').value = c.serial_port || 'auto';
    $('cfgFps').value = c.capture_fps ?? 60;
    $('cfgQuality').value = c.capture_quality ?? 88;
    $('cfgPort').value = c.port ?? 8118;
    $('groupsBody').innerHTML = (st.groups && st.groups.length ? st.groups : [{}]).map(groupRowHtml).join('');
  }

  async function saveSettings() {
    const cfg = {
      universal_triggers: $('cfgUniversal').value.split(/[,，]/).map((s) => s.trim()).filter(Boolean),
      ack_template: $('cfgAck').value.trim(),
      reply_style: $('cfgReplyStyle').value,
      group_entry_mode: $('cfgEntryMode').value,
      full_sweep_sec: +$('cfgSweepSec').value || 20,
      top_scan_interval_sec: +$('cfgTopSec').value || 2,
      max_sweep_pages: +$('cfgMaxPages').value || 14,
      per_minute: +$('cfgPerMin').value || 30,
      per_group_seconds: +$('cfgPerGroup').value || 0,
      max_fail_streak: +$('cfgFailStreak').value || 3,
      window_title: $('cfgWindowTitle').value.trim() || 'Mirrorfox',
      serial_port: $('cfgSerialPort').value.trim() || 'auto',
      capture_fps: +$('cfgFps').value || 60,
      capture_quality: +$('cfgQuality').value || 88,
      port: +$('cfgPort').value || 8118,
    };
    const groups = [...$('groupsBody').querySelectorAll('tr')].map((tr) => ({
      enabled: tr.querySelector('.g-enabled').checked,
      name: tr.querySelector('.g-name').value.trim(),
      triggers: tr.querySelector('.g-triggers').value.split(/[,，]/).map((s) => s.trim()).filter(Boolean),
      requireAt: tr.querySelector('.g-requireAt').checked,
      replyStyle: tr.querySelector('.g-style').value,
    })).filter((g) => g.name);
    const r1 = await post('/api/console/config', cfg, 'PUT');
    const r2 = await post('/api/console/groups', { groups }, 'PUT');
    if (r1.code === 0 && r2.code === 0) {
      toast('设置已保存并生效');
      closeModal('settingsModal');
      pollNow();
    } else {
      toast('保存失败：' + ((r1.data && r1.data.error) || (r2.data && r2.data.error) || '未知错误'), true);
    }
  }

  // ------------------------------------------------------------ 事件绑定
  function bind() {
    $('btnStart').addEventListener('click', async () => {
      await post('/api/console/patrol/start');
      toast('已开始巡检'); pollNow();
    });
    $('btnPause').addEventListener('click', async () => {
      await post('/api/console/patrol/pause');
      toast('已暂停巡检'); pollNow();
    });
    $('btnResume').addEventListener('click', async () => {
      await post('/api/console/patrol/resume');
      toast('已继续巡检'); pollNow();
    });
    $('btnStop').addEventListener('click', async () => {
      const r = await post('/api/console/emergency-stop');
      toast((r.data && r.data.released) ? '已急停并释放所有按键' : '已急停（暂停巡检）');
      pollNow();
    });
    $('btnCalib').addEventListener('click', async () => {
      const btn = $('btnCalib');
      btn.disabled = true; btn.textContent = '🎯 校准中…';
      const r = await post('/api/console/calibrate');
      btn.disabled = false; btn.textContent = '🎯 自动校准';
      if (r.code === 0) toast('自动校准完成'); else toast('校准失败：' + ((r.data && r.data.error) || '未知错误'), true);
      pollNow();
    });
    $('btnTest').addEventListener('click', () => {
      const groups = (lastStatus && lastStatus.groups) || [];
      const first = groups.find((g) => g.enabled !== false);
      $('testGroup').value = $('testGroup').value || (first && first.name) || '';
      openModal('testModal');
    });
    $('btnTestSubmit').addEventListener('click', async () => {
      const body = { group: $('testGroup').value.trim(), sender: $('testSender').value.trim(), text: $('testText').value.trim() };
      if (!body.group) { toast('请填写群名', true); return; }
      const r = await post('/api/console/queue/test', body);
      if (r.code === 0) { toast('已入队，开始处理'); closeModal('testModal'); pollNow(); }
      else toast('入队失败：' + ((r.data && r.data.error) || '未知错误'), true);
    });
    $('btnClear').addEventListener('click', async () => {
      await post('/api/console/queue/clear');
      toast('队列已清空'); pollNow();
    });
    $('btnClearLogs').addEventListener('click', () => {
      logs = [];
      $('terminal').innerHTML = '';
    });
    $('btnSettings').addEventListener('click', () => {
      if (!lastStatus) { toast('状态加载中，请稍候', true); return; }
      fillSettings(lastStatus);
      openModal('settingsModal');
    });
    $('btnSaveSettings').addEventListener('click', saveSettings);
    $('btnAddGroup').addEventListener('click', () => {
      $('groupsBody').insertAdjacentHTML('beforeend', groupRowHtml({ name: '', triggers: [], enabled: true, requireAt: true, replyStyle: 'quote' }));
    });
    $('groupsBody').addEventListener('click', (ev) => {
      const btn = ev.target.closest('.rm');
      if (btn) btn.closest('tr').remove();
    });
    $('btnPreview').addEventListener('click', () => {
      previewOn = !previewOn;
      $('side').classList.toggle('hidden', !previewOn);
      $('btnPreview').textContent = previewOn ? '📱 预览：开' : '📱 预览：关';
      $('btnPreview').classList.toggle('ghost', !previewOn);
      $('preview').src = previewOn ? ('/api/console/frame.mjpg?t=' + Date.now()) : '';
    });

    document.querySelectorAll('[data-close]').forEach((b) => {
      b.addEventListener('click', () => closeModal(b.dataset.close));
    });
    document.querySelectorAll('#settingsModal, #testModal').forEach((m) => {
      m.addEventListener('mousedown', (ev) => { if (ev.target === m) m.classList.add('hidden'); });
    });

    $('levelFilters').addEventListener('click', (ev) => {
      const btn = ev.target.closest('.chip');
      if (!btn) return;
      levelFilter = btn.dataset.lv;
      $('levelFilters').querySelectorAll('.chip').forEach((c) => c.classList.toggle('active', c === btn));
      renderLogsFull();
    });
    $('moduleFilter').addEventListener('change', () => {
      moduleFilter = $('moduleFilter').value;
      renderLogsFull();
    });
    $('search').addEventListener('input', () => {
      searchText = $('search').value.trim();
      renderLogsFull();
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    bind();
    poll();
  });
})();
