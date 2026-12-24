import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import app

class BatchReleaseTests(unittest.TestCase):
    def test_zero_rounds_repeat_until_batch_is_stopped(self):
        def post(path, body):
            handler = object.__new__(app.Handler)
            handler.path = path
            handler.server = Mock(server_port=8765)
            raw = json.dumps(body).encode()
            handler.headers = {'Content-Length': str(len(raw))}
            handler.rfile = io.BytesIO(raw)
            handler.send_json = Mock()
            handler.do_POST()
            return handler.send_json.call_args.args

        jobs = {}
        executed = []

        def run(jid, cfg):
            current = jobs[jid]
            if current['test_round'] > 2:
                raise KeyboardInterrupt('A job ran after the batch was stopped')
            executed.append((current['test_round'], cfg['device']))
            if executed[-1] == (2, 'B'):
                self.assertEqual(post('/api/stop', {'id': jid}), ({'ok': True},))
            current['status'] = 'stopped' if current.get('stop_requested') else 'passed'
            current['finished'] = current['started']

        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'ROOT', Path(tmp)), \
             patch.object(app, 'JOBS', jobs), patch.object(app, 'BATCH_RUNNING', threading.Event()), \
             patch.object(app, 'request'), patch.object(app.threading, 'Thread') as worker, \
             patch.object(app, 'run_job', side_effect=run), patch.object(app.cloud_memory, 'sync'), \
             patch.object(app.cloud_memory, 'notify'):
            targets = [{'platform': 'Android', 'device': device} for device in ('A', 'B')]
            response, = post('/api/batch', {'bundle': 'test.app', 'targets': targets, 'test_rounds': 0})
            self.assertEqual(response['count'], 2)
            self.assertEqual(len(jobs), 2)
            app.run_batch(*worker.call_args.kwargs['args'])

            self.assertEqual(executed, [(1, 'A'), (1, 'B'), (2, 'A'), (2, 'B')])
            pending = [job for job in jobs.values() if job['test_round'] == 3]
            self.assertEqual(len(pending), 2)
            for job in pending:
                report = Path(tmp) / 'reports' / job['id'] / 'report.json'
                self.assertEqual(json.loads(report.read_text())['status'], 'stopped')
                self.assertIn('第 3 轮', job['label'])
            self.assertFalse(app.BATCH_RUNNING.is_set())

    def test_finalization_exception_releases_batch(self):
        event=threading.Event();event.set()
        with patch.object(app,'BATCH_RUNNING',event), patch.object(app,'_run_batch'), patch.object(app,'finalize_batch',side_effect=RuntimeError('finalize failed')):
            with self.assertRaisesRegex(RuntimeError,'finalize failed'):app.run_batch([])
        self.assertFalse(event.is_set())

    def test_execution_failure_still_finalizes_and_releases(self):
        event=threading.Event();event.set()
        with patch.object(app,'BATCH_RUNNING',event), patch.object(app,'_run_batch',side_effect=RuntimeError('run failed')), patch.object(app,'finalize_batch') as finalize:
            with self.assertRaisesRegex(RuntimeError,'run failed'):app.run_batch([])
            finalize.assert_called_once_with([], close_pending=True)
        self.assertFalse(event.is_set())

    def test_corrupt_optional_cache_does_not_block_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app.cloud_library.save_config(root, {'url': 'http://127.0.0.1:8848', 'read_token': 'test-token'})
            state = root/'.runtime/cloud-memory/state.json'
            state.parent.mkdir(parents=True)
            state.write_text('{')
            jobs = {'job': {'status': 'queued', 'logs': []}}

            def complete(entries):
                jobs['job']['status'] = 'passed'

            with patch.object(app, 'ROOT', root), patch.object(app, 'JOBS', jobs), \
                 patch.object(app, '_run_batch', side_effect=complete) as run, patch.object(app.cloud_memory, 'notify'):
                app.run_batch([('job', {})])
            run.assert_called_once_with([('job', {})])
            self.assertEqual(jobs['job']['status'], 'passed')

    def test_interrupted_batch_finalizes_pending_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jobs = {'job': {'status': 'queued', 'logs': []}}
            with patch.object(app, 'ROOT', root), patch.object(app, 'JOBS', jobs), \
                 patch.object(app, '_run_batch', side_effect=RuntimeError('run failed')), \
                 patch.object(app.cloud_memory, 'sync'), patch.object(app.cloud_memory, 'notify'):
                with self.assertRaisesRegex(RuntimeError, 'run failed'):
                    app.run_batch([('job', {})])
            report = json.loads((root/'reports/job/report.json').read_text())
            self.assertEqual(jobs['job']['status'], 'failed')
            self.assertEqual(report['status'], 'failed')
            self.assertFalse(app.BATCH_RUNNING.is_set())

    def test_worker_launch_failure_closes_queued_jobs(self):
        jobs={'job':{'status':'queued','logs':[]}}
        event=threading.Event()
        event.set()
        with tempfile.TemporaryDirectory() as tmp, patch.object(app,'ROOT',Path(tmp)), \
             patch.object(app,'JOBS',jobs), patch.object(app,'BATCH_RUNNING',event), \
             patch.object(threading.Thread,'start',side_effect=RuntimeError('launch')):
            with self.assertRaisesRegex(RuntimeError,'launch'):
                app.start_batch_worker([('job',{})])
        self.assertFalse(event.is_set())
        self.assertEqual(jobs['job']['status'],'failed')
