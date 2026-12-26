import tempfile
import unittest
from array import array
from pathlib import Path
from unittest.mock import patch
import engine


class Versions(unittest.TestCase):
    def test_same_size_weights_and_interrupted_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'models/potion'
            folder.mkdir(parents=True)
            weights=folder/'model.safetensors'
            weights.write_bytes(b'old')
            (folder/'tokenizer.json').write_bytes(b'tokenizer')
            with patch.multiple(engine,ROOT=root,BOOKS=root/'books',STATE=root/'data',DB=root/'data/test.db'),patch.object(engine,'ollama',return_value={}):
                engine.init()
                (engine.BOOKS/'chapter.txt').write_text('book material')
                engine.index()
                first=engine.models()[engine.EMBED]
                with patch.object(engine,'make_vectors',return_value=[array('f',[1,0])]):
                    engine.embed()
                weights.write_bytes(b'new')
                second=engine.models()[engine.EMBED]
                self.assertNotEqual(first,second)
                with patch.object(engine,'make_vectors',side_effect=InterruptedError):
                    with self.assertRaises(InterruptedError):
                        engine.embed()
                with engine.database() as db:
                    self.assertEqual(db.execute('SELECT model FROM vec').fetchone()[0],first)
                    self.assertEqual(engine.vector_search(db,'x',[],second),[])
                self.assertTrue(engine.retrieval('material',[],True)['items'])
