import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import engine
import workspace_store as store


class Migration(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(engine,STATE=root,DB=root/'test.db'))
        self.data=dict(draft='Я',quotes=[dict(book=777,original='Цитата',translation='Правка')],
                       cards=[dict(due=123)],turns=[dict(text=str(i)) for i in range(500)],start=400,unknown='✓')
        with engine.database() as db:
            db.execute('CREATE TABLE workspace(folder TEXT PRIMARY KEY,data TEXT)')
            db.execute('INSERT INTO workspace VALUES(?,?)',('',json.dumps(self.data)))

    def test_roundtrip(self):
        initial=store.workspace({'folder':''})[0]
        backup=store.migrate()
        self.assertTrue((backup/'shelf.db').exists())
        store.migrate()
        self.assertEqual(store.workspace({'folder':''})[0],initial)
        store.workspace(dict(folder='',expected_revision=0,operation='one',changes={'draft':'Новый'}))
        store.migrate(rollback=True)
        self.assertEqual(store.workspace({'folder':''})[0]['data'],dict(initial['data'],draft='Новый'))

    def test_interruption(self):
        initial=store.workspace({'folder':''})[0]
        with patch.object(store,'write_fields',side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                store.migrate()
        self.assertEqual(store.workspace({'folder':''})[0],initial)

    def test_outdated_machine_run_cannot_write_even_with_current_revision(self):
        quote=store.workspace({'folder':''})[0]['data']['quotes'][0]
        quote['translationRun']='new'
        store.workspace(dict(folder='',expected_revision=0,operation='one',changes={'quotes':[quote]}))
        invalid=dict(quote,translation='stale',generatedBy='old')
        with self.assertRaises(ValueError):
            store.workspace(dict(folder='',expected_revision=1,operation='two',changes={'quotes':[invalid]}))
        self.assertEqual(store.workspace({'folder':''})[0]['data']['quotes'][0]['translation'],'Правка')
