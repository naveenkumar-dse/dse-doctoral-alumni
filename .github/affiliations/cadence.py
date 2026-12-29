"""Use calendar days in India. A calendar month is not a fixed 30-day period."""
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import os

START=date(2026,12,31)
PERIOD=30
STATE=Path('.github/affiliations/last-check.json')

def due(today,last=None):
    days=(today-START).days
    lag=days%PERIOD
    # Retry a missed slot on the next two days without moving the calendar.
    return days>=0 and lag<=2 and (last is None or last<today-timedelta(days=lag))

def today_ist():
    return datetime.now(ZoneInfo('Asia/Kolkata')).date()

def should_run():
    if os.environ['GITHUB_EVENT_NAME']=='workflow_dispatch':
        return True
    previous=date.fromisoformat(json.loads(STATE.read_text())['checked_on']) if STATE.exists() else None
    return due(today_ist(),previous)

def record():
    # The only incoming data used in the durable receipt are bounded numeric totals.
    today=today_ist()
    if os.environ['GITHUB_EVENT_NAME']!='schedule' or not should_run():
        raise ValueError('Not due for a scheduled check')
    record={'checked_on':today.isoformat(),'run_id':int(os.environ['GITHUB_RUN_ID'])}
    for name in ['profiles','with_links','matches','candidates']:
        record[name]=int(os.environ[name.upper()])
    if not (0<=record['candidates']<=record['matches']<=record['with_links']<=record['profiles']<=100000):
        raise ValueError('Unexpected totals')
    STATE.write_text(json.dumps(record,indent=2)+'\n')

if __name__=='__main__':
    import sys
    if sys.argv[1:]==['record']:
        record()
    elif sys.argv[1:]==['due']:
        with open(os.environ['GITHUB_OUTPUT'],'a') as f:
            f.write('due='+str(should_run()).lower()+'\n')
    else:
        raise ValueError('Expected due or record')
