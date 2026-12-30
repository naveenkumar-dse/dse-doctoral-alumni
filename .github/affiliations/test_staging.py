"""Verify publication boundaries using a temporary repository."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import staging


class StagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / staging.LOG
        self.log.parent.mkdir(parents=True)
        self.receipt = self.root / staging.RECEIPT
        self.page = self.root / 'index.html'
        self.page.write_text('original\n')
        self.other = self.root / 'other.txt'
        self.other.write_text('unchanged\n')
        self.start_patch(patch.dict(os.environ, GITHUB_EVENT_NAME='schedule', GITHUB_RUN_ID='42'))
        self.start_patch(patch('staging.today_ist', return_value=date(2026, 12, 31)))
        self.start_patch(patch('staging.git', self.git))
        self.git('init', '-q')
        self.commit_fixture()
        self.row = json.dumps(dict(date='2026-12-31', run=42)) + '\n'
        self.receipt.write_text(json.dumps(dict(checked_on='2026-12-31', run_id=42)))

    def start_patch(self, p):
        p.start()
        self.addCleanup(p.stop)

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args])

    def commit_fixture(self):
        self.git('add', '--', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')

    def publish(self, log):
        self.page.write_text('updated\n')
        self.log.write_text(log)
        self.git('add', '--', 'index.html', staging.LOG)

    def test_first_run_and_exact_files(self):
        self.publish(self.row + self.row)
        with self.assertRaises(ValueError):
            staging.check('publish')
        with patch.dict(os.environ, GITHUB_EVENT_NAME='workflow_dispatch'):
            staging.check('publish')
        self.git('add', '--', staging.RECEIPT)
        staging.check('publish')
        with patch.dict(os.environ, GITHUB_EVENT_NAME='workflow_dispatch'):
            with self.assertRaises(ValueError):
                staging.check('publish')
        self.other.write_text('unrelated\n')
        with self.assertRaises(ValueError):
            staging.check('publish')
        self.git('add', '--', 'other.txt')
        with self.assertRaises(ValueError):
            staging.check('publish')

    def test_receipt_only(self):
        self.git('add', '--', staging.RECEIPT)
        staging.check('receipt')
        with patch.dict(os.environ, GITHUB_EVENT_NAME='workflow_dispatch'):
            with self.assertRaises(ValueError):
                staging.check('receipt')
        for bad in ('{"run_id":43,"checked_on":"2026-12-31"}',
                    '{"run_id":42,"checked_on":"2026-02-31"}'):
            self.receipt.write_text(bad)
            self.git('add', '--', staging.RECEIPT)
            with self.assertRaises(ValueError):
                staging.check('receipt')

    def test_preserve_previous_log_and_validate_every_line(self):
        old = '{"run":41,"date":"2026-11-30"}\n'
        self.log.write_text(old)
        self.receipt.unlink()
        self.commit_fixture()
        os.environ['GITHUB_EVENT_NAME'] = 'workflow_dispatch'
        self.publish(old + self.row)
        staging.check('publish')
        for bad in (self.row, old + self.row + old, old + self.row.rstrip(),
                    old + self.row + 'invalid\n', old + self.row.replace('12-31', '12-32')):
            self.publish(bad)
            with self.assertRaises(ValueError):
                staging.check('publish')

    def test_reject_deletion(self):
        self.publish(self.row)
        self.git('add', '--', staging.RECEIPT)
        self.page.unlink()
        self.git('add', '--', 'index.html')
        with self.assertRaises(ValueError):
            staging.check('publish')
