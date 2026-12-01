#!/usr/bin/env python3
"""Sciaga cala historie kanalow tekstowych serwera do history.db (dlugi kontekst ksalol-samy).

Uzycie: .venv/bin/python archive.py "spelniacz zyczen"   (fragment nazwy serwera; bez argumentu - wszystkie)
Mozna przerwac i puscic ponownie - kanaly sciagniete do konca sa pomijane, reszta leci od najstarszej zapisanej.
"""

import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

import store
from token_helper import get_token

PAUSE = 1.0  # s miedzy zapytaniami - zostawia zapas limitu dla dzialajacego bota
HEADERS = {'Authorization': 'Bot ' + get_token(), 'User-Agent': 'DiscordBot (ksalol-chan, 0.4)'}


def api(path: str):
    for _ in range(8):
        try:
            request = urllib.request.Request('https://discord.com/api/v10' + path, headers=HEADERS)
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.load(response)
                # Bez 429: bot jedzie na tym samym tokenie, wiec archiwum idzie wolno i szanuje kubelek limitu.
                if response.headers.get('X-RateLimit-Remaining') == '0':
                    time.sleep(float(response.headers.get('X-RateLimit-Reset-After', 1)) + 0.5)
                time.sleep(PAUSE)
                return data
        except urllib.error.HTTPError as error:
            if error.code == 429:
                time.sleep(float(error.headers.get('Retry-After', 2)) + 0.5)
                continue
            return error.code
        except OSError:
            time.sleep(3)
    return 0


def row(m: dict, guild_id: int) -> tuple:
    content = m.get('content') or ''
    for u in m.get('mentions', []):  # <@id> -> @nick, jak clean_content w discord.py
        content = re.sub(rf'<@!?{u["id"]}>', '@' + (u.get('global_name') or u['username']), content)
    if not content and m.get('attachments'):
        content = '[zalacznik]'
    ref = m.get('referenced_message') or {}
    reply_to = (ref.get('author') or {}).get('global_name') or (ref.get('author') or {}).get('username')
    a = m['author']
    return (int(m['id']), int(m['channel_id']), guild_id, int(a['id']), a['username'],
            a.get('global_name') or a['username'], int(a.get('bot', False)),
            datetime.fromisoformat(m['timestamp']).timestamp(), content, reply_to)


def main() -> None:
    wanted = sys.argv[1].lower() if len(sys.argv) > 1 else ''
    db = store.connect()
    for guild in api('/users/@me/guilds'):
        if wanted not in guild['name'].lower():
            continue
        channels = api(f"/guilds/{guild['id']}/channels")
        for channel in channels if isinstance(channels, list) else []:
            cid = int(channel['id'])
            if channel['type'] not in (0, 5) or db.execute('SELECT 1 FROM archived WHERE channel_id=?', (cid,)).fetchone():
                continue
            oldest = db.execute('SELECT MIN(id) FROM messages WHERE channel_id=?', (cid,)).fetchone()[0]
            before, total = (f'&before={oldest}' if oldest else ''), 0
            while True:
                batch = api(f'/channels/{cid}/messages?limit=100{before}')
                if not isinstance(batch, list):
                    print(f"#{channel['name']}: blad {batch}, przerywam kanal", flush=True)
                    break
                if not batch:
                    db.execute('INSERT OR IGNORE INTO archived VALUES (?)', (cid,))
                    db.commit()
                    break
                store.insert(db, [row(m, int(guild['id'])) for m in batch])
                total += len(batch)
                before = f"&before={batch[-1]['id']}"
                if total % 2000 == 0:
                    print(f"#{channel['name']}: {total}...", flush=True)
            print(f"#{channel['name']}: {total} nowych", flush=True)
    print('razem w bazie:', db.execute('SELECT COUNT(*) FROM messages').fetchone()[0], flush=True)


if __name__ == '__main__':
    main()
