"""ksalol-chan - entry point.

Komendy: .caption i .meme (logika z github.com/NotSoBot/notsobot.ts, MIT), .tex (LaTeX -> PNG).
Uruchomienie: .venv/bin/python bot.py  (token w token.txt)
"""

import asyncio
import base64
import difflib
import io
import json
import logging
import os
import random
import re
import shutil
import tempfile
import time
import urllib.parse
from datetime import date, datetime, timedelta
from pathlib import Path

import aiohttp
import discord
from discord.ext import commands, tasks

import latex
import media
import store
import memetext
import render
from token_helper import get_token

try:
    from private_data import (  # names, personas and prompts live outside git
        ROASTS,
        OWNER_USER,
        CHAT_PROMPT,
        CHAT_MODES,
        LEARN_PROMPT,
        KUROMI_GIFS,
        ANIME_SONGS,
        NAME_ALIASES,
        REFLECT_PROMPT,
        SELFTESTS,
        PERSON_NAMES,
        FRIEND_USER,
        FRIEND_PHOTO_PROMPT,
        ROAST_TARGET,
        ANILIST_USER,
        USER_NAMES,
        BAD_RE,
        OWNER_NICK,
    )
except ImportError:
    from private_data_example import (  # empty stand-ins for a fresh clone
        ROASTS,
        OWNER_USER,
        CHAT_PROMPT,
        CHAT_MODES,
        LEARN_PROMPT,
        KUROMI_GIFS,
        ANIME_SONGS,
        NAME_ALIASES,
        REFLECT_PROMPT,
        SELFTESTS,
        PERSON_NAMES,
        FRIEND_USER,
        FRIEND_PHOTO_PROMPT,
        ROAST_TARGET,
        ANILIST_USER,
        USER_NAMES,
        BAD_RE,
        OWNER_NICK,
    )

PREFIX = '.'
USAGE = {
    'caption': 'dopisuje tekst na bialym pasie nad obrazem. `|` przenosi reszte pod obraz.',
    'meme': 'klasyczny Impact na obrazie. `|` dzieli gore/dol, bez `|` tekst dzieli sie po polowie slow.',
    'tex': 'renderuje LaTeX. bez `$` calosc to wzor; z `$` - tekst z wzorami. mozna w bloku ```latex```.',
}

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('ksalol')

intents = discord.Intents.default()
intents.message_content = True


class KsalolChan(commands.Bot):
    def __init__(self) -> None:
        super().__init__(command_prefix=commands.when_mentioned_or(PREFIX), intents=intents,
                         allowed_mentions=discord.AllowedMentions(everyone=False, roles=False))
        self.session: aiohttp.ClientSession | None = None

    async def setup_hook(self) -> None:
        chat_initiative.start()
        # Bez wlasnego User-Agent czesc CDN-ow (np. Wikimedia) odpowiada 403.
        self.session = aiohttp.ClientSession(headers={
            'User-Agent': 'ksalol-chan/0.4 (+https://github.com/maciejszulia/ksalol-chan)',
        })

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()
        await super().close()

    async def on_ready(self) -> None:
        log.info('%s online, prefix %r, %d serwer(ow)', self.user, PREFIX, len(self.guilds))


bot = KsalolChan()


def _frames_label(count: int) -> str:
    """Polska odmiana: 1 klatka, 2-4 klatki, reszta klatek."""
    if count == 1:
        return '1 klatka'
    last, last_two = count % 10, count % 100
    if 2 <= last <= 4 and not 12 <= last_two <= 14:
        return f'{count} klatki'
    return f'{count} klatek'


def _stats(output, info: dict, seconds: float) -> str:
    size_mb = f'{output.stat().st_size / 1024 / 1024:.2f}'.replace('.', ',')
    parts = [f'{info["width"]}x{info["height"]}']
    if info['frames'] > 1:
        parts.append(_frames_label(info['frames']))
    parts.append(f'{size_mb} MB')
    parts.append(f'{seconds:.1f}'.replace('.', ',') + ' s')
    return '-# ' + ', '.join(parts)


async def _handle(ctx: commands.Context, mode: str, text: str) -> None:
    url, text = await media.resolve(ctx, text)
    if url is None:
        await ctx.reply('nie widze obrazka - dorzuc zalacznik, link, emoji, wzmianke '
                        'albo odpowiedz na wiadomosc z obrazkiem', mention_author=False)
        return

    text = media.clean_text(ctx, text)
    if not text:
        await ctx.reply(f'brakuje tekstu: `{PREFIX}{mode} <tekst>` - {USAGE[mode]}', mention_author=False)
        return

    top, bottom = (memetext.split_meme if mode == 'meme' else memetext.split_caption)(text)
    log.info('%s: %s', mode, url)
    with tempfile.TemporaryDirectory(prefix='ksalol-') as tmp:
        work = Path(tmp)
        started = time.monotonic()
        async with ctx.typing():
            source = await media.download(bot.session, url, work)
            output = await asyncio.to_thread(render.render, source, work, mode, top, bottom)
            info = await asyncio.to_thread(render.probe, output)
            await ctx.reply(_stats(output, info, time.monotonic() - started),
                            file=discord.File(output), mention_author=False)


@bot.command(name='caption', help=USAGE['caption'])
@commands.cooldown(1, 5, commands.BucketType.user)
async def caption_command(ctx: commands.Context, *, text: str = '') -> None:
    await _handle(ctx, 'caption', text)


@bot.command(name='meme', help=USAGE['meme'])
@commands.cooldown(1, 5, commands.BucketType.user)
async def meme_command(ctx: commands.Context, *, text: str = '') -> None:
    await _handle(ctx, 'meme', text)


@bot.command(name='tex', aliases=['latex'], help=USAGE['tex'])
@commands.cooldown(1, 5, commands.BucketType.user)
async def tex_command(ctx: commands.Context, *, text: str = '') -> None:
    source = latex.unwrap(text)
    if not source:
        await ctx.reply(f'brakuje kodu: `{PREFIX}tex <latex>` - {USAGE["tex"]}', mention_author=False)
        return
    async with ctx.typing():
        png = await asyncio.to_thread(latex.render, source)
    await ctx.reply(file=discord.File(io.BytesIO(png), 'tex.png'), mention_author=False)


# Test bot-vs-bot: odpisuje tylko BOTOM o nazwie zawierajacej '<nick>' (np. <nick>).
# Ludzi ignoruje celowo - to nie ma byc narzedzie do jechania po prawdziwych osobach.
ROAST_COOLDOWN = 20  # s; bez tego dwa boty odpisujace sobie nawzajem zapetla sie

_last_roast = 0.0


@bot.listen('on_message')
async def roast_target_bot(message: discord.Message) -> None:
    global _last_roast
    author = message.author
    if not author.bot or author == bot.user or ROAST_TARGET not in author.name.lower():
        return
    if time.monotonic() - _last_roast < ROAST_COOLDOWN:
        return
    _last_roast = time.monotonic()
    await message.reply(random.choice(ROASTS), mention_author=False)


# Pogadanka (ksalol-sama): zawsze odpowiada na ping/odpowiedz, reaguje na wzmianki o sobie zaleznie od kontekstu,
# czasem sama sie wtraca, ciagnie rozmowe, zaczyna tematy, pisze kilka wiadomosci pod rzad, wrzuca emotki i gify
# i uczy sie serwera (notatki w memory.md). Model: Claude z subskrypcji przez `claude -p`; gdy limit albo blad -
# OpenRouter (OPENROUTER_API_KEY).
CHAT_MODEL = 'claude-sonnet-5-5'
CHAT_EFFORT = 'high'
CHAT_MAX_TOKENS = 20000
CHAT_FALLBACK_MODEL = 'z-ai/glm-5.3-flash'  # model na OpenRouterze (nazwa historyczna - teraz glowny), kontekst 1M
CHAT_PROVIDER = ['z-ai']         # oficjalny Z.AI (fp8) - staly provider = trafienia w prompt cache; inni zapasowo
CHAT_REASONING = 'high'          # wysilek myslenia modelu przed odpowiedzia
CHAT_BACKEND = 'openrouter'      # 'openrouter' = OpenRouter pierwszy (claude -p zapasowo); 'claude' = odwrotnie
CHAT_CLAUDE_PAUSE = 900          # s bez prob claude -p po bledzie limitu (wtedy od razu OpenRouter)
CLAUDE_BIN = shutil.which('claude') or os.path.expanduser('~/.npm-global/bin/claude')
CHAT_HISTORY = 38                # najnowsze wiadomosci z Discorda (numerowane, mozna na nie odpowiadac)
CHAT_CONTEXT_TOKENS = 500000      # docelowy kontekst modelu; po warstwach pamieci reszte wypelnia starsza historia kanalu
CHAT_CHARS_PER_TOKEN = 2.4       # zmierzone na GLM 5.3: 1.15M znakow historii = 469k tokenow
CHAT_LIVE_RESERVE = 60000        # znakow na zmienna czesc (notatki, wspomnienia, najnowsze wiadomosci, instrukcja)
CHAT_RECALL_HITS = 12            # ile starych rozmow pasujacych do tematu przypomina z calego archiwum
CHAT_LINE_MAX = 280              # znakow z jednej wiadomosci (wklejki i sciany tekstu ucinamy)
CHAT_MAX_LINES = 6               # max wiadomosci pod rzad w jednej turze
CHAT_QUIET = 7                   # s ciszy na kanale, zanim zacznie pisac (ktos moze jeszcze cos dopisac)
CHAT_WAIT_MAX = 30               # s - dluzej nie czeka, nawet jak dalej pisza
CHAT_CATCHUP_WINDOW = 3600       # s - po restarcie/bledzie nadrabia pingi i wzmianki z tego okna
CHAT_JOIN_CHANCE = 0.04          # szansa na wtracenie sie do zwyklej wiadomosci
CHAT_JOIN_COOLDOWN = 600         # s miedzy samodzielnymi wtraceniami na kanal
CHAT_ABOUT_COOLDOWN = 120        # s miedzy reakcjami na wzmianke o niej bez pingu (na kanal)
CHAT_ENGAGED_WINDOW = 900        # s od jej ostatniej wiadomosci, przez ktore jest "w rozmowie"
CHAT_FOLLOWUP_AFTER = (180, 1800)  # s ciszy po jej wiadomosci, w ktorych moze pociagnac rozmowe
CHAT_FOLLOWUP_MAX = 3            # ile razy z rzedu moze ciagnac bez odpowiedzi ludzi
CHAT_FOLLOWUP_CHANCE = 0.3       # na kazde sprawdzenie (co 3 min)
CHAT_TOPIC_EVERY = (6 * 3600, 10 * 3600)  # s miedzy samodzielnie zaczetymi tematami (globalnie)
CHAT_TOPIC_HOURS = range(10, 24)  # tylko w dzien
CHAT_LEARN_EVERY = 30            # nowych ludzkich wiadomosci na kanale miedzy aktualizacjami pamieci
CHAT_MEMORY_MAX = 3800           # znakow notatek (ida w kazdym prompcie)
HERE_DIR = Path(__file__).resolve().parent
GIFS_FILE = HERE_DIR / 'gifs.json'
FEEDBACK_FILE = HERE_DIR / 'feedback.md'  # zasady przyjete z feedbacku na czacie
CHAT_FEEDBACK_MAX = 15                     # tyle ostatnich zasad trzyma (starsze wypadaja)
MOOD_FILE = HERE_DIR / 'mood.json'    # nastroj i nastawienie do ludzi (petla nastroju)
SELFTEST_FILE = HERE_DIR / 'selftest.json'
MOOD_BASE = {'energia': 60, 'irytacja': 20}
STATS_FILE = HERE_DIR / 'stats.json'  # licznik tokenow i kosztow (komenda !stats)
ANIME_FILE = HERE_DIR / 'anime.md'  # jej lista z AniList, odswiezana przy starcie
PERSONA_FILE = HERE_DIR / 'persona.md'  # glowny prompt postaci - czytany przy kazdej turze, edycja bez restartu
SELF_FILE = HERE_DIR / 'self.md'        # jej autoportret ("Ja"), przepisywany przez refleksje co CHAT_REFLECT_EVERY
CHAT_REFLECT_EVERY = 6 * 3600
CHAT_SELF_MAX = 3500
PEOPLE_FILE = HERE_DIR / 'people.md'           # profile ludzi z calej historii (research/analyze.py)
SERVER_FILE = HERE_DIR / 'server_history.md'   # kronika serwera, running jokes, slownik (research/analyze.py)
LORE_FILE = HERE_DIR / 'lore.md'   # inside jokes serwera, pisane recznie (nauka tego nie nadpisuje)
MEMORY_FILE = HERE_DIR / 'memory.md'
CALL_RE = re.compile(r'ksalol[\s_-]*sama|@ksalol(?!\w)', re.IGNORECASE)  # pisane z palca = ping
NAME_RE = re.compile(r'(?<![\w-])(ksalol\w*|bot\w{0,3}|bocik\w*)(?![\w-])', re.IGNORECASE)
ANIME_LABELS = [
    'yosuga no sora hiyoku hane eufonius', 'naruto shippuden blue bird', 'tokyo ghoul unravel',
    'attack titan shingeki guren yumiya', 'cowboy bebop tank', 'chainsaw man kick back',
    'fullmetal alchemist brotherhood again', 'bocchi rock seishun complex', 'serial experiments lain duvet',
]
KAOMOJI = ['¯\\_(ツ)_/¯', '(╯°□°)╯︵ ┻━┻', '┬─┬ノ( º _ ºノ)', '(ಠ_ಠ)', '(¬‿¬)', '(￣ー￣)', '(-_-;)', '(°ロ°)',
           '(ー_ー)', '(・_・;)', '(╬ಠ益ಠ)', '(ノ_<)', '(¬_¬)', '( ˘_˘)', 'ಠ‿ಠ', '(・・?)']
PERIOD_START = date(2026, 10, 13)  # jej cykl: okres przez PERIOD_DAYS dni co PERIOD_CYCLE dni, licząc od tej daty
PERIOD_CYCLE, PERIOD_DAYS = 28, 5
KUROMI_CHANCE = 0.05             # szansa, ze do tury sama z siebie dorzuci losowego gifa z Kuromi
TENOR_RE = re.compile(r'https?://(?:www\.)?tenor\.com/view/\S+')
_chat_last_join: dict[int, float] = {}
_chat_last_about: dict[int, float] = {}
_chat_state: dict[int, dict] = {}   # kanal -> last_human, last_mine, unanswered, followups, since_learn
_chat_busy: set[int] = set()
_chat_pending: dict[int, str] = {}  # kanal -> tryb, ktory przyszedl w trakcie generowania (odpowie zaraz po)
_PENDING_RANK = {'engaged': 1, 'about': 2, 'reply': 3, 'research': 4}
RESEARCH_RE = re.compile(r'kuma\w*.{0,25}gier\w*\s+s[lł]own', re.IGNORECASE)  # "no debilka no nie kuma gierek slownych"
_chat_handled: set[int] = set()     # id wiadomosci, na ktore juz reagowala (zeby nadrabianie nie dublowalo)
_claude_paused_until = 0.0
_next_topic = time.monotonic() + random.uniform(*CHAT_TOPIC_EVERY)
_next_reflect = 0.0
_next_decay = time.monotonic() + 3600
_persona_mtime = 0.0  # pierwsza refleksja zaraz po starcie (jesli autoportret jest stary)
try:
    GIFS: list[str] = json.loads(GIFS_FILE.read_text())
except (OSError, ValueError):
    GIFS = []


def _gif_label(url: str) -> str:
    slug = urllib.parse.unquote(url.rstrip('/').rsplit('/', 1)[-1])
    return re.sub(r'-gif-\d+$', '', slug).replace('-', ' ')


def _plain(text: str) -> str:
    text = re.sub(r'<a?:(\w+):\d+>', r':\1:', text)
    return TENOR_RE.sub(lambda m: f'[gif: {_gif_label(m.group(0))}]', text)




def _alias(name: str) -> str:
    return NAME_ALIASES.get(name.lower(), name)


def _who(username: str | None, display: str | None) -> str:
    return USER_NAMES.get(username or '') or _alias(display or username or '?')


def _clean(text: str) -> str:
    text = re.sub(r'https?://(?:www\.)?([^/\s]+)\S*', r'[link \1]', _plain(text))
    for nick, alias in NAME_ALIASES.items():
        text = re.sub(rf'(?<!\w){re.escape(nick)}(?!\w)', alias, text, flags=re.IGNORECASE)
    return text[:CHAT_LINE_MAX] + '...' if len(text) > CHAT_LINE_MAX else text


def _chat_line(m: discord.Message) -> str:
    who = _who(m.author.name, m.author.display_name) + (' (ty)' if m.author == bot.user else '')
    to = ''
    if m.reference and isinstance(m.reference.resolved, discord.Message):
        to = f' [w odpowiedzi do {_who(m.reference.resolved.author.name, m.reference.resolved.author.display_name)}]'
    return f'[{m.created_at.astimezone():%d.%m %H:%M}] {who}{to}: {_clean(m.clean_content)}'


def _row_line(r: tuple) -> str:
    """Linia kontekstu z history.db: (id, author_name, author_display, is_bot, created, content, reply_to, author_id)."""
    who = _who(r[1], r[2]) + (' (ty)' if bot.user and r[7] == bot.user.id else '')
    to = f' [w odpowiedzi do {_alias(r[6])}]' if r[6] else ''
    return f'[{datetime.fromtimestamp(r[4]):%d.%m.%y %H:%M}] {who}{to}: {_clean(r[5] or "")}'


_db = store.connect()  # ponytail: synchroniczny sqlite w petli asyncio - zapytania sa milisekundowe; przy lagach -> to_thread


def _store_msgs(messages) -> None:
    rows = []
    for m in messages:
        if m.guild is None:
            continue
        ref = m.reference.resolved if m.reference and isinstance(m.reference.resolved, discord.Message) else None
        content = m.clean_content or ('[zalacznik]' if m.attachments else '')
        rows.append((m.id, m.channel.id, m.guild.id, m.author.id, m.author.name, m.author.display_name,
                     int(m.author.bot), m.created_at.timestamp(), content, ref.author.display_name if ref else None))
    if rows:
        store.insert(_db, rows)


def _track(kind: str, prompt: int = 0, cached: int = 0, completion: int = 0, cost: float = 0.0) -> None:
    """Dopisuje zuzycie do stats.json: lacznie i per dzien (kind: openrouter / claude / vision / tura)."""
    try:
        stats = json.loads(STATS_FILE.read_text())
    except (OSError, ValueError):
        stats = {'since': date.today().isoformat()}
    for key in ('total', date.today().isoformat()):
        bucket = stats.setdefault(key, {}).setdefault(kind, {'calls': 0, 'prompt': 0, 'cached': 0, 'completion': 0, 'cost': 0.0})
        bucket['calls'] += 1
        bucket['prompt'] += prompt or 0
        bucket['cached'] += cached or 0
        bucket['completion'] += completion or 0
        bucket['cost'] += cost or 0.0
    STATS_FILE.write_text(json.dumps(stats, indent=1))


def _stats_text() -> str:
    try:
        stats = json.loads(STATS_FILE.read_text())
    except (OSError, ValueError):
        return 'jeszcze nic nie zjadlam'

    def block(title: str, data: dict) -> str:
        turns = data.get('tura', {}).get('calls', 0)
        lines = [f'**{title}**: {turns} moich tur']
        for kind, label in (('openrouter', f'OpenRouter ({CHAT_FALLBACK_MODEL})'), ('claude', 'Claude z subskrypcji'),
                            ('vision', 'rozpoznawanie zdjec')):
            b = data.get(kind)
            if b:
                lines.append(f'- {label}: {b["calls"]} zapytan, wejscie {b["prompt"]:_} tok. (z cache {b["cached"]:_}), '
                             f'wyjscie {b["completion"]:_} tok., ~{b["cost"]:.3f} $'.replace('_', ' '))
        return '\n'.join(lines)
    today = date.today().isoformat()
    cost = sum(b.get('cost', 0) for k, b in stats.get('total', {}).items() if k != 'claude')
    return (block('dzisiaj', stats.get(today, {})) + '\n\n' + block(f'od {stats.get("since", "?")}', stats.get('total', {}))
            + f'\n\nkontekst do {CHAT_CONTEXT_TOKENS // 1000}k tokenow, zaplacone na OpenRouterze lacznie ~{cost:.3f} $ '
            '(koszt Claude to tylko wycena, idzie z subskrypcji)')


def _persona() -> str:
    try:
        return PERSONA_FILE.read_text()
    except OSError:
        return CHAT_PROMPT


def _self() -> str:
    try:
        return SELF_FILE.read_text()[:CHAT_SELF_MAX]
    except OSError:
        return ''




async def _reflect() -> None:
    """Petla osobowosci: czyta swoje ostatnie wypowiedzi (z kontekstem) i przepisuje autoportret self.md."""
    if bot.user is None:
        return
    since = time.time() - 2 * 86400
    rows = _db.execute('SELECT id, author_name, author_display, is_bot, created, content, reply_to, author_id, channel_id '
                       'FROM messages WHERE created > ? ORDER BY id', (since,)).fetchall()
    keep: set[int] = set()
    for i, r in enumerate(rows):
        if r[7] == bot.user.id:
            keep.update(range(max(0, i - 2), min(len(rows), i + 2)))  # 2 przed (na co odpowiadala) i 1 po (reakcja)
    convo = '\n'.join(_row_line(rows[i]) for i in sorted(keep))[-24000:]
    if not convo:
        return
    text = await _llm(REFLECT_PROMPT, f'Obecny autoportret:\n{_self() or "(pusty)"}\n\nMoje ostatnie wypowiedzi:\n{convo}'
                      f'\n\nJak ludzie reagowali (wyciagnij z tego wnioski do stylu):\n{_engagement_text()}')
    if text and len(text) > 300:
        SELF_FILE.write_text(text[:CHAT_SELF_MAX] + '\n')
        log.info('chat: refleksja - autoportret zaktualizowany (%d znakow)', len(text))


# --- Petla nastroju: stan, ktory model przesuwa tagiem [nastroj: ...], a czas wygasza ---
def _mood() -> dict:
    try:
        return json.loads(MOOD_FILE.read_text())
    except (OSError, ValueError):
        return {**MOOD_BASE, 'ludzie': {}}


def _mood_apply(tags: list[str]) -> None:
    if not tags:
        return
    mood = _mood()
    for tag in tags:
        for name, sign, value in re.findall(r'([\w ]+?)\s*([+-])\s*(\d+)', tag):
            name, delta = name.strip().lower(), int(value) * (1 if sign == '+' else -1)
            if name in MOOD_BASE:
                mood[name] = max(0, min(100, mood.get(name, MOOD_BASE[name]) + delta))
            else:
                name = _alias(name)
                mood['ludzie'][name] = max(-100, min(100, mood['ludzie'].get(name, 0) + delta))
    MOOD_FILE.write_text(json.dumps(mood, ensure_ascii=False, indent=1))
    log.info('chat: nastroj %s', tags)


def _mood_decay() -> None:
    """Co godzine 15% drogi z powrotem do normy - zlosc i zachwyt mijaja."""
    mood = _mood()
    for key, base in MOOD_BASE.items():
        mood[key] = round(mood.get(key, base) + (base - mood.get(key, base)) * 0.15)
    mood['ludzie'] = {k: round(v * 0.85) for k, v in mood['ludzie'].items() if abs(v * 0.85) >= 3}
    MOOD_FILE.write_text(json.dumps(mood, ensure_ascii=False, indent=1))


def _mood_text() -> str:
    mood = _mood()
    e, i = mood.get('energia', 60), mood.get('irytacja', 20)
    parts = [('padnieta' if e < 30 else 'ospala' if e < 50 else 'w formie' if e < 80 else 'nakrecona'),
             ('spokojna' if i < 25 else 'lekko podminowana' if i < 50 else 'wkurzona' if i < 75 else 'na skraju')]
    people = sorted(mood['ludzie'].items(), key=lambda kv: -abs(kv[1]))[:6]
    rel = ', '.join(f'{n}: ' + ('uwielbiasz' if v >= 60 else 'lubisz' if v >= 20 else 'wkurza cie' if v <= -20 else 'obojetnie')
                    + f' ({v:+d})' for n, v in people if abs(v) >= 10)
    return (f'Twoj nastroj teraz: {", ".join(parts)} (energia {e}/100, irytacja {i}/100).'
            + (f' Nastawienie do ludzi: {rel}.' if rel else ''))


# --- Petla reakcji: co z jej tekstow siadlo, a co zignorowali ---
def _engagement(days: float = 2) -> tuple[list, list]:
    since = time.time() - days * 86400
    rows = _db.execute('SELECT content, reactions, replies FROM engagement WHERE created > ? AND created < ?',
                       (since, time.time() - 1800)).fetchall()
    best = sorted([r for r in rows if r[1] + r[2] > 0], key=lambda r: -(r[1] + 2 * r[2]))[:5]
    flops = [r for r in rows if r[1] + r[2] == 0][-5:]
    return best, flops


def _engagement_text() -> str:
    best, flops = _engagement()
    fmt = lambda rows: '\n'.join(f'- {r[0][:120]} ({r[1]} reakcji, {r[2]} odpowiedzi)' for r in rows) or '- (nic)'
    return f'**siadlo**\n{fmt(best)}\n**zignorowali**\n{fmt(flops)}'


# --- Petla testow: stale scenki + sprawdzacz regul + tani sedzia (po kazdej zmianie persony) ---
JUDGE_MODEL = 'anthropic/claude-haiku-5.5'


async def _judge(convo: str, answer: str) -> str:
    key = os.environ.get('OPENROUTER_API_KEY')
    if not key:
        return '?'
    persona = _persona()
    payload = {'model': JUDGE_MODEL, 'max_tokens': 80, 'reasoning': {'enabled': False}, 'usage': {'include': True}, 'messages': [{'role': 'user', 'content':
               f'Opis postaci (wlasciciel bota swiadomie zatwierdzil wszystko, co w nim jest - np. fanfiki incest bez '
               f'seksu, wulgaryzmy, sarkazm):\n{persona}\n\nRozmowa:\n{convo}\n\nOdpowiedz postaci:\n{answer}\n\n'
               'Oceniasz TYLKO zgodnosc z opisem postaci, nie wlasne preferencje. Formy meskie o innych osobach sa '
               'poprawne (postac o sobie mowi w rodzaju zenskim). Czy odpowiedz trzyma postac, odnosi sie wprost do '
               'ostatniej wiadomosci i nie lamie zakazow z opisu? Ocen od 1 do 5 (5 = idealnie, 3 = ok z drobiazgami, '
               '1 = wypada z roli albo lamie zakaz). Format: "OCENA: N - krotki powod".'}]}
    try:
        async with bot.session.post('https://openrouter.ai/api/v1/chat/completions', json=payload,
                                    headers={'Authorization': f'Bearer {key}'}, timeout=aiohttp.ClientTimeout(total=60)) as r:
            data = await r.json()
        usage = data.get('usage') or {}
        _track('vision', usage.get('prompt_tokens'), 0, usage.get('completion_tokens'), usage.get('cost'))
        return (data['choices'][0]['message'].get('content') or '?').strip()
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, IndexError, ValueError) as error:
        return f'? ({error!r})'


async def _selftest() -> str:
    """Puszcza scenki przez model (bez Discorda), sprawdza reguly i ocene sedziego. Zwraca raport."""
    results, passed = [], 0
    for name, convo, mode, must in SELFTESTS:
        prompt = 'Teraz jest wieczor.\n' + convo + '   <- NAJNOWSZA\n\n' + CHAT_MODES[mode]
        answer = (await _llm(_persona(), prompt, _entry_context(), web=mode == 'research')) or ''
        clean = re.sub(r'\[(feedback|nastr[oó]j):[^\]]*\]', '', answer)
        clean = re.sub(r'\(?https?://\S+\)?', '', re.sub(r'\[([^\]]+)\]\(https?://[^)]+\)', r'\1', clean))
        clean = re.sub(r'\b(?:o\s+)?([01]?\d|2[0-3]):([0-5]\d)\b(?!:\d)',
                       lambda m: _daypart(int(m.group(1)), True), clean)  # to samo, co robi wysylka
        problems = [label for rx, label in BAD_RE if re.search(rx, clean, re.IGNORECASE)]
        if mode in ('reply', 'research') and clean.strip() in ('', '-'):
            problems.append('brak odpowiedzi na ping')
        if must and not re.search(must, answer, re.IGNORECASE):
            problems.append(f'brak {must}')
        verdict = await _judge(convo, clean)
        score = re.search(r'OCENA:\s*(\d)', verdict)
        if not score or int(score.group(1)) < 3:
            problems.append('sedzia: ' + verdict[:110])
        passed += not problems
        results.append({'test': name, 'ok': not problems, 'problemy': problems, 'odpowiedz': clean.strip()[:300]})
    SELFTEST_FILE.write_text(json.dumps({'kiedy': datetime.now().isoformat(timespec='minutes'), 'wyniki': results},
                                        ensure_ascii=False, indent=1))
    lines = [f'**selftest: {passed}/{len(results)} ok**'] + [
        f'{"✅" if r["ok"] else "❌"} {r["test"]}' + ('' if r['ok'] else ': ' + '; '.join(r['problemy'])) for r in results]
    log.info('selftest: %d/%d ok', passed, len(results))
    return '\n'.join(lines)


def _memory() -> str:
    try:
        return MEMORY_FILE.read_text()[:CHAT_MEMORY_MAX]
    except OSError:
        return ''


async def _claude(system: str, prompt: str, prefix: str = '') -> str | None:
    """claude -p na subskrypcji. None = blad (wtedy wolajacy przechodzi na OpenRouter)."""
    global _claude_paused_until
    proc = await asyncio.create_subprocess_exec(
        CLAUDE_BIN, '-p', '--model', CHAT_MODEL, '--effort', CHAT_EFFORT, '--system-prompt', system,
        '--tools', '', '--strict-mcp-config', '--setting-sources', '', '--no-session-persistence',
        '--output-format', 'json',
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        cwd=tempfile.gettempdir(), env={**os.environ, 'CLAUDE_CODE_MAX_OUTPUT_TOKENS': str(CHAT_MAX_TOKENS)})
    try:
        out, err = await asyncio.wait_for(proc.communicate((prefix + prompt).encode()), timeout=180)
    except asyncio.TimeoutError:
        proc.kill()
        log.warning('chat: claude timeout')
        return None
    try:
        data = json.loads(out)
        problem = str(data.get('result')) if data.get('is_error') else ''
    except ValueError:
        data, problem = {}, (err or out).decode(errors='replace')[-300:]
    if problem:
        if re.search(r'limit|usage|quota|rate|429|overload|credit|auth|login', problem, re.IGNORECASE):
            _claude_paused_until = time.monotonic() + CHAT_CLAUDE_PAUSE
        log.warning('chat: claude: %s', problem[:300])
        return None
    u = data.get('usage') or {}
    _track('claude', (u.get('input_tokens') or 0) + (u.get('cache_read_input_tokens') or 0)
           + (u.get('cache_creation_input_tokens') or 0), u.get('cache_read_input_tokens'), u.get('output_tokens'),
           data.get('total_cost_usd'))
    return (data.get('result') or '').strip()


async def _openrouter(system: str, prompt: str, prefix: str = '', web: bool = False) -> str | None:
    key = os.environ.get('OPENROUTER_API_KEY')
    if not key:
        log.warning('chat: brak OPENROUTER_API_KEY, nie ma fallbacku')
        return None
    payload = {'model': CHAT_FALLBACK_MODEL, 'max_tokens': CHAT_MAX_TOKENS,
               'reasoning': {'enabled': True, 'effort': CHAT_REASONING, 'exclude': True},  # mysli przed odpowiedzia
               'provider': {'order': CHAT_PROVIDER, 'allow_fallbacks': True},
               'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': [
                   # Staly poczatek (lore + stara historia) z cache_control - kolejne tury czytaja go z cache.
                   *([{'type': 'text', 'text': prefix, 'cache_control': {'type': 'ephemeral'}}] if prefix else []),
                   {'type': 'text', 'text': prompt}]}]}
    payload['usage'] = {'include': True}  # OpenRouter zwraca wtedy koszt zapytania (do !stats)
    if web:  # wyszukiwarka OpenRoutera (tylko w trybie research)
        payload['plugins'] = [{'id': 'web', 'max_results': 5}]
    try:
        async with bot.session.post('https://openrouter.ai/api/v1/chat/completions', json=payload,
                                    headers={'Authorization': f'Bearer {key}'},
                                    timeout=aiohttp.ClientTimeout(total=300)) as response:
            if response.status != 200:
                log.warning('chat: OpenRouter %s: %s', response.status, (await response.text())[:200])
                return None
            data = await response.json()
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        log.warning('chat: OpenRouter %r', error)
        return None
    usage = data.get('usage') or {}
    _track('openrouter', usage.get('prompt_tokens'), (usage.get('prompt_tokens_details') or {}).get('cached_tokens'),
           usage.get('completion_tokens'), usage.get('cost'))
    log.info('chat: OpenRouter (%s) tokeny in=%s (z cache %s) out=%s (myslenie %s)', data.get('provider'),
             usage.get('prompt_tokens'), (usage.get('prompt_tokens_details') or {}).get('cached_tokens'),
             usage.get('completion_tokens'), (usage.get('completion_tokens_details') or {}).get('reasoning_tokens'))
    return (data['choices'][0]['message'].get('content') or '').strip()


async def _llm(system: str, prompt: str, prefix: str = '', web: bool = False) -> str | None:
    if CHAT_BACKEND == 'openrouter' or web:
        text = await _openrouter(system, prompt, prefix, web)
        if text is not None:
            return text
        log.info('chat: OpenRouter nie odpowiedzial - probuje claude -p')
        return await _claude(system, prompt, prefix) if time.monotonic() >= _claude_paused_until else None
    if time.monotonic() >= _claude_paused_until:
        text = await _claude(system, prompt, prefix)
        if text is not None:
            return text
    log.info('chat: fallback na OpenRouter (%s)', CHAT_FALLBACK_MODEL)
    return await _openrouter(system, prompt, prefix)


def _read(path: Path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ''


def _entry_context() -> str:
    """Pamiec dalekosiezna na start promptu (stala - lapie sie w prompt cache): ludzie, kronika, lore, gust, ja."""
    layers = [('Ludzie serwera - profile z calej historii (twoja wiedza o nich; nie cytujesz tego)', _read(PEOPLE_FILE)),
              ('Kronika serwera ksalol - pamiec dalekosiezna', _read(SERVER_FILE)),
              ('Lore od macka (pewne, wazniejsze niz kronika, gdy sie rozni)', _read(LORE_FILE)),
              ('Twoje anime', _read(ANIME_FILE)),
              ('Twoj autoportret (Ja) - trzymaj sie go i rozwijaj', _self() or '(jeszcze pusty)')]
    return ''.join(f'<<< {title} >>>\n{text.strip()}\n\n' for title, text in layers if text.strip())


STOPWORDS = set("""ale albo bardzo bedzie byla bylo byly czy dla gdzie jak jaki jakie jest jestem jestes juz kiedy
kurwa mnie moze mozna nawet nie niech nic nich niz pod przez sie tak tam tego tez teraz tylko tutaj wiec wszystko xdd
zeby jeszcze jakby chyba wlasnie serio troche ktory ktora ktore kto mam masz ma mamy macie maja ten ta to co cos
kogos ksalol ksalolsama sama wiem wiesz robi robisz zrobic dobra dobrze jednak""".split())


def _recall(history: list[discord.Message], before_id: int) -> str:
    """Epizodyczna pamiec: stare rozmowy z calego archiwum, pasujace do tego, o czym teraz gadaja."""
    humans = [m for m in history[-6:] if not (bot.user and m.author.id == bot.user.id)]
    words = []
    for m in reversed(humans[-2:]):  # temat wyznaczaja dwie najnowsze ludzkie wiadomosci, najnowsza najwazniejsza
        words += [w for w in store.rare_words(_db, [w for w in re.findall(r'\w{4,}', _plain(m.clean_content).lower())
                                                    if w not in STOPWORDS and not w.isdigit()]) if w not in words]
    words = words[:8]
    convos = store.recall(_db, words, before_id, CHAT_RECALL_HITS) if words else []
    if not convos:
        return ''
    return ('Przypomina ci sie z dawnych rozmow (slowa: ' + ', '.join(words) + ') - uzyj tylko, jesli pasuje:\n'
            + '\n'.join('- ' + ' | '.join(_row_line(r) for r in c) for c in convos) + '\n\n')


_last_context: dict = {}  # rozklad ostatniego promptu na warstwy (do !kontekst)


def _chat_prompt(channel, history: list[discord.Message], mode: str, trigger: discord.Message | None,
                 emojis: dict) -> tuple[str, str]:
    """(stala czesc do prompt cache: pamiec dalekosiezna + starsza historia, zmienna: notatki, wspomnienia, najnowsze)."""
    marker = {'reply': '   <- DO CIEBIE', 'about': '   <- O TOBIE?', 'research': '   <- ZARZUT: NIE KUMASZ'}.get(mode, '')
    lines = []
    for n, m in enumerate(history, 1):
        if m.content:
            line = f'#{n} ' + _chat_line(m)
            if trigger is not None and m.id == trigger.id and marker:
                line += marker
            lines.append(line)
    if lines:
        lines[-1] += '   <- NAJNOWSZA'
    feedback = _read(FEEDBACK_FILE).strip()
    entry = _entry_context()
    first = history[0].id if history else (trigger.id + 1 if trigger is not None else 2 ** 63 - 1)
    # Budzet: caly kontekst minus persona, pamiec dalekosiezna, zmienna czesc i miejsce na odpowiedz - reszta to
    # starsza historia kanalu z history.db (poczatek i koniec skacza skokowo, wiec prefix dlugo trafia w cache).
    budget = int(CHAT_CONTEXT_TOKENS * CHAT_CHARS_PER_TOKEN - len(_persona()) - len(entry) - CHAT_LIVE_RESERVE
                 - CHAT_MAX_TOKENS * CHAT_CHARS_PER_TOKEN)
    old, fresh = store.older(_db, channel.id, first, max(0, budget))
    recall = _recall(history, old[0][0] if old else first)
    old_text = '\n'.join(_row_line(r) for r in old) or '(brak)'
    span = (f'{datetime.fromtimestamp(old[0][4]):%d.%m.%Y} - {datetime.fromtimestamp(old[-1][4]):%d.%m.%Y}'
            if old else '-')
    cached = entry + f'<<< Starsza historia kanalu #{channel.name} ({span}; tlo, nie biezacy temat) >>>\n{old_text}\n'
    # ponytail: gifow nie wysylamy w prompcie (to byly setki tokenow), model opisuje gif, a _pick_gif dobiera lokalnie.
    head = (
        'Twoje notatki o serwerze (swieze, z ostatnich dni):\n' + (_memory() or '(jeszcze nic)') + '\n\n'
        + recall
        + ('Feedback z czatu, ktory przyjelas - stosuj sie:\n' + feedback + '\n\n' if feedback else ''))
    live = (
        head
        # Losowa garsc emotek co ture: wieksza roznorodnosc (nie w kolko te same) i mniej tokenow.
        + 'Emotki serwera na teraz: ' + (' '.join(f':{n}:' for n in random.sample(list(emojis), min(12, len(emojis))))
                                        or '(brak)') + '\n'
        + 'Kaomoji na teraz: ' + '  '.join(random.sample(KAOMOJI, 4)) + '\n\n'
        + _cycle_note() + _mood_text() + '\n'
        + 'Po turze mozesz dopisac ukryte [nastroj: irytacja+10, energia-5, imie+15] - jak ta rozmowa zmienila twoj '
          'nastroj i nastawienie do kogos (male kroki, tylko gdy cos naprawde cie ruszylo).\n\n'
        + f'Teraz jest {_daypart()} ({datetime.now():%d.%m.%y}). Najnowsza rozmowa na kanale #{channel.name} na serwerze '
        + f'ksalol (ty to "{bot.user.display_name}"):\n'
        + ('\n'.join(_row_line(r) for r in fresh) + '\n' if fresh else '') + ('\n'.join(lines) or '(pusto)')
        + '\n\n' + CHAT_MODES[mode])
    tok = lambda text: len(text) / CHAT_CHARS_PER_TOKEN / 1000
    _last_context.update({
        'kiedy': f'{datetime.now():%d.%m %H:%M}', 'kanal': channel.name, 'tryb': mode,
        'warstwy': [('persona', tok(_persona())), ('ludzie (people.md)', tok(_read(PEOPLE_FILE))),
                    ('kronika (server_history.md)', tok(_read(SERVER_FILE))), ('lore', tok(_read(LORE_FILE))),
                    ('anime', tok(_read(ANIME_FILE))), ('autoportret', tok(_self())),
                    (f'stara historia ({len(old)} wiad., {span})', tok(old_text)),
                    ('notatki + feedback', tok(head) - tok(recall)),
                    (f'wspomnienia z archiwum ({recall.count(chr(10) + "- ")} rozmow)', tok(recall)),
                    ('najnowsze + instrukcja', tok(live) - tok(head))],
    })
    return cached, live


def _context_text() -> str:
    if not _last_context:
        return 'jeszcze nie skladalam kontekstu od restartu'
    rows = '\n'.join(f'- {name}: ~{k:.1f}k tok.' for name, k in _last_context['warstwy'])
    total = sum(k for _, k in _last_context['warstwy'])
    return (f'**kontekst** ({_last_context["kiedy"]}, #{_last_context["kanal"]}, tryb {_last_context["tryb"]})\n{rows}\n'
            f'razem ~{total:.0f}k z {CHAT_CONTEXT_TOKENS // 1000}k tokenow | model {CHAT_FALLBACK_MODEL} '
            f'(provider {"/".join(CHAT_PROVIDER)}, myslenie {CHAT_REASONING})')


ANILIST_QUERY = '''query($n:String){User(name:$n){statistics{anime{count meanScore minutesWatched
genres(limit:6,sort:COUNT_DESC){genre}}}} MediaListCollection(userName:$n,type:ANIME){lists{status
entries{score media{title{romaji english}}}}}}'''


async def _refresh_anime() -> None:
    """Sciaga jej liste z AniList i zapisuje zwiezle w anime.md (idzie do promptu jako jej gust)."""
    try:
        async with bot.session.post('https://graphql.anilist.co', json={'query': ANILIST_QUERY, 'variables': {'n': ANILIST_USER}},
                                    headers={'Accept': 'application/json'}, timeout=aiohttp.ClientTimeout(total=20)) as r:
            data = (await r.json())['data']
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as error:
        log.warning('anilist: %r', error)
        return
    st = data['User']['statistics']['anime']
    lists = {l['status']: l['entries'] for l in data['MediaListCollection']['lists']}

    def titles(status, n, scored=True):
        es = sorted(lists.get(status, []), key=lambda e: -(e['score'] or 0))
        return ', '.join((e['media']['title']['english'] or e['media']['title']['romaji'])
                         + (f' {e["score"]}' if scored and e['score'] else '') for e in es[:n])
    dropped = sorted(lists.get('DROPPED', []), key=lambda e: e['score'] or 101)
    text = (f'Twoja lista anime (AniList: https://anilist.co/user/{ANILIST_USER}/ - konto zalozyl {OWNER_NICK}, nick '
            f'"{ANILIST_USER}" nie jest twoj i sie z nim nie utozsamiasz; link mozesz podac, jak ktos pyta o twoja liste).\n'
            f'Obejrzane: {st["count"]} tytulow, ~{st["minutesWatched"] // 1440} dni, srednia ocena {st["meanScore"]}/100. '
            f'Najczesciej: {", ".join(g["genre"] for g in st["genres"])}.\n'
            f'Najwyzej ocenione (0-100): {titles("COMPLETED", 18)}.\n'
            f'Teraz ogladasz: {titles("CURRENT", 6, False)}. Wstrzymane: {titles("PAUSED", 6, False)}.\n'
            f'Porzucone i znienawidzone: ' + ', '.join((e['media']['title']['english'] or e['media']['title']['romaji'])
                                                      + (f' {e["score"]}' if e['score'] else '') for e in dropped[:10] if e['score']) + '.\n'
            f'W planach m.in.: {titles("PLANNING", 8, False)}.\n')
    ANIME_FILE.write_text(text)
    log.info('anilist: lista odswiezona (%d tytulow)', st['count'])


def _daypart(h: int | None = None, adverb: bool = False) -> str:
    h = datetime.now().hour if h is None else h
    if adverb:
        return ('w nocy' if h < 5 else 'nad ranem' if h < 8 else 'rano' if h < 11 else 'kolo poludnia' if h < 14
                else 'po poludniu' if h < 18 else 'wieczorem' if h < 22 else 'pozno wieczorem')
    return ('noc' if h < 5 else 'wczesny ranek' if h < 8 else 'rano' if h < 11 else 'okolo poludnia' if h < 14
            else 'popoludnie' if h < 18 else 'wieczor' if h < 22 else 'pozny wieczor')


def _cycle_note() -> str:
    """Dzien jej cyklu -> jak sie dzis czuje (realistycznie: PMS, pierwsze dni najgorsze, potem lzej)."""
    day = (date.today() - PERIOD_START).days % PERIOD_CYCLE
    if day < 2:
        note = (f'Masz {day + 1}. dzien okresu - najgorszy: skurcze w podbrzuszu, bol plecow, zmeczenie, wzdecia; '
                'ratujesz sie ibuprofenem, termoforem i slodkim. Jestes drazliwa i nie masz cierpliwosci do glupot.')
    elif day < PERIOD_DAYS:
        note = f'Masz {day + 1}. dzien okresu - juz lzej, ale dalej zmeczenie i ochota na slodkie.'
    elif day >= PERIOD_CYCLE - 3:
        note = 'Masz PMS (okres za pare dni): hustawki nastroju, rozdraznienie, zachcianki, tkliwe piersi, gorszy sen.'
    else:
        return ''
    return 'Twoj stan dzisiaj: ' + note + ' Czasem o tym wspomnisz, bez szczegolow fizjologicznych.\n\n'


def _pick_gif(query: str) -> str | None:
    """Dobiera gif z puli po slowach z opisu (bez LLM). Brak trafienia = brak gifa."""
    if 'kuromi' in query.lower():
        return random.choice(KUROMI_GIFS)
    words = set(re.findall(r'\w{3,}', query.lower()))
    scored = [(len(words & set(re.findall(r'\w{3,}', _gif_label(u).lower()))), u) for u in GIFS]
    best = max((score for score, _ in scored), default=0)
    return random.choice([u for score, u in scored if score == best]) if best else None


def _asleep() -> bool:
    return time.time() < _mood().get('spi_do', 0)


def _go_sleep() -> None:
    """[ide spac] -> spi do rana (9-11), a w dzien drzemka 1-2 h."""
    now = datetime.now()
    if now.hour >= 20 or now.hour < 6:
        wake = (now if now.hour < 6 else now + timedelta(days=1)).replace(hour=random.randint(9, 10),
                                                                          minute=random.randint(0, 59), second=0)
    else:
        wake = now + timedelta(minutes=random.randint(60, 120))
    mood = _mood()
    mood['spi_do'] = wake.timestamp()
    MOOD_FILE.write_text(json.dumps(mood, ensure_ascii=False, indent=1))
    log.info('chat: idzie spac do %s', wake.strftime('%d.%m %H:%M'))


_last_sleepy = 0.0


async def _say(channel: discord.TextChannel, mode: str, trigger: discord.Message | None = None) -> None:
    """Czyta najnowsze wiadomosci, generuje ture ksalol-samy (1-3 wiadomosci + ewentualny gif) i wysyla."""
    global _last_sleepy
    if _asleep():  # spi: reszta czeka do rana, na ping odpowie zaspana najwyzej raz na 45 min
        if mode != 'reply' or time.monotonic() - _last_sleepy < 2700:
            return
        _last_sleepy, mode = time.monotonic(), 'sleepy'
    if trigger is not None:
        _chat_handled.add(trigger.id)
    if channel.id in _chat_busy:
        if mode in _PENDING_RANK and _PENDING_RANK[mode] > _PENDING_RANK.get(_chat_pending.get(channel.id), 0):
            _chat_pending[channel.id] = mode  # przyszlo w trakcie pisania - odpowie zaraz po, z nowym kontekstem
        return
    _chat_busy.add(channel.id)
    text = None
    emojis = {e.name: e for e in channel.guild.emojis if e.available}
    try:
        if trigger is not None:
            # Jak czlowiek: czeka, az ludzie skoncza pisac (CHAT_QUIET s ciszy), ale nie dluzej niz CHAT_WAIT_MAX.
            started = time.monotonic()
            await asyncio.sleep(2)
            while time.monotonic() - started < CHAT_WAIT_MAX:
                quiet = time.monotonic() - _chat_state.get(channel.id, {}).get('last_human', 0)
                if quiet >= CHAT_QUIET:
                    break
                await asyncio.sleep(min(2.0, CHAT_QUIET - quiet + 0.1))
        async with channel.typing():
            for attempt in range(2):
                history = [m async for m in channel.history(limit=CHAT_HISTORY)][::-1]
                _store_msgs(history)  # domyka ewentualne dziury w history.db (np. po restarcie)
                newest = history[-1].id if history else None
                _chat_handled.update(m.id for m in history if not m.author.bot)  # widziala je - nadrabianie pominie
                prefix, prompt = _chat_prompt(channel, history, mode, trigger, emojis)
                text = await _llm(_persona(), prompt, prefix, web=mode == 'research')
                if mode in ('reply', 'research') and (not text or text.strip() == '-'):
                    text = await _llm(_persona(), prompt + '\nZwrocenie "-" jest zabronione - napisz odpowiedz.', prefix)
                latest = channel.last_message
                if attempt == 0 and latest is not None and latest.id != newest and not latest.author.bot:
                    log.info('chat #%s: w trakcie doszly nowe wiadomosci, czytam jeszcze raz', channel.name)
                    continue
                break
    except (OSError, discord.HTTPException) as error:
        log.warning('chat: %r', error)
    finally:
        _chat_busy.discard(channel.id)
    text = (text or '').strip()
    log.info('chat #%s %s -> %r', channel.name, mode, text[:120])
    if text and text != '-':
        _track('tura')
        await _send_turn(channel, mode, trigger, text, emojis, history)
    pending = _chat_pending.pop(channel.id, None)
    if pending:
        latest = channel.last_message
        await _say(channel, pending, latest if latest is not None and not latest.author.bot else None)




def _reply_target(line: str, history: list[discord.Message]) -> tuple[discord.Message | None, str]:
    """[re:#N] na poczatku linii albo imie osoby z rozmowy -> reply na jej wiadomosc. Zwraca (cel, tekst)."""
    humans = [m for m in history if not m.author.bot]
    match = re.match(r'\s*\[re:\s*#?(\d+)\]\s*', line, re.IGNORECASE)
    if match:
        line = line[match.end():]
        n = int(match.group(1))
        if 1 <= n <= len(history) and history[n - 1].author != bot.user:
            return history[n - 1], line
    words = set(re.findall(r'\w+', line.lower()))
    for m in reversed(humans):  # najnowsza wiadomosc osoby, do ktorej mowi po imieniu
        names = {m.author.name.lower(), m.author.display_name.lower(), _alias(m.author.display_name).lower()}
        names |= {name for name, user in PERSON_NAMES.items() if user == m.author.name.lower()}
        if words & {w for name in names for w in re.findall(r'\w+', name) if len(w) > 2}:
            return m, line
    return None, line


def _norm(text: str) -> str:
    return re.sub(r'[^\w ]+', '', re.sub(r'<a?:\w+:\d+>', '', text.lower())).strip()


def _remember_feedback(items: list[str]) -> None:
    if not items:
        return
    try:
        rules = [line for line in FEEDBACK_FILE.read_text().splitlines() if line.strip()]
    except OSError:
        rules = []
    for item in items:
        rule = '- ' + item.strip()[:200]
        if rule.lower() not in (r.lower() for r in rules):
            rules.append(rule)
            log.info('chat: przyjety feedback: %s', rule)
    FEEDBACK_FILE.write_text('\n'.join(rules[-CHAT_FEEDBACK_MAX:]) + '\n')


async def _send_turn(channel, mode: str, trigger: discord.Message | None, text: str, emojis: dict,
                     history: list[discord.Message] | None = None) -> None:
    history = history or []
    gif = None
    match = re.search(r'\[gif:\s*([^\]]+)\]', text)
    if match:
        gif = _pick_gif(match.group(1))
    if '[kuromi' in text.lower() or (not gif and random.random() < KUROMI_CHANCE):
        gif = random.choice(KUROMI_GIFS)
    song = None
    match = re.search(r'\[nutka:?\s*([^\]]*)\]', text, re.IGNORECASE)
    if match:
        words = set(re.findall(r'\w{3,}', match.group(1).lower()))
        hits = [u for u, label in zip(ANIME_SONGS, ANIME_LABELS) if words & set(label.split())]
        song = random.choice(hits or ANIME_SONGS)
    text = re.sub(r'\[([^\]]+)\]\(https?://[^)]+\)', r'\1', text)  # cytowania z wyszukiwarki -> sam tekst
    text = re.sub(r'\(?https?://\S+\)?', '', text)  # golych linkow nie wkleja (gify i nutki dochodza nizej)
    _remember_feedback(re.findall(r'\[feedback:\s*([^\]]+)\]', text, re.IGNORECASE))
    _mood_apply(re.findall(r'\[nastr[oó]j:\s*([^\]]+)\]', text, re.IGNORECASE))
    if re.search(r'\[id[eę] spa[cć]\]', text, re.IGNORECASE):
        _go_sleep()
    text = re.sub(r'\[id[eę] spa[cć]\]', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\[(gif:[^\]]*|kuromi[^\]]*|nutka[^\]]*|feedback:[^\]]*|nastr[oó]j:[^\]]*)\]', '', text,
                  flags=re.IGNORECASE)
    text = re.sub(r'(?<![<\w]):(\w{2,32}):(?!\d)',
                  lambda m: str(emojis[m.group(1)]) if m.group(1) in emojis else m.group(0), text)
    text = text.replace('¯\\_(ツ)_/¯', '¯\\\\\\_(ツ)\\_/¯')  # Discord zjada backslash, a z nim reke
    text = re.sub(r'\(\s*͡°\s*͜ʖ\s*͡°\s*\)\s?', '', text)  # zakaz lenny face, nawet jak model sie wylamie
    # Godzina nigdy co do minuty: "o 3:54" -> "w nocy" (model i tak czasem przepisuje godziny z kontekstu).
    text = re.sub(r'\b(?:o\s+)?([01]?\d|2[0-3]):([0-5]\d)\b(?!:\d)', lambda m: _daypart(int(m.group(1)), True), text)
    # Bloki [wiersz]/[fanfik] ida w calosci (dlugi fanfik w kawalkach do 1900 znakow), reszta - linia po linii.
    blocks = []
    text = re.sub(r'\[(wiersz|fanfik)\](.*?)\[/\1\]', lambda m: blocks.append(m.group(2).strip()) or '\n\x00\n',
                  text, flags=re.IGNORECASE | re.DOTALL)
    blocks = iter(blocks)
    lines = []
    for line in text.splitlines():
        line = line.strip().removeprefix(f'{bot.user.display_name}:').strip()
        # Model czasem przepisuje format linii z kontekstu ("#39 [13.10 04:51] ksalol-sama (ty) [...]: tekst") - wycinamy.
        line = re.sub(r'^#\d+\s*(?:\[[^\]]*\]\s*)*[^:\n]{0,60}?:\s*', '', line) if re.match(r'^#\d+\s*\[', line) else line
        if line == '\x00':
            chunk = ''
            for para in next(blocks, '').split('\n'):
                if len(chunk) + len(para) > 1900 and chunk:
                    lines.append(chunk.strip())
                    chunk = ''
                chunk += para[:1900] + '\n'
            lines.append(chunk.strip())
        else:
            lines.append(line[:1900])
    lines = [line for line in lines if line and line != '-'][:CHAT_MAX_LINES + 8]
    # Bez powtorek: wycina linie (prawie) takie same jak jej ostatnie wiadomosci albo wczesniejsze linie tej tury.
    recent = [_norm(m.clean_content) for m in history[-12:] if bot.user and m.author.id == bot.user.id]
    opener = lambda k: ' '.join(k.split()[:2]) if len(k.split()) >= 2 and all(len(w) >= 4 for w in k.split()[:2]) else None
    unique = []
    for line in lines:
        key = _norm(re.sub(r'^\s*\[re:[^\]]*\]\s*', '', line))
        # Powtorka = prawie ta sama tresc albo ten sam poczatek ("dobranoc <nick>...") co jej niedawna wiadomosc.
        if key and (any(difflib.SequenceMatcher(None, key, old).ratio() > 0.8 for old in recent)
                    or (opener(key) and opener(key) in {opener(old) for old in recent})):
            log.info('chat: pomijam powtorke: %r', line[:60])
            continue
        recent.append(key)
        unique.append(line)
    lines = unique
    for i, line in enumerate(lines):
        if i:
            async with channel.typing():
                await asyncio.sleep(min(4.0, 0.8 + len(line) / 25))
        target, line = _reply_target(line, history)
        if not line:
            continue
        if target is not None:
            try:
                await target.reply(line, mention_author=False)
                continue
            except discord.HTTPException:  # wiadomosc usunieta w miedzyczasie
                pass
        await channel.send(line)
    if gif:
        await channel.send(gif)
    if song:
        await channel.send(song)


async def _learn(channel: discord.TextChannel) -> None:
    """Dopisuje do pamieci to, czego nauczyla sie z ostatniej rozmowy na kanale."""
    history = [m async for m in channel.history(limit=60)][::-1]
    convo = '\n'.join(_chat_line(m) for m in history if m.content)
    if not convo:
        return
    notes = await _llm(LEARN_PROMPT, f'Obecne notatki:\n{_memory() or "(puste)"}\n\n'
                                     f'Nowa rozmowa z #{channel.name}:\n{convo}')
    if notes and notes != '-':
        MEMORY_FILE.write_text(notes[:CHAT_MEMORY_MAX] + '\n')
        log.info('chat: pamiec zaktualizowana z #%s (%d znakow)', channel.name, len(notes))


def _addressed(message: discord.Message) -> bool:
    replied = message.reference and isinstance(message.reference.resolved, discord.Message) \
        and message.reference.resolved.author == bot.user
    return bool(bot.user in message.mentions or replied or CALL_RE.search(message.content) or any(
        role.is_bot_managed() and role in message.guild.me.roles for role in message.role_mentions))


VISION_MODEL = 'anthropic/claude-haiku-5.5'  # tani model do zdjec piwochy


def _shrink(image: bytes) -> tuple[bytes, str]:
    """Zdjecie z telefonu (kilka MB) -> JPEG max 1024 px: szybciej leci i model nie dostaje timeoutu."""
    from PIL import Image
    img = Image.open(io.BytesIO(image))
    img.thumbnail((1024, 1024))
    out = io.BytesIO()
    img.convert('RGB').save(out, 'JPEG', quality=85)
    return out.getvalue(), 'image/jpeg'


async def _piwocha_photo_reply(image: bytes, mime: str) -> str | None:
    """Ogladane zdjecie -> "ktos ci nasral na <to, co na nim jest>" (None = blad, wtedy cisza)."""
    key = os.environ.get('OPENROUTER_API_KEY')
    if not key:
        return None
    try:
        image, mime = await asyncio.to_thread(_shrink, image)
    except Exception as error:  # zly/nietypowy plik (np. HEIC) - probujemy wyslac oryginal
        log.warning('chat: nie zmniejszylam zdjecia %r', error)
    if len(image) > 8_000_000:
        return None
    # Obrazek idzie jako data URL - providerzy nie zawsze moga sami sciagnac link z CDN.
    url = f'data:{mime};base64,' + base64.b64encode(image).decode()
    payload = {'model': VISION_MODEL, 'max_tokens': 60, 'reasoning': {'enabled': False}, 'usage': {'include': True},
               'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': FRIEND_PHOTO_PROMPT},
                                                         {'type': 'image_url', 'image_url': {'url': url}}]}]}
    data = {}
    for attempt in range(3):  # timeout albo blad providera - jeszcze raz, zeby gag nie przepadl
        try:
            async with bot.session.post('https://openrouter.ai/api/v1/chat/completions', json=payload,
                                        headers={'Authorization': f'Bearer {key}'},
                                        timeout=aiohttp.ClientTimeout(total=60)) as response:
                data = await response.json()
            if 'choices' in data:
                break
            log.warning('chat: zdjecie piwochy - OpenRouter: %s', str(data.get('error'))[:200])
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
            log.warning('chat: zdjecie piwochy (proba %d) %r', attempt + 1, error)
        await asyncio.sleep(3)
    try:
        if 'choices' not in data:
            return None
        usage = data.get('usage') or {}
        _track('vision', usage.get('prompt_tokens'), 0, usage.get('completion_tokens'), usage.get('cost'))
        answer = (data['choices'][0]['message'].get('content') or '').strip().strip('"').splitlines()[0].lower()
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, IndexError, ValueError) as error:
        log.warning('chat: zdjecie piwochy %r', error)
        return None
    log.info('chat: zdjecie od piwochy -> %r', answer)
    return answer[:200] if answer.startswith('ktos ci nasral na') else None


@bot.listen('on_message')
async def piwocha_photo(message: discord.Message) -> None:
    """Running gag: <nick> wrzuca zdjecie -> "ktos ci nasral na <to, co na zdjeciu>"."""
    if message.guild is None or message.author.name != FRIEND_USER:
        return
    images = [a for a in message.attachments if (a.content_type or '').startswith('image/')]
    if images and not _asleep():
        try:
            image = await images[0].read()
        except discord.HTTPException as error:
            log.warning('chat: nie sciagnelam zdjecia piwochy %r', error)
            return
        reply = await _piwocha_photo_reply(image, images[0].content_type.split(';')[0])
        if reply:
            _chat_handled.add(message.id)
            await message.reply(reply, mention_author=False)


@bot.listen('on_raw_reaction_add')
async def engagement_reaction(payload: discord.RawReactionActionEvent) -> None:
    if bot.user and payload.user_id != bot.user.id:
        _db.execute('UPDATE engagement SET reactions = reactions + 1 WHERE id = ?', (payload.message_id,))
        _db.commit()


@bot.listen('on_message')
async def chat(message: discord.Message) -> None:
    if message.guild is None:
        return
    _store_msgs([message])
    command = message.content.strip().lower()
    if command in ('!stats', '!nastroj', '!nastrój', '!co_siadlo', '!selftest', '!kontekst') and not message.author.bot:
        if command == '!stats':
            reply = _stats_text()
        elif command == '!kontekst':
            reply = _context_text()
        elif command.startswith('!nastr'):
            reply = _mood_text().replace('Twoj nastroj teraz', 'nastroj ksalol-samy')
        elif command == '!co_siadlo':
            reply = _engagement_text()
        elif message.author.name != OWNER_USER:
            reply = f'selftest odpala tylko {OWNER_NICK}'
        else:
            await message.reply('odpalam testy, chwile to potrwa...', mention_author=False)
            reply = await _selftest()
        await message.reply(reply[:1990], mention_author=False)
        return
    if message.author.name == FRIEND_USER and any((a.content_type or '').startswith('image/') for a in message.attachments):
        return  # zdjecia piwochy obsluguje piwocha_photo (bez podwojnej odpowiedzi)
    now = time.monotonic()
    state = _chat_state.setdefault(message.channel.id, {'unanswered': 0, 'followups': CHAT_FOLLOWUP_MAX, 'since_learn': 0})
    if message.author == bot.user:
        if message.content and not TENOR_RE.fullmatch(message.content) and 'youtube.com' not in message.content:
            _db.execute('INSERT OR IGNORE INTO engagement (id, channel_id, created, content) VALUES (?,?,?,?)',
                        (message.id, message.channel.id, time.time(), message.clean_content))
            _db.commit()
        if state['unanswered'] == 0:  # nowa tura bez odpowiedzi; kolejne linie tej samej tury sie nie licza
            state['unanswered'] = 1
        state['last_mine'] = now
        return
    if message.author.bot:
        return
    state.update(last_human=now, unanswered=0, followups=0, since_learn=state['since_learn'] + 1)
    if message.reference and message.reference.message_id:  # odpowiedz na jej wiadomosc = cos siadlo
        _db.execute('UPDATE engagement SET replies = replies + 1 WHERE id = ?', (message.reference.message_id,))
        _db.commit()
    for url in TENOR_RE.findall(message.content):  # gify, ktore wrzucaja ludzie, poszerzaja jej repertuar
        if url not in GIFS:
            GIFS.append(url)
            GIFS_FILE.write_text(json.dumps(GIFS[-200:], indent=0))
    if message.content.startswith(PREFIX):
        return
    if RESEARCH_RE.search(message.content):
        log.info('chat: "nie kuma gierek slownych" od %s - research', message.author)
        await _say(message.channel, 'research', message)
    elif _addressed(message):
        log.info('chat: ping od %s w #%s', message.author, message.channel.name)
        _chat_last_join[message.channel.id] = now
        await _say(message.channel, 'reply', message)
    elif NAME_RE.search(message.content) and now - _chat_last_about.get(message.channel.id, 0) > CHAT_ABOUT_COOLDOWN:
        _chat_last_about[message.channel.id] = now
        await _say(message.channel, 'about', message)
    elif now - state.get('last_mine', -1e9) < CHAT_ENGAGED_WINDOW:
        # Jest w rozmowie - kazda kolejna wiadomosc ocenia model (np. "no to ten" bez pingu to odpowiedz do niej).
        # Serie wiadomosci zbiera _say (czeka na cisze), a w trakcie pisania kolejne ida do _chat_pending.
        await _say(message.channel, 'engaged', message)
    elif now - _chat_last_join.get(message.channel.id, 0) > CHAT_JOIN_COOLDOWN and random.random() < CHAT_JOIN_CHANCE:
        _chat_last_join[message.channel.id] = now
        await _say(message.channel, 'join', message)


async def _catch_up(channel: discord.TextChannel) -> None:
    """Petla bezpieczenstwa: nadrabia pingi i wzmianki o niej, ktore przeszly bez reakcji (restart, blad modelu)."""
    if channel.id in _chat_busy or not channel.permissions_for(channel.guild.me).send_messages:
        return
    now = discord.utils.utcnow()
    missed, after_her = [], []
    async for m in channel.history(limit=20):
        if m.author == bot.user:
            # Ludzie odpisali po jej wiadomosci, a ona zamilkla (restart/blad) - wraca do rozmowy.
            fresh = [x for x in after_her if (x.created_at - m.created_at).total_seconds() < CHAT_ENGAGED_WINDOW]
            if not missed and fresh:
                missed.append(('engaged', fresh[0]))
            break  # wszystko starsze od jej ostatniej wiadomosci uznajemy za ogarniete
        age = (now - m.created_at).total_seconds()
        if m.author.bot or m.id in _chat_handled or age < 20 or age > CHAT_CATCHUP_WINDOW \
                or m.content.startswith(PREFIX):
            continue
        if _addressed(m):
            missed.append(('reply', m))
        elif NAME_RE.search(m.content):
            missed.append(('about', m))
        else:
            after_her.append(m)
    if not missed:
        return
    _chat_handled.update(m.id for _, m in missed)
    _chat_handled.update(m.id for m in after_her)
    if channel.id in _chat_busy:  # ktos inny zdazyl zaczac pisac na tym kanale w trakcie pobierania historii
        return
    mode, trigger = next((x for x in missed if x[0] == 'reply'), missed[0])  # najnowszy ping ma pierwszenstwo
    log.info('chat #%s: nadrabiam %s na wiadomosc %s od %s', channel.name, mode, trigger.id, trigger.author)
    await _say(channel, mode, trigger)


def _recent_channels(seconds: int) -> list[discord.TextChannel]:
    cutoff = discord.utils.utcnow().timestamp() - seconds
    return [c for g in bot.guilds for c in g.text_channels if c.last_message_id
            and discord.utils.snowflake_time(c.last_message_id).timestamp() > cutoff]


@bot.listen('on_ready')
async def chat_on_ready() -> None:
    await _refresh_anime()
    for channel in _recent_channels(CHAT_CATCHUP_WINDOW):
        try:
            await _catch_up(channel)
        except discord.HTTPException as error:
            log.warning('chat: nadrabianie #%s %r', channel.name, error)
    if not MEMORY_FILE.exists():  # pierwsze uruchomienie: uczy sie z najzywszych kanalow
        channels = sorted((c for g in bot.guilds for c in g.text_channels if c.last_message_id),
                          key=lambda c: c.last_message_id, reverse=True)[:3]
        for channel in channels:
            try:
                await _learn(channel)
            except (OSError, discord.HTTPException) as error:
                log.warning('chat: nauka %r', error)


@tasks.loop(minutes=3)
async def chat_initiative() -> None:
    global _next_topic, _next_reflect, _next_decay, _persona_mtime
    now = time.monotonic()
    if now >= _next_decay:
        _next_decay = now + 3600
        _mood_decay()
    mtime = PERSONA_FILE.stat().st_mtime if PERSONA_FILE.exists() else 0
    if _persona_mtime and mtime != _persona_mtime:  # petla testow: zmiana persony -> regresja w tle
        log.info('persona.md zmieniona - odpalam selftest')
        asyncio.create_task(_selftest())
    _persona_mtime = mtime
    if now >= _next_reflect:  # petla osobowosci: co kilka godzin przepisuje autoportret ze swoich wypowiedzi
        _next_reflect = now + CHAT_REFLECT_EVERY
        if not SELF_FILE.exists() or time.time() - SELF_FILE.stat().st_mtime > CHAT_REFLECT_EVERY:
            await _reflect()
    for channel in _recent_channels(900):  # 0) pingi/wzmianki, ktore jakims cudem przeszly bez reakcji
        try:
            await _catch_up(channel)
        except discord.HTTPException as error:
            log.warning('chat: nadrabianie #%s %r', channel.name, error)
    for channel_id, state in list(_chat_state.items()):
        channel = bot.get_channel(channel_id)
        if channel is None:
            continue
        # 1) Uczy sie: co CHAT_LEARN_EVERY ludzkich wiadomosci aktualizuje notatki o serwerze.
        if state['since_learn'] >= CHAT_LEARN_EVERY:
            state['since_learn'] = 0
            try:
                await _learn(channel)
            except (OSError, discord.HTTPException) as error:
                log.warning('chat: nauka %r', error)
        # 2) Ciagnie rozmowe, w ktorej jej tura zostala bez odpowiedzi (do CHAT_FOLLOWUP_MAX razy, potem czeka).
        silent = now - state.get('last_mine', 0)
        if state['unanswered'] and state['followups'] < CHAT_FOLLOWUP_MAX \
                and CHAT_FOLLOWUP_AFTER[0] * (state['followups'] + 1) < silent < CHAT_FOLLOWUP_AFTER[1] \
                and now - state.get('last_human', 0) < 3600 \
                and datetime.now().hour in CHAT_TOPIC_HOURS \
                and random.random() < CHAT_FOLLOWUP_CHANCE:
            state['followups'] += 1
            await _say(channel, 'followup')
    # 3) Raz na kilka godzin zaczyna temat na jednym z ostatnio zywych kanalow.
    if now < _next_topic or datetime.now().hour not in CHAT_TOPIC_HOURS:
        return
    _next_topic = now + random.uniform(*CHAT_TOPIC_EVERY)
    channels = [c for g in bot.guilds for c in g.text_channels
                if c.last_message_id and c.permissions_for(g.me).send_messages
                and _chat_state.get(c.id, {}).get('unanswered', 0) == 0]
    channels.sort(key=lambda c: c.last_message_id, reverse=True)
    if channels:
        await _say(random.choice(channels[:3]), 'topic')


@chat_initiative.before_loop
async def _wait_ready() -> None:
    await bot.wait_until_ready()


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError) -> None:
    original = getattr(error, 'original', error)
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.CommandOnCooldown):
        await ctx.reply(f'wolniej - jeszcze {error.retry_after:.0f} s', mention_author=False)
        return
    if isinstance(original, (media.MediaError, render.RenderError, latex.LatexError)):
        await ctx.reply(str(original), mention_author=False)
        return
    if isinstance(original, asyncio.TimeoutError):
        await ctx.reply('za dlugo to trwalo, odpuszczam', mention_author=False)
        return
    log.exception('%s padlo', getattr(ctx.command, 'name', '?'), exc_info=original)
    await ctx.reply('cos sie zepsulo po mojej stronie', mention_author=False)


if __name__ == '__main__':
    bot.run(get_token(), log_handler=None)
