(function () {
  'use strict';

  var S = window.Sofa;
  var $ = S.$;
  var cfg = JSON.parse($('game-config').textContent);
  var clock = S.createClock();
  var state = null;
  var previous = { status: null, phase: null, questionId: null, answered: 0 };
  var lastTick = null;
  var host = null;           // сокет ведущего, если экран открыл сам ведущий

  var PHASE_LABEL = {
    idle: 'Скоро следующий вопрос',
    board: 'Выбор вопроса',
    open: 'Отвечайте!',
    locked: 'Кто-то нажал первым',
    revealed: 'Ответ'
  };

  S.bindSoundToggle($('sound-toggle'));
  S.bindFullscreen($('fullscreen-toggle'));

  S.connect({
    path: cfg.wsPath,
    onStatus: function (text) { S.setConn($('conn'), text); },
    onMessage: function (msg) {
      if (msg.type === 'state') {
        state = msg;
        clock.sync(msg.server_now);
        react(msg);
        render();
        previous = {
          status: msg.status,
          phase: msg.phase,
          questionId: msg.question ? msg.question.id : null,
          answered: msg.answered_player_ids.length
        };
      }
    }
  });

  /** Звуки и конфетти при смене фазы игры. */
  function react(s) {
    var qid = s.question ? s.question.id : null;
    if (s.status === 'running' && s.phase === 'open' && (previous.phase !== 'open' || previous.questionId !== qid)) {
      S.sound.play(previous.phase === 'board' ? 'pick' : 'start');
    }
    if (s.phase === 'open' && previous.phase === 'open' && previous.questionId === qid &&
        s.answered_player_ids.length > previous.answered) {
      S.sound.play('flag');
    }
    if (s.phase === 'locked' && previous.phase !== 'locked') S.sound.play('buzz');
    if (s.phase === 'revealed' && previous.phase !== 'revealed' && previous.status !== null) {
      var anyCorrect = !!s.reveal && s.reveal.results.some(function (r) { return r.is_correct; });
      S.sound.play(anyCorrect ? 'correct' : 'wrong');
      if (anyCorrect) S.confetti({ count: 100 });
    }
    if (s.status === 'finished' && previous.status !== 'finished' && previous.status !== null) {
      S.sound.play('fanfare');
      S.confetti({ count: 280 });
    }
  }

  function render() {
    var s = state;
    if (!s) return;
    var lobby = s.status === 'lobby';
    $('lobby').hidden = !lobby;
    $('game').hidden = s.status !== 'running';
    $('finished').hidden = s.status !== 'finished';
    $('board-card').hidden = lobby;

    if (lobby) {
      S.renderChips($('lobby-players'), s.players);
      $('player-count').textContent = s.players.length ? '· ' + s.players.length : '';
    }
    if (s.status === 'running') renderGame(s);
    if (s.status === 'finished') S.renderPodium($('podium'), s.players);

    S.renderBoard($('scores'), s.players, { limit: 12 });
    renderHostDock(s);
  }

  function renderBoardZone(s) {
    var show = s.phase === 'board' && !!s.board;
    $('board-zone').hidden = !show;
    if (!show) return;
    var title = $('board-title');
    title.replaceChildren();
    var chooser = s.board.chooser;
    if (chooser) {
      title.append(S.avatar(chooser.nickname), document.createTextNode('Выбирает '), S.el('b', '', chooser.nickname));
    } else {
      title.append(document.createTextNode('Выбирайте вопрос!'));
    }
    title.append(S.el('span', 'left', 'осталось ' + s.board.left));
    // Ведущий может выбрать клетку прямо на экране (например, если игрок замешкался).
    S.renderJeopardy($('board'), s.board, {
      canPick: !!host,
      onPick: function (cell) { hostSend('pick_question', { question_id: cell.id }); }
    });
  }

  function renderGame(s) {
    var q = s.phase === 'board' ? null : s.question;
    $('phase-pill').dataset.phase = s.phase;
    $('phase-label').textContent = PHASE_LABEL[s.phase] || '';
    renderBoardZone(s);

    $('q-zone').hidden = !q && s.phase === 'board';
    var meta = $('q-meta');
    meta.replaceChildren();
    if (q) {
      meta.append(
        S.el('span', 'tag', 'Вопрос ' + q.number + ' из ' + s.total_questions),
        S.el('span', 'tag', q.round_title + ' · ' + (S.ROUND_LABEL[q.round_type] || q.round_type)),
        S.el('span', 'tag lime', q.points + ' очк.')
      );
    }
    var cat = $('q-cat');
    cat.hidden = !(q && q.round_type === 'board' && q.category);
    cat.textContent = q && q.category ? q.category + ' за ' + q.points : '';
    $('q-text').textContent = q ? q.text : '';
    if (q && previous.questionId !== q.id) {
      S.retrigger($('q-text'), 'enter');
      S.retrigger(cat, 'enter');
    }

    var img = $('q-image');
    if (q && q.image_url) {
      img.src = q.image_url;
      img.hidden = false;
    } else {
      img.removeAttribute('src');
      img.hidden = true;
    }

    var locked = s.phase === 'locked' && !!s.locked_by;
    $('locked-box').hidden = !locked;
    if (locked) {
      $('locked-name').textContent = s.locked_by.nickname;
      $('locked-avatar').replaceChildren(S.avatar(s.locked_by.nickname));
    }

    var tf = !!q && q.round_type === 'truefalse';
    renderFlags(s, tf);

    var reveal = $('reveal-box');
    reveal.hidden = !q || s.phase !== 'revealed' || !s.reveal || tf;
    if (!reveal.hidden) {
      $('reveal-answer').textContent = s.reveal.correct_answer || '—';
      var list = $('reveal-results');
      list.replaceChildren();
      s.reveal.results.forEach(function (r) {
        var li = S.el('li', r.is_correct ? 'ok' : 'bad');
        var pts = r.points > 0 ? ' +' + r.points : (r.points < 0 ? ' −' + Math.abs(r.points) : '');
        li.append(S.avatar(r.nickname), S.el('span', '', r.nickname + pts));
        list.append(li);
      });
    }
    S.showTimer($('timer'), clock, s);
  }

  /**
   * «Правда или миф»: пока идёт время, видно только, кто поднял флажок (цвет скрыт).
   * После ответа флажки «переворачиваются»: зелёный — правда, красный — миф.
   */
  function renderFlags(s, tf) {
    var box = $('flags-box');
    var show = tf && (s.phase === 'open' || s.phase === 'revealed');
    box.hidden = !show;
    if (!show) return;

    var revealed = s.phase === 'revealed' && !!s.reveal;
    var byPlayer = {};
    if (revealed) s.reveal.results.forEach(function (r) { byPlayer[r.player_id] = r; });
    var raised = s.answered_player_ids;

    var key = JSON.stringify([s.question.id, revealed, raised, revealed ? s.reveal.results : null,
      s.players.map(function (p) { return [p.id, p.is_connected]; })]);
    if (box._key === key) return;
    var flip = revealed && box._revealedFor !== s.question.id;
    box._key = key;
    if (revealed) box._revealedFor = s.question.id;

    var verdict = $('tf-verdict');
    verdict.hidden = !revealed;
    var why = (revealed && s.reveal.explanation) || '';
    $('tf-why').textContent = why;
    $('tf-why').hidden = !why;
    var tally = $('tf-tally');
    tally.hidden = !revealed;
    if (revealed) {
      var v = s.reveal.verdict;
      verdict.className = 'tf-verdict ' + (v || '');
      verdict.replaceChildren(S.flag(v), S.el('span', '', 'Это ' + (S.CHOICE_LABEL[v] || s.reveal.correct_answer).toLowerCase() + '!'));
      if (flip) S.retrigger(verdict, 'enter');
      var t = s.reveal.tally || { truth: 0, myth: 0 };
      var total = t.truth + t.myth;
      $('tally-truth').textContent = String(t.truth);
      $('tally-myth').textContent = String(t.myth);
      $('tally-bar').style.width = (total ? Math.round(100 * t.truth / total) : 50) + '%';
    }

    var online = s.players.filter(function (p) { return p.is_connected || raised.indexOf(p.id) !== -1; });
    $('flags-count').textContent = revealed
      ? 'Угадали: ' + s.reveal.results.filter(function (r) { return r.is_correct; }).length + ' из ' + s.reveal.results.length
      : 'Флажков поднято: ' + raised.length + ' из ' + online.length;

    var list = $('flags');
    list.replaceChildren();
    online.forEach(function (p, i) {
      var r = byPlayer[p.id];
      var up = raised.indexOf(p.id) !== -1;
      var li = S.el('li', up ? 'up' : 'down');
      if (r) {
        li.classList.add(r.is_correct ? 'ok' : 'bad');
        if (flip) {
          li.classList.add('flip');
          li.style.animationDelay = (i * 0.06) + 's';
        }
      }
      li.append(S.flag(r ? r.choice : null), S.avatar(p.nickname), S.el('span', 'nm', p.nickname));
      if (r && r.confident) li.append(S.el('span', 'fire', '🔥×2'));
      if (r && r.points) li.append(S.el('span', 'pts', (r.points > 0 ? '+' : '−') + Math.abs(r.points)));
      list.append(li);
    });
  }

  // ---------- управление с экрана (только для ведущего) ----------

  function hostSend(action, payload) {
    if (!host) return false;
    return host.send(action, payload);
  }

  /** Главное действие: одна кнопка (и пробел / стрелка / кликер) ведёт всю игру. */
  function primaryAction(s) {
    if (!s) return null;
    if (s.status === 'lobby') return { label: '▶ Начать игру', action: 'start_game', hint: 'начать игру' };
    if (s.status !== 'running') return null;
    if (s.phase === 'open') return { label: '⏹ Показать ответ', action: 'reveal', hint: 'показать ответ' };
    if (s.phase === 'locked') return { label: 'Решите: верно или нет', action: null, hint: '1 — верно, 2 — неверно' };
    if (s.phase === 'board') return { label: 'Выбирают вопрос…', action: null, hint: 'клик по клетке — выбрать за игрока' };
    var first = s.question_number === 0 && !s.board;
    return { label: first ? '▶ Первый вопрос' : '▶ Дальше', action: 'open_question', hint: 'следующий вопрос' };
  }

  function renderHostDock(s) {
    if (!host) return;
    var dock = $('host-dock');
    dock.hidden = s.status === 'finished';
    var p = primaryAction(s);
    var primary = $('h-primary');
    primary.textContent = p ? p.label : '';
    primary.disabled = !p || !p.action;
    $('h-hint').textContent = p ? p.hint : '';
    var locked = s.phase === 'locked';
    $('h-correct').hidden = !locked;
    $('h-wrong').hidden = !locked;
    $('h-skip').hidden = !(s.status === 'running' && s.phase === 'board');
    $('h-finish').hidden = s.status !== 'running';
  }

  function runPrimary() {
    var p = primaryAction(state);
    if (p && p.action) hostSend(p.action);
  }

  if (cfg.hostWsPath) {
    host = S.connect({
      path: cfg.hostWsPath,
      onStatus: function () { /* статус показывает основной сокет */ },
      onMessage: function (msg) {
        // Состояние ведущего (с ответами игроков) на проектор не выводим — только ошибки.
        if (msg.type === 'error') S.toast(msg.message);
      },
      onFatal: function () {
        host = null;
        var dock = $('host-dock');
        if (dock) dock.hidden = true;
      }
    });
    document.body.classList.add('with-dock');

    $('h-primary').onclick = runPrimary;
    $('h-correct').onclick = function () { hostSend('judge_buzz', { correct: true }); };
    $('h-wrong').onclick = function () { hostSend('judge_buzz', { correct: false }); };
    $('h-skip').onclick = function () {
      if (confirm('Закончить табло? Несыгранные вопросы пропадут.')) hostSend('skip_round');
    };
    $('h-finish').onclick = function () {
      if (confirm('Завершить игру? Отвечать после этого будет нельзя.')) hostSend('finish_game');
    };

    // Пробел / Enter / → / PageDown (так листают презентационные кликеры) — главное действие.
    document.addEventListener('keydown', function (e) {
      if (e.repeat || e.altKey || e.ctrlKey || e.metaKey) return;
      var tag = (e.target && e.target.tagName) || '';
      if (tag === 'INPUT' || tag === 'TEXTAREA') return;
      var k = e.key;
      if (k === ' ' || k === 'Enter' || k === 'ArrowRight' || k === 'PageDown') {
        if (tag === 'BUTTON' && (k === ' ' || k === 'Enter')) return;  // фокус на кнопке — пусть нажмётся она
        e.preventDefault();
        runPrimary();
      } else if (state && state.phase === 'locked' && (k === '1' || k === '+')) {
        hostSend('judge_buzz', { correct: true });
      } else if (state && state.phase === 'locked' && (k === '2' || k === '-')) {
        hostSend('judge_buzz', { correct: false });
      }
    });
  }

  setInterval(function () {
    var left = S.showTimer($('timer'), clock, state);
    if (left !== null && left <= 5 && left > 0 && left !== lastTick) S.sound.play('tick');
    lastTick = left;
  }, 100);
})();
