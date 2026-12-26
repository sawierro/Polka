import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import engine
from llm import jobs, gateway


class Jobs(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(engine,'DB',root/'jobs.db'))
        self.enterContext(gateway.operation())

    def test_delivery(self):
        with jobs.claim('one','/answer',{'a':1}) as job:
            job.finish({'answer':'first'})
        with jobs.claim('one','/answer',{'a':1}) as job:
            self.assertEqual(job.cached,{'answer':'first'})
        with self.assertRaises(jobs.Conflict):
            with jobs.claim('one','/answer',{'a':2}):
                self.fail()

    def test_cancel_between_steps(self):
        calls=[]
        def execute(timeout):
            calls.append(timeout)
            return 'ok'
        with self.assertRaises(jobs.Stopped):
            with jobs.claim('op','/explain',{}) as job:
                gateway.call('codex','a',5,execute)
                jobs.control('op','cancel')
                gateway.call('codex','b',5,execute)
        self.assertEqual(len(calls),1)
        self.assertEqual(jobs.control('op','status')['status'],'cancelled')

    def test_cancel_before_claim(self):
        jobs.control('early','cancel')
        with self.assertRaises(jobs.Stopped):
            with jobs.claim('early','/explain',{}):
                self.fail()

    def test_resume_confirmed_step(self):
        calls=[]
        def execute(timeout):
            calls.append(1)
            gateway.sent()
            return 'ok'
        with self.assertRaises(RuntimeError):
            with jobs.claim('retry','/synthesis',{}):
                gateway.call('codex','a',5,execute)
                raise RuntimeError()
        with gateway.operation(),jobs.claim('retry','/synthesis',{}) as job:
            self.assertEqual(gateway.call('codex','a',5,execute),'ok')
            job.finish({'answer':'ok'})
        self.assertEqual(calls,[1])
