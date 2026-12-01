"""Podzial tekstu na gore/dol - port 1:1 z notsobot.ts.

Zrodla (MIT, github.com/NotSoBot/notsobot.ts):
  src/utils/formatter/commands/media.iv.manipulation.caption.ts -> splitText
  src/utils/formatter/commands/media.iv.manipulation.meme.ts    -> splitText
"""


def split_caption(text: str) -> tuple[str, str | None]:
    """`|` dzieli na gore/dol. Bez `|` calosc idzie na gore."""
    if '|' in text:
        parts = text.split('|')
        return parts[0], '|'.join(parts[1:])
    return text, None


def split_meme(text: str) -> tuple[str, str | None]:
    """`|` dzieli na gore/dol. Bez `|` slowa dzielone na pol. Jedno slowo -> tylko gora."""
    if '|' in text:
        parts = text.split('|')
        return parts[0], '|'.join(parts[1:])
    if ' ' in text:
        words = text.split(' ')
        half = len(words) // 2
        return ' '.join(words[:half]), ' '.join(words[half:])
    return text, None


if __name__ == '__main__':
    # caption: tylko `|` dzieli
    assert split_caption('what an idiot') == ('what an idiot', None)
    assert split_caption('gora|dol') == ('gora', 'dol')
    assert split_caption('a|b|c') == ('a', 'b|c')
    assert split_caption('') == ('', None)
    assert split_caption('|dol') == ('', 'dol')

    # meme: `|` ma pierwszenstwo, potem polowa slow
    assert split_meme('what an idiot | lmao') == ('what an idiot ', ' lmao')
    assert split_meme('jedno') == ('jedno', None)
    assert split_meme('what an idiot') == ('what', 'an idiot')       # 3 slowa -> half=1
    assert split_meme('a b c d') == ('a b', 'c d')                   # 4 slowa -> half=2
    assert split_meme('a|b|c') == ('a', 'b|c')
    assert split_meme('') == ('', None)

    # polskie znaki przechodza bez zmian
    assert split_meme('zazolc gesla | jazn') == ('zazolc gesla ', ' jazn')
    assert split_caption('ąęćłńóśżź') == ('ąęćłńóśżź', None)

    print('memetext: OK')
