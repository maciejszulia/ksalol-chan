"""Render .caption i .meme: Pillow rysuje warstwe tekstu, ffmpeg sklada ja z mediami.

Jedna sciezka dla obrazow, GIF-ow i wideo - ffmpeg nakłada statyczny PNG przez overlay
(eof_action=repeat trzyma klatke do konca materialu).
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).parent / 'fonts'
FONT_MEME = FONTS / 'impact.ttf'
FONT_CAPTION = FONTS / 'Anton-Regular.ttf'

FFMPEG_TIMEOUT = 180
# Bez tego ffprobe/ffmpeg czasem nie dociagaja parametrow strumienia (zero wymiarow)
# na plikach przepakowanych przez aplikacje do memow albo przez Discorda.
DEEP_PROBE = ['-analyzeduration', '100M', '-probesize', '100M']
MAX_OUTPUT_BYTES = 8 * 1024 * 1024  # limit uploadu Discorda bez Nitro
SHRINK_WIDTHS = (640, 480, 360)  # kolejne proby, gdy wynik nie miesci sie w limicie


class RenderError(Exception):
    pass


def _ffprobe(path: Path) -> tuple[dict, str]:
    out = subprocess.run(
        ['ffprobe', '-v', 'error', *DEEP_PROBE, '-show_streams', '-show_format', '-of', 'json', str(path)],
        capture_output=True, text=True, timeout=60,
    )
    stderr = (out.stderr or '').strip()
    if out.returncode != 0:
        raise RenderError(f'nie rozpoznaje tego pliku: {stderr[:200] or "ffprobe milczy"}')
    return json.loads(out.stdout or '{}'), stderr


def _pillow_size(path: Path) -> tuple[int, int]:
    """Zapasowe zrodlo wymiarow, gdy ffprobe ich nie poda."""
    try:
        with Image.open(path) as image:
            return image.size
    except Exception:
        return 0, 0


def _decode_webp(src: Path, out_dir: Path) -> tuple[Path, str | None]:
    """ffmpeg nie dekoduje animowanego WebP ("image data not found"), a Discord
    podaje wlasnie WebP przez media.discordapp.net. Rozkladamy plik Pillow
    i skladamy bezstratny plik posredni (ffv1), ktory ffmpeg juz przelknie.

    Zwraca (plik dla ffmpeg, wymuszony rodzaj). Rodzaj jest wymuszony, bo plik
    posredni wyglada jak zwykly film, a animowany obrazek ma wyjsc jako GIF -
    czyli zapetlony i odtwarzany sam, tak jak zrodlo.

    ponytail: stale fps ze sredniej dlugosci klatek - gubi zmienne opoznienia.
    Jesli kiedys bedzie to przeszkadzac, trzeba budowac wejscie z concat demuxera.
    """
    with src.open('rb') as handle:
        header = handle.read(12)
    if header[:4] != b'RIFF' or header[8:12] != b'WEBP':
        return src, None

    with Image.open(src) as image:
        if not getattr(image, 'is_animated', False):
            dst = out_dir / 'decoded.png'
            image.convert('RGBA').save(dst)
            return dst, 'image' 

        frames_dir = out_dir / 'webp-frames'
        frames_dir.mkdir(exist_ok=True)
        durations = []
        for index in range(image.n_frames):
            image.seek(index)
            image.convert('RGB').save(frames_dir / f'{index:05d}.png')
            durations.append(image.info.get('duration') or 100)

    average = sum(durations) / len(durations)
    fps = round(1000 / average, 3) if average else 10.0
    dst = out_dir / 'decoded.mkv'
    _run_ffmpeg(['-framerate', str(fps), '-i', str(frames_dir / '%05d.png'),
                 '-c:v', 'ffv1', str(dst)])
    return dst, 'gif' 


def _area(stream: dict) -> int:
    return int(stream.get('width') or 0) * int(stream.get('height') or 0)


def probe(path: Path) -> dict:
    """-> {width, height, kind: image|gif|video, has_audio, frames}"""
    info, stderr = _ffprobe(path)
    streams = info.get('streams', [])
    videos = [s for s in streams if s.get('codec_type') == 'video']
    if not videos:
        raise RenderError('w pliku nie ma obrazu')

    # Pomijamy okladki (attached_pic) i bierzemy najwiekszy strumien obrazu.
    real = [s for s in videos if not s.get('disposition', {}).get('attached_pic')]
    video = max(real or videos, key=_area)

    width, height = int(video.get('width') or 0), int(video.get('height') or 0)
    if not width or not height:
        width, height = _pillow_size(path)
    if not width or not height:
        raise RenderError(
            f'nie odczytam wymiarow ({path.suffix or "bez rozszerzenia"}, '
            f'{path.stat().st_size} B, strumienie: {[s.get("codec_name") for s in streams]}'
            + (f', {stderr[:120]}' if stderr else '') + ')')

    fmt = info.get('format', {}).get('format_name', '')
    codec = video.get('codec_name', '')
    try:
        frames = int(video.get('nb_frames', 0))
    except (TypeError, ValueError):
        frames = 0
    if frames <= 1:  # kontenery bez nb_frames (mkv, gif) - licz z czasu i klatkazu
        try:
            num, _, den = video.get('avg_frame_rate', '0/1').partition('/')
            fps = float(num) / float(den or 1)
            duration = float(video.get('duration') or info.get('format', {}).get('duration') or 0)
            frames = max(frames, round(fps * duration))
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    if 'gif' in fmt or codec == 'apng':
        kind = 'gif' if frames != 1 else 'image'
    elif codec in ('png', 'mjpeg', 'bmp', 'webp', 'apng') and frames <= 1:
        kind = 'image'
    else:
        kind = 'video'

    has_audio = any(s.get('codec_type') == 'audio' for s in streams)
    return {'width': width, 'height': height, 'kind': kind,
            'has_audio': has_audio, 'frames': max(frames, 1)}


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_w: int) -> list[str] | None:
    """Zawija po slowach. None gdy nawet pojedyncze slowo sie nie miesci."""
    lines: list[str] = []
    for paragraph in text.split('\n'):
        words = paragraph.split()
        if not words:
            lines.append('')
            continue
        current = words[0]
        if font.getlength(current) > max_w:
            return None
        for word in words[1:]:
            if font.getlength(f'{current} {word}') <= max_w:
                current = f'{current} {word}'
            else:
                lines.append(current)
                current = word
                if font.getlength(current) > max_w:
                    return None
        lines.append(current)
    return lines


def _fit(text: str, font_path: Path, max_w: int, max_h: int,
         size_hi: int, size_lo: int = 10) -> tuple[ImageFont.FreeTypeFont, list[str], int]:
    """Najwieksza wielkosc czcionki, przy ktorej zawiniety tekst miesci sie w ramce."""
    fallback = None
    for size in range(max(size_hi, size_lo), size_lo - 1, -1):
        font = ImageFont.truetype(str(font_path), size)
        lines = _wrap(text, font, max_w)
        line_h = round(size * 1.12)
        if fallback is None:
            fallback = (font, lines or [text], line_h)
        if lines and len(lines) * line_h <= max_h:
            return font, lines, line_h
    # Nic nie pasuje: najmniejszy rozmiar, twarde lamanie po znakach.
    font = ImageFont.truetype(str(font_path), size_lo)
    line_h = round(size_lo * 1.12)
    lines = _wrap(text, font, max_w) or _hard_wrap(text, font, max_w)
    return font, lines[:max(1, max_h // line_h)], line_h


def _hard_wrap(text: str, font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    lines, current = [], ''
    for char in text:
        if font.getlength(current + char) <= max_w or not current:
            current += char
        else:
            lines.append(current)
            current = char
    if current:
        lines.append(current)
    return lines


def _draw_block(draw: ImageDraw.ImageDraw, lines: list[str], font: ImageFont.FreeTypeFont,
                line_h: int, center_x: int, top_y: int, fill, stroke_w: int, stroke_fill) -> None:
    for i, line in enumerate(lines):
        draw.text((center_x, top_y + i * line_h), line, font=font, fill=fill,
                  anchor='ma', stroke_width=stroke_w, stroke_fill=stroke_fill)


def _meme_layer(width: int, height: int, top: str, bottom: str | None) -> Image.Image:
    """Biale wersaliki z czarna obwodka, na obrazie. Klasyczny Impact."""
    layer = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    margin = max(4, round(width * 0.02))
    max_w = width - 2 * margin
    max_h = round(height * 0.32)
    start = max(14, height // 7)

    for text, at_top in ((top, True), (bottom, False)):
        if not text or not text.strip():
            continue
        font, lines, line_h = _fit(text.strip().upper(), FONT_MEME, max_w, max_h, start)
        stroke = max(1, round(font.size / 15))
        block_h = len(lines) * line_h
        y = margin if at_top else height - margin - block_h
        _draw_block(draw, lines, font, line_h, width // 2, y, 'white', stroke, 'black')
    return layer


def _caption_bars(width: int, top: str, bottom: str | None) -> tuple[int, int, list]:
    """Wysokosci bialych pasow + gotowe bloki tekstu do narysowania."""
    margin_x = max(8, round(width * 0.05))
    max_w = width - 2 * margin_x
    start = max(14, width // 14)
    pad_y = max(6, round(start * 0.45))

    blocks = []
    heights = []
    for text in (top, bottom):
        if not text or not text.strip():
            heights.append(0)
            blocks.append(None)
            continue
        font, lines, line_h = _fit(text.strip(), FONT_CAPTION, max_w, start * 6, start)
        bar_h = 2 * pad_y + len(lines) * line_h
        heights.append(bar_h)
        blocks.append((lines, font, line_h, pad_y))
    return heights[0], heights[1], blocks


def _caption_layer(width: int, out_w: int, out_h: int, src_h: int,
                   bar_top: int, blocks: list) -> Image.Image:
    """Czarny tekst na pasach; same pasy robi ffmpeg (pad color=white)."""
    layer = Image.new('RGBA', (out_w, out_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    if blocks[0]:
        lines, font, line_h, pad_y = blocks[0]
        _draw_block(draw, lines, font, line_h, width // 2, pad_y, 'black', 0, None)
    if blocks[1]:
        lines, font, line_h, pad_y = blocks[1]
        _draw_block(draw, lines, font, line_h, width // 2, bar_top + src_h + pad_y, 'black', 0, None)
    return layer


def _run_ffmpeg(args: list[str]) -> None:
    out = subprocess.run(['ffmpeg', '-y', '-v', 'error', *args],
                         capture_output=True, text=True, timeout=FFMPEG_TIMEOUT)
    if out.returncode != 0:
        raise RenderError(f'ffmpeg: {(out.stderr or "").strip()[:300]}')


def render(src: Path, out_dir: Path, mode: str, top: str, bottom: str | None = None) -> Path:
    """Sklada gotowy plik. mode: 'meme' | 'caption'. Zwraca sciezke wyjscia."""
    if mode not in ('meme', 'caption'):
        raise ValueError(mode)
    if not (top and top.strip()) and not (bottom and bottom.strip()):
        raise RenderError('brak tekstu')

    src, forced_kind = _decode_webp(src, out_dir)
    meta = probe(src)
    width, height = meta['width'], meta['height']
    kind = forced_kind or meta['kind']

    if mode == 'meme':
        bar_top = bar_bottom = 0
        pad_color = 'black'
    else:
        bar_top, bar_bottom, blocks = _caption_bars(width, top, bottom)
        pad_color = 'white'

    out_w, out_h = width, height + bar_top + bar_bottom
    if kind == 'video':  # yuv420p wymaga parzystych wymiarow
        out_w += out_w % 2
        out_h += out_h % 2

    layer = (_meme_layer(out_w, out_h, top, bottom) if mode == 'meme'
             else _caption_layer(width, out_w, out_h, height, bar_top, blocks))
    layer_path = out_dir / 'layer.png'
    layer.save(layer_path)

    chain = []
    if (out_w, out_h) != (width, height):
        chain.append(f'pad={out_w}:{out_h}:0:{bar_top}:color={pad_color}')
    pre = f'[0:v]{",".join(chain)}[b];[b][1:v]' if chain else '[0:v][1:v]'

    def build(shrink_to: int | None) -> tuple[Path, list[str]]:
        """shrink_to: szerokosc, do ktorej zmniejszamy, gdy wynik nie miesci sie w limicie."""
        scale = f',scale={shrink_to}:-2:flags=lanczos' if shrink_to else ''
        if kind == 'gif':
            dst = out_dir / 'out.gif'
            graph = (f'{pre}overlay=0:0{scale}[o];[o]split[s0][s1];'
                     f'[s0]palettegen=stats_mode=diff[p];'
                     f'[s1][p]paletteuse=dither=bayer:diff_mode=rectangle')
            return dst, [*DEEP_PROBE, '-i', str(src), '-i', str(layer_path),
                         '-filter_complex', graph, '-loop', '0', '-an', str(dst)]
        if kind == 'video':
            dst = out_dir / 'out.mp4'
            crf = '30' if shrink_to else '23'
            graph = f'{pre}overlay=0:0{scale},format=yuv420p[v]'
            return dst, [*DEEP_PROBE, '-i', str(src), '-i', str(layer_path),
                         '-filter_complex', graph, '-map', '[v]', '-map', '0:a?',
                         '-c:v', 'libx264', '-crf', crf, '-preset', 'veryfast',
                         '-c:a', 'copy', '-movflags', '+faststart', str(dst)]
        dst = out_dir / 'out.png'
        return dst, [*DEEP_PROBE, '-i', str(src), '-i', str(layer_path),
                     '-filter_complex', f'{pre}overlay=0:0{scale}', '-frames:v', '1', str(dst)]

    dst, args = build(None)
    _run_ffmpeg(args)
    if not dst.exists() or dst.stat().st_size == 0:
        raise RenderError('ffmpeg nie zapisal wyniku')

    # Za duzy wynik zmniejszamy zamiast odrzucac - filmy po dodaniu tekstu czesto
    # przekraczaja limit Discorda.
    for shrink_to in SHRINK_WIDTHS:
        if dst.stat().st_size <= MAX_OUTPUT_BYTES:
            break
        if out_w <= shrink_to:
            continue
        dst, args = build(shrink_to)
        _run_ffmpeg(args)

    if dst.stat().st_size > MAX_OUTPUT_BYTES:
        raise RenderError(f'wynik ma {dst.stat().st_size / 1024 / 1024:.1f} MB, '
                          f'Discord przyjmie 8 MB - sprobuj krotszym fragmentem')
    return dst


if __name__ == '__main__':
    import tempfile

    for f in (FONT_MEME, FONT_CAPTION):
        assert f.exists(), f'brak czcionki: {f}'
    assert shutil.which('ffmpeg') and shutil.which('ffprobe'), 'brak ffmpeg/ffprobe'

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # zrodla testowe: PNG 400x300 (nieparzysta wysokosc po pasach), GIF 10 klatek, MP4 z audio
        _run_ffmpeg(['-f', 'lavfi', '-i', 'testsrc=size=401x300:duration=1:rate=1',
                     '-frames:v', '1', str(tmp / 'a.png')])
        _run_ffmpeg(['-f', 'lavfi', '-i', 'testsrc=size=200x150:duration=1:rate=10',
                     str(tmp / 'a.gif')])
        # animowany WebP: ffmpeg go NIE dekoduje, ffprobe podaje 0x0 - musi isc przez Pillow
        _run_ffmpeg(['-f', 'lavfi', '-i', 'testsrc=size=200x150:duration=1:rate=10',
                     '-c:v', 'libwebp_anim', '-loop', '0', str(tmp / 'a.webp')])
        _run_ffmpeg(['-f', 'lavfi', '-i', 'testsrc=size=320x240:duration=2:rate=15',
                     '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2',
                     '-c:v', 'libx264', '-c:a', 'aac', '-pix_fmt', 'yuv420p', str(tmp / 'a.mp4')])

        assert probe(tmp / 'a.png')['kind'] == 'image'
        assert probe(tmp / 'a.gif')['kind'] == 'gif'
        assert probe(tmp / 'a.mp4')['kind'] == 'video'
        assert probe(tmp / 'a.mp4')['has_audio'] is True

        # sam ffprobe nie widzi wymiarow animowanego WebP - dlatego _decode_webp
        raw, _ = _ffprobe(tmp / 'a.webp')
        assert _area(raw['streams'][0]) == 0, 'ffprobe nagle czyta animowany webp - sprawdz _decode_webp'
        decoded, forced = _decode_webp(tmp / 'a.webp', tmp)
        assert decoded.suffix == '.mkv' and forced == 'gif', (decoded, forced)

        for name, mode, top, bottom in [
            ('a.png', 'meme', 'zazolc gesla', 'jazn'),
            ('a.webp', 'meme', 'animowany webp', 'dziala'),   # ma wyjsc GIF-em, nie mp4
            ('a.webp', 'caption', 'webp z pasem', None),
            ('a.png', 'caption', 'ąęćłńóśżź test bardzo dlugiego napisu ktory sie zawija', None),
            ('a.gif', 'meme', 'gif', 'dziala'),
            ('a.gif', 'caption', 'gif z pasem', 'i na dole'),
            ('a.mp4', 'meme', 'wideo', None),
            ('a.mp4', 'caption', 'wideo z pasem', None),
        ]:
            work = tmp / f'{name}-{mode}'
            work.mkdir()
            out = render(tmp / name, work, mode, top, bottom)
            info = probe(out)
            src_info = probe(_decode_webp(tmp / name, work)[0])
            assert info['width'] >= src_info['width'], (name, mode, info)
            if mode == 'caption':
                assert info['height'] > src_info['height'], f'{name}/{mode}: brak pasa'
            if info['kind'] == 'video':
                assert info['width'] % 2 == 0 and info['height'] % 2 == 0, 'nieparzyste wymiary'
                if src_info['has_audio']:
                    assert info['has_audio'], 'zgubiony dzwiek'
            if name == 'a.webp':
                assert out.suffix == '.gif', f'animowany webp wyszedl jako {out.suffix}'
            print(f'  {name:7s} {mode:8s} -> {out.name} {info["width"]}x{info["height"]} '
                  f'{out.stat().st_size // 1024} KB')

        # jedno slowo dluzsze niz obraz nie moze wysadzic renderu
        out = render(tmp / 'a.png', tmp, 'meme', 'a' * 200, None)
        assert out.exists()

        try:
            render(tmp / 'a.png', tmp, 'meme', '   ', None)
        except RenderError:
            pass
        else:
            raise AssertionError('pusty tekst powinien rzucic RenderError')

    print('render: OK')
