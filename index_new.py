"""Index new and changed books and prune missing sources."""
import sys
import engine


def update():
    engine.init()
    engine.cancel.clear()
    engine.progress(error="")
    print(f"Проверяю файлы в {engine.BOOKS} и подпапках…",flush=True)
    count=engine.index(ocr=True,notify=lambda name: print("  "+name,flush=True))
    print(f"Обновлено файлов: {count}. Достраиваю смысловой индекс…",flush=True)
    import local_server
    local_server.start()
    engine.embed()
    library=engine.inventory(probe_model=True)
    print(f"Доступно файлов: {sum(bool(b['n']) for b in library['books'])}. "
          f"Фрагментов с векторами: {library['vectors']} из {library['total']}.")
    errors=[b for b in library['books'] if b['error']]
    for book in errors:
        print(f"{book['path']}: {book['error']}",file=sys.stderr)
    if library['status']['error']:
        print(library['status']['error'],file=sys.stderr)
    return int(bool(errors or library['status']['error'] or library['vectors']!=library['total']))


if __name__=="__main__":
    try:
        sys.exit(update())
    except KeyboardInterrupt:
        sys.exit("Остановлено. Для продолжения запустите IndexNew.cmd ещё раз.")
    except Exception as error:
        sys.exit(f"Ошибка индексации: {error}")
