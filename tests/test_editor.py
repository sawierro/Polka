import json
import unittest
from unittest.mock import patch
import study


class Editor(unittest.TestCase):
    def test_bad_reference_blocks_generation(self):
        for draft in ['Условие [0]', 'Данные [1] [9]']:
            data=dict(action='verify',text=json.dumps(dict(draft=draft,plan='',sources=[dict(ref='[1]',text='цитата')])))
            with patch.object(study,'generate',return_value='OK') as generate:
                with self.assertRaises(ValueError):
                    study.write(data)
                generate.assert_not_called()

    def test_plan_rejects_foreign_id(self):
        with patch.object(study,'generate',return_value='Недостоверный пункт [5]'):
            with self.assertRaises(ValueError):
                study.write(dict(action='plan',text=json.dumps(dict(plan='',sources=[dict(ref='[1]',text='источник')]))))
