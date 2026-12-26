/* Редактор раунда (templates/quizzes/round_form.html).
 *
 * Всё строится поверх обычного Django-formset с префиксом «q»: сервер видит те же поля,
 * что и без JavaScript. Скрипт только добавляет удобства:
 *  - «Своя игра» — таблица «темы × цены»: клетка = вопрос (поля category и points);
 *  - «Правда или миф» — две кнопки вместо ввода текста;
 *  - эмодзи-ребус — крупный предпросмотр и быстрая вставка эмодзи;
 *  - другие верные варианты ответа — чипами;
 *  - «＋ Добавить вопрос» без перезагрузки страницы.
 * Текст вставляется только как текст (textContent), без innerHTML.
 */
(function () {
  'use strict';

  var form = document.getElementById('round-editor');
  if (!form) return;

  var PREFIX = 'q';
  var list = document.getElementById('q-list');
  var template = document.getElementById('q-template');
  var totalInput = form.querySelector('[name="' + PREFIX + '-TOTAL_FORMS"]');
  var maxInput = form.querySelector('[name="' + PREFIX + '-MAX_NUM_FORMS"]');
  var boardSection = document.getElementById('board-editor');
  var table = document.getElementById('beditor');
  var warning = document.getElementById('board-warning');
  var dialog = document.getElementById('cell-dialog');
  var dialogBody = document.getElementById('cell-dialog-body');
  var dialogTitle = document.getElementById('cell-dialog-title');
  var addButton = document.getElementById('add-question');
  var roundPoints = form.querySelector('[name="round-points"]');
  var HOST_JUDGED = { buzzer: true, board: true };
  var MAX_QUESTIONS = 100;

  var dirty = false;
  var listView = false;          // в «Своей игре» можно переключиться на обычный список

  form.classList.add('js-on');
  addButton.hidden = false;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function button(className, text, label) {
    var b = el('button', className, text);
    b.type = 'button';
    if (label) b.setAttribute('aria-label', label);
    return b;
  }

  // ---------- карточки вопросов (формы formset) ----------

  function cards() { return Array.prototype.slice.call(form.querySelectorAll('.q-card')); }
  function field(card, name) { return card.querySelector('[name$="-' + name + '"]'); }
  function val(card, name) { var f = field(card, name); return f ? f.value.trim() : ''; }
  function setVal(card, name, value) { var f = field(card, name); if (f) f.value = value; }

  function isDeleted(card) { var d = field(card, 'DELETE'); return !!(d && d.checked); }
  function isExisting(card) { return card.dataset.existing === '1'; }
  function hasImage(card) {
    var f = field(card, 'image');
    return !!((f && f.files && f.files.length) || card.querySelector('.q-thumb'));
  }
  function isBlank(card) {
    return !isExisting(card) && !val(card, 'text') && !val(card, 'correct_answer') &&
      !val(card, 'acceptable_answers') && !val(card, 'explanation') && !hasImage(card);
  }
  function hasErrors(card) { return card.classList.contains('has-error'); }

  /** Новая пустая форма из <template>: __prefix__ → следующий номер формы. */
  function addCard() {
    var index = parseInt(totalInput.value, 10) || 0;
    var max = Math.min(MAX_QUESTIONS, parseInt(maxInput && maxInput.value, 10) || MAX_QUESTIONS);
    if (cards().filter(function (c) { return !isDeleted(c); }).length >= max) {
      alert('В раунде может быть не больше ' + MAX_QUESTIONS + ' вопросов.');
      return null;
    }
    var fragment = template.content.cloneNode(true);
    fragment.querySelectorAll('*').forEach(function (node) {
      ['name', 'id', 'for', 'aria-describedby'].forEach(function (attr) {
        var v = node.getAttribute(attr);
        if (v && v.indexOf('__prefix__') !== -1) node.setAttribute(attr, v.split('__prefix__').join(String(index)));
      });
    });
    var card = fragment.querySelector('.q-card');
    list.append(card);
    totalInput.value = String(index + 1);
    enhance(card);
    return card;
  }

  /** Убирает вопрос: сохранённый помечается на удаление, новый очищается (Django его пропустит). */
  function clearCard(card) {
    if (isExisting(card)) {
      var d = field(card, 'DELETE');
      if (d) d.checked = true;
      card.classList.add('deleted');
    } else {
      ['category', 'text', 'correct_answer', 'acceptable_answers', 'explanation', 'points', 'time_limit', 'ORDER'].forEach(function (n) {
        setVal(card, n, '');
      });
      var img = field(card, 'image');
      if (img) img.value = '';
      if (card._sync) card._sync();
    }
  }

  // ---------- «Правда или миф»: две кнопки ----------

  var TRUTH = ['правда', 'да', 'верно', 'истина', 'true', 'truth'];
  var MYTH = ['миф', 'ложь', 'нет', 'неверно', 'неправда', 'false', 'myth'];
  function truthOf(text) {
    var t = (text || '').toLowerCase().replace(/ё/g, 'е').replace(/[^\p{L}\p{N}\s]/gu, '').trim();
    if (TRUTH.indexOf(t) !== -1) return 'truth';
    if (MYTH.indexOf(t) !== -1) return 'myth';
    return null;
  }

  function enhanceTruth(card) {
    var input = field(card, 'correct_answer');
    if (!input) return;
    input.classList.add('answer-input');
    var group = el('div', 'tf-pick');
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', 'Правда или миф');
    var truth = button('tf-choice truth', '✔ Правда');
    var myth = button('tf-choice myth', '✘ Миф');
    function paint() {
      var v = truthOf(input.value);
      truth.setAttribute('aria-pressed', v === 'truth' ? 'true' : 'false');
      myth.setAttribute('aria-pressed', v === 'myth' ? 'true' : 'false');
    }
    truth.onclick = function () { input.value = 'Правда'; paint(); changed(card); };
    myth.onclick = function () { input.value = 'Миф'; paint(); changed(card); };
    input.addEventListener('input', paint);
    group.append(truth, myth);
    input.after(group);
    paint();
    return paint;
  }

  // ---------- эмодзи-ребус ----------

  var EMOJI = ['🎄', '🎅', '❄️', '⛄', '🎁', '⭐', '🔔', '🦌', '🍊', '🥂', '🎆', '🕯️',
    '👨', '👩', '👶', '👑', '❤️', '💔', '🔥', '💧', '🌙', '☀️', '🏠', '🚗',
    '✈️', '🚢', '🐶', '🐱', '🐻', '🦁', '🐟', '🍎', '🍕', '🎵', '🎬', '📚',
    '⚽', '💰', '⏰', '🌍', '➕', '➡️', '❓', '❗', '1️⃣', '2️⃣', '3️⃣'];

  function enhanceEmoji(card) {
    var tools = card.querySelector('.emoji-tools');
    var text = field(card, 'text');
    if (!tools || !text) return;
    tools.hidden = false;
    var preview = tools.querySelector('.emoji-preview');
    var palette = tools.querySelector('.emoji-palette');
    function paint() {
      preview.textContent = text.value.trim() || 'Здесь появится ребус крупно, как на экране';
      preview.classList.toggle('placeholder', !text.value.trim());
    }
    EMOJI.forEach(function (e) {
      var b = button('emoji-key', e, 'Вставить ' + e);
      b.onclick = function () {
        var start = text.selectionStart != null ? text.selectionStart : text.value.length;
        var end = text.selectionEnd != null ? text.selectionEnd : text.value.length;
        text.value = text.value.slice(0, start) + e + text.value.slice(end);
        text.focus();
        text.selectionStart = text.selectionEnd = start + e.length;
        paint();
        changed(card);
      };
      palette.append(b);
    });
    text.addEventListener('input', paint);
    paint();
    return paint;
  }

  // ---------- другие верные варианты — чипами ----------

  function enhanceChips(card) {
    var area = field(card, 'acceptable_answers');
    if (!area) return;
    area.classList.add('chips-source');
    var box = el('div', 'chip-input field');
    var chips = el('span', 'chip-list');
    var input = el('input');
    input.type = 'text';
    input.maxLength = 300;
    input.placeholder = 'Вариант и Enter';
    input.setAttribute('aria-label', 'Добавить верный вариант ответа');
    box.append(chips, input);
    area.after(box);
    var help = area.closest('.form-row') && area.closest('.form-row').querySelector('.help');
    if (help) help.textContent = 'Впишите вариант и нажмите Enter. Регистр, «ё» и знаки препинания не важны.';

    function values() {
      return area.value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
    }
    function paint() {
      chips.replaceChildren();
      values().forEach(function (v, i) {
        var chip = el('span', 'vchip');
        chip.append(el('span', '', v));
        var x = button('vchip-x', '✕', 'Убрать вариант «' + v + '»');
        x.onclick = function () {
          var rest = values();
          rest.splice(i, 1);
          area.value = rest.join('\n');
          paint();
          changed(card);
          input.focus();
        };
        chip.append(x);
        chips.append(chip);
      });
    }
    function commit() {
      var parts = input.value.split(/[;\n]/).map(function (s) { return s.trim(); }).filter(Boolean);
      if (!parts.length) return;
      var all = values();
      parts.forEach(function (p) { if (all.indexOf(p) === -1) all.push(p); });
      area.value = all.join('\n');
      input.value = '';
      paint();
      changed(card);
    }
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ';') { e.preventDefault(); commit(); }
      else if (e.key === 'Backspace' && !input.value && values().length) {
        var rest = values(); rest.pop(); area.value = rest.join('\n'); paint(); changed(card);
      }
    });
    input.addEventListener('blur', commit);
    box.addEventListener('click', function (e) { if (e.target === box || e.target === chips) input.focus(); });
    paint();
    return paint;
  }

  function enhance(card) {
    if (card._enhanced) return;
    card._enhanced = true;
    var painters = [enhanceTruth(card), enhanceEmoji(card), enhanceChips(card)].filter(Boolean);
    card._sync = function () { painters.forEach(function (p) { p(); }); };
    card.addEventListener('input', function () { changed(card); });
    card.addEventListener('change', function () { changed(card); });
  }

  function changed(card) {
    dirty = true;
    if (card && card._cell) renderBoardSoon();
  }

  // ---------- тип раунда ----------

  function currentType() {
    var checked = form.querySelector('[name="round-round_type"]:checked');
    return checked ? checked.value : form.dataset.type;
  }

  function applyType() {
    var type = currentType();
    form.dataset.type = type;
    form.classList.toggle('judged', !!HOST_JUDGED[type]);
    var board = type === 'board' && !listView;
    boardSection.hidden = !board;
    form.classList.toggle('board-mode', board);
    form.querySelectorAll('[data-action="board-view"]').forEach(function (b) { b.hidden = type !== 'board'; });
    if (board) buildBoard();
  }

  form.querySelectorAll('[name="round-round_type"]').forEach(function (radio) {
    radio.addEventListener('change', function () {
      // Подсказка: у «Своей игры» штраф за ошибку по умолчанию есть.
      var penalty = form.querySelector('[name="round-wrong_penalty"]');
      if (radio.value === 'board' && penalty && !dirty) penalty.checked = true;
      listView = false;
      dirty = true;
      applyType();
    });
  });

  // ---------- «Своя игра»: таблица ----------

  /* Модель табло: rows — темы по порядку, prices — цены по возрастанию,
     rows[i].cells[price] — карточка вопроса этой клетки. */
  var model = null;

  function defaultPoints() { return parseInt(roundPoints && roundPoints.value, 10) || 100; }
  function cardPrice(card) {
    var p = parseInt(val(card, 'points'), 10);
    return isNaN(p) ? defaultPoints() : p;
  }

  function buildBoard() {
    var rows = [];
    var byName = {};
    var prices = [];
    var clashes = [];
    cards().forEach(function (card) { card._cell = false; });
    cards().forEach(function (card) {
      if (isDeleted(card) || isBlank(card)) return;
      var name = val(card, 'category');
      var price = cardPrice(card);
      if (!(name in byName)) { byName[name] = rows.length; rows.push({ name: name, cells: {} }); }
      var row = rows[byName[name]];
      if (prices.indexOf(price) === -1) prices.push(price);
      if (row.cells[price]) { clashes.push((name || 'без темы') + ' · ' + price); return; }
      row.cells[price] = card;
      card._cell = true;
    });
    if (!rows.length) {
      // Пустой раунд: заготовка 5 тем × 5 цен.
      var defaults = (form.dataset.boardPoints || '100,200,300,400,500').split(',').map(Number);
      prices = defaults;
      for (var i = 1; i <= 5; i++) rows.push({ name: 'Тема ' + i, cells: {} });
    }
    prices.sort(function (a, b) { return a - b; });
    model = { rows: rows, prices: prices };
    warning.hidden = !clashes.length;
    warning.textContent = clashes.length
      ? 'В одной клетке оказалось несколько вопросов (' + clashes.join(', ') + '). ' +
        'Откройте «Показать списком» и поменяйте тему или очки у лишних.'
      : '';
    renderBoard();
  }

  var renderTimer = 0;
  function renderBoardSoon() {
    clearTimeout(renderTimer);
    renderTimer = setTimeout(function () { if (!dialog.open) renderBoard(); }, 120);
  }

  function rowLabel(row, index) { return row.name || 'Тема ' + (index + 1); }

  function renderBoard() {
    if (!model || boardSection.hidden) return;
    table.replaceChildren();
    var head = el('thead');
    var hr = el('tr');
    hr.append(el('th', 'corner', 'Темы ↓  Цены →'));
    model.prices.forEach(function (price, col) {
      var th = el('th', 'price-head');
      var input = el('input', 'field price-input');
      input.type = 'number';
      input.min = '0';
      input.max = '10000';
      input.value = String(price);
      input.setAttribute('aria-label', 'Цена столбца ' + (col + 1));
      input.addEventListener('change', function () { setPrice(col, input); });
      var del = button('icon-btn', '✕', 'Удалить столбец ' + price);
      del.onclick = function () { removeColumn(col); };
      th.append(input, del);
      hr.append(th);
    });
    var addCol = button('btn small', '＋ Цена', 'Добавить столбец с ценой');
    addCol.onclick = addColumn;
    var thAdd = el('th', 'add-col');
    thAdd.append(addCol);
    hr.append(thAdd);
    head.append(hr);

    var body = el('tbody');
    model.rows.forEach(function (row, r) {
      var tr = el('tr');
      var th = el('th', 'theme-head');
      th.scope = 'row';
      var name = el('input', 'field theme-input');
      name.type = 'text';
      name.maxLength = 100;
      name.value = row.name;
      name.placeholder = 'Тема ' + (r + 1);
      name.setAttribute('aria-label', 'Название темы ' + (r + 1));
      name.addEventListener('input', function () { renameRow(r, name); });
      var del = button('icon-btn', '✕', 'Удалить тему ' + rowLabel(row, r));
      del.onclick = function () { removeRow(r); };
      th.append(name, del);
      tr.append(th);
      model.prices.forEach(function (price) {
        var td = el('td');
        var card = row.cells[price];
        var cell = button('bcell');
        var status = !card ? 'is-empty' : hasErrors(card) ? 'is-error' : 'is-filled';
        cell.classList.add(status);
        if (card) {
          var text = val(card, 'text');
          cell.append(el('span', 'bcell-q', text || '(без текста)'));
          var answer = val(card, 'correct_answer');
          if (answer) cell.append(el('span', 'bcell-a', answer));
          if (hasImage(card)) cell.append(el('span', 'bcell-img', '🖼'));
        } else {
          cell.append(el('span', 'bcell-plus', '＋'));
        }
        cell.setAttribute('aria-label', rowLabel(row, r) + ', ' + price + ': ' +
          (card ? 'изменить вопрос' : 'добавить вопрос'));
        cell.onclick = function () { openCell(r, price); };
        td.append(cell);
        tr.append(td);
      });
      tr.append(el('td', 'add-col'));
      body.append(tr);
    });
    var addTr = el('tr', 'add-row');
    var addTh = el('th');
    var addRowBtn = button('btn small', '＋ Тема');
    addRowBtn.onclick = addRow;
    addTh.append(addRowBtn);
    addTr.append(addTh);
    body.append(addTr);
    table.append(head, body);
  }

  function rowCards(row) { return Object.keys(row.cells).map(function (k) { return row.cells[k]; }); }

  function renameRow(r, input) {
    var row = model.rows[r];
    row.name = input.value.trim();
    rowCards(row).forEach(function (card) { setVal(card, 'category', row.name); });
    var same = model.rows.filter(function (other) { return other.name && other.name === row.name; }).length > 1;
    input.classList.toggle('invalid', same);
    input.title = same ? 'Такая тема уже есть — на табло строки сольются' : '';
    dirty = true;
  }

  function setPrice(col, input) {
    var old = model.prices[col];
    var price = parseInt(input.value, 10);
    if (isNaN(price) || price < 0 || price > 10000) { input.value = String(old); return; }
    if (price !== old && model.prices.indexOf(price) !== -1) {
      alert('Столбец с ценой ' + price + ' уже есть.');
      input.value = String(old);
      return;
    }
    model.prices[col] = price;
    model.rows.forEach(function (row) {
      if (row.cells[old]) {
        row.cells[price] = row.cells[old];
        delete row.cells[old];
        setVal(row.cells[price], 'points', String(price));
      }
    });
    model.prices.sort(function (a, b) { return a - b; });
    dirty = true;
    renderBoard();
  }

  function addColumn() {
    var last = model.prices.length ? model.prices[model.prices.length - 1] : 0;
    var step = model.prices.length > 1 ? last - model.prices[model.prices.length - 2] : 100;
    var next = last + (step > 0 ? step : 100);
    while (model.prices.indexOf(next) !== -1) next += 100;
    model.prices.push(next);
    dirty = true;
    renderBoard();
  }

  function addRow() {
    model.rows.push({ name: 'Тема ' + (model.rows.length + 1), cells: {} });
    dirty = true;
    renderBoard();
    var inputs = table.querySelectorAll('.theme-input');
    var last = inputs[inputs.length - 1];
    if (last) { last.focus(); last.select(); }
  }

  function removeRow(r) {
    var row = model.rows[r];
    var filled = rowCards(row).length;
    if (filled && !confirm('Удалить тему «' + rowLabel(row, r) + '» и её вопросы (' + filled + ')?')) return;
    rowCards(row).forEach(function (card) { clearCard(card); card._cell = false; });
    model.rows.splice(r, 1);
    dirty = true;
    renderBoard();
  }

  function removeColumn(col) {
    var price = model.prices[col];
    var filled = model.rows.filter(function (row) { return row.cells[price]; });
    if (filled.length && !confirm('Удалить столбец ' + price + ' и его вопросы (' + filled.length + ')?')) return;
    filled.forEach(function (row) { clearCard(row.cells[price]); row.cells[price]._cell = false; delete row.cells[price]; });
    model.prices.splice(col, 1);
    dirty = true;
    renderBoard();
  }

  // ---------- окно клетки ----------

  var openState = null;   // { card, placeholder, row, price }

  function openCell(r, price) {
    var row = model.rows[r];
    if (!row.name) {
      // Без названия темы клетки на табло попадут в «Без темы» — назовём за пользователя.
      row.name = 'Тема ' + (r + 1);
    }
    var card = row.cells[price];
    if (!card) {
      card = addCard();
      if (!card) return;
      row.cells[price] = card;
      card._cell = true;
    }
    setVal(card, 'category', row.name);
    setVal(card, 'points', String(price));
    var placeholder = document.createComment('q-card');
    card.before(placeholder);
    dialogBody.append(card);
    openState = { card: card, placeholder: placeholder, row: row, price: price };
    dialogTitle.textContent = row.name + ' · ' + price;
    if (dialog.showModal) dialog.showModal(); else dialog.setAttribute('open', '');
    var text = field(card, 'text');
    if (text) text.focus();
  }

  function closeCell() {
    if (!openState) return;
    var s = openState;
    openState = null;
    s.placeholder.replaceWith(s.card);
    if (isBlank(s.card)) {
      // Окно закрыли, ничего не вписав — клетка остаётся пустой.
      clearCard(s.card);
      s.card._cell = false;
      delete s.row.cells[s.price];
    }
    if (dialog.open) { if (dialog.close) dialog.close(); else dialog.removeAttribute('open'); }
    renderBoard();
  }

  function clearOpenCell() {
    if (!openState) return;
    var s = openState;
    if (!isBlank(s.card) && !confirm('Очистить клетку «' + s.row.name + ' · ' + s.price + '»?')) return;
    clearCard(s.card);
    s.card._cell = false;
    delete s.row.cells[s.price];
    openState = null;
    s.placeholder.replaceWith(s.card);
    dialog.close();
    dirty = true;
    renderBoard();
  }

  dialog.addEventListener('cancel', function (e) { e.preventDefault(); closeCell(); });
  dialog.addEventListener('click', function (e) { if (e.target === dialog) closeCell(); });

  // ---------- кнопки ----------

  form.addEventListener('click', function (e) {
    var target = e.target.closest('[data-action]');
    if (!target) return;
    var action = target.dataset.action;
    if (action === 'close-cell') closeCell();
    else if (action === 'clear-cell') clearOpenCell();
    else if (action === 'list-view') { listView = true; applyType(); }
    else if (action === 'board-view') { listView = false; applyType(); boardSection.scrollIntoView({ block: 'start' }); }
  });

  // Enter в однострочном поле не должен отправлять всю форму: в таблице он просто
  // подтверждает ввод, в окне клетки — закрывает окно.
  form.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' || e.target.tagName !== 'INPUT' || e.target.type === 'submit') return;
    if (e.target.closest('.beditor')) {
      e.preventDefault();
      e.target.blur();
    } else if (openState && e.target.closest('#cell-dialog')) {
      e.preventDefault();
      if (!e.target.closest('.chip-input')) closeCell();
    }
  });

  addButton.addEventListener('click', function () {
    var card = addCard();
    if (!card) return;
    if (currentType() === 'board') setVal(card, 'points', String(defaultPoints()));
    card.scrollIntoView({ behavior: 'smooth', block: 'center' });
    var text = field(card, 'text');
    if (text) text.focus({ preventScroll: true });
  });

  // ---------- сохранение ----------

  form.addEventListener('submit', function () {
    if (openState) closeCell();
    if (form.classList.contains('board-mode') && model) {
      // Порядок вопросов = порядок клеток: темы сверху вниз, цены по возрастанию.
      cards().forEach(function (card) { if (!card._cell) setVal(card, 'ORDER', isBlank(card) ? '' : val(card, 'ORDER')); });
      var n = 0;
      var tail = cards().filter(function (c) { return !c._cell && !isDeleted(c) && !isBlank(c); });
      model.rows.forEach(function (row) {
        model.prices.forEach(function (price) {
          var card = row.cells[price];
          if (!card) return;
          n += 1;
          setVal(card, 'category', row.name);
          setVal(card, 'points', String(price));
          setVal(card, 'ORDER', String(n));
        });
      });
      tail.forEach(function (card) { n += 1; setVal(card, 'ORDER', String(n)); });
    }
    dirty = false;
  });

  window.addEventListener('beforeunload', function (e) {
    if (!dirty) return;
    e.preventDefault();
    e.returnValue = '';
  });

  // ---------- старт ----------

  cards().forEach(enhance);
  dirty = false;
  applyType();
  // После неудачного сохранения сразу видно, где ошибка.
  var firstError = form.querySelector('.q-card.has-error');
  if (firstError && !form.classList.contains('board-mode')) firstError.scrollIntoView({ block: 'center' });
})();
