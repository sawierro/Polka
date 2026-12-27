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

    def test_interrupted_job_retains_inputs_and_steps(self):
        with jobs.claim('restart','/synthesis',{'detail':'full'}) as job:
            job.record(1,'v1',{'notes':[]})
        jobs.recover_interrupted()
        self.assertEqual(jobs.listing()[0]['status'],'interrupted')
        self.assertEqual(jobs.saved_input('restart'),('/synthesis',{'detail':'full'}))
        with jobs.claim('restart','/synthesis',{'detail':'full'}) as job:
            self.assertEqual(job.prior(1,'v1'),{'notes':[]})
            job.finish({'answer':'ready'})
        self.assertEqual(jobs.listing()[0]['status'],'done')

    def test_unknown_cloud_input_is_never_replayed(self):
        with jobs.claim('cloud','/cloud',{'files':['one shot']}) as job:
            job.update("delivery='UNKNOWN'",())
        jobs.recover_interrupted()
        with self.assertRaises(ValueError):
            jobs.saved_input('cloud')
        with self.assertRaises(jobs.Conflict):
            with jobs.claim('cloud','/cloud',{'files':['one shot']}):
                self.fail()

    def test_shared_budget_stops_next_post_before_send(self):
        sent=[]
        def execute(timeout):
            gateway.sent()
            sent.append(timeout)
            return 'ok'
        with gateway.shared_budget('batch'), gateway.operation():
            gateway.call('codex','a',5,execute)
        with jobs.transaction() as con:
            con.execute('UPDATE generation_budgets SET calls=64 WHERE id=?',('batch',))
        with gateway.shared_budget('batch'), gateway.operation(), self.assertRaisesRegex(ValueError,'общий бюджет'):
            gateway.call('codex','b',5,execute)
        self.assertEqual(len(sent),1)

    def test_expired_budget_may_continue_without_resetting_quota(self):
        with gateway.shared_budget('long'):
            gateway.budget_time()
            with jobs.transaction() as con:
                con.execute('UPDATE generation_budgets SET expires=0,calls=7,input=1000 WHERE id=?',('long',))
            self.assertLess(gateway.budget_time(),0)
            gateway.continue_budget()
            self.assertGreater(gateway.budget_time(),0)
            with jobs.transaction() as con:
                self.assertEqual(tuple(con.execute(
                    'SELECT calls,input FROM generation_budgets WHERE id=?',('long',)).fetchone()),(7,1000))
