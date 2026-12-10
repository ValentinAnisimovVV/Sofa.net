(function () {
  'use strict';

  var S = window.Sofa;
  var $ = S.$;
  var cfg = JSON.parse($('game-config').textContent);
  var storeKey = 'sofa-quiz:' + cfg.code;
  var clock = S.createClock();

  var state = null;          // последнее состояние игры
  var me = null;             // {id, nickname, token} — после входа
  var pending = null;        // {nickname, token} — что отправить при подключении
  var pendingAnswerText = null;
  var myAnswerText = null;
  var myAnswerQuestion = null;
  var lastQuestionId = null;
  var celebrated = false;
  var kicked = false;
  var conn = null;

  function loadSaved() {
    try { return JSON.parse(localStorage.getItem(storeKey)) || null; } catch (e) { return null; }
  }
  function saveMe(value) {
    try { localStorage.setItem(storeKey, JSON.stringify(value)); } catch (e) { /* приватный режим */ }
  }
  function forget() {
    try { localStorage.removeItem(storeKey); } catch (e) { /* ignore */ }
  }

  function onMessage(msg) {
    if (msg.type === 'state') {
      state = msg;
      clock.sync(msg.server_now);
      render();
    } else if (msg.type === 'joined') {
      me = { id: msg.player_id, nickname: msg.nickname, token: msg.token };
      pending = { nickname: msg.nickname, token: msg.token };
      saveMe(me);
      $('join-error').textContent = '';
      render();
    } else if (msg.type === 'answer_saved') {
      myAnswerText = pendingAnswerText;
      myAnswerQuestion = state && state.question ? state.question.id : null;
      render();
    } else if (msg.type === 'error') {
      if (!me) {
        $('join-error').textContent = msg.message;
        pending = null;
      } else {
        S.toast(msg.message);
      }
    } else if (msg.type === 'kicked') {
      // Сервер закроет это соединение. Показываем форму входа: можно вернуться с новым ником.
      kicked = true;
      me = null;
      pending = null;
      state = null;
      myAnswerText = myAnswerQuestion = lastQuestionId = null;
      celebrated = false;
      forget();
      conn.stop();
      $('join-error').textContent = 'Ведущий удалил вас из игры';
      S.toast('Ведущий удалил вас из игры');
      render();
    }
  }

  function phaseText(s) {
    if (s.status === 'finished') return 'Игра завершена';
    if (s.status === 'lobby') return 'Ждём начала игры';
    if (s.phase === 'idle') return 'Ведущий готовит вопрос';
    if (s.phase === 'open') return 'Вопрос открыт!';
    if (s.phase === 'locked') {
      if (s.locked_by && s.locked_by.player_id !== me.id) return 'Первым нажал: ' + s.locked_by.nickname;
      return 'Ждём решения ведущего';
    }
    return 'Ответ показан';
  }

  /** Итоги в конце игры: пьедестал и место этого игрока. */
  function renderFinished(s) {
    S.renderPodium($('podium'), s.players);
    var index = s.players.findIndex(function (p) { return p.id === me.id; });
    var place = $('my-place');
    place.replaceChildren();
    if (index === -1) return;
    place.append(document.createTextNode('Вы заняли '), S.el('b', '', (index + 1) + ' место'), document.createTextNode(' из ' + s.players.length));
    if (index === 0 && !celebrated) {
      celebrated = true;
      S.confetti({ count: 260 });
      S.vibrate([100, 60, 100, 60, 200]);
    }
  }

  /** Вид гигантской кнопки в зависимости от того, что происходит. */
  function buzzView(s, buzzedByMe) {
    var iAmFirst = !!s.locked_by && s.locked_by.player_id === me.id;
    if (s.phase === 'open' && !buzzedByMe) return { state: 'ready', label: 'ЖМИ!', enabled: true };
    if (buzzedByMe && s.phase === 'locked' && iAmFirst) return { state: 'pressed', label: 'Вы первые!' };
    if (buzzedByMe) return { state: 'pressed', label: 'Вы нажали' };
    if (s.phase === 'locked') return { state: 'locked', label: 'Опоздали' };
    return { state: 'closed', label: s.phase === 'revealed' ? 'Раунд окончен' : 'Ждём' };
  }

  function render() {
    $('join').hidden = !!me;
    $('game').hidden = !me;
    if (!me) return;

    var holder = $('me-avatar');
    if (holder._nick !== me.nickname) {
      holder.replaceChildren(S.avatar(me.nickname));
      holder._nick = me.nickname;
    }
    $('me').textContent = me.nickname;

    var s = state;
    if (!s) {
      $('phase-text').textContent = 'Подключение…';
      return;
    }

    var finished = s.status === 'finished';
    $('stage').hidden = finished;
    $('finished').hidden = !finished;
    if (finished) {
      renderFinished(s);
      S.renderBoard($('scores'), s.players, { meId: me.id });
      return;
    }

    $('phase-pill').dataset.phase = s.status === 'running' ? s.phase : 'idle';
    $('phase-text').textContent = phaseText(s);

    var q = s.question;
    var buzzer = !!q && q.round_type === 'buzzer';
    var qid = q ? q.id : null;
    var newQuestion = qid !== lastQuestionId;
    if (newQuestion) {
      lastQuestionId = qid;
      $('answer').value = '';
      if (q) S.retrigger($('q'), 'enter');
    }
    var answered = myAnswerQuestion !== null && myAnswerQuestion === qid && myAnswerText !== null;
    var buzzedByMe = s.buzzed_player_ids.indexOf(me.id) !== -1;

    $('q').hidden = !q;
    var meta = $('q-meta');
    meta.replaceChildren();
    if (q) meta.append(S.el('span', 'tag', q.round_title), S.el('span', 'tag lime', q.points + ' очк.'));
    $('q-text').textContent = q ? q.text : '';
    var img = $('q-image');
    if (q && q.image_url) {
      img.src = q.image_url;
      img.hidden = false;
    } else {
      img.removeAttribute('src');
      img.hidden = true;
    }

    // Кнопка: только в кнопочном раунде.
    $('buzz-zone').hidden = !buzzer;
    if (buzzer) {
      var view = buzzView(s, buzzedByMe);
      var buzz = $('buzz');
      buzz.dataset.state = view.state;
      buzz.disabled = !view.enabled;
      buzz.textContent = view.label;
    }

    // Ответ текстом: в раундах sync / emoji / media, пока вопрос открыт.
    var canType = !!q && !buzzer && s.phase === 'open';
    $('answer-form').hidden = !(canType && !answered);
    $('answer-status').hidden = !(canType && answered);
    $('answer-text').textContent = answered ? 'Ответ принят: ' + myAnswerText : '';
    if (canType && !answered && newQuestion) $('answer').focus();

    renderResult(s, buzzer, answered);
    S.renderBoard($('scores'), s.players, { meId: me.id });
    S.showTimer($('timer'), clock, s);
  }

  function renderResult(s, buzzer, answered) {
    var box = $('result');
    if (s.phase !== 'revealed' || !s.reveal) {
      box.hidden = true;
      box._key = null;
      return;
    }

    var mine = null;
    var winner = null;
    s.reveal.results.forEach(function (r) {
      if (r.player_id === me.id) mine = r;
      if (r.is_correct && !winner) winner = r;
    });

    var kind = mine && mine.is_correct ? 'ok' : (mine ? 'bad' : '');
    var key = s.question.id + ':' + kind;
    if (box._key === key) return;       // уже показано — не перезапускаем анимацию
    box._key = key;

    var title;
    var sub = [];
    if (kind === 'ok') {
      title = 'Верно!';
      sub.push('+' + mine.points + ' очков');
    } else {
      title = kind === 'bad'
        ? 'Не засчитано'
        : (buzzer ? 'Вы не нажимали' : (answered ? 'Ответ не засчитан' : 'Вы не ответили'));
      if (winner) sub.push('Верно ответил(а): ' + winner.nickname);
      if (s.reveal.correct_answer) sub.push('Правильный ответ: ' + s.reveal.correct_answer);
    }

    box.className = 'result-banner' + (kind ? ' ' + kind : '');
    $('result-ico').textContent = kind === 'ok' ? '✔' : (kind === 'bad' ? '✘' : '•');
    $('result-title').textContent = title;
    $('result-sub').textContent = sub.join(' · ');
    box.hidden = false;

    if (kind === 'ok') {
      S.confetti({ count: 130 });
      S.vibrate([80, 50, 80]);
    } else if (kind === 'bad') {
      S.vibrate(220);
    }
  }

  $('join').onsubmit = function (e) {
    e.preventDefault();
    var nickname = $('nickname').value.trim();
    if (!nickname) {
      $('join-error').textContent = 'Введите ник';
      return;
    }
    $('join-error').textContent = '';
    pending = { nickname: nickname, token: null };
    if (kicked) {
      // После удаления старое соединение закрыто: подключаемся заново, вход уйдёт в onOpen.
      kicked = false;
      openConnection();
      return;
    }
    conn.send('join', pending);
  };

  $('buzz').onclick = function (e) {
    if (conn.send('buzz')) {
      S.ripple(this, e);
      S.vibrate(50);
    }
  };

  $('answer-form').onsubmit = function (e) {
    e.preventDefault();
    var text = $('answer').value.trim();
    if (!text) return;
    pendingAnswerText = text;
    conn.send('submit_answer', { text: text });
  };

  // Если игрок уже входил в эту игру — сразу возвращаем его (по токену, очки сохранятся).
  var saved = loadSaved();
  if (saved && saved.id) {
    me = { id: saved.id, nickname: saved.nickname, token: saved.token };
    pending = { nickname: saved.nickname, token: saved.token };
    $('nickname').value = saved.nickname;
  }

  function openConnection() {
    conn = S.connect({
      path: cfg.wsPath,
      onStatus: function (text) { S.setConn($('conn'), text); },
      onOpen: function (send) {
        if (pending && !kicked) send('join', pending);
      },
      onMessage: onMessage,
      onFatal: function (code, text) {
        $('join-error').textContent = text;
        S.toast(text);
      }
    });
  }

  openConnection();
  render();
  setInterval(function () { S.showTimer($('timer'), clock, state); }, 100);
})();
