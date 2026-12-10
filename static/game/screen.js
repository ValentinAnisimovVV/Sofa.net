(function () {
  'use strict';

  var S = window.Sofa;
  var $ = S.$;
  var cfg = JSON.parse($('game-config').textContent);
  var clock = S.createClock();
  var state = null;
  var previous = { status: null, phase: null, questionId: null };
  var lastTick = null;

  var PHASE_LABEL = {
    idle: 'Скоро следующий вопрос',
    open: 'Отвечайте!',
    locked: 'Кто-то нажал первым',
    revealed: 'Ответ'
  };
  var ROUND_LABEL = { buzzer: 'кнопка', sync: 'синхрон', emoji: 'эмодзи-ребус', media: 'по картинке' };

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
          questionId: msg.question ? msg.question.id : null
        };
      }
    }
  });

  /** Звуки и конфетти при смене фазы игры. */
  function react(s) {
    var qid = s.question ? s.question.id : null;
    if (s.status === 'running' && s.phase === 'open' && (previous.phase !== 'open' || previous.questionId !== qid)) {
      S.sound.play('start');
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
  }

  function renderGame(s) {
    var q = s.question;
    $('phase-pill').dataset.phase = s.phase;
    $('phase-label').textContent = PHASE_LABEL[s.phase] || '';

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
    if (q && previous.questionId !== q.id) S.retrigger($('q-text'), 'enter');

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

    var reveal = $('reveal-box');
    reveal.hidden = s.phase !== 'revealed' || !s.reveal;
    if (!reveal.hidden) {
      $('reveal-answer').textContent = s.reveal.correct_answer || '—';
      var list = $('reveal-results');
      list.replaceChildren();
      s.reveal.results.forEach(function (r) {
        var li = S.el('li', r.is_correct ? 'ok' : 'bad');
        li.append(S.avatar(r.nickname), S.el('span', '', r.nickname + (r.is_correct ? ' +' + r.points : '')));
        list.append(li);
      });
    }
    S.showTimer($('timer'), clock, s);
  }

  setInterval(function () {
    var left = S.showTimer($('timer'), clock, state);
    if (left !== null && left <= 5 && left > 0 && left !== lastTick) S.sound.play('tick');
    lastTick = left;
  }, 100);
})();
