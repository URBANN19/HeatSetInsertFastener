# Heat-Set Insert Fastener (Autodesk Fusion Add-In)

<p align="center">
  <img src="AddInIcon.svg" alt="Heat-Set Insert Fastener" width="96"/>
</p>

Dodatek (Add-In) do **Autodesk Fusion**, który działa jak wbudowane narzędzie **Insert Fastener**, ale dla **mosiężnych wkładek gwintowanych wtapianych (heat-set inserts)** do druku 3D.

Klikasz okrągłe krawędzie istniejących otworów, wciskasz **Wstaw**, a dodatek automatycznie generuje i osadza modele 3D mosiężnych wkładek w jednym wspólnym komponencie **`Inserty`** — z prawdziwymi połączeniami sztywnymi (**Rigid Joint**).

> **English summary:** An Autodesk Fusion Python Add-In that works like *Insert Fastener* for 3D-printed heat-set brass threaded inserts. Select one or multiple circular hole edges, click **Wstaw** (*Insert*), and it automatically snaps 3D brass insert components (or your own `.step` models) into a tidy `Inserty` sub-assembly with parametric **Rigid Joints**.

---

## Funkcje

- **Wielokrotne zaznaczanie otworów** — klikasz jedną lub kilkadziesiąt okrągłych krawędzi naraz (w bryle głównej i w podkomponentach), a następnie zatwierdzasz przyciskiem **Wstaw**.
- **Automatyczne wykrywanie rozmiaru i kierunku** — skrypt sam rozpoznaje środek, oś, kierunek w głąb bryły oraz średnicę pierwszego otworu i dobiera pasujący preset (np. otwór `Ø 4.0 mm` → `ruthex M3`).
- **Porządek w drzewku (komponent `Inserty`)** — wszystkie wstawione wkładki trafiają do jednego wspólnego komponentu zbiorczego (domyślnie `Inserty`), a kolejne wkładki tego samego rozmiaru są lekkimi instancjami jednego komponentu (`:1`, `:2`, `:3`...).
- **Prawdziwy parametryczny `Rigid Joint`** — każda wkładka dostaje sztywne połączenie z krawędzią otworu:
  - nie rozjeżdża się przy przesuwaniu komponentów w złożeniu,
  - automatycznie podąża za otworem po edycji szkicu.
- **Wbudowany generator modeli 3D z mosiądzu** — realistyczna bryła obrotowa z końcówką prowadzącą, rowkiem na wypływający plastik, fazkami, wyglądem/materiałem mosiądzu i wewnętrznym gwintem kosmetycznym ISO.
- **34 gotowe presety (`presets.json`)** — m.in. **ruthex**, **CNCKITCHEN**, **3D-Jake**, **Voron / Generic** (M2 – M10).
- **Obsługa własnych plików `.step` / `.stp`** — wrzuć własne modele do folderu `models/` i wybieraj je bezpośrednio z listy.
- **Opcjonalne dopasowanie otworu** — zaznaczenie opcji *Dopasuj / wytnij otwór pod wkładkę* pozwala dodatkowo rozwiercić mniejszy otwór do wymaganej średnicy `d3` i dodać fazę wejściową.
- **Flip & Offset** — możliwość odwrócenia kierunku wkładki oraz zadania zagłębienia (offsetu).

---

## Instalacja (Windows)

### Opcja 1: `git clone` (najszybsza)
Otwórz PowerShell i sklonuj repozytorium bezpośrednio do folderu Add-Ins Fusiona:

```powershell
git clone https://github.com/URBANN19/HeatSetInsertFastener.git "$env:APPDATA\Autodesk\Autodesk Fusion 360\API\AddIns\HeatSetInsertFastener"
```

### Opcja 2: Pobranie ZIP z GitHub
1. Kliknij **Code → Download ZIP** i rozpakuj archiwum.
2. Zmień nazwę rozpakowanego folderu z `HeatSetInsertFastener-main` na **`HeatSetInsertFastener`**.
3. Przenieś folder do:
   - **Windows:** `%AppData%\Autodesk\Autodesk Fusion 360\API\AddIns\HeatSetInsertFastener`
   - **macOS:** `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/HeatSetInsertFastener`

### Uruchomienie w Fusion
1. Zrestartuj **Autodesk Fusion** (dodatek ma ustawione `runOnStartup: true`) lub wciśnij **`Shift + S`** → zakładka **Add-Ins** → **HeatSetInsertFastener** → **Run**.
2. Ikona **Heat-Set Insert Fastener** pojawi się na pasku **SOLID → INSERT** (obok *Insert Fastener*).

---

## Jak używać

1. Otwórz projekt z gotowymi otworami w bryle lub złożeniu.
2. Kliknij **SOLID → INSERT → Heat-Set Insert Fastener**.
3. Klikaj po kolei **okrągłe krawędzie otworów** (możesz zaznaczyć dowolną liczbę).
4. Sprawdź automatycznie dobrany rozmiar (lub wybierz innego producenta / preset / własny plik `.step` z `models/`).
5. Opcjonalnie ustaw **Komponent zbiorczy** (domyślnie `Inserty`), **Offset**, **Flip** lub **Dopasuj / wytnij otwór**.
6. Kliknij **Wstaw**.

---

## Własne presety i modele STEP

- **Dodawanie presetów:** edytuj plik [`presets.json`](presets.json) i dopisz własny wpis (`Manufacturer`, `Thread`, `outer_dia`, `pilot_dia`, `hole_dia`, `length`, `length_plus`).
- **Własne modele STEP:** skopiuj pliki `.step` lub `.stp` do folderu [`models/`](models/README.txt), a następnie w oknie wtyczki wybierz **Model 3D wkładki → Własny plik STEP (models/)**.

---

## Struktura projektu

```text
HeatSetInsertFastener/
├── HeatSetInsertFastener.manifest   # Manifest Fusion Add-In
├── HeatSetInsertFastener.py         # Punkt wejścia (run / stop)
├── config.py                        # Konfiguracja i nazwa dodatku
├── presets.json                     # Baza 34 presetów wkładek (M2–M10)
├── AddInIcon.svg                    # Ikona dodatku
├── commands/
│   ├── __init__.py
│   └── insertFastener/
│       ├── entry.py                 # Okno dialogowe, generator 3D, Rigid Joint, wycinanie
│       └── resources/               # Ikony 16x16 / 32x32 / 64x64
├── lib/
│   └── fusionAddInUtils/            # Narzędzia zdarzeń i logowania Fusion API
└── models/                          # Folder na opcjonalne własne pliki .step
```

---

## Licencja

[MIT](LICENSE)
