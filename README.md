# ksalol-chan

![Ksalol-sama](ksalol-sama.png)
*don't worry, she will comfort you ~~ just let her...*

Bot Discorda z komendami `.caption` i `.meme` - logika przeniesiona z
[notsobot.ts](https://github.com/NotSoBot/notsobot.ts) (MIT) - oraz `.tex` do renderowania LaTeX-a.

## Komendy

| Komenda | Co robi |
|---|---|
| `.caption <tekst>` | czarny tekst na bialym pasie nad obrazem; `|` przenosi reszte pod obraz |
| `.meme <tekst>` | bialy Impact z czarna obwodka na obrazie; `|` dzieli gore/dol, bez `|` tekst dzieli sie po polowie slow |
| `.tex <latex>` (`.latex`) | PNG z LaTeX-a; bez `$` calosc to wzor (`.tex \frac{a}{b}`), z `$` tekst z wzorami; dziala tez blok ` ```latex ` |

Zrodlo obrazu, w tej kolejnosci: zalacznik -> wiadomosc, na ktora odpowiadasz -> link w tekscie
-> custom emoji -> wzmianka uzytkownika (awatar) -> ostatnie 25 wiadomosci kanalu.
Dziala na obrazach, GIF-ach i wideo.

## Setup

```sh
./start.py
```

Skrypt robi wszystko sam: zaklada `.venv`, dociaga zaleznosci, kopiuje Impact, sprawdza token,
sprawdza czy **Message Content Intent** jest wlaczony, wypisuje link zapraszajacy bota na serwer
i odpala bota. Pyta tylko o token - i tylko wtedy, gdy ten w `token.txt` nie dziala.

`./start.py --token` wymusza podanie nowego tokenu.

Token: [Developer Portal](https://discord.com/developers/applications/779002408101478400/bot) -> **Reset Token**.
Na tej samej stronie, nizej: Privileged Gateway Intents -> **Message Content Intent** -> ON.

Wymagany `ffmpeg` z `ffprobe` w PATH. Do `.tex`: `pdflatex` (TeX Live z `amsmath` i `standalone`),
`pdftoppm` (poppler) i `bwrap` (bubblewrap).

`.tex` wykonuje kod od dowolnej osoby z serwera, wiec pdflatex chodzi w sandboksie `bwrap`: bez sieci,
bez `$HOME`, z `/usr` tylko do odczytu i tmpfs 64 MB, z limitem 15 s. Flagi TeX-a (`openin_any=p`)
nie wystarczaja - `\input{/etc/passwd}` przez nie przechodzi.

## Czcionki

- `fonts/Anton-Regular.ttf` - do `.caption`, OFL, w repo (`fonts/Anton-OFL.txt`).
  NotSoBot uzywa Futura Condensed Extra Bold, ktorej nie ma na wolnej licencji.
- `fonts/impact.ttf` - do `.meme`, **nie jest w repo** (licencja Monotype). Skopiuj z Windowsa:
  `cp /mnt/windows/Windows/Fonts/impact.ttf fonts/` albo zainstaluj `ttf-ms-fonts` z AUR.

## Testy

Kazdy modul ma wlasny self-check, bez frameworka i bez Discorda:

```sh
.venv/bin/python memetext.py   # podzial tekstu
.venv/bin/python media.py      # walidacja URL-i (SSRF), regexy
.venv/bin/python render.py     # render PNG/GIF/MP4 w obu trybach
.venv/bin/python latex.py      # LaTeX -> PNG, sandbox (passwd/token.txt), timeout, limit rozmiaru
```

## Stare pliki

`legacy.py`, `ksalol_chan.py`, `ksalol-chan-dev.py` to poprzednie podejscia - zostaja jako historia,
nic ich nie importuje.

## Documentation

- [Architecture (arc42, diagrams, decision records)](docs/architecture/README.md)
