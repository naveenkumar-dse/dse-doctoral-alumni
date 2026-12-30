"""Check the Git index and this run's evidence immediately before committing."""
import json
import os
import subprocess
import sys

from cadence import STATE, today_ist

LOG = '.github/affiliations/changes.jsonl'
RECEIPT = STATE.as_posix()


def git(*args):
    return subprocess.check_output(['git', *args])


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_record(raw, run, day, id_key, date_key):
    record = json.loads(raw.decode('utf-8'))
    require(isinstance(record, dict) and type(record.get(id_key)) is int
            and record[id_key] == run and record.get(date_key) == day,
            'Unexpected run ID or date in staged evidence')


def check(mode):
    event = os.environ['GITHUB_EVENT_NAME']
    run = int(os.environ['GITHUB_RUN_ID'])
    day = today_ist().isoformat()
    require(run > 0 and event in ('schedule', 'workflow_dispatch'), 'Invalid run context')
    require(mode == 'publish' or (mode == 'receipt' and event == 'schedule'),
            'Invalid staging mode for this event')
    expected = {'index.html', LOG} if mode == 'publish' else set()
    if event == 'schedule':
        expected.add(RECEIPT)

    flags = ('--no-renames', '--name-only', '--ignore-submodules=none', '-z')
    staged = git('diff', '--cached', *flags, 'HEAD', '--').split(b'\0')[:-1]
    require(set(staged) == {p.encode() for p in expected}, 'Unexpected staged file set')
    require(not git('diff', *flags, '--'), 'Unstaged changes to tracked files')
    for path in expected:
        require(git('ls-files', '--stage', '--', path).startswith(b'100644 '),
                'Expected a regular non-executable file')

    if mode == 'publish':
        # A clean first deployment has no evidence log yet.
        before = git('show', 'HEAD:' + LOG) if git('ls-tree', 'HEAD', '--', LOG) else b''
        after = git('show', ':' + LOG)
        require((not before or before.endswith(b'\n')) and after.startswith(before)
                and len(after) > len(before) and after.endswith(b'\n'),
                'The evidence log must only append complete rows')
        for line in after[len(before):-1].split(b'\n'):
            validate_record(line, run, day, 'run', 'date')
    if event == 'schedule':
        validate_record(git('show', ':' + RECEIPT), run, day, 'run_id', 'checked_on')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('Expected publish or receipt')
    check(sys.argv[1])
