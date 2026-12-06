"""Общие строковые константы игры (значения совпадают с теми, что хранятся в БД и ходят по WebSocket)."""


class Status:
    LOBBY = 'lobby'
    RUNNING = 'running'
    FINISHED = 'finished'


class Phase:
    IDLE = 'idle'            # вопрос не открыт
    OPEN = 'open'            # принимаем кнопку и ответы
    LOCKED = 'locked'        # кнопка нажата, ждём решения ведущего
    REVEALED = 'revealed'    # ответ показан


class RoundType:
    BUZZER = 'buzzer'
