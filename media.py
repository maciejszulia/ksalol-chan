"""Skad wziac media do .caption / .meme i jak je bezpiecznie sciagnac.

Kolejnosc szukania (jak w notsobot.ts: Parameters.mediaUrlPositional):
attachment -> odpowiedz na wiadomosc -> URL w tekscie -> custom emoji -> wzmianka -> historia kanalu.
"""

import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import aiohttp

URL_RE = re.compile(r'https?://\S+')
EMOJI_RE = re.compile(r'<(a?):(\w+):(\d+)>')
MENTION_RE = re.compile(r'<@!?(\d+)>')

MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
HISTORY_LIMIT = 25
MAX_REDIRECTS = 3
ALLOWED_TYPES = ('image/', 'video/')
# media.discordapp.net oddaje material przeskalowany i przekodowany na WebP,
# ktorego ffmpeg nie dekoduje. cdn.discordapp.com ma oryginal pod ta sama sygnatura.
DISCORD_PROXY_HOST = 'media.discordapp.net'
DISCORD_TRANSCODE_PARAMS = ('format', 'width', 'height', 'quality', 'size')


class MediaError(Exception):
    pass


def _assert_public(url: str) -> None:
    """Blokuje SSRF: tylko http(s) i tylko adresy publiczne.

    ponytail: sprawdzenie przy rozwiazaniu DNS, wiec teoretycznie mozliwy rebinding
    miedzy sprawdzeniem a polaczeniem. Przy bocie na jedno podworko wystarczy;
    docelowo - wlasny connector aiohttp pinujacy zweryfikowane IP.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise MediaError('tylko adresy http/https')
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror:
        raise MediaError('nie rozwiazuje tego adresu')
    for *_, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            raise MediaError('ten adres wskazuje na siec lokalna')


def _prefer_original(url: str) -> str:
    """Zamienia proxy Discorda na CDN i zdejmuje parametry przekodowania."""
    parsed = urlparse(url)
    if parsed.hostname != DISCORD_PROXY_HOST:
        return url
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
             if key not in DISCORD_TRANSCODE_PARAMS]
    return urlunparse(parsed._replace(netloc='cdn.discordapp.com', query=urlencode(query)))


def _looks_like_media(url: str) -> bool:
    path = urlparse(url).path.lower()
    return path.endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp',
                          '.mp4', '.webm', '.mov', '.mkv', '.avi'))


def _from_message(message) -> str | None:
    for attachment in message.attachments:
        # content_type bywa pusty (starsze wiadomosci, nietypowe kontenery) - wtedy
        # decyduje rozszerzenie, a prawdziwym sedzia jest i tak ffprobe.
        content_type = attachment.content_type or ''
        if content_type.startswith(ALLOWED_TYPES) or _looks_like_media(attachment.url):
            return attachment.url
    for embed in message.embeds:
        for candidate in (embed.image, embed.thumbnail, embed.video):
            if candidate and candidate.url:
                return candidate.url
    match = URL_RE.search(message.content or '')
    if match and _looks_like_media(match.group(0)):
        return match.group(0)
    return None


async def resolve(ctx, text: str) -> tuple[str | None, str]:
    """-> (url mediow albo None, tekst bez zuzytego tokenu)."""
    if url := _from_message(ctx.message):
        if (match := URL_RE.search(text)) and match.group(0) == url:
            text = text.replace(url, '', 1)
        return url, text.strip()

    reference = ctx.message.reference
    if reference is not None:
        replied = reference.resolved
        if replied is None and reference.message_id:
            try:
                replied = await ctx.channel.fetch_message(reference.message_id)
            except Exception:
                replied = None
        if replied is not None and (url := _from_message(replied)):
            return url, text.strip()

    if match := URL_RE.search(text):
        return match.group(0), text.replace(match.group(0), '', 1).strip()

    if match := EMOJI_RE.search(text):
        animated, _, emoji_id = match.groups()
        ext = 'gif' if animated else 'png'
        url = f'https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=512'
        return url, text.replace(match.group(0), '', 1).strip()

    if match := MENTION_RE.search(text):
        user = ctx.message.mentions[0] if ctx.message.mentions else None
        if user is not None:
            return user.display_avatar.replace(size=512, static_format='png').url, \
                   text.replace(match.group(0), '', 1).strip()

    try:
        async for message in ctx.channel.history(limit=HISTORY_LIMIT):
            if url := _from_message(message):
                return url, text.strip()
    except Exception:
        pass

    return None, text.strip()


def clean_text(ctx, text: str) -> str:
    """Wzmianki -> czytelne nazwy (notsobot: Parameters.parsedMentionsText)."""
    names = {str(user.id): user.display_name for user in ctx.message.mentions}
    text = MENTION_RE.sub(lambda m: names.get(m.group(1), '@' + m.group(1)), text)
    return EMOJI_RE.sub(lambda m: m.group(2), text).strip()


async def download(session: aiohttp.ClientSession, url: str, dest_dir: Path) -> Path:
    """Sciaga zweryfikowany URL. Najpierw probuje oryginalu z CDN-u Discorda."""
    original = _prefer_original(url)
    if original != url:
        try:
            return await _fetch(session, original, dest_dir)
        except MediaError:
            pass  # sygnatura albo sciezka nie pasuje - wracamy do adresu z wiadomosci
    return await _fetch(session, url, dest_dir)


async def _fetch(session: aiohttp.ClientSession, url: str, dest_dir: Path) -> Path:
    timeout = aiohttp.ClientTimeout(total=60, connect=15)
    for _ in range(MAX_REDIRECTS + 1):
        _assert_public(url)
        async with session.get(url, timeout=timeout, allow_redirects=False) as response:
            if response.status in (301, 302, 303, 307, 308):
                location = response.headers.get('Location')
                if not location:
                    raise MediaError('przekierowanie donikad')
                url = str(response.url.join(aiohttp.client.URL(location)))
                continue
            if response.status != 200:
                raise MediaError(f'serwer odpowiedzial {response.status}')

            content_type = (response.headers.get('Content-Type') or '').split(';')[0].strip()
            # Discord i czesc CDN-ow potrafi oddac zalacznik jako octet-stream.
            generic = content_type in ('', 'application/octet-stream', 'binary/octet-stream')
            if not content_type.startswith(ALLOWED_TYPES) and not (generic and _looks_like_media(url)):
                raise MediaError(f'to nie jest obraz ani wideo ({content_type or "brak typu"})')
            declared = response.headers.get('Content-Length')
            if declared and int(declared) > MAX_DOWNLOAD_BYTES:
                raise MediaError('plik za duzy')

            suffix = (Path(urlparse(url).path).suffix.lower().lstrip('.')
                      if generic else content_type.split('/')[-1].split('+')[0])
            dest = dest_dir / f'src.{suffix or "bin"}'
            size = 0
            with dest.open('wb') as handle:
                async for chunk in response.content.iter_chunked(64 * 1024):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD_BYTES:
                        raise MediaError('plik za duzy')
                    handle.write(chunk)
            if not size:
                raise MediaError('pusty plik')
            return dest
    raise MediaError('za duzo przekierowan')


if __name__ == '__main__':
    import asyncio

    # SSRF: adresy lokalne i inne schematy odpadaja, publiczne przechodza
    for bad in ('http://127.0.0.1/x.png', 'http://localhost:8765/a.png',
                'http://192.168.1.1/a.png', 'http://[::1]/a.png',
                'file:///etc/passwd', 'ftp://example.com/a.png', 'http://0.0.0.0/a.png'):
        try:
            _assert_public(bad)
        except MediaError:
            pass
        else:
            raise AssertionError(f'przepuszczony: {bad}')
    _assert_public('https://cdn.discordapp.com/embed/avatars/0.png')

    assert _looks_like_media('https://x/y.PNG') and _looks_like_media('https://x/y.mp4')
    assert not _looks_like_media('https://x/y.txt')
    # zalacznik Discorda z podpisem w query wciaz ma rozpoznawalne rozszerzenie
    assert _looks_like_media('https://cdn.discordapp.com/attachments/1/2/klip.mp4?ex=a&is=b&hm=c')
    assert _looks_like_media('https://media.discordapp.net/attachments/1/2/mem.GIF?width=498')

    # proxy -> CDN, sygnatura zostaje, parametry przekodowania znikaja
    proxied = ('https://media.discordapp.net/attachments/1/2/klip.mp4'
               '?ex=aa&is=bb&hm=cc&width=498&height=278&format=webp')
    fixed = _prefer_original(proxied)
    assert fixed.startswith('https://cdn.discordapp.com/attachments/1/2/klip.mp4?'), fixed
    assert 'ex=aa' in fixed and 'is=bb' in fixed and 'hm=cc' in fixed, fixed
    assert 'format' not in fixed and 'width' not in fixed, fixed
    # adresy spoza Discorda zostaja nietkniete
    assert _prefer_original('https://example.com/a.gif?width=10') == 'https://example.com/a.gif?width=10' 

    assert EMOJI_RE.search('<a:pepe:123>').groups() == ('a', 'pepe', '123')
    assert MENTION_RE.search('<@!42>').group(1) == '42'
    assert URL_RE.search('caption https://a/b.png tekst').group(0) == 'https://a/b.png'

    print('media: OK')
