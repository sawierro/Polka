"""Read-only terminal monitor for the active embedding profile."""
import argparse
import json
import sqlite3
import os
import shutil
import sys
import time
from collections import deque
from contextlib import closing
from datetime import datetime, timedelta

import engine


def snapshot(model):
    with closing(sqlite3.connect(engine.DB.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.execute('BEGIN')
        books = db.execute('SELECT count(*) FROM books').fetchone()[0]
        total = db.execute('SELECT count(*) FROM chunks').fetchone()[0]
        staging = db.execute('SELECT 1 FROM vec_stage LIMIT 1').fetchone()
        table = 'vec_stage' if staging else 'vec'
        ready = engine.vector_count(db, model, table) if model else None
        return books, total, ready, table


def recent(path, now):
    if not path.exists():
        return
    with path.open('rb') as stream:
        stream.seek(max(0, path.stat().st_size - 32768))
        lines = stream.readlines()
    for line in lines:
        try:
            item = json.loads(line)
            stamp = datetime.fromisoformat(item['time']).timestamp()
            if 0 <= now - stamp <= 600:
                yield stamp, int(item['indexed']), int(item['total'])
        except (ValueError, KeyError, TypeError):
            continue


class Pace:
    def __init__(self):
        self.history = deque()
        self.changed = None

    def update(self, now, count, total):
        rows = self.history
        if rows and (rows[-1][2] != total or rows[-1][1] > count or now - rows[-1][0] > 180):
            rows.clear()
        if not rows or rows[-1][1] != count:
            self.changed = now
        rows.append((now, count, total))
        while now - rows[0][0] > 600:
            rows.popleft()
        elapsed = now - rows[0][0]
        if now - self.changed >= 180:
            return 'Нет прироста 3 мин или дольше. Проверьте процесс индексации.'
        if elapsed < 30 or count == rows[0][1]:
            return 'Измеряю скорость…'
        speed = (count - rows[0][1]) / elapsed
        minutes = round((total - count) / speed / 60)
        finish = datetime.fromtimestamp(now) + timedelta(minutes=minutes)
        return (f'{speed*60:.1f} фрагм/мин   Осталось ≈ {minutes//60} ч {minutes%60:02} мин'
                f'   До {finish:%d.%m %H:%M}')


def render(state, pace, now, width):
    books, total, count, table = state
    title = f'ПОЛКА   /   {engine.EMBED}   /   {datetime.fromtimestamp(now):%H:%M:%S}'
    if count is None:
        return title + '\nOllama не подтвердил профиль. Проверяю повторно.'
    if not total:
        return title + '\nНет фрагментов для индексации.'
    size = max(10, min(52, width-14))
    filled = size * count // total
    bar = '█' * filled + '░' * (size-filled)
    if 0 < count < total:
        bar = bar[:filled] + '▌' + bar[filled+1:]
    stage = 'Сборка нового индекса' if table == 'vec_stage' else 'Основной индекс'
    line = f'{stage}   ·   книг {books}\n[{bar}] {count/total:6.2%}'
    nums = f'Готово {count:,} из {total:,}   ·   осталось {total-count:,}'.replace(',', ' ')
    if count == total:
        status = 'Ожидание публикации' if table == 'vec_stage' else 'Индекс готов'
    else:
        status = pace.update(now, count, total)
    if count < total:
        status += f'\nБез прироста: {int(now-pace.changed)} с'
    return '\n'.join([title, line, nums, status])


def placement():
    try:
        models = engine.ollama('ps', timeout=1.5).get('models', [])
    except ValueError:
        return 'Ollama недоступен'
    for model in models:
        if model.get('name') == engine.EMBED and model.get('size'):
            gpu = model.get('size_vram')
            if gpu is not None:
                return f'Доля модели на GPU: {gpu/model["size"]:.0%}   VRAM: {gpu/2**30:.2f} ГиБ'
    return 'Модель сейчас не загружена'


def main():
    parser = argparse.ArgumentParser(description='Прогресс смыслового индекса Полки')
    parser.add_argument('--once', action='store_true', help='показать один снимок')
    args = parser.parse_args()
    live = sys.stdout.isatty() and not args.once
    if live and os.name == 'nt':
        import ctypes
        handle = ctypes.windll.kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint()
        kernel = ctypes.windll.kernel32
        if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            live = bool(kernel.SetConsoleMode(handle, mode.value | 4))
        else:
            live = False
    pace = Pace()
    model = None
    while True:
        try:
            current = engine.embedding_version()
            if current != model:
                pace = Pace()
                model = current
            state = snapshot(model)
            now = time.time()
            if state[3] == 'vec_stage' and not pace.history and model:
                for stamp, count, total in recent(engine.STATE/'q4_check.log', now):
                    if total == state[1] and count <= state[2]:
                        pace.update(stamp, count, total)
            message = render(state, pace, now, shutil.get_terminal_size().columns)
            if model:
                message += '\n' + placement()
            if live and model and state[1] and state[2] == state[1] and state[3] == 'vec':
                print('\033[H\033[J' + message, flush=True)
                input('Enter — закрыть монитор')
                return
            if live:
                message += '\nОбновление каждые 10 с   ·   Ctrl+C закрывает только монитор'
        except (sqlite3.Error, OSError) as exc:
            message = f'Индекс пока недоступен. {exc}'
            if args.once:
                raise SystemExit(message)
        print(('\033[H\033[J' if live else '') + message, flush=True)
        if args.once:
            return
        time.sleep(10)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
