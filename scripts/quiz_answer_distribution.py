"""Read retained Iris confirmations and compare answer ship-type proportions. No writes."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
import sys

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ship_quiz import QuizCatalog, KST, RANKED_COOLDOWN_ROOM_ID, normalize
from scripts.restore_quiz_today import query, CORRECT


def count_answers(logs, bot_id, catalog):
    names = defaultdict(set)
    for question in catalog.details.values():
        names[normalize(question['name'])].add(question['kind'])
    counts = Counter()
    seen = set()
    unknown = unsupported = total = 0
    for row in logs:
        if str(row.get('user_id')) != str(bot_id) or str(row['id']) in seen:
            continue
        seen.add(str(row['id']))
        text = str(row.get('message') or '').replace('\r\n', '\n').strip()
        match = CORRECT.fullmatch(text)
        if not match:
            unsupported += int(text.startswith('🎉 ') and '님 정답!' in text)
            continue
        total += 1
        kinds = names.get(normalize(match[2]), set())
        if len(kinds) != 1:
            unknown += 1
        else:
            counts[next(iter(kinds))] += 1
    return counts, total, unknown, unsupported


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--iris', default='http://127.0.0.1:3000')
    parser.add_argument('--room', default=RANKED_COOLDOWN_ROOM_ID)
    args = parser.parse_args()
    base = args.iris.rstrip('/')
    response = requests.get(base + '/config', timeout=10)
    response.raise_for_status()
    document = response.json()
    if not isinstance(document, dict) or document.get('error'):
        raise ValueError('Iris 계정 조회 실패')
    config = document.get('payload', document)
    uid = str(config.get('bot_id', '')) if isinstance(config, dict) else ''
    if not uid.isdecimal() or int(uid) <= 0:
        raise ValueError('봇 계정 ID를 확인하지 못했습니다.')
    cursor = (-1, -1)
    logs = []
    end = int(datetime.now(KST).timestamp()) + 1
    while True:
        rows = query(base, 'SELECT id,user_id,message,v,type,created_at FROM db1.chat_logs '
                     'WHERE chat_id=? AND created_at<? AND (created_at>? OR (created_at=? AND id>?)) '
                     'ORDER BY created_at,id LIMIT 500',
                     [str(args.room), end, cursor[0], cursor[0], cursor[1]])
        if not rows:
            break
        next_cursor = (int(rows[-1]['created_at']), int(rows[-1]['id']))
        if next_cursor <= cursor:
            raise ValueError('로그 페이지 순서 오류')
        logs.extend(rows)
        cursor = next_cursor
        if len(logs) > 500000:
            raise ValueError('조회 기록이 50만 건을 초과했습니다. 집계를 중단합니다.')
    catalog = QuizCatalog()
    counts, total, unknown, unsupported = count_answers(logs, uid, catalog)
    print('[실제 퀴즈 정답 함종 비율]')
    if logs:
        stamps = [int(row['created_at']) for row in logs]
        print('보존 채팅 기록: ' + datetime.fromtimestamp(min(stamps), KST).strftime('%Y-%m-%d %H:%M')
              + ' ~ ' + datetime.fromtimestamp(max(stamps), KST).strftime('%Y-%m-%d %H:%M'))
    print(f'정답 발표 {total}건 / 함종 확인 {sum(counts.values())}건 / 함종 미확인 {unknown}건 / 미지원 정답 형식 {unsupported}건')
    if not counts:
        print('집계 가능한 정답 기록이 없습니다.')
        return
    forms = Counter(q['kind'] for q in catalog.details.values())
    print('\n함종 | 실제 정답 수 | 실제 정답 비율 | 칸무스 비율(개장형 포함) | 차이')
    for kind in sorted(forms, key=lambda k: -forms[k]):
        observed = 100 * counts[kind] / sum(counts.values())
        actual = 100 * forms[kind] / sum(forms.values())
        print(f'{kind} | {counts[kind]} | {observed:.2f}% | {actual:.2f}% | {observed-actual:+.2f}%p')
    print('\n보존된 정답 발표 기준이며 삭제·유실된 기록은 포함하지 않습니다. 보너스 정답도 포함합니다.')
    print('정답 발표의 개장형 명칭을 현재 도감과 대조합니다. 미확인 건은 비율 분모에서 제외합니다.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, requests.RequestException) as error:
        print('집계 실패: ' + (str(error) if isinstance(error, ValueError) else type(error).__name__))
        raise SystemExit(1)
