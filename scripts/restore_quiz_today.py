"""Preview or restore this quiz day's results from local Iris chat logs."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys
import uuid

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from equipment_lookup import normalize
from ship_quiz import KST, RANKED_COOLDOWN_ROOM_ID, QuizCatalog, answer_day, answer_penalty_step

CORRECT = re.compile(r'🎉 (.+)님 정답!\n정답: ([^\n]+)\n\n\+1점 · 누적 (\d+)점(?:\n✔️ 오늘 정답 5회 완료)?(?:\n다음 문제: !퀴즈)?')


def query(base, sql, bind):
    response = requests.post(base + '/query', json={'query': sql, 'bind': bind}, timeout=30)
    response.raise_for_status()
    document = response.json()
    if not isinstance(document, dict) or document.get('error') or not isinstance(document.get('data'), list):
        raise ValueError('Iris 로그 조회 실패. /query 응답 형식을 확인해 주세요.')
    return document['data']


def read_logs(base, room, start, end):
    # The v/user_id columns are required by Iris to decrypt message text.
    columns = 'id,user_id,message,v,type,created_at'
    if not query(base, 'SELECT id FROM db1.chat_logs WHERE chat_id=? AND created_at<? LIMIT 1',
                 [room, start]):
        raise ValueError('03시 이전 로그가 없어 오늘 전체 로그의 보존 여부를 확인할 수 없습니다. 적용하지 않습니다.')
    result = []
    cursor = (start, -1)
    while True:
        rows = query(base, f'SELECT {columns} FROM db1.chat_logs WHERE chat_id=? '
                     'AND created_at>=? AND created_at<? '
                     'AND (created_at>? OR (created_at=? AND id>?)) ORDER BY created_at,id LIMIT 500',
                     [room, start, end, cursor[0], cursor[0], cursor[1]])
        if not rows:
            break
        next_cursor = (int(rows[-1]['created_at']), int(rows[-1]['id']))
        if next_cursor <= cursor:
            raise ValueError('로그 페이지 순서가 잘못되었습니다. 적용하지 않습니다.')
        result.extend(rows)
        cursor = next_cursor
        if len(result) > 100000:
            raise ValueError('조회 로그가 너무 많습니다. 적용하지 않습니다.')
    return result


def snapshot(database, room):
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        row = db.execute('SELECT state FROM rooms WHERE room=?', (room,)).fetchone()
        if not row:
            raise ValueError('이 방의 퀴즈 기록이 없습니다.')
        scores = db.execute('SELECT player,name,points FROM scores WHERE room=? ORDER BY player', (room,)).fetchall()
    return row[0], scores


def reconstruct(logs, bot_id, scores, answers):
    """Use only the logged-in bot's exact confirmations; never count answer attempts."""
    score_by_id = {str(uid): (name, int(points)) for uid, name, points in scores}
    names = defaultdict(set)
    for uid, (name, _) in score_by_id.items():
        names[name].add(uid)
    recent = []
    events = []
    seen_logs = set()
    seen_awards = set()
    for log in sorted(logs, key=lambda r: (int(r['created_at']), int(r['id']))):
        log_id = str(log['id'])
        if log_id in seen_logs:
            continue
        seen_logs.add(log_id)
        uid = str(log['user_id'])
        text = str(log.get('message') or '').replace('\r\n', '\n').strip()
        stamp = int(log['created_at'])
        if text.startswith('!정답 '):
            recent.append((stamp, uid, normalize(text[len('!정답 '):])))
        if uid != str(bot_id):
            continue
        match = CORRECT.fullmatch(text)
        if not match:
            if text.startswith('🎉 ') and '님 정답!' in text:
                raise ValueError('지원하지 않는 정답 안내 형식이 있습니다. 적용하지 않습니다.')
            continue
        name, solution, points = match.groups()
        points = int(points)
        key = normalize(solution)
        families = answers.get(key, set())
        candidates = set(names.get(name, set()))
        possible = {p for t,p,a in recent if 0 <= stamp-t <= 300
                    and (a == key or (families and answers.get(a, set()) == families))}
        if len(candidates) != 1:
            candidates = (candidates & possible) if candidates else possible
        if len(candidates) != 1:
            raise ValueError(f'정답자 사용자 ID를 유일하게 확인하지 못했습니다: {name}')
        player = next(iter(candidates))
        if player not in score_by_id:
            raise ValueError('현재 점수표에 없는 정답자가 있습니다. 적용하지 않습니다.')
        award = (player, points)
        if award in seen_awards:
            continue  # Duplicate delivery of the same cumulative-score confirmation.
        seen_awards.add(award)
        events.append((player, points))
    if not events:
        raise ValueError('오늘 정답 안내 로그가 없습니다. 일일 기록을 0으로 덮어쓰지 않습니다.')
    counts = Counter(p for p, _ in events)
    last_points = {}
    for player, points in events:
        if player in last_points and points != last_points[player] + 1:
            raise ValueError('정답 안내의 누적 점수가 연속되지 않습니다. 로그 누락/점수 변경을 확인해 주세요.')
        last_points[player] = points
    baseline = {p: points-counts[p] for p, (_, points) in score_by_id.items()}
    if any(points < 0 for points in baseline.values()):
        raise ValueError('로그와 현재 누적 점수가 일치하지 않습니다.')
    for player, points in last_points.items():
        if points != score_by_id[player][1]:
            raise ValueError('로그의 마지막 누적 점수와 현재 점수가 다릅니다. 봇을 멈춘 뒤 다시 실행해 주세요.')
    bonus = Counter()
    for player, points in events:
        baseline[player] += 1
        if baseline[player] != points:
            raise ValueError('오늘의 점수 변화가 로그와 맞지 않습니다. 적용하지 않습니다.')

    for player, count in counts.items():
        points = score_by_id[player][1]
        rank = 1 + sum(value > points for value in baseline.values())
        bonus[player] = answer_penalty_step(rank) * count
    return dict(counts), dict(bonus)


def replacement(raw, room, day, counts, bonus):
    state = json.loads(raw)
    old = state.get('answer_penalties' if room == RANKED_COOLDOWN_ROOM_ID else 'daily_answers', {})
    if old.get('day') == day:
        for player, count in old.get('wins', {}).items():
            if count > counts.get(player, 0):
                raise ValueError('조회 로그보다 기존 일일 정답 수가 많습니다. 로그가 빠졌을 수 있어 적용하지 않습니다.')
    if room == RANKED_COOLDOWN_ROOM_ID:
        state['answer_penalties'] = dict(version=3, day=day, players=bonus, wins=counts)
    else:
        state['daily_answers'] = dict(day=day, wins=counts)
    return state


def apply(database, room, original, scores, updated, day):
    with closing(sqlite3.connect(database.as_uri() + '?mode=rw', uri=True, timeout=15)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            if answer_day(datetime.now(KST)) != day:
                raise ValueError('복구 중 03시 경계를 지났습니다. 다시 실행해 주세요.')
            current = db.execute('SELECT state FROM rooms WHERE room=?', (room,)).fetchone()
            current_scores = db.execute('SELECT player,name,points FROM scores WHERE room=? ORDER BY player', (room,)).fetchall()
            if not current or current[0] != original or current_scores != scores:
                raise ValueError('조회 중 퀴즈 기록이 바뀌었습니다. 파이썬 봇만 멈춘 뒤 다시 실행해 주세요.')
            backup_dir = database.parent / 'backups'
            backup_dir.mkdir(exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
            backup = backup_dir / f'before-today-restore-{stamp}-{uuid.uuid4().hex[:8]}.sqlite3'
            with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as reader, \
                    closing(sqlite3.connect(backup)) as target:
                reader.backup(target)
            db.execute('UPDATE rooms SET state=? WHERE room=?', (json.dumps(updated, ensure_ascii=False), room))
            db.commit()
            return backup
        except Exception:
            db.rollback()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--room', default=RANKED_COOLDOWN_ROOM_ID)
    parser.add_argument('--iris', default='http://127.0.0.1:3000')
    parser.add_argument('--apply', action='store_true', help='Back up and replace today totals; default is preview only')
    args = parser.parse_args()
    database = (ROOT / '.quiz/quiz.sqlite3').resolve()
    now = datetime.now(KST)
    day = answer_day(now)
    start = datetime.fromisoformat(day).replace(hour=3, tzinfo=KST)
    try:
        raw, scores = snapshot(database, args.room)
        response = requests.get(args.iris.rstrip('/') + '/config', timeout=10)
        response.raise_for_status()
        config = response.json()
        if not isinstance(config, dict):
            raise ValueError('Iris 설정 응답이 올바르지 않습니다.')
        config = config.get('payload', config)
        if not isinstance(config, dict):
            raise ValueError('Iris 설정 응답이 올바르지 않습니다.')
        bot_id = str(config.get('bot_id') or config.get('botId') or '')
        if not bot_id.isdecimal() or int(bot_id) <= 0:
            raise ValueError('Iris 봇 사용자 ID를 확인할 수 없습니다.')
        logs = read_logs(args.iris.rstrip('/'), args.room, int(start.timestamp()), int(now.timestamp()) + 1)
        counts, bonus = reconstruct(logs, bot_id, scores, QuizCatalog().answers)
        updated = replacement(raw, args.room, day, counts, bonus)
        names = {str(p): n for p,n,_ in scores}
        print(f'조회된 정답 안내 기준: {start:%Y-%m-%d %H:%M} ~ {now:%Y-%m-%d %H:%M} (한국시간)')
        for player in sorted(counts, key=lambda p: (-counts[p], names[p])):
            suffix = f' / 가산 {bonus.get(player, 0)}초' if args.room == RANKED_COOLDOWN_ROOM_ID else ''
            print(f'· {names[player]}: 오늘 {counts[player]}개{suffix}')
        print('누적 점수·출제 횟수·진행 문제는 유지합니다. 기존 기록에 더하지 않고 오늘 합계로 복구합니다.')
        if args.apply:
            backup = apply(database, args.room, raw, scores, updated, day)
            print(f'복구 완료. 백업: {backup}')
        else:
            print('미리보기만 완료했습니다. 적용하려면 파이썬 봇만 멈추고 같은 명령 뒤에 --apply를 붙여 실행하세요.')
    except (ValueError, KeyError, TypeError, sqlite3.Error, OSError, requests.RequestException) as error:
        raise SystemExit(str(error))


if __name__ == '__main__':
    main()
