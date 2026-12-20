"""Reviewed wiki snapshots layered over the upstream quest database."""
from copy import deepcopy
import json
import unicodedata


# The archived wiki snapshot used sequential numbers for all sortie tasks.
# EO separates onetime, weekly and monthly codes. Never retain conflicting
# sequential numbers as command aliases.
OCTOBER_CODES = {
    '2610 B1': ('2610 B1', 984),
    '2610 B2': ('2610 Bw1', 985),
    '2610 B3': ('2610 B2', 986),
    '2610 B4': ('2610 Bm1', 987),
    '2610 B5': ('2610 B3', 1038),
    '2610 B6': ('2610 Bw2', 1039),
    '2610 B7': ('2610 Bm2', 1040),
    '2610 B8': ('2610 B4', 1002),
    '2610 C1': ('2610 Cw1', 359),
    '2610 F1': ('2610 Fm1', 1119),
    '2610 F2': ('2610 F1', 1171),
}


def canonicalize_october(update):
    """Convert the reviewed snapshot once, preserving original source rows."""
    update = deepcopy(update)
    update['source']['code_policy'] = 'EO canonical codes; original wiki codes retained only as source_wiki_id, not search aliases'
    update['source']['code_reference'] = 'ElectronicObserverEN/Data@79a2c818924060dcb3b18dbdb043b855bcc04694:Data/Quests.json'
    for row in update['quests']:
        source = row.get('source_wiki_id', row['wiki_id'])
        if source not in OCTOBER_CODES:
            continue
        already = 'source_wiki_id' in row
        code, api_id = OCTOBER_CODES[source]
        row.update(wiki_id=code, source_wiki_id=source, game_api_id=api_id)
        row['aliases'] = [code.replace(' ', '')]
        if not already:
            row['prerequisite_codes'] = [OCTOBER_CODES.get(c, (c, None))[0]
                                         for c in row['prerequisite_codes']]
    return update


def identity(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())


def apply_updates(data, root):
    path = root / 'data/quest_wiki_updates.json'
    if not path.exists():
        return data
    data = deepcopy(data)
    update = json.loads(path.read_text(encoding='utf-8'))
    november_path = root / 'data/quest_november_updates.json'
    if november_path.exists():
        november = json.loads(november_path.read_text(encoding='utf-8'))
        update['quests'].extend(november['quests'])
        data['sources']['wiki_november_quests'] = november['source']
    saury_path = root / 'data/quest_saury_2026_updates.json'
    if saury_path.exists():
        saury = json.loads(saury_path.read_text(encoding='utf-8'))
        # EO reused 2611 F1 for two different API IDs. Retain the permanent
        # torpedo quest under its wiki code; reserve 2611 F1 for saury.
        for row in update['quests']:
            if row.get('game_api_id') == 1172:
                row['wiki_id'] = 'F144'
                row['aliases'] = ['F144']
            if row.get('game_api_id') == 386:
                row.update(deepcopy(saury['existing_updates']['386']))
        update['quests'].extend(saury['quests'])
        data['sources']['wiki_saury_2026_quests'] = saury['source']
    december_path = root / 'data/quest_december_updates.json'
    if december_path.exists():
        december = json.loads(december_path.read_text(encoding='utf-8'))
        update['quests'].extend(december['quests'])
        data['sources']['december_2026'] = december['source']
    by_code = {q['wiki_id'].replace(' ', '').casefold(): key for key, q in data['quests'].items()}
    keys = {}
    for row in update['quests']:
        code = row['wiki_id']
        if code in keys:
            raise ValueError('Duplicate wiki update: ' + code)
        key = row.get('storage_key') or (str(row['game_api_id']) if row.get('game_api_id') else by_code.get(
            code.replace(' ', '').casefold(), 'wiki:' + code.replace(' ', '')))
        previous = data['quests'].get(key)
        if previous and previous.get('name_jp') and identity(previous['name_jp']) != identity(row['name_jp']):
            raise ValueError('Quest code/title conflict requires review: ' + code)
        keys[code] = key
        item = deepcopy(row)
        item['game_id'] = int(key) if key.isdigit() else key
        item['aliases'] = list(dict.fromkeys([*item.get('aliases', []), code.replace(' ', '')]))
        data['quests'][key] = item
        data['codes'][key] = code
    lookup = {q['wiki_id'].replace(' ', '').casefold(): key for key, q in data['quests'].items()}
    lookup.update({code.replace(' ', '').casefold(): key for key, code in data['codes'].items()
                   if code.replace(' ', '').casefold() not in lookup})
    for row in update['quests']:
        item = data['quests'][keys[row['wiki_id']]]
        item['prereqs'] = []
        for code in item.pop('prerequisite_codes'):
            key = lookup.get(code.replace(' ', '').casefold())
            if key is None:
                raise ValueError('Unresolved wiki prerequisite: ' + code)
            item['prereqs'].append(int(key) if key.isdigit() else key)
    data['sources']['wiki_new_quests'] = update['source']
    supplement_path = root / 'data/quest_translation_supplements.json'
    if supplement_path.exists():
        supplement = json.loads(supplement_path.read_text(encoding='utf-8'))
        for row in supplement['quests']:
            key = str(row['game_id'])
            if data['quests'].get(key) == row:
                continue  # Applying the same reviewed overlay twice is harmless.
            if key in data['quests'] or any(identity(q['wiki_id']) == identity(row['wiki_id'])
                                            for q in data['quests'].values()):
                raise ValueError('Duplicate supplemental quest: ' + row['wiki_id'])
            data['quests'][key] = deepcopy(row)
            data['codes'][key] = row['wiki_id']
        data['sources']['translation_supplements'] = supplement['source']
    if december_path.exists():
        for row in data['quests'].values():
            if row.get('limited') and row.get('release_date', '') in ('2026-10-14', '2026-11-11', '2026-11-24'):
                row['unavailable'] = True
            if row.get('name_jp') == '秋季大演習':
                row['unavailable'] = True
    return data
