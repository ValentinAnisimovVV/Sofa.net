/* Общие функции экранов ведущего, игрока и зала. Подключается первым. */
window.Sofa = (function () {
  'use strict';

  var CLOSE_MESSAGES = {
    4403: 'Нет доступа к этой игре',
    4404: 'Игра не найдена — проверьте ссылку или код',
    4429: 'Слишком много запросов, подождите минуту'
  };

  var REDUCED_MOTION = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  function $(id) { return document.getElementById(id); }

  /** Создаёт элемент и безопасно задаёт текст (как текст, а не как разметку). */
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function toast(text) {
    var node = $('toast');
    if (!node) return;
    node.textContent = text;
    node.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(function () { node.hidden = true; }, 3200);
  }

  function setConn(node, text) {
    if (!node) return;
    node.textContent = text;
    node.dataset.ok = text === 'в сети' ? '1' : '0';
  }

  /** Перезапускает CSS-анимацию на элементе. */
  function retrigger(node, cls) {
    node.classList.remove(cls);
    void node.offsetWidth;
    node.classList.add(cls);
  }

  function vibrate(pattern) {
    try {
      // Браузер разрешает вибрацию только после касания страницы пользователем.
      if (navigator.userActivation && !navigator.userActivation.hasBeenActive) return;
      if (navigator.vibrate) navigator.vibrate(pattern);
    } catch (e) { /* не поддерживается */ }
  }

  function socketUrl(path) {
    var proto = location.protocol === 'https:' ? 'wss' : 'ws';
    return proto + '://' + location.host + path;
  }

  /**
   * WebSocket с переподключением (1, 2, 4… до 10 секунд).
   * opts: path, onMessage(msg), onStatus(text), onOpen(send), onFatal(code, text).
   * Коды 4403/4404/4429 — окончательные: переподключаться бессмысленно.
   */
  function connect(opts) {
    var ws = null;
    var retryDelay = 1000;
    var stopped = false;

    function send(action, payload) {
      if (!ws || ws.readyState !== WebSocket.OPEN) {
        toast('Нет соединения с сервером');
        return false;
      }
      ws.send(JSON.stringify(Object.assign({ action: action }, payload || {})));
      return true;
    }

    function open() {
      ws = new WebSocket(socketUrl(opts.path));
      ws.onopen = function () {
        retryDelay = 1000;
        opts.onStatus('в сети');
        if (opts.onOpen) opts.onOpen(send);
      };
      ws.onmessage = function (e) {
        var msg;
        try { msg = JSON.parse(e.data); } catch (err) { return; }  // битое сообщение не ломает экран
        opts.onMessage(msg);
      };
      ws.onclose = function (e) {
        if (stopped) return;
        if (CLOSE_MESSAGES[e.code]) {
          stopped = true;
          opts.onStatus(CLOSE_MESSAGES[e.code]);
          if (opts.onFatal) opts.onFatal(e.code, CLOSE_MESSAGES[e.code]);
          return;
        }
        opts.onStatus('нет связи, переподключаюсь…');
        setTimeout(open, retryDelay);
        retryDelay = Math.min(retryDelay * 2, 10000);
      };
    }

    open();
    return {
      send: send,
      stop: function () { stopped = true; if (ws) ws.close(); }
    };
  }

  /** Сверка часов с сервером и обратный отсчёт до дедлайна. */
  function createClock() {
    var offset = 0;
    return {
      sync: function (serverNow) { offset = Date.parse(serverNow) - Date.now(); },
      msLeft: function (deadline) { return Math.max(0, Date.parse(deadline) - (Date.now() + offset)); }
    };
  }

  /**
   * Рисует кольцо таймера открытого вопроса. Возвращает оставшиеся секунды или null, если вопрос не идёт.
   * root — элемент .ring (см. templates/partials/ring.html).
   */
  function showTimer(root, clock, state) {
    var q = state && state.question;
    var fg = root.querySelector('.fg');
    var num = root.querySelector('.num');
    if (!q || !q.deadline || state.phase !== 'open') {
      root.classList.add('idle');
      root.classList.remove('urgent');
      fg.style.strokeDashoffset = '100';
      num.textContent = '—';
      return null;
    }
    var total = Math.max(1, q.time_limit) * 1000;
    var ms = clock.msLeft(q.deadline);
    var left = Math.ceil(ms / 1000);
    root.classList.remove('idle');
    root.classList.toggle('urgent', left <= 5);
    fg.style.strokeDashoffset = String(100 * (1 - Math.min(1, ms / total)));
    num.textContent = String(left);
    return left;
  }

  // ---------- аватары, фишки, таблица, пьедестал ----------

  function hue(name) {
    var h = 0;
    for (var i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) % 360;
    return h;
  }

  /** Круглый аватар с первой буквой ника; цвет зависит от ника. */
  function avatar(nickname, size) {
    var name = (nickname || '?').trim() || '?';
    var node = el('span', 'avatar', Array.from(name)[0]);
    node.style.setProperty('--h', String(hue(name)));
    if (size) node.style.setProperty('--s', size);
    node.setAttribute('aria-hidden', 'true');
    return node;
  }

  /** Фишки игроков. Анимация появления — только у новых. */
  function renderChips(box, players) {
    var seen = box._seen || (box._seen = new Set());
    box.replaceChildren();
    players.forEach(function (p) {
      var chip = el('span', 'chip' + (p.is_connected ? '' : ' off'));
      chip.append(avatar(p.nickname), el('span', '', p.nickname));
      if (!seen.has(p.id)) {
        chip.classList.add('pop');
        seen.add(p.id);
      }
      box.append(chip);
    });
  }

  /**
   * Таблица очков. opts: meId (подсветить себя), limit, onKick(player).
   * У тех, у кого очки выросли с прошлой отрисовки, показывается «+N».
   */
  function renderBoard(list, players, opts) {
    opts = opts || {};
    var prev = list._scores || {};
    var next = {};
    list.replaceChildren();
    var rows = opts.limit ? players.slice(0, opts.limit) : players;
    rows.forEach(function (p, index) {
      var li = el('li', (p.id === opts.meId ? 'me' : '') + (p.is_connected ? '' : ' off'));
      var rank = el('span', 'rank', String(index + 1));
      if (index < 3 && p.score > 0) rank.dataset.rank = String(index + 1);

      li.append(rank, avatar(p.nickname), el('span', 'name', p.nickname));
      if (prev[p.id] !== undefined && p.score > prev[p.id]) {
        li.append(el('span', 'delta', '+' + (p.score - prev[p.id])));
      }
      var score = el('b', 'score' + (prev[p.id] !== undefined && p.score > prev[p.id] ? ' up' : ''), String(p.score));
      li.append(score);

      if (opts.onKick) {
        var kick = el('button', 'link', '✕');
        kick.type = 'button';
        kick.title = 'Удалить игрока';
        kick.onclick = function () { opts.onKick(p); };
        li.append(kick);
      }
      next[p.id] = p.score;
      list.append(li);
    });
    list._scores = next;
  }

  /** Пьедестал: 2-е, 1-е, 3-е место (в таком порядке слева направо). */
  function renderPodium(box, players) {
    box.replaceChildren();
    var top = players.slice(0, 3);
    [1, 0, 2].forEach(function (i) {
      var p = top[i];
      if (!p) return;
      var step = el('div', 'step');
      step.dataset.place = String(i + 1);
      if (i === 0) step.append(el('span', 'crown', '👑'));
      step.append(avatar(p.nickname), el('span', 'nm', p.nickname), el('span', 'pts', p.score + ' очк.'), el('span', 'place', String(i + 1)));
      box.append(step);
    });
  }

  /** Волна от нажатия на кнопку (ev — событие клика; без координат — из центра). */
  function ripple(button, ev) {
    var rect = button.getBoundingClientRect();
    var size = Math.max(rect.width, rect.height);
    var x = ev && ev.clientX ? ev.clientX - rect.left : rect.width / 2;
    var y = ev && ev.clientY ? ev.clientY - rect.top : rect.height / 2;
    var wave = el('span', 'ripple');
    wave.style.width = wave.style.height = size / 2 + 'px';
    wave.style.left = x - size / 4 + 'px';
    wave.style.top = y - size / 4 + 'px';
    wave.onanimationend = function () { wave.remove(); };
    button.append(wave);
  }

  // ---------- конфетти ----------

  function confetti(opts) {
    if (REDUCED_MOTION) return;
    var count = (opts && opts.count) || 170;
    var canvas = el('canvas');
    canvas.style.cssText = 'position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:70';
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
    document.body.append(canvas);
    var ctx = canvas.getContext('2d');
    var colors = ['#e7f40e', '#ffffff', '#4d8bff', '#ff6b84', '#2fe3a0', '#b36bff'];
    var originY = canvas.height * 0.38;
    var parts = [];
    for (var i = 0; i < count; i++) {
      var angle = Math.random() * Math.PI * 2;
      var speed = 5 + Math.random() * 12;
      parts.push({
        x: canvas.width / 2, y: originY,
        vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed - 4,
        size: 6 + Math.random() * 8, rot: Math.random() * 6, vr: (Math.random() - 0.5) * 0.4,
        color: colors[i % colors.length], life: 120 + Math.random() * 60
      });
    }
    var frame = 0;
    (function step() {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      var alive = 0;
      parts.forEach(function (p) {
        if (p.life <= 0) return;
        alive += 1;
        p.vx *= 0.992; p.vy = p.vy * 0.992 + 0.3;
        p.x += p.vx; p.y += p.vy; p.rot += p.vr; p.life -= 1;
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.rot);
        ctx.globalAlpha = Math.min(1, p.life / 40);
        ctx.fillStyle = p.color;
        ctx.fillRect(-p.size / 2, -p.size / 4, p.size, p.size / 2);
        ctx.restore();
      });
      frame += 1;
      if (alive > 0 && frame < 400) requestAnimationFrame(step);
      else canvas.remove();
    })();
  }

  // ---------- звуки (WebAudio; по умолчанию выключены) ----------

  var sound = (function () {
    var ctx = null;
    var on = false;
    try { on = localStorage.getItem('sofa-sound') === '1'; } catch (e) { /* ignore */ }

    function ensure() {
      if (!ctx) {
        var AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return null;
        ctx = new AC();
      }
      if (ctx.state === 'suspended') ctx.resume();
      return ctx;
    }
    // Браузер разрешает звук только после действия пользователя.
    document.addEventListener('pointerdown', function () { if (on) ensure(); }, { once: true });

    function tone(freq, start, dur, type, vol) {
      var c = ensure();
      if (!c) return;
      var t = c.currentTime + start;
      var osc = c.createOscillator();
      var gain = c.createGain();
      osc.type = type || 'sine';
      osc.frequency.setValueAtTime(freq, t);
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.exponentialRampToValueAtTime(vol || 0.2, t + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + dur);
      osc.connect(gain);
      gain.connect(c.destination);
      osc.start(t);
      osc.stop(t + dur + 0.05);
    }

    var library = {
      tick: function () { tone(880, 0, 0.08, 'square', 0.07); },
      start: function () { tone(523, 0, 0.12, 'triangle'); tone(784, 0.12, 0.22, 'triangle'); },
      buzz: function () { tone(440, 0, 0.12, 'sawtooth', 0.14); tone(660, 0.1, 0.24, 'sawtooth', 0.14); },
      correct: function () { [523, 659, 784, 1047].forEach(function (f, i) { tone(f, i * 0.1, 0.26, 'triangle', 0.2); }); },
      wrong: function () { tone(220, 0, 0.3, 'sawtooth', 0.15); tone(165, 0.18, 0.4, 'sawtooth', 0.15); },
      fanfare: function () { [523, 523, 523, 659, 784, 1047].forEach(function (f, i) { tone(f, i * 0.14, 0.32, 'triangle', 0.22); }); }
    };

    return {
      isOn: function () { return on; },
      set: function (value) {
        on = !!value;
        try { localStorage.setItem('sofa-sound', on ? '1' : '0'); } catch (e) { /* ignore */ }
        if (on) ensure();
      },
      play: function (name) { if (on && library[name]) library[name](); }
    };
  })();

  function bindSoundToggle(button) {
    function paint() {
      button.setAttribute('aria-pressed', sound.isOn() ? 'true' : 'false');
      button.textContent = sound.isOn() ? '🔊 Звук включён' : '🔇 Включить звук';
    }
    button.onclick = function () {
      sound.set(!sound.isOn());
      paint();
      if (sound.isOn()) sound.play('start');
    };
    paint();
  }

  /** Кнопка «Скопировать»: копирует текст и коротко меняет подпись. */
  function bindCopy(button, text) {
    if (!button) return;
    var label = button.textContent;
    button.onclick = function () {
      function done(ok) {
        button.textContent = ok ? '✔ Скопировано' : 'Не удалось скопировать';
        setTimeout(function () { button.textContent = label; }, 1800);
      }
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(false); });
        return;
      }
      // В локальной сети по http буфер обмена недоступен — старый способ через скрытое поле.
      var area = el('textarea');
      area.value = text;
      area.setAttribute('readonly', '');
      area.style.cssText = 'position:fixed;opacity:0;top:0;left:0';
      document.body.append(area);
      area.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      area.remove();
      done(ok);
    };
  }

  /** Кнопка «Во весь экран» (для проектора). Прячется, если браузер не умеет. */
  function bindFullscreen(button) {
    if (!button) return;
    var root = document.documentElement;
    if (!root.requestFullscreen) { button.hidden = true; return; }
    function paint() {
      var on = !!document.fullscreenElement;
      button.setAttribute('aria-pressed', on ? 'true' : 'false');
      button.textContent = on ? '⤡ Свернуть' : '⤢ Во весь экран';
    }
    button.onclick = function () {
      if (document.fullscreenElement) document.exitFullscreen();
      else root.requestFullscreen().catch(function () { toast('Браузер не разрешил полноэкранный режим'); });
    };
    document.addEventListener('fullscreenchange', paint);
    paint();
  }

  return {
    $: $,
    bindCopy: bindCopy,
    bindFullscreen: bindFullscreen,
    el: el,
    toast: toast,
    setConn: setConn,
    retrigger: retrigger,
    vibrate: vibrate,
    connect: connect,
    createClock: createClock,
    showTimer: showTimer,
    avatar: avatar,
    renderChips: renderChips,
    renderBoard: renderBoard,
    renderPodium: renderPodium,
    ripple: ripple,
    confetti: confetti,
    sound: sound,
    bindSoundToggle: bindSoundToggle
  };
})();
