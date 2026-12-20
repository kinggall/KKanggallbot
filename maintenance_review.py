"""One-week read-only recheck of unresolved public maintenance data.

Results/candidate snapshots live in the PC cache, never in tracked bot files.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading

import requests

ROOT = Path(__file__).resolve().parent
SOURCES = {
    'improvement': 'https://raw.githubusercontent.com/ElectronicObserverEN/Data/master/Data/EquipmentUpgrades.json',
    'development': 'https://raw.githubusercontent.com/SkywalkerJi/kc-development-tools/main/public/data/DevelopmentPool.json',
}


def cache_dir():
    base = Path(os.environ['LOCALAPPDATA']) if os.environ.get('LOCALAPPDATA') else Path.home() / '.cache'
    return base / 'KKanggallbot' / 'maintenance-review'


def inspect_sources(root=ROOT, get=requests.get):
    pending = json.loads((root/'data/improvement_updates_20261218.json').read_text(encoding='utf-8'))['pending_helpers']
    report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'helpers': [], 'sources': {}}
    snapshots = {}
    for kind, url in SOURCES.items():
        response = get(url, timeout=30)
        response.raise_for_status()
        if len(response.content) > 8 * 1024 * 1024:
            raise ValueError('Oversized public snapshot')
        document = json.loads(response.content.decode('utf-8-sig'))
        if not isinstance(document, list) or not document:
            raise ValueError('Invalid public snapshot')
        snapshots[kind] = document
        report['sources'][kind] = {'url': url, 'sha256': hashlib.sha256(response.content).hexdigest()}
    rows = {r['eq_id']: r for r in snapshots['improvement']}
    for wanted in pending:
        row = rows.get(wanted['equipment_id'], {})
        for sid in wanted['ship_ids']:
            helpers = [h for route in row.get('improvement', []) for h in route['helpers']
                       if sid in h['ship_ids'] and h['days'] and set(h['days']) <= set(range(7))]
            days = sorted({d for h in helpers for d in h['days']})
            report['helpers'].append({'equipment_id': wanted['equipment_id'], 'ship_id': sid,
                                      'weekdays_found': days, 'requires_review': True})
    baseline = json.loads((root/'data/development/DevelopmentPool.json').read_text(encoding='utf-8'))
    report['development_changed'] = snapshots['development'] != baseline
    from bs4 import BeautifulSoup
    report['quest_prerequisites'] = []
    for row in json.loads((root/'data/quest_december_updates.json').read_text(encoding='utf-8'))['quests']:
        if not row.get('prerequisite_incomplete'):
            continue
        url = row['source_url']
        if not url.startswith('https://zekamashi.net/kancolle-kouryaku/'):
            raise ValueError('Unexpected reviewed quest source')
        response = get(url, timeout=30)
        response.raise_for_status()
        if len(response.content) > 8 * 1024 * 1024:
            raise ValueError('Oversized reviewed quest source')
        soup = BeautifulSoup(response.content, 'html.parser')
        article = soup.select_one('article')
        if article is None:
            raise ValueError('Quest article unavailable')
        text = article.get_text(' ', strip=True)
        snippets = [text[max(0,n-20):n+250] for n in range(len(text)) if text.startswith('前提', n)]
        report['quest_prerequisites'].append({'code':row['wiki_id'], 'source_url':url,
                                            'source_sha256':hashlib.sha256(response.content).hexdigest(),
                                            'statements':snippets[:5], 'requires_review':True})
    report['note'] = 'Public sources rechecked. Candidate data only; runtime files and quiz scores were not modified.'
    return report, snapshots


def tick(now=None, *, root=ROOT, directory=None, get=requests.get):
    now = now or datetime.now(timezone.utc)
    config = json.loads((root/'data/maintenance_review_schedule.json').read_text(encoding='utf-8'))
    due = datetime.fromisoformat(config['run_after'])
    if now < due:
        return
    directory = Path(directory) if directory else cache_dir()
    directory.mkdir(parents=True, exist_ok=True)
    job = config['id']
    with sqlite3.connect(directory/'jobs.sqlite3', timeout=10) as db:
        db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, status TEXT, next_attempt REAL)')
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT status,next_attempt FROM jobs WHERE id=?',(job,)).fetchone()
        if row and (row[0] == 'done' or row[1] > now.timestamp()):
            return
        db.execute('INSERT INTO jobs VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,next_attempt=excluded.next_attempt',
                   (job, 'running', now.timestamp()+3600))
    try:
        report, snapshots = inspect_sources(root, get)
        for kind, snapshot in snapshots.items():
            (directory/(job+'-'+kind+'.json')).write_text(json.dumps(snapshot,ensure_ascii=False),encoding='utf-8')
        destination = directory/(job+'-report.json')
        temporary = destination.with_suffix('.tmp')
        temporary.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        temporary.replace(destination)
    except Exception as exc:
        print('[멘테 자료 재확인 실패] ' + type(exc).__name__ + ' · 1시간 후 재시도')
        return
    with sqlite3.connect(directory/'jobs.sqlite3') as db:
        db.execute('UPDATE jobs SET status=? WHERE id=?',('done',job))
    found = sum(bool(r['weekdays_found']) for r in report['helpers'])
    print(f'[멘테 자료 재확인 완료] 개수 요일 확인 가능 {found}/{len(report["helpers"])}건 · 개발 원본 변경 {report["development_changed"]} · 결과: {destination}')


def start_worker():
    def run():
        stop = threading.Event()
        while True:
            try:
                tick()
            except Exception as exc:
                print('[멘테 자료 재확인 일정 오류] ' + type(exc).__name__)
            stop.wait(60)
    worker = threading.Thread(target=run,name='maintenance-review',daemon=True)
    worker.start()
    return worker


if __name__ == '__main__':
    report, _ = inspect_sources()
    print(json.dumps(report,ensure_ascii=False,indent=2))
