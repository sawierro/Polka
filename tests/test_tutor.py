import unittest
from unittest.mock import patch
import cloud_cli
import study
import engine


class Tutor(unittest.TestCase):
    def test_long_history(self):
        data=dict(question='latest',original='original',history=[dict(input='h',output='x'*6001)])
        self.enterContext(patch.object(cloud_cli,'reference_context',return_value=[]))
        prompt,_=cloud_cli.make_prompt('tutor',data,[])
        self.assertIn('original',prompt)
        self.assertIn('latest',prompt)
        self.assertNotIn('x'*6001,prompt)

    def test_direct_ru(self):
        with patch.object(study,'generate',return_value='Какой шаг?') as model,patch.object(study,'translate') as translate:
            study.tutor(dict(model=engine.CHAT,question='попытка',original='условие',english=False))
            translate.assert_not_called()
            self.assertIn('условие',model.call_args.args[0][-1]['content'])
