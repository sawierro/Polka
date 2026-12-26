import unittest
from unittest.mock import patch
import engine
import model_setup
from llm import registry


class Registry(unittest.TestCase):
    def test_change_invalidates(self):
        old=registry.profile(engine.CHAT,'digest-1','1')
        new=registry.profile(engine.CHAT,'digest-2','1')
        self.assertNotEqual(old['key'],new['key'])
        self.assertNotEqual(old['key'],registry.profile(engine.CHAT,'digest-1','2')['key'])
        self.assertEqual(new['verified'],[])

    def test_choice(self):
        config=dict(vram=6,ram=16,router='balanced')
        with patch.object(model_setup,'stored_profile',return_value=config),patch.object(engine,'models',return_value={engine.CHAT:'test'}):
            self.assertEqual(model_setup.model_for('summary'),engine.CHAT)
            self.assertEqual(model_setup.model_for('summary',True),engine.STRONG)
            config.update(vram=0,ram=4)
            with self.assertRaises(ValueError):
                model_setup.model_for('summary',True)
