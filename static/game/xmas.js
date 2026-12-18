/* Новогоднее оформление: падающий снег (canvas за карточками) и гирлянда вдоль верха страницы.
   Включается классом theme-xmas на <html>. SofaXmas.set(true/false) — для предпросмотра в редакторе. */
window.SofaXmas = (function () {
  'use strict';

  var root = document.documentElement;
  var REDUCED = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  var SVG = 'http://www.w3.org/2000/svg';
  var canvas = null;
  var garland = null;
  var flakes = [];
  var running = false;
  var raf = 0;

  // ---------- снег ----------

  function makeFlake(w, h, anywhere) {
    var r = 0.8 + Math.random() * 2.6;
    return {
      x: Math.random() * w,
      y: anywhere ? Math.random() * h : -10,
      r: r,
      vy: 0.25 + r * 0.32 + Math.random() * 0.3,
      sway: Math.random() * Math.PI * 2,
      swaySpeed: 0.005 + Math.random() * 0.015,
      alpha: 0.45 + Math.random() * 0.5
    };
  }

  function resizeSnow() {
    if (!canvas) return;
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(window.innerWidth * dpr);
    canvas.height = Math.round(window.innerHeight * dpr);
    canvas.getContext('2d').setTransform(dpr, 0, 0, dpr, 0, 0);
    // Плотность от площади экрана: на телефоне ~45 снежинок, на проекторе до 170.
    var want = Math.min(170, Math.max(35, Math.round(window.innerWidth * window.innerHeight / 11000)));
    while (flakes.length < want) flakes.push(makeFlake(window.innerWidth, window.innerHeight, true));
    flakes.length = want;
  }

  function drawSnow() {
    if (!running) return;
    var ctx = canvas.getContext('2d');
    var w = window.innerWidth;
    var h = window.innerHeight;
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#ffffff';
    for (var i = 0; i < flakes.length; i++) {
      var f = flakes[i];
      f.sway += f.swaySpeed;
      f.y += f.vy;
      f.x += Math.sin(f.sway) * 0.45;
      if (f.y > h + 6) { flakes[i] = makeFlake(w, h, false); continue; }
      if (f.x < -6) f.x = w + 6; else if (f.x > w + 6) f.x = -6;
      ctx.globalAlpha = f.alpha;
      ctx.beginPath();
      ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
    raf = requestAnimationFrame(drawSnow);
  }

  // ---------- гирлянда ----------

  function svg(tag, attrs) {
    var node = document.createElementNS(SVG, tag);
    Object.keys(attrs).forEach(function (k) { node.setAttribute(k, attrs[k]); });
    return node;
  }

  function buildGarland() {
    if (!garland) return;
    var w = window.innerWidth;
    var span = w < 600 ? 90 : 130;          // ширина одного провиса провода
    var sag = w < 600 ? 14 : 20;
    var count = Math.max(2, Math.round(w / span));
    span = w / count;
    garland.replaceChildren();
    garland.setAttribute('viewBox', '0 0 ' + w + ' 46');
    var d = '';
    var bulbs = [];
    for (var i = 0; i < count; i++) {
      var x0 = i * span;
      var x1 = x0 + span;
      var cx = x0 + span / 2;
      d += (i === 0 ? 'M' + x0 + ' 2' : '') + ' Q' + cx + ' ' + (2 + sag * 2) + ' ' + x1 + ' 2';
      // лампочки на провисе: точки квадратичной кривой при t = 0.2, 0.5, 0.8
      [0.2, 0.5, 0.8].forEach(function (t) {
        var x = (1 - t) * (1 - t) * x0 + 2 * (1 - t) * t * cx + t * t * x1;
        var y = (1 - t) * (1 - t) * 2 + 2 * (1 - t) * t * (2 + sag * 2) + t * t * 2;
        bulbs.push([x, y]);
      });
    }
    garland.append(svg('path', { d: d, class: 'wire' }));
    bulbs.forEach(function (p, index) {
      var g = svg('g', { transform: 'translate(' + p[0].toFixed(1) + ' ' + p[1].toFixed(1) + ')' });
      g.append(svg('rect', { x: -2.5, y: 0, width: 5, height: 4, rx: 1, class: 'cap' }));
      g.append(svg('ellipse', { cx: 0, cy: 9, rx: 4.2, ry: 6.5, class: 'bulb c' + (index % 4) }));
      garland.append(g);
    });
  }

  // ---------- включение ----------

  var resizeTimer = 0;
  function onResize() {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () { resizeSnow(); buildGarland(); }, 150);
  }

  function onVisibility() {
    if (!canvas) return;
    if (document.hidden) { running = false; cancelAnimationFrame(raf); }
    else if (!running && root.classList.contains('theme-xmas') && !REDUCED) { running = true; drawSnow(); }
  }

  function enable() {
    if (!garland) {
      garland = svg('svg', { class: 'xmas-garland', 'aria-hidden': 'true', preserveAspectRatio: 'none' });
      document.body.append(garland);
    }
    buildGarland();
    if (!REDUCED) {
      if (!canvas) {
        canvas = document.createElement('canvas');
        canvas.className = 'xmas-snow';
        canvas.setAttribute('aria-hidden', 'true');
        var bg = document.querySelector('.bg');
        if (bg) bg.after(canvas); else document.body.prepend(canvas);
      }
      resizeSnow();
      if (!running) { running = true; drawSnow(); }
    }
    window.addEventListener('resize', onResize);
    document.addEventListener('visibilitychange', onVisibility);
  }

  function disable() {
    running = false;
    cancelAnimationFrame(raf);
    if (canvas) { canvas.remove(); canvas = null; }
    if (garland) { garland.remove(); garland = null; }
    flakes = [];
    window.removeEventListener('resize', onResize);
    document.removeEventListener('visibilitychange', onVisibility);
  }

  function set(on) {
    root.classList.toggle('theme-xmas', !!on);
    if (on) enable(); else disable();
  }

  function isOn() { return root.classList.contains('theme-xmas'); }

  if (isOn()) enable();

  // Галочка «Новогоднее оформление» в форме квиза сразу показывает тему.
  var toggle = document.querySelector('input[name="christmas"]');
  if (toggle) toggle.addEventListener('change', function () { set(toggle.checked); });

  return { set: set, isOn: isOn };
})();
