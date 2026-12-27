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

    def test_patch_one_turn_does_not_replace_other_rows(self):
        store.migrate()
        turns=store.workspace({'folder':''})[0]['data']['turns']
        target=dict(turns[-1],text='Новая строка')
        request=dict(folder='',operation='patch',expected_revision=0,changes={},
                     lists={'turns':{'upsert':[target]}})
        self.assertEqual(store.workspace(request)[1],200)
        self.assertEqual(store.workspace(request)[0]['revision'],1)
        with engine.database() as db:
            rows=db.execute("SELECT position,revision,origin FROM desk_fields WHERE field='turns' AND position>=0 ORDER BY position").fetchall()
            self.assertEqual(tuple(rows[-1]),(499,1,'user'))
            self.assertEqual(tuple(rows[0]),(0,0,'import'))
        self.assertEqual(store.workspace({'folder':''})[0]['data']['turns'],turns[:-1]+[target])

    def test_patch_rejects_duplicate_or_missing_ids(self):
        for order in [['missing'],['a','a']]:
            with self.assertRaises(ValueError):
                store.workspace(dict(folder='',operation='bad',expected_revision=0,changes={},
                                    lists={'cards':{'upsert':[],'order':order}}))
        self.assertEqual(store.workspace({'folder':''})[0]['revision'],0)

    def test_patch_insert_move_remove_and_empty(self):
        store.migrate()
        turns=store.workspace({'folder':''})[0]['data']['turns']
        old,first=turns[-1],turns[0]
        added=dict(entryId='extra',text='Новый')
        changes=dict(turns=dict(upsert=[added],order=['extra',old['entryId'],first['entryId']]))
        store.workspace(dict(folder='',operation='move',expected_revision=0,changes={'searches':[]},lists=changes))
        after=store.workspace({'folder':''})[0]['data']
        self.assertEqual(after['turns'],[added,old,first])
        self.assertEqual(after['searches'],[])

    def test_related_rows_roundtrip_and_translation_history(self):
        store.migrate()
        loaded=store.workspace({'folder':''})[0]
        quote=loaded['data']['quotes'][0]
        card=loaded['data']['cards'][0]
        footer=dict(id='session',original='Задача')
        attempts=[dict(id='a',score=.5),dict(id='b',score=1)]
        changes=dict(quotes=[dict(quote,translation='Вторая версия')],
                     cards=[dict(card,attempts=attempts)],lesson=footer)
        request=dict(folder='',operation='related',expected_revision=0,changes=changes)
        self.assertEqual(store.workspace(request)[1],200)
        request=dict(folder='',operation='attempt',expected_revision=1,
                     changes={'cards':[dict(card,attempts=attempts[:1])]})
        store.workspace(request)
        with engine.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM desk_attempts").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT revision FROM desk_fields WHERE field='cards' AND position=0").fetchone()[0],1)
        self.assertEqual([v['translation'] for v in store.history(
            {'folder':'','quote':quote['entryId']})['versions']],['Вторая версия','Правка'])
        normalized=store.workspace({'folder':''})[0]
        self.assertEqual(normalized['data']['lesson'],footer)
        store.migrate(rollback=True)
        self.assertEqual(store.workspace({'folder':''})[0],normalized)
