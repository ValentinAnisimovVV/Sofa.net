(function () {
  'use strict';

  var S = window.Sofa;
  var $ = S.$;
  var cfg = JSON.parse($('game-config').textContent);
  var clock = S.createClock();
  var state = null;
  var lastQuestionId = null;
  var celebrated = false;

  var PHASE_LABEL = {
    idle: 'Откройте вопрос, когда все готовы',
    board: 'Табло: игрок выбирает вопрос',
    open: 'Вопрос открыт',
    locked: 'Кто-то нажал — решите, верно ли',
    revealed: 'Ответ показан'
  };
  var ROUND_LABEL = S.ROUND_LABEL;

  var conn = S.connect({
    path: cfg.wsPath,
    onStatus: function (text) { S.setConn($('conn'), text); },
    onMessage: function (msg) {
      if (msg.type === 'state') {
        state = msg;
        clock.sync(msg.server_now);
        render();
      } else if (msg.type === 'error') {
        S.toast(msg.message);
      }
    }
  });

  function send(action, payload) { return conn.send(action, payload); }

  function button(label, cls, onClick, title) {
    var b = S.el('button', cls, label);
    b.type = 'button';
    b.onclick = onClick;
    if (title) b.title = title;
    return b;
  }

  function render() {
    var s = state;
    if (!s) return;
    var lobby = s.status === 'lobby';
    var running = s.status === 'running';
    var finished = s.status === 'finished';

    $('lobby').hidden = !lobby;
    $('game').hidden = !running;
    $('finished').hidden = !finished;
    $('dock').hidden = !running;

    if (lobby) renderLobby(s);
    if (running) renderGame(s);
    if (finished) {
      S.renderPodium($('podium'), s.players);
      if (!celebrated) {
        celebrated = true;
        S.confetti({ count: 240 });
      }
    }

    S.renderBoard($('leaderboard'), s.players, {
      onKick: function (p) {
        if (confirm('Удалить игрока ' + p.nickname + '?')) send('kick_player', { player_id: p.id });
      }
    });
  }

  function renderLobby(s) {
    S.renderChips($('lobby-players'), s.players);
    $('player-count').textContent = s.players.length ? '· ' + s.players.length : '';
  }

  function renderBoardZone(s) {
    var show = s.phase === 'board' && !!s.board;
    $('board-zone').hidden = !show;
    if (!show) return;
    var title = $('board-title');
    title.replaceChildren();
    var chooser = s.board.chooser;
    if (chooser) title.append(S.avatar(chooser.nickname), document.createTextNode('Выбирает '), S.el('b', '', chooser.nickname));
    else title.append(document.createTextNode('Выбрать может любой игрок'));
    title.append(S.el('span', 'left', 'осталось ' + s.board.left));
    S.renderJeopardy($('board'), s.board, {
      canPick: true,
      onPick: function (cell) { send('pick_question', { question_id: cell.id }); }
    });
  }

  function renderGame(s) {
    var q = s.phase === 'board' ? null : s.question;
    var buzzer = !!q && (q.round_type === 'buzzer' || q.round_type === 'board');

    $('phase-pill').dataset.phase = s.phase;
    $('phase-label').textContent = PHASE_LABEL[s.phase] || s.phase;
    renderBoardZone(s);
    var cat = $('q-cat');
    cat.hidden = !(q && q.round_type === 'board' && q.category);
    cat.textContent = q && q.category ? q.category + ' за ' + q.points : '';

    var meta = $('q-meta');
    meta.replaceChildren();
    if (q) {
      meta.append(
        S.el('span', 'tag', 'Вопрос ' + q.number + ' из ' + s.total_questions),
        S.el('span', 'tag', q.round_title + ' · ' + (ROUND_LABEL[q.round_type] || q.round_type)),
        S.el('span', 'tag lime', q.points + ' очк.')
      );
    }
    $('q-text').textContent = q ? q.text : '';

    var img = $('q-image');
    if (q && q.image_url) {
      img.src = q.image_url;
      img.hidden = false;
    } else {
      img.removeAttribute('src');
      img.hidden = true;
    }

    var qid = q ? q.id : null;
    if (qid !== lastQuestionId) {
      lastQuestionId = qid;
      if (q) {
        S.retrigger($('q-text'), 'enter');
        S.retrigger(img, 'enter');
      }
    }

    // Нажатие на кнопку: решение ведущего.
    var showBuzz = buzzer && s.phase === 'locked' && !!s.locked_by;
    $('buzz-box').hidden = !showBuzz;
    if (showBuzz) {
      $('buzz-name').textContent = s.locked_by.nickname;
      $('buzz-avatar').replaceChildren(S.avatar(s.locked_by.nickname));
      $('buzz-stakes').textContent = q.penalty
        ? 'Верно: +' + q.points + ' · неверно: −' + q.points
        : 'Верно: +' + q.points;
    }

    var answers = (s.host && s.host.answers) || [];
    $('answers-box').hidden = !(q && !buzzer && answers.length > 0);
    $('answers-count').textContent = answers.length ? '· ' + answers.length : '';
    renderAnswers(answers);

    $('reveal-box').hidden = s.phase !== 'revealed';
    $('reveal-answer').textContent = s.reveal ? (s.reveal.correct_answer || '—') : '';
    var why = (s.reveal && s.reveal.explanation) || '';
    $('reveal-why').textContent = why;
    $('reveal-why').hidden = !why;

    $('btn-next').textContent = s.phase === 'board'
      ? 'Выбирают вопрос на табло…'
      : (s.question_number === 0 && !s.board ? '▶ Открыть первый вопрос' : '▶ Дальше');
    $('btn-next').disabled = !(s.phase === 'idle' || s.phase === 'revealed');
    $('btn-skip').hidden = s.phase !== 'board';
    $('btn-reveal').disabled = !(s.phase === 'open' || s.phase === 'locked');
    $('btn-correct').disabled = s.phase !== 'locked';
    $('btn-wrong').disabled = s.phase !== 'locked';

    S.showTimer($('timer'), clock, state);
  }

  function renderAnswers(answers) {
    var list = $('answers');
    list.replaceChildren();
    answers.forEach(function (a) {
      var li = S.el('li');
      if (a.is_correct === true) li.classList.add('ok');
      else if (a.is_correct === false) li.classList.add('bad');
      li.append(
        S.avatar(a.nickname),
        S.el('span', 'who', a.nickname),
        S.el('span', 'said', a.text + (a.confident ? ' 🔥×2' : '')),
        button('✔', 'btn ok small', function () { send('judge_answer', { answer_id: a.id, correct: true }); }, 'Засчитать'),
        button('✘', 'btn bad small', function () { send('judge_answer', { answer_id: a.id, correct: false }); }, 'Не засчитывать')
      );
      list.append(li);
    });
  }

  S.bindCopy($('btn-copy-link'), cfg.joinUrl);
  $('btn-start').onclick = function () { send('start_game'); };
  $('btn-next').onclick = function () { send('open_question'); };
  $('btn-reveal').onclick = function () { send('reveal'); };
  $('btn-skip').onclick = function () {
    if (confirm('Закончить табло? Несыгранные вопросы пропадут.')) send('skip_round');
  };
  $('btn-correct').onclick = function () { send('judge_buzz', { correct: true }); };
  $('btn-wrong').onclick = function () { send('judge_buzz', { correct: false }); };
  $('btn-finish').onclick = function () {
    if (confirm('Завершить игру? Отвечать после этого будет нельзя.')) send('finish_game');
  };

  setInterval(function () { S.showTimer($('timer'), clock, state); }, 100);
})();
