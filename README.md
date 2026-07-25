# VideoAudioFitter

Et lille Windows-program til at bygge musikvideoer: klip musikken op der hvor
det giver mening, læg en video ind i hvert stykke, og lad programmet skære
videoerne til så de passer præcis. Så slipper du for at sidde og finpudse det
samme i Premiere Pro.

![Programmet med lydkurve, klipliste og forhåndsvisning](docs/skaermbillede.png)

## Sådan arbejder man i programmet

1. **Åbn musikken** (Ctrl+O). Programmet tegner lydkurven og finder tempoet.
2. **Sæt klippunkter.** Tryk mellemrum for at afspille, og tryk **M** (eller
   Enter) i takt med musikken hver gang der skal klippes. "Ryk til beat" retter
   automatisk de små unøjagtigheder, så klippene lander præcist på slaget.
   Har du travlt, kan du bruge **Automatisk…** og få klip på hvert 4., 8. eller
   16. slag på én gang.
3. **Tilføj dine videoer** (Ctrl+I), eller træk dem ind i vinduet. De bliver
   fordelt ud på klippene i den rækkefølge de hedder noget — og vist som
   billeder hen over musikken, så du kan se hele filmen som et storyboard og
   vurdere om rækkefølgen passer til nummeret. Også i kliplisten står der et
   lille billede ved hver video.
4. **Få videoen til at passe.** Er videoen 10 sekunder og er der kun plads til
   5, trækker du det lyse felt i filmstrimlen **Hele videoen** hen hvor klippet
   skal starte — så ser du præcis hvilket stykke du vælger. Skyderen **Start i
   videoen** gør det samme, hvis du hellere vil ramme et bestemt sekundtal.
   **▶ Afspil dette klip med musikken** viser om det sidder som det skal.
5. **Eksportér** (Ctrl+E). Programmet klipper det hele sammen, lægger musikken
   på og gemmer en færdig MP4-fil.

Undervejs viser listen med grønt, gult og rødt om hvert klip er i orden:

| Status | Betyder |
| --- | --- |
| Grøn | Videoen er lang nok — teksten viser hvor meget du kan rykke rundt med |
| Gul | Videoen er for kort — resten fyldes ud (sæt farten ned eller frys sidste billede) |
| Rød | Der er ikke valgt en video endnu — stykket bliver sort i eksporten |

## Installation

Programmet skal bruge Python 3.11 eller nyere. Hent det på
[python.org](https://www.python.org/downloads/) og husk fluebenet ved
**"Add Python to PATH"** under installationen.

Dobbeltklik derefter på **`start.bat`**. Første gang henter den de nødvendige
pakker (et par minutter), derefter starter programmet med det samme.

ffmpeg følger med automatisk, så der er ikke mere at installere. Vil du hellere
bruge din egen udgave, lægger du bare `ffmpeg.exe` i samme mappe som programmet
(eller i en undermappe der hedder `ffmpeg`).

### Vil du have en rigtig .exe-fil?

Kør **`build_windows.bat`**. Den bygger programmet til
`dist\VideoAudioFitter\VideoAudioFitter.exe`, som kan startes uden Python.

### På Mac eller Linux

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

## Genveje

| Tast | Gør |
| --- | --- |
| Mellemrum | Afspil / pause |
| **M** eller Enter | Sæt klippunkt hvor afspilningen er nået til |
| Delete | Fjern det nærmeste klippunkt |
| Ctrl+Z | Fortryd |
| ← / → | Spol 5 sekunder |
| Ctrl+← / Ctrl+→ | Hop til forrige/næste klippunkt |
| Ctrl+B | Sæt klippunkter automatisk |
| Ctrl+O / Ctrl+I | Åbn musik / tilføj videoer |
| Ctrl+S | Gem projektet |
| Ctrl+E | Eksportér den færdige video |
| Ctrl+[ og Ctrl+] | Brug kun musikken fra / til her |

I lydkurven kan klippunkter **trækkes** med musen, **højreklik** fjerner et, og
**dobbeltklik** sætter et nyt. Ctrl+rullehjul zoomer ind — og jo mere du zoomer,
jo flere billeder vises der af hver video i storyboardet. Vil du have lydkurven
større, kan billederne slås fra med **Vis videobilleder**.

## Godt at vide

- **Projekter gemmes som `.vafit`-filer.** De indeholder klippunkter og
  henvisninger til dine filer — ikke selve videoerne. Flytter du filerne
  bagefter, siger programmet til.
- **Videoerne behøver ikke være ens.** Forskellige størrelser, billedrater og
  formater bliver skaleret ind i den størrelse du vælger ved eksporten, med
  sorte kanter hvis formatet er anderledes.
- **Lyden fra videoklippene bruges ikke** — musikken kører ubrudt hen over det
  hele, så synkroniseringen holder.
- **Er en video for kort til sit klip**, kan du enten sætte farten ned (giver
  slowmotion) eller fryse det sidste billede. Du vælger pr. klip.
- **Tomme klip bliver sorte** i stedet for at forsvinde, så resten af klippene
  bliver ved med at ligge på beatet.

## Sådan er det bygget

| Fil | Indhold |
| --- | --- |
| `videofitter/audio.py` | Lydkurve, tempo og beat-detektion (spectral flux + autokorrelation) |
| `videofitter/project.py` | Projektmodellen: klippunkter, videoer og hvor de starter |
| `videofitter/render.py` | Eksporten — bygger og kører ffmpeg-kommandoerne |
| `videofitter/waveform.py` | Lydkurven man klipper i, med storyboardet over musikken |
| `videofitter/filmstrip.py` | Filmstrimlen hvor man vælger hvilket stykke af videoen der bruges |
| `videofitter/thumbnails.py` | Henter billeder fra videoerne i baggrunden og gemmer dem |
| `videofitter/main_window.py` | Hovedvinduet |
| `videofitter/media.py` | Finder ffmpeg og læser oplysninger om filerne |

Eksporten renderer hvert stykke for sig med samme størrelse og billedrate,
samler dem uden at komprimere igen, og lægger til sidst musikken på. Derfor
bliver den færdige film præcis lige så lang som musikken.

## Test

```bash
python tests/test_core.py    # lydanalyse, projektmodel og en rigtig eksport
python tests/test_gui.py     # brugerfladen, kører uden skærm
```

Begge tests laver selv det materiale de skal bruge med ffmpeg.
