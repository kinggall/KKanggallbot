"""Reviewed availability changes whose new probabilities are not yet published upstream."""
import json
from pathlib import Path


def updates(root):
    path = Path(root) / 'data/development_updates_20261218.json'
    return json.loads(path.read_text(encoding='utf-8'))['groups'] if path.exists() else []


def item_reply(root, item_id, name):
    group = next((g for g in updates(root) if item_id in g['items']), None)
    if not group:
        return None
    return (f'[개발 변경 · {name}]\n' + group['text'] +
            '\n· 정확한 레시피·개발 확률·실패율: 최신 수치 확인 중\n'
            '· 2026-12-18 공식 공지 기준. 기존 확률표로 최적 레시피를 판정하지 않습니다.')


def secretary_reply(root, info):
    groups = [g for g in updates(root) if info['type'] in g.get('types', []) or info['base'] in g.get('families', [])]
    if not groups:
        return None
    return ('[개발 변경 · 2026-12-18]\n' + '\n'.join(g['text'] for g in groups) +
            '\n· 이 비서함의 최신 확률표는 확인 중입니다. 개발 결과별 확률·실패율 표시는 보류합니다.')
