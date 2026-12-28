import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from watchdog.events import FileCreatedEvent, FileMovedEvent, FileDeletedEvent

import engine as e
from book_watch import BookWatcher


class Events(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(e,BOOKS=root/'books',STATE=root/'data',DB=root/'test.db'))
        self.enterContext(patch.object(e,'embedding_version',return_value=None))
        self.enterContext(patch.object(e,'launch',side_effect=lambda *a,**kw:e.index(candidates=kw['candidates'])))
        e.init()
        e.cancel.clear()
        e.progress(error='')
        self.path=e.BOOKS/'first.txt'
        self.path.write_text('Source before rename.',encoding='utf8')
        e.index()
        self.watcher=BookWatcher()

    def test_move_journal_replay_and_idle(self):
        dest=e.BOOKS/'new.txt'
        self.path.rename(dest)
        self.watcher.event(FileMovedEvent(str(self.path),str(dest)))
        with patch.object(e,'files',side_effect=AssertionError('unexpected walk')):
            restarted=BookWatcher()
            restarted.drain()
            restarted.drain()
            restarted.drain()
        with e.database() as db:
            self.assertEqual(tuple(db.execute('SELECT id,path FROM books').fetchone()),(1,dest.name))
            self.assertFalse(db.execute('SELECT * FROM library_events').fetchall())

    def test_unfinished_copy_requires_publication(self):
        second=e.BOOKS/'copy.txt'
        second.write_text('Partial file',encoding='utf8')
        self.watcher.event(FileCreatedEvent(str(second)))
        self.watcher.drain()
        self.watcher.drain()
        self.assertFalse(e.launch.called)
        second.write_text('Complete file',encoding='utf8')
        self.watcher.record([(second.name,'confirmed')])
        self.watcher.drain()
        with e.database() as db:
            self.assertEqual(db.execute('SELECT body FROM chunks ORDER BY id DESC').fetchone()[0],'Complete file')

    def test_unavailable_root_never_deletes(self):
        e.BOOKS.rename(e.BOOKS.parent/'offline')
        self.watcher.event(FileDeletedEvent(str(self.path)))
        with self.assertRaises(OSError):
            self.watcher.drain()
        with e.database() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM books').fetchone()[0],1)

    def test_duplicate_destinations_do_not_inherit_the_book(self):
        for name in ['a.txt','b.txt']:
            (e.BOOKS/name).write_bytes(self.path.read_bytes())
        self.path.unlink()
        e.index()
        with e.database() as db:
            self.assertNotIn(1,[r[0] for r in db.execute('SELECT id FROM books')])
            self.assertEqual(db.execute('SELECT book_id FROM detached_book').fetchone()[0],1)
