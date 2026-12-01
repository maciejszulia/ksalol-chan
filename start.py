#!/usr/bin/env python3
"""Setup i start ksalol-chan: srodowisko, czcionki, token, intent - potem bot rusza.

Uzycie:  ./start.py        (pyta o token tylko wtedy, gdy ten w token.txt nie dziala)
         ./start.py --token   wymusza podanie nowego tokenu
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from getpass import getpass
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV_PY = HERE / '.venv' / 'bin' / 'python'
TOKEN_FILE = HERE / 'token.txt'
IMPACT_SRC = Path('/mnt/windows/Windows/Fonts/impact.ttf')

DISCORD = 'https://discord.com'
PORTAL = f'{DISCORD}/developers/applications'
# View Channel + Send Messages + Attach Files + Read Message History
INVITE_PERMISSIONS = 1024 | 2048 | 32768 | 65536
MESSAGE_CONTENT_FLAGS = (1 << 18) | (1 << 19)  # pelny + limited (bot ponizej 100 serwerow)

GREEN, YELLOW, RED, DIM, OFF = '\033[32m', '\033[33m', '\033[31m', '\033[2m', '\033[0m'


def step(text: str) -> None:
    print(f'{DIM}==>{OFF} {text}')


def die(text: str, hint: str = '') -> None:
    print(f'{RED}x{OFF} {text}')
    if hint:
        print(f'  {hint}')
    sys.exit(1)


def api(path: str, token: str) -> dict | int:
    """Zwraca JSON albo kod bledu HTTP."""
    request = urllib.request.Request(
        f'https://discord.com/api/v10{path}',
        headers={'Authorization': f'Bot {token}', 'User-Agent': 'DiscordBot (ksalol-chan, 0.4)'},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        return error.code
    except OSError as error:
        die(f'brak polaczenia z Discordem: {error}')


def ensure_env() -> None:
    if not VENV_PY.exists():
        step('tworze .venv')
        subprocess.run([sys.executable, '-m', 'venv', str(HERE / '.venv')], check=True)
    step('sprawdzam zaleznosci')
    subprocess.run([str(VENV_PY), '-m', 'pip', 'install', '-q', '-r', str(HERE / 'requirements.txt')],
                   check=True)

    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        die('brak ffmpeg/ffprobe w PATH', 'sudo pacman -S ffmpeg')
    if not all(shutil.which(tool) for tool in ('pdflatex', 'pdftoppm', 'bwrap')):
        die('brak pdflatex/pdftoppm/bwrap w PATH (komenda .tex)',
            'sudo pacman -S texlive-basic texlive-latexextra poppler bubblewrap')

    impact = HERE / 'fonts' / 'impact.ttf'
    if not impact.exists():
        if IMPACT_SRC.exists():
            step('kopiuje Impact z partycji Windows')
            shutil.copy(IMPACT_SRC, impact)
        else:
            die('brak fonts/impact.ttf',
                f'zamontuj partycje Windows albo: yay -S ttf-ms-fonts && cp /usr/share/fonts/TTF/impact.ttf {impact}')


def stored_token() -> str:
    try:
        return TOKEN_FILE.read_text().strip()
    except OSError:
        return ''


def ask_token() -> str:
    print()
    print(f'  Token bierzesz stad: {PORTAL}/779002408101478400/bot -> Reset Token')
    try:
        token = getpass('  Wklej token (nie bedzie widac): ').strip().strip('"\'')
    except (EOFError, KeyboardInterrupt):
        print()
        die('przerwane - bez tokenu bot nie wystartuje')
    if not token:
        die('nic nie wklejono')
    return token


def resolve_token(force_ask: bool) -> tuple[str, dict]:
    token = '' if force_ask else stored_token()
    while True:
        if not token:
            token = ask_token()
        step('sprawdzam token')
        identity = api('/users/@me', token)
        if isinstance(identity, dict):
            return token, identity
        if identity == 401:
            print(f'{RED}x{OFF} ten token jest niewazny (401)')
            token = ''
        else:
            die(f'Discord odpowiedzial {identity}')


def save_token(token: str) -> None:
    if stored_token() != token:
        TOKEN_FILE.write_text(token + '\n')
        step(f'zapisano {TOKEN_FILE.name}')
    os.chmod(TOKEN_FILE, 0o600)


def check_intent(token: str) -> str:
    app_id = '779002408101478400'
    while True:
        application = api('/applications/@me', token)
        if not isinstance(application, dict):
            print(f'{YELLOW}!{OFF} nie sprawdze intentu (HTTP {application})')
            return app_id

        app_id = application.get('id', app_id)
        if application.get('flags', 0) & MESSAGE_CONTENT_FLAGS:
            print(f'{GREEN}v{OFF} Message Content Intent wlaczony')
            return app_id

        print(f'{YELLOW}!{OFF} Message Content Intent WYLACZONY - bot nie zobaczy tresci wiadomosci')
        print(f'  {PORTAL}/{app_id}/bot -> Privileged Gateway Intents -> Message Content Intent')
        try:
            answer = input('  Wlacz go i nacisnij Enter (albo "n" zeby pominac): ')
        except (EOFError, KeyboardInterrupt):
            print()
            return app_id
        if answer.strip().lower() == 'n':
            return app_id


def main() -> None:
    force_ask = '--token' in sys.argv[1:]
    ensure_env()
    token, identity = resolve_token(force_ask)
    print(f'{GREEN}v{OFF} token dziala: {identity.get("username")} (id {identity.get("id")})')
    save_token(token)
    app_id = check_intent(token)

    print()
    print('  Zaproszenie bota na serwer:')
    print(f'  {DISCORD}/oauth2/authorize'
          f'?client_id={app_id}&scope=bot&permissions={INVITE_PERMISSIONS}')
    print()
    print(f'{GREEN}==>{OFF} startuje bota, Ctrl+C konczy')
    print(f'{DIM}    komendy: .caption <tekst> | .meme <tekst>{OFF}')
    print()
    os.execv(str(VENV_PY), [str(VENV_PY), str(HERE / 'bot.py')])


if __name__ == '__main__':
    main()
