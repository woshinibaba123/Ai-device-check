import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock

import app
from devicecheck.automation import automation
from devicecheck.runtime import cancellation
from devicecheck.cases import case_progress
from devicecheck.reports import history_retention
from devicecheck.reports import html_report


class ProgressTests(unittest.TestCase):
    def test_append_only_checkpoints_and_final_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)
            job={}
            progress=case_progress.CaseProgress(folder,job,threading.Lock())
            rows=[{'id':'甲','steps':[1]}]
            with patch('devicecheck.cases.case_progress.time.monotonic',return_value=10):
                progress(rows)
                rows.append({'id':'乙'})
                progress(rows)
                progress(rows)
            self.assertEqual(job['case_results'],rows)
            self.assertEqual(json.loads((folder/'case-results.json').read_text(encoding='utf8')),rows[:1])
            journal=folder/'case-results.jsonl'
            self.assertEqual(list(map(json.loads,journal.read_text(encoding='utf8').splitlines())),rows)
            progress.finish(rows)
            self.assertFalse(journal.exists())
            self.assertEqual(json.loads((folder/'case-results.json').read_text(encoding='utf8')),rows)

    def test_summary_keeps_pass_with_review(self):
        job={'case_results':[{'result':'pass','review_items':[1],'steps':[{}]},
                             {'result':'skip','status':'待转换'}]}
        summary=app.job_summary(job)
        self.assertNotIn('case_results',summary)
        self.assertEqual(summary['case_counts'],dict(total=2,passed=1,review=1,assertions=0,blocked=0,skipped=1,missing=0))
        self.assertEqual(len(job['case_results']),2)

    def test_generation_revision_never_replays(self):
        for final,status in [('B','revised'),('A','failed')]:
            snapshots=[{'document':{'cases':['A']},'status':'running'},
                       {'document':{'cases':[final]},'status':'failed'}]
            cfg={}
            with patch.object(app.codebuddy_bridge,'generation_snapshot',side_effect=snapshots), \
                 patch.object(app.codebuddy_bridge,'book',side_effect=lambda d:{'cases':[{'id':'1','title':d['cases'][0]}]}) as book, \
                 patch.object(app.case_runner,'run',return_value=[{'id':'1','result':'pass'}]) as run:
                rows=app.stream_case_run(None,'g',cfg,Mock(),Mock(),Mock(),lambda:False,Mock())
            self.assertEqual(run.call_count,1)
            self.assertEqual(book.call_count,1 if final=='A' else 2)
            self.assertEqual(cfg['generation_summary']['status'],status)
            self.assertEqual(cfg['case_book']['cases'][0]['title'],'A')
            self.assertEqual(rows[0]['result'],'pass')
            self.assertIn('AI 生成未完整结束',html_report.render(dict(case_results=rows,generation_summary=cfg['generation_summary'])))

    def test_cancel_during_retry_does_not_issue_another_source_request(self):
        call=Mock(side_effect=TimeoutError())
        explorer=automation.Explorer(call,'s','Android',Mock(),Mock())
        explorer.wait_for_read=Mock(side_effect=cancellation.Cancelled())
        with self.assertRaises(cancellation.Cancelled):explorer.source()
        self.assertEqual(call.call_count,1)

    def test_windows_retention_releases_lock_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            fake=Mock()
            with patch.dict('sys.modules',msvcrt=fake),patch.object(history_retention,'os',Mock(name='nt')) as system,patch.object(history_retention,'_prune',side_effect=OSError):
                system.name='nt'
                with self.assertRaises(OSError):history_retention.prune(root)
            self.assertEqual([c.args[1] for c in fake.locking.call_args_list],[fake.LK_NBLCK,fake.LK_UNLCK])

    def test_summary_endpoint_does_not_change_legacy_or_detail_response(self):
        rows=[{'result':'pass','steps':[{'action':'assert'}]}]
        job={'id':'abc','case_results':rows}
        def get(path):
            handler=object.__new__(app.Handler)
            handler.path=path
            handler.send_json=Mock()
            handler.do_GET()
            return handler.send_json.call_args.args
        with patch.object(app,'JOBS',{'abc':job}),patch.object(history_retention,'last_check',0,create=True), \
             patch.object(history_retention,'prune',side_effect=OSError('busy')),patch('sys.stderr'):
            self.assertEqual(get('/api/jobs?summary=1'),([app.job_summary(job)],))
            self.assertEqual(get('/api/job-cases/abc'),(rows,))
            self.assertEqual(get('/api/jobs'),([job],))
            self.assertEqual(get('/api/job-cases/gone')[1],404)
