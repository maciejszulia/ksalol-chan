"""Render .tex: LaTeX -> PNG w sandboksie bubblewrap.

Kod pisze kazdy z serwera, wiec pdflatex nie widzi niczego poza /usr i wlasnym tmpfs:
bez sieci, bez $HOME, bez shell-escape. Samo openin_any=p NIE blokuje \\input{/etc/passwd}
(sprawdzone 06.10.2026) - stad bwrap, a nie flagi TeX-a.
"""

import re
import subprocess

TIMEOUT = 15
TMPFS_BYTES = 64 * 1024 * 1024
MAX_PNG_BYTES = 8 * 1024 * 1024
MAX_SIDE_PX = 4000  # \rule{200in}{200in} nie wysadzi pamieci przy rasteryzacji
MAX_DPI = 300

TEMPLATE = r'''\documentclass[border=6pt,varwidth=15cm]{standalone}
\usepackage[T1]{fontenc}
\usepackage{amsmath,amssymb}
\begin{document}
%s
\end{document}
'''

# Wszystko w jednym przebiegu w sandboksie: zrodlo na stdin, PNG na stdout, blad TeX-a na stderr.
SCRIPT = r'''cat > t.tex
pdflatex -no-shell-escape -interaction=nonstopmode -halt-on-error t.tex >/dev/null 2>&1 \
  || { grep -m1 -A2 '^!' t.log >&2; exit 1; }
dpi=$(pdfinfo t.pdf | awk -v max=%d -v cap=%d '/^Page size/ {
  side = ($3 > $5 ? $3 : $5); d = int(max * 72 / side); print (d < cap ? (d < 1 ? 1 : d) : cap) }')
exec pdftoppm -png -singlefile -r "$dpi" t.pdf
''' % (MAX_SIDE_PX, MAX_DPI)

SANDBOX = [
    'bwrap', '--ro-bind', '/usr', '/usr',
    '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64', '--symlink', 'usr/bin', '/bin',
    '--ro-bind', '/etc/texmf', '/etc/texmf', '--ro-bind', '/var/lib/texmf', '/var/lib/texmf',
    '--ro-bind', '/etc/fonts', '/etc/fonts', '--dev', '/dev',
    '--size', str(TMPFS_BYTES), '--tmpfs', '/work', '--chdir', '/work',
    '--unshare-all', '--die-with-parent', '--new-session',
    '--clearenv', '--setenv', 'PATH', '/usr/bin', '--setenv', 'HOME', '/work',
]

CODE_BLOCK_RE = re.compile(r'^```(?:latex|tex)?\s*\n?(.*?)```$|^`(.*)`$', re.S)
# Zrodlo samo otwiera tryb matematyczny -> nie owijamy. pmatrix/cases zyja w srodku wzoru, wiec nie tu.
OWN_MATH_RE = re.compile(r'\$|\\\[|\\\(|\\begin\{(?:equation|align|gather|multline|flalign|alignat)')


class LatexError(Exception):
    pass


def unwrap(text: str) -> str:
    """Zdejmuje ```latex ...``` albo `...` z wiadomosci Discorda."""
    text = text.strip()
    match = CODE_BLOCK_RE.match(text)
    if match:
        text = match.group(1) if match.group(1) is not None else match.group(2)
    return text.strip()


def render(source: str, timeout: int = TIMEOUT) -> bytes:
    """Zrodlo bez $ / \\[ / \\begin{align...} to sam wzor - ladujemy go w \\[ \\]."""
    if not source:
        raise LatexError('brak kodu')
    if not OWN_MATH_RE.search(source):
        source = '\\[ %s \\]' % source
    try:
        out = subprocess.run([*SANDBOX, 'timeout', str(timeout), 'sh', '-c', SCRIPT],
                             input=(TEMPLATE % source).encode(), capture_output=True,
                             timeout=timeout + 5)
    except subprocess.TimeoutExpired:
        raise LatexError('LaTeX liczyl za dlugo, odpuszczam')
    if out.returncode == 124:
        raise LatexError('LaTeX liczyl za dlugo, odpuszczam')
    if out.returncode != 0 or not out.stdout.startswith(b'\x89PNG'):
        detail = out.stderr.decode(errors='replace').strip()[:400] or 'brak szczegolow'
        raise LatexError(f'LaTeX nie przeszedl:\n```\n{detail}\n```')
    if len(out.stdout) > MAX_PNG_BYTES:
        raise LatexError('wynik za duzy dla Discorda')
    return out.stdout


if __name__ == '__main__':
    assert unwrap('```latex\n\\frac12\n```') == '\\frac12'
    assert unwrap('```\nx^2```') == 'x^2'
    assert unwrap('`a+b`') == 'a+b'
    assert unwrap(' e^{i\\pi} ') == 'e^{i\\pi}'

    assert render('\\int_0^1 x\\,dx = \\frac{1}{2}').startswith(b'\x89PNG')
    assert render('Zażółć gęślą jaźń: $E = mc^2$').startswith(b'\x89PNG')
    assert render('\\begin{align} a &= b \\\\ c &= d \\end{align}').startswith(b'\x89PNG')
    assert render('\\begin{pmatrix} 1 & 0 \\\\ 0 & 1 \\end{pmatrix}').startswith(b'\x89PNG')

    for evil in ('\\input{/etc/passwd}', '\\input{/home/ms/ksalol-chan/token.txt}',
                 '\\frac{', ''):
        try:
            render(evil)
        except LatexError:
            pass
        else:
            raise AssertionError(f'powinno odmowic: {evil!r}')

    try:
        render('$x$ \\loop\\iftrue\\repeat', timeout=2)
    except LatexError as error:
        assert 'za dlugo' in str(error), error
    else:
        raise AssertionError('petla powinna skonczyc sie timeoutem')

    big = render('\\rule{100in}{100in}')
    width, height = int.from_bytes(big[16:20], 'big'), int.from_bytes(big[20:24], 'big')
    assert max(width, height) <= MAX_SIDE_PX, (width, height)
    print('latex.py: ok')
