"""Retry an incomplete Pages deployment without changing any directory data."""
from pathlib import Path
import os
import subprocess
import time
from datetime import date
from cadence import previous, today_ist

SITE='https://naveenkumar-dse.github.io/dse-doctoral-alumni/'
REPO='naveenkumar-dse/dse-doctoral-alumni'

def eligible(receipt,today):
    if receipt.get('published') is not True:
        return False
    return (today-date.fromisoformat(receipt['checked_on'])).days in (1,2,3,7,14,21)

def matches(sha,expected):
    # No redirects or credentials. A matching body is sufficient even after a build API error.
    result=subprocess.run(['curl','-fsS','--max-time','15','--max-filesize','6291456',
                           SITE+'?revision='+sha],stdout=subprocess.PIPE)
    return result.returncode==0 and result.stdout==expected

def pending():
    if (os.environ['GITHUB_EVENT_NAME']!='schedule' or os.environ['GITHUB_REPOSITORY']!=REPO
            or os.environ['GITHUB_REF']!='refs/heads/main' or not eligible(previous(),today_ist())):
        return False
    head=subprocess.check_output(['git','log','-1','--format=%H%n%ae%n%s'],text=True).splitlines()
    if head!=[os.environ['GITHUB_SHA'],'41898282+github-actions[bot]@users.noreply.github.com',
              'Update verified DSE directory records']:
        return False
    data=Path('index.html').read_bytes()
    if not data or matches(head[0],data):
        return False
    time.sleep(10)
    return not matches(head[0],data)

def wait():
    sha=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    expected=Path('index.html').read_bytes()
    for attempt in range(22):
        if matches(sha,expected):
            print('The public directory matches the verified commit.')
            return
        time.sleep(10)
    raise SystemExit('Pages did not confirm the published directory.')

if __name__=='__main__':
    import sys
    if sys.argv[1:]==['verify']:
        wait()
    elif sys.argv[1:]==['pending']:
        with open(os.environ['GITHUB_OUTPUT'],'a') as f:
            f.write('repair='+str(pending()).lower()+'\n')
    else:
        raise ValueError('Unknown deployment operation')
