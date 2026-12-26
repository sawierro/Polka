import unittest
from llm import gateway


class GatewayTests(unittest.TestCase):
    def test_budget_and_privacy(self):
        calls = []
        def adapter(timeout):
            calls.append(timeout)
            return "private output"
        with gateway.operation(max_calls=1) as op:
            self.assertEqual(gateway.call("codex","private input",10,adapter),"private output")
            with self.assertRaises(ValueError):
                gateway.call("codex","private input",10,adapter)
            self.assertEqual(len(calls),1)
            events=gateway.diagnostics(op.id)
            self.assertNotIn("private",repr(events))
            self.assertEqual(events[-1]["status"],"LIMIT")

    def test_context_limit(self):
        with self.assertRaises(ValueError):
            gateway.reserve_local(dict(messages=[dict(content='ю'*5000)],options=dict(num_ctx=4096,num_predict=500)))

    def test_unknown_delivery(self):
        def fail(timeout):
            gateway.sent()
            raise ValueError("private path")
        with gateway.operation() as op:
            with self.assertRaises(ValueError):
                gateway.call("claude","secret",30,fail)
            events=gateway.diagnostics(op.id)
            self.assertEqual(events[-1]['delivery'],'UNKNOWN')
            self.assertNotIn('private',repr(events))
