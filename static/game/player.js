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
  var mine = null;           // мой ответ на текущий вопрос: {questionId, text, confident}
  var tfDraft = { questionId: null, confident: false };  // «Уверен!» до выбора флажка
  var lastQuestionId = null;
  var wasChooser = false;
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
      mine = { questionId: msg.question_id, text: msg.text, confident: !!msg.confident };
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
      mine = null;
      lastQuestionId = null;
      celebrated = false;
      forget();
      conn.stop();
      $('join-error').textContent = 'Ведущий удалил вас из игры';
      S.toast('Ведущий удалил вас из игры');
      render();
    }
  }

  function isChooser(s) {
    var board = s.board;
    if (!board || s.phase !== 'board') return false;
    return !board.chooser || board.chooser.player_id === me.id;
  }

  function phaseText(s) {
    if (s.status === 'finished') return 'Игра завершена';
    if (s.status === 'lobby') return 'Ждём начала игры';
    if (s.phase === 'idle') return 'Ведущий готовит вопрос';
    if (s.phase === 'board') {
      if (isChooser(s)) return 'Ваш выбор!';
      return 'Выбирает: ' + s.board.chooser.nickname;
    }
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

  /** Табло «Своей игры»: выбирает тот, кто последним ответил верно. */
  function renderBoardZone(s) {
    var show = s.status === 'running' && s.phase === 'board' && !!s.board;
    $('board-zone').hidden = !show;
    if (!show) {
      wasChooser = false;
      return;
    }
    var chooser = isChooser(s);
    if (chooser && !wasChooser) S.vibrate([60, 40, 60]);
    wasChooser = chooser;

    var title = $('board-title');
    title.replaceChildren();
    if (chooser) {
      title.append(S.el('b', '', 'Ваш ход!'), document.createTextNode(' Выберите тему и цену'));
    } else {
      title.append(S.avatar(s.board.chooser.nickname), document.createTextNode(' Выбирает '), S.el('b', '', s.board.chooser.nickname));
    }
    title.className = 'board-title' + (chooser ? ' mine' : '');

    S.renderJeopardy($('board'), s.board, {
      canPick: chooser,
      onPick: function (cell) {
        if (conn.send('pick_question', { question_id: cell.id })) S.vibrate(40);
      }
    });
  }

  /** «Правда или миф»: два флажка и «Уверен!». Ответ можно менять, пока идёт время. */
  function renderTrueFalse(s, q) {
    var show = !!q && q.round_type === 'truefalse' && (s.phase === 'open' || s.phase === 'revealed');
    $('tf-zone').hidden = !show;
    if (!show) return;

    if (tfDraft.questionId !== q.id) tfDraft = { questionId: q.id, confident: false };
    var my = mine && mine.questionId === q.id ? mine : null;
    var choice = my ? (my.text === 'Правда' ? 'truth' : 'myth') : null;
    var confident = my ? my.confident : tfDraft.confident;
    var open = s.phase === 'open';

    [['truth', $('tf-truth')], ['myth', $('tf-myth')]].forEach(function (pair) {
      var button = pair[1];
      var on = choice === pair[0];
      button.setAttribute('aria-pressed', on ? 'true' : 'false');
      button.disabled = !open;
      button.classList.toggle('dim', !!choice && !on);
      var holder = button.querySelector('.tf-flag');
      if (!holder.firstChild) holder.append(S.flag(pair[0]));
    });
    var conf = $('tf-confident');
    conf.setAttribute('aria-pressed', confident ? 'true' : 'false');
    conf.disabled = !open;

    var status = $('tf-status');
    if (!open) {
      status.textContent = choice ? 'Ваш флажок: ' + S.CHOICE_LABEL[choice] + (confident ? ' 🔥×2' : '') : 'Вы не подняли флажок';
    } else if (choice) {
      status.textContent = 'Флажок поднят: ' + S.CHOICE_LABEL[choice] + (confident ? ' 🔥×2' : '') + ' · можно передумать, пока идёт время';
    } else {
      status.textContent = 'Поднимите флажок: правда это или миф?';
    }
  }

  function sendChoice(choice, confident) {
    if (conn.send('submit_answer', { text: choice, confident: confident })) {
      S.vibrate(30);
    }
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
    renderBoardZone(s);

    // На табло вопрос ещё не выбран: прячем прошлый вопрос.
    var q = s.phase === 'board' ? null : s.question;
    var type = q ? q.round_type : null;
    var buzzer = type === 'buzzer' || type === 'board';
    var qid = q ? q.id : null;
    var newQuestion = qid !== lastQuestionId;
    if (newQuestion) {
      lastQuestionId = qid;
      $('answer').value = '';
      if (q) S.retrigger($('q'), 'enter');
    }
    var my = mine && q && mine.questionId === q.id ? mine : null;
    var buzzedByMe = s.buzzed_player_ids.indexOf(me.id) !== -1;

    $('q').hidden = !q;
    var meta = $('q-meta');
    meta.replaceChildren();
    if (q) meta.append(S.el('span', 'tag', q.round_title), S.el('span', 'tag lime', q.points + ' очк.'));
    var cat = $('q-cat');
    cat.hidden = !(q && type === 'board' && q.category);
    cat.textContent = q && q.category ? q.category + ' · ' + q.points : '';
    $('q-text').textContent = q ? q.text : '';
    var img = $('q-image');
    if (q && q.image_url) {
      img.src = q.image_url;
      img.hidden = false;
    } else {
      img.removeAttribute('src');
      img.hidden = true;
    }

    // Кнопка: в раундах «кнопка» и «своя игра».
    $('buzz-zone').hidden = !buzzer;
    if (buzzer) {
      var view = buzzView(s, buzzedByMe);
      var buzz = $('buzz');
      buzz.dataset.state = view.state;
      buzz.disabled = !view.enabled;
      buzz.textContent = view.label;
      var risk = $('buzz-risk');
      risk.hidden = !(q.penalty && s.phase === 'open' && !buzzedByMe);
      risk.textContent = 'Верно: +' + q.points + ' · ошибка: −' + q.points;
    }

    renderTrueFalse(s, q);

    // Ответ текстом: в раундах sync / emoji / media, пока вопрос открыт.
    var canType = !!q && !buzzer && type !== 'truefalse' && s.phase === 'open';
    $('answer-form').hidden = !(canType && !my);
    $('answer-status').hidden = !(canType && my);
    $('answer-text').textContent = my ? 'Ответ принят: ' + my.text : '';
    if (canType && !my && newQuestion) $('answer').focus();

    renderResult(s, q, buzzer, !!my);
    S.renderBoard($('scores'), s.players, { meId: me.id });
    S.showTimer($('timer'), clock, s);
  }

  function signed(points) {
    return (points > 0 ? '+' : points < 0 ? '−' : '') + Math.abs(points) + ' очков';
  }

  function renderResult(s, q, buzzer, answered) {
    var box = $('result');
    if (!q || s.phase !== 'revealed' || !s.reveal) {
      box.hidden = true;
      box._key = null;
      return;
    }

    var my = null;
    var winner = null;
    s.reveal.results.forEach(function (r) {
      if (r.player_id === me.id) my = r;
      if (r.is_correct && !winner) winner = r;
    });

    var kind = my && my.is_correct ? 'ok' : (my ? 'bad' : '');
    var key = q.id + ':' + kind + ':' + (my ? my.points : '');
    if (box._key === key) return;       // уже показано — не перезапускаем анимацию
    box._key = key;

    var tf = q.round_type === 'truefalse';
    var title;
    var sub = [];
    if (kind === 'ok') {
      title = tf ? (my.confident ? 'Угадали — и рискнули! 🔥' : 'Угадали!') : 'Верно!';
      sub.push(signed(my.points));
    } else {
      if (kind === 'bad') title = tf ? 'Мимо!' : 'Не засчитано';
      else title = buzzer ? 'Вы не нажимали' : (tf ? 'Вы не подняли флажок' : (answered ? 'Ответ не засчитан' : 'Вы не ответили'));
      if (my && my.points < 0) sub.push(signed(my.points));
      if (winner && !tf) sub.push('Верно ответил(а): ' + winner.nickname);
      if (s.reveal.correct_answer) sub.push((tf ? 'Это ' : 'Правильный ответ: ') + s.reveal.correct_answer);
    }

    box.className = 'result-banner' + (kind ? ' ' + kind : '');
    $('result-ico').textContent = kind === 'ok' ? '✔' : (kind === 'bad' ? '✘' : '•');
    $('result-title').textContent = title;
    $('result-sub').textContent = sub.join(' · ');
    var why = s.reveal.explanation || '';
    $('result-why').textContent = why;
    $('result-why').hidden = !why;
    box.hidden = false;

    if (kind === 'ok') {
      S.confetti({ count: my.confident ? 220 : 130 });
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

  function currentTf() {
    var q = state && state.question;
    if (!q || q.round_type !== 'truefalse' || state.phase !== 'open') return null;
    return q;
  }

  $('tf-truth').onclick = function (e) {
    var q = currentTf();
    if (!q) return;
    S.ripple(this, e);
    var my = mine && mine.questionId === q.id ? mine : null;
    sendChoice('truth', my ? my.confident : tfDraft.confident);
  };
  $('tf-myth').onclick = function (e) {
    var q = currentTf();
    if (!q) return;
    S.ripple(this, e);
    var my = mine && mine.questionId === q.id ? mine : null;
    sendChoice('myth', my ? my.confident : tfDraft.confident);
  };
  $('tf-confident').onclick = function () {
    var q = currentTf();
    if (!q) return;
    var my = mine && mine.questionId === q.id ? mine : null;
    if (my) {
      // Флажок уже поднят — меняем ставку на сервере.
      sendChoice(my.text === 'Правда' ? 'truth' : 'myth', !my.confident);
    } else {
      tfDraft = { questionId: q.id, confident: !tfDraft.confident };
      render();
    }
  };

  $('answer-form').onsubmit = function (e) {
    e.preventDefault();
    var text = $('answer').value.trim();
    if (!text) return;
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
