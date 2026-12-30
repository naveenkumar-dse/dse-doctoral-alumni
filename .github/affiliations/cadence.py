"""Keep a fixed 30-day calendar and retry unfinished work without moving the next date."""
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import os

START=date(2026,12,31)
PERIOD=30
STATE=Path('.github/affiliations/last-check.json')

def slot(today):
    return today-timedelta(days=(today-START).days%PERIOD)

def due(today,last=None):
    # After an outage, run only the latest missed check. Never replay old updates.
    return today>=START and (last is None or last<slot(today))

def today_ist():
    return datetime.now(ZoneInfo('Asia/Kolkata')).date()

def previous():
    return json.loads(STATE.read_text()) if STATE.exists() else {}

def follow_up(today,prior):
    if not prior or prior.get('retry') is not True:
        return False
    day=date.fromisoformat(prior['checked_on'])
    return slot(today)<=day<today and prior.get('follow_ups',0)<2

def should_run():
    if os.environ['GITHUB_EVENT_NAME']=='workflow_dispatch':
        return True
    prior=previous()
    last=date.fromisoformat(prior['checked_on']) if prior else None
    today=today_ist()
    return due(today,last) or follow_up(today,prior)

def record():
    today=today_ist()
    if os.environ['GITHUB_EVENT_NAME']!='schedule' or not should_run():
        raise ValueError('Not due for a scheduled check')
    prior=previous()
    count=prior.get('follow_ups',0)+1 if follow_up(today,prior) else 0
    status=os.environ['PUBLISHED']
    retry=os.environ['RETRY']
    if status not in ('true','false') or retry not in ('true','false'):
        raise ValueError('Incomplete scheduled outcome')
    record={'checked_on':today.isoformat(),'run_id':int(os.environ['GITHUB_RUN_ID']),
            'published':status=='true','retry':retry=='true' and count<2,'follow_ups':count}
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
