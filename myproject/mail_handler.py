"""Письма администраторам об ошибках — без личных данных.

Стандартный AdminEmailHandler Django вкладывает в письмо весь запрос: IP, имя пользователя и поля форм
(при сбое регистрации — почту и пароль). Здесь уходят только адрес страницы, тип ошибки и стек вызова.
Текст исключения тоже не отправляется (база может вписать в него почту) — он остаётся в журнале сервера.
"""
import traceback

from django.utils.log import AdminEmailHandler


class SafeAdminEmailHandler(AdminEmailHandler):
    def emit(self, record):
        request = getattr(record, 'request', None)
        # path — без параметров запроса: в них тоже могут быть личные данные.
        where = f'{request.method} {request.path}' if request is not None else record.name
        lines = [f'Где: {where}']
        name = record.levelname
        if record.exc_info and record.exc_info[0]:
            exc_type, _, tb = record.exc_info
            name = exc_type.__name__
            lines += [f'Ошибка: {exc_type.__module__}.{name}', '', ''.join(traceback.format_tb(tb))]
        lines.append('Подробности — в журнале сервера.')
        self.send_mail(self.format_subject(f'{name}: {where}'), '\n'.join(lines), fail_silently=True)
