import unittest
from unittest.mock import patch
import engine
import study


class GenerationTests(unittest.TestCase):
    def test_denies_unknown_or_remote_before_chat(self):
        for tags in ([],[dict(name=engine.CHAT,remote_host="host",digest="id")],
                     [dict(name=engine.CHAT,remote_model="x",digest="id")]):
            with patch.object(engine,"ollama",return_value={"models":tags}) as transport:
                with self.assertRaises(ValueError):
                    study.generate([])
                self.assertEqual([c.args[0] for c in transport.call_args_list],["tags"])

    def test_completion(self):
        tags = dict(models=[dict(name=engine.CHAT,digest='abc')])
        good = dict(done=True,done_reason='stop',message=dict(role='assistant',content='Ответ'))
        for change in (dict(done=False),dict(done_reason='length'),dict(done_reason='other'),
                       dict(message=dict(content=True)),dict(message=dict(content=' ')),
                       dict(message=dict(content='ok',tool_calls=[{}])),dict(error='error')):
            with patch.object(engine,"ollama",side_effect=[tags,{**good,**change}]):
                with self.assertRaises(ValueError):
                    study.generate([])
        with patch.object(engine,"ollama",side_effect=[tags,good]):
            self.assertEqual(study.generate([]),"Ответ")

    def test_strict_json(self):
        from llm.validation import strict_json
        for invalid in ('{}{}','{"x":0,"x":1}','NaN'):
            with self.assertRaises(ValueError):
                strict_json(invalid)

    def test_status_and_role(self):
        from llm import gateway
        tags={'models':[dict(name=engine.CHAT,digest='abc')]}
        for extra,status in (({'done_reason':'length'},'TRUNCATED'),({'refusal':'no'},'REFUSED'),
                             ({'message':{'content':'missing role'}},'INVALID')):
            with gateway.operation() as op,patch.object(engine,'ollama',side_effect=[tags,dict(done=True,**extra)]):
                with self.assertRaises(ValueError):
                    study.generate([])
                self.assertEqual(gateway.diagnostics(op.id)[-1]['status'],status)
