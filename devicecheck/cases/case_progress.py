"""Incremental checkpoints for append-only, completed case rows."""
import json
import time


def write_snapshot(folder, rows):
    target = folder / 'case-results.json'
    temporary = target.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(target)


class CaseProgress:
    def __init__(self, folder, job, lock):
        self.folder, self.job, self.lock = folder, job, lock
        self.count = 0
        self.last_snapshot = None

    def __call__(self, rows):
        if len(rows) <= self.count:
            return
        lines = [json.dumps(row, ensure_ascii=False) for row in rows[self.count:]]
        completed = [json.loads(line) for line in lines]
        with self.lock:
            self.job.setdefault('case_results', []).extend(completed)
        self.count = len(rows)
        with (self.folder / 'case-results.jsonl').open('a', encoding='utf-8') as stream:
            stream.write('\n'.join(lines) + '\n')
        now = time.monotonic()
        if self.last_snapshot is None or now - self.last_snapshot >= 30:
            write_snapshot(self.folder, rows)
            self.last_snapshot = now

    def finish(self, rows):
        write_snapshot(self.folder, rows)
        (self.folder / 'case-results.jsonl').unlink(missing_ok=True)
