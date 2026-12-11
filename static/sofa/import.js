// Загрузка презентации: большой файл идёт долго — блокируем кнопку, чтобы не отправить дважды.
(function () {
  var form = document.getElementById('import-form');
  if (!form) return;
  form.addEventListener('submit', function () {
    var button = form.querySelector('[type=submit]');
    if (!button) return;
    button.disabled = true;
    button.textContent = 'Загружаем… это может занять минуту';
  });
})();
