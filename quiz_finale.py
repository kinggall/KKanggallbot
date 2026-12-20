"""One-off 2026 year-end quiz finale. Persistent jobs, no nickname permissions."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import threading

KST = timezone(timedelta(hours=9))
ROOM = '18182686594126049'
START = datetime(2026, 12, 31, 15, tzinfo=KST)
END = datetime(2026, 12, 31, 22, tzinfo=KST)
NOTICE = '''[칸무스 퀴즈 · 마지막 피버타임]

칸무스 퀴즈는 오늘을 마지막으로 종료합니다.
함께해 주신 여러분 감사합니다!

🔥 오늘 15시~22시
· 출제 횟수 제한 없음
· 정답 제출 쿨타임 없음
· 하루 정답 5회 제한 해제

참여 방법: !퀴즈 / !정답 함선명

22시 신규 출제를 종료하고,
진행 중인 마지막 문제를 마친 뒤 최종 순위를 발표합니다.'''


REMINDER = '''🔥 시즌1 마지막 퀴즈 피버타임 진행 중!
오늘 22시까지 횟수·대기시간 제한 없이 참여할 수 있습니다.
참여: !퀴즈'''
REMINDERS = (
    (START.replace(hour=18), 'reminder18'),
    (START.replace(hour=21), 'reminder21'),
)


def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS quiz_finale (room TEXT PRIMARY KEY, leaders TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS quiz_finale_notices (kind TEXT PRIMARY KEY, status TEXT NOT NULL)')


def leaders(db, room, now):
    if str(room) != ROOM or now < START:
        return None
    stored = db.execute('SELECT leaders FROM quiz_finale WHERE room=?', (ROOM,)).fetchone()
    if stored:
        return json.loads(stored[0])
    if now >= END:
        return None
    rows = db.execute('SELECT player,points FROM scores WHERE room=? ORDER BY points DESC,name,player LIMIT 5', (ROOM,)).fetchall()
    result = [[str(uid), int(points)] for uid, points in rows]
    db.execute('INSERT INTO quiz_finale VALUES (?,?)', (ROOM, json.dumps(result)))
    return result


def ceiling(db, fixed, player):
    if not fixed:
        return None
    ids = [uid for uid, _ in fixed]
    if player == ids[0]:
        return fixed[0][1]
    index = ids.index(player) if player in ids else len(ids)
    above = ids[index - 1]
    row = db.execute('SELECT points FROM scores WHERE room=? AND player=?', (ROOM, above)).fetchone()
    return (int(row[0]) - 1) if row else -1


def points(db, player):
    row = db.execute('SELECT points FROM scores WHERE room=? AND player=?', (ROOM, player)).fetchone()
    return int(row[0]) if row else 0


def final_ranking(text):
    return text.replace('[칸무스 퀴즈 순위]', '[칸무스 퀴즈 · 시즌1 최종순위]', 1)


def tick(service, send):
    """Reserve each message durably before sending to avoid duplicate restart sends.

    Ambiguous delivery failures are logged and not automatically resent.
    """
    from ship_quiz import ranking_text
    now = service.now().astimezone(KST)
    if now < START:
        return
    message = kind = None
    with closing(sqlite3.connect(service.database, timeout=15)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        leaders(db, ROOM, now)
        if now < END:
            kind, message = 'start', NOTICE
            # Only the latest notice is relevant after a delayed startup.
            # Never send a backlog of the start and both reminders together.
            for scheduled, reminder_kind in REMINDERS:
                if now >= scheduled:
                    kind, message = reminder_kind, REMINDER
        else:
            row = db.execute('SELECT state FROM rooms WHERE room=?', (ROOM,)).fetchone()
            active = json.loads(row[0]).get('active') if row else None
            if not active:
                kind = 'end'
                message = '[칸무스 퀴즈 · 시즌1 종료]\n\n함께해 주셔서 감사합니다!\n\n' + final_ranking(ranking_text(db, ROOM))
        if not kind:
            return
        inserted = db.execute('INSERT OR IGNORE INTO quiz_finale_notices VALUES (?,?)', (kind, 'attempted')).rowcount
        if not inserted:
            return
    try:
        send(ROOM, message)
    except Exception as exc:
        print('[퀴즈 종료 공지 전송 실패] ' + kind + ': ' + type(exc).__name__)
        return
    with closing(sqlite3.connect(service.database)) as db, db:
        db.execute('UPDATE quiz_finale_notices SET status=? WHERE kind=?', ('sent', kind))


def start_worker(service_factory, reply_url):
    import requests
    def send(room, text):
        response = requests.post(reply_url, json={'type':'text', 'room':room, 'data':text}, timeout=10)
        response.raise_for_status()
    def run():
        stop = threading.Event()
        while True:
            try:
                tick(service_factory(), send)
            except Exception as exc:
                print('[퀴즈 종료 일정 오류] ' + type(exc).__name__)
            stop.wait(1)
    worker = threading.Thread(target=run, name='quiz-finale', daemon=True)
    worker.start()
    return worker
