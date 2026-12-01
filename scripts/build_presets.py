"""Writes the starting presets into data/presets/ from the compact table below (run from the repo root:
core/.venv/bin/python scripts/build_presets.py). A preset is an arrangement of scenes; the look is a theme.

A scene is written as three letters: kind, block, layout.
  kind    Z photo + zoom, K photo + camera move, S static photo, P product photo, W video, M person speaking,
          N own recording, T text card, E photo + camera move + effect
  block   h hook, p product, b benefits, r price, q quote, s steps, d countdown, c call to action
  layout  b text at the bottom, t at the top, c in the middle, l on the left
Sound: - none, m music only, v voice-over and music.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))
from addmixer import presets  # noqa: E402

KIND = {"Z": "photo_zoom", "K": "photo_camera", "S": "photo_static", "P": "product_photo", "W": "video",
        "M": "talking_person", "N": "own_footage", "T": "plain_card", "E": "photo_camera_effect"}
BLOCK = {"h": "hook", "p": "product", "b": "benefits", "r": "price", "q": "quote", "s": "steps", "d": "countdown", "c": "cta"}
LAYOUT = {"b": "text_bottom", "t": "text_top", "c": "text_center", "l": "text_left"}
SOUND = {"-": "silent", "m": "music_only", "v": "voice_music"}

PRESETS = {
 "product_banner": [
  ("Product solo", "Produkt solo", "-", "Ppb"),
  ("Product with price", "Produkt z ceną", "-", "Ppb Trc"),
  ("Product in three shots", "Produkt w trzech ujęciach", "-", "Spb Sbb Pcc"),
  ("Hero and details", "Bohater i detale", "-", "Spt Sbl Sbl Pcb"),
  ("Slow zoom on the product", "Powolny zoom na produkt", "m", "Zpb Pcc"),
  ("Product with a slogan", "Produkt z hasłem", "-", "Thc Ppb"),
  ("Benefit and product", "Korzyść i produkt", "-", "Sbt Ppb"),
  ("Product in motion", "Produkt w ruchu", "m", "Wpb Pcc"),
  ("Floating product", "Produkt w ruchu kamery", "m", "Kpb Zbl Pcc"),
  ("Price first", "Najpierw cena", "-", "Trc Ppb"),
  ("Two sides", "Dwie strony", "-", "Spl Spl Pcc"),
  ("Spoken banner", "Baner z lektorem", "v", "Zpb Kbb Pcc"),
 ],
 "promotion": [
  ("Discount with a countdown", "Rabat z odliczaniem", "m", "Thc Zpb Tdc Pcc"),
  ("Discount code", "Kod rabatowy", "m", "Zpb Trc Pcc"),
  ("Dynamic sale", "Dynamiczna wyprzedaż", "v", "Whc Kpb Trc Pcc"),
  ("Price cut", "Obniżka ceny", "-", "Ppb Trc"),
  ("Last days", "Ostatnie dni", "m", "Tdc Zpb Trc Pcc"),
  ("Bundle offer", "Oferta w zestawie", "v", "Zhb Kbb Kbb Trc Pcc"),
  ("Flash sale", "Błyskawiczna wyprzedaż", "m", "Thc Trc Pcc"),
  ("Second one cheaper", "Drugi taniej", "m", "Zpb Zpb Trc Pcc"),
  ("Weekend offer", "Oferta weekendowa", "v", "Khb Zpb Tdc Pcc"),
  ("Free delivery", "Darmowa dostawa", "-", "Spb Tbc Pcc"),
  ("Sale in video", "Wyprzedaż w wideo", "v", "Whb Wpb Trc Pcc"),
  ("Three reasons to buy now", "Trzy powody, by kupić teraz", "v", "Thc Zbb Zbb Zbb Trc Pcc"),
 ],
 "new_product": [
  ("Teaser with a mystery", "Zapowiedź z tajemnicą", "m", "Ehc Zpb Tdc"),
  ("Premiere", "Premiera", "v", "Whb Zpb Kbb Pcc"),
  ("Countdown", "Odliczanie", "m", "Tdc Tdc Tdc Pcc"),
  ("It is here", "Już jest", "m", "Thc Zpb Pcc"),
  ("First look", "Pierwsze spojrzenie", "v", "Kpb Zbl Zbl Pcc"),
  ("What is new", "Co nowego", "v", "Thc Kbb Kbb Kbb Pcc"),
  ("Coming soon", "Już wkrótce", "-", "Spc Tdc"),
  ("Launch day", "Dzień premiery", "v", "Whb Wpb Trc Pcc"),
  ("New collection", "Nowa kolekcja", "m", "Zpb Zpb Zpb Pcc"),
  ("Before the premiere", "Przed premierą", "m", "Ehc Tdc Pcc"),
  ("New and its price", "Nowość i cena", "-", "Spb Trc Pcc"),
  ("Maker presents", "Twórca przedstawia", "v", "Mhb Zpb Pcc"),
 ],
 "slideshow": [
  ("Classic", "Klasyczny", "m", "Zpb Zpb Zpb Zpb Pcc"),
  ("With camera moves", "Z ruchem kamery", "m", "Kpb Zpb Kpb Zpb Pcc"),
  ("With a description", "Z opisem", "v", "Zpb Zbb Zbb Pcc"),
  ("Three photos", "Trzy zdjęcia", "m", "Zpb Zpb Pcc"),
  ("Photos with a title", "Zdjęcia z tytułem", "m", "Thc Zpb Zpb Zpb Pcc"),
  ("Calm gallery", "Spokojna galeria", "m", "Spb Spb Spb Spb"),
  ("Story in photos", "Opowieść w zdjęciach", "v", "Khb Zpb Kbb Zbb Pcc"),
  ("Details", "Detale", "m", "Zbl Zbl Zbl Pcc"),
  ("Six frames", "Sześć kadrów", "m", "Zpb Kpb Zpb Kpb Zpb Pcc"),
  ("Photos and price", "Zdjęcia i cena", "m", "Zpb Zpb Trc Pcc"),
  ("Silent carousel", "Cicha karuzela", "-", "Spb Spb Spb Pcc"),
  ("Photos with captions on top", "Zdjęcia z podpisem u góry", "m", "Zpt Zpt Zpt Pcc"),
 ],
 "voiceover_video": [
  ("Hook, product, benefits, call", "Haczyk, produkt, korzyści, wezwanie", "v", "Zhc Wpb Kbb Pcc"),
  ("Story", "Opowieść", "v", "Whb Zpb Wbb Kbb Pcc"),
  ("Short form", "Krótka forma", "v", "Wpb Pcc"),
  ("Problem and solution", "Problem i rozwiązanie", "v", "Whc Zpb Kbb Pcc"),
  ("Three benefits", "Trzy korzyści", "v", "Zhc Wbb Wbb Wbb Pcc"),
  ("Product in use", "Produkt w użyciu", "v", "Wpb Wbb Trc Pcc"),
  ("Calm narration", "Spokojna narracja", "v", "Khb Kpb Kbb Pcc"),
  ("With the price", "Z ceną", "v", "Whb Zpb Trc Pcc"),
  ("Fast cuts", "Szybkie cięcia", "v", "Whc Wpb Wbb Wbb Pcc"),
  ("One long shot", "Jedno długie ujęcie", "v", "Wpb"),
  ("Opening card", "Z planszą otwarcia", "v", "Thc Wpb Kbb Pcc"),
  ("Presenter", "Prezenter", "v", "Mhb Wpb Zbb Pcc"),
 ],
 "own_recording": [
  ("Recording with subtitles", "Nagranie z napisami", "v", "Npb"),
  ("Recording with intro and call", "Nagranie ze wstępem i wezwaniem", "v", "Thc Npb Pcc"),
  ("Two recordings", "Dwa nagrania", "v", "Npb Tbc Nbb Pcc"),
  ("Recording and photos", "Nagranie i zdjęcia", "v", "Npb Zbb Zbb Pcc"),
  ("Recording with the price", "Nagranie z ceną", "v", "Npb Trc Pcc"),
  ("Three recordings", "Trzy nagrania", "v", "Nhb Npb Nbb Pcc"),
  ("Recording with music", "Nagranie z muzyką", "m", "Npb Pcc"),
  ("Recording after a hook", "Nagranie po haczyku", "v", "Zhc Npb Pcc"),
  ("Recording between cards", "Nagranie między planszami", "m", "Thc Npb Tcc"),
  ("Long recording", "Długie nagranie", "v", "Npt"),
  ("Recording and steps", "Nagranie i kroki", "v", "Npb Tsc Tsc Pcc"),
  ("Recording with a quote", "Nagranie z cytatem", "v", "Npb Tqc Pcc"),
 ],
 "before_after": [
  ("Simple comparison", "Proste porównanie", "-", "Shb Sbb Pcc"),
  ("With a card between", "Z planszą pomiędzy", "m", "Zhb Tbc Zbb Pcc"),
  ("Video before and after", "Wideo przed i po", "v", "Whb Tbc Wbb Pcc"),
  ("Before, after, price", "Przed, po, cena", "m", "Zhb Zbb Trc Pcc"),
  ("Three changes", "Trzy zmiany", "v", "Zhb Zbb Zhb Zbb Pcc"),
  ("Before and after with voice", "Przed i po z lektorem", "v", "Khb Kbb Pcc"),
  ("Result first", "Najpierw efekt", "m", "Zbb Zhb Pcc"),
  ("Own recording before and after", "Własne nagranie przed i po", "v", "Nhb Nbb Pcc"),
  ("Two photos", "Dwa zdjęcia", "-", "Sht Sbt"),
  ("How it changed", "Jak się zmieniło", "v", "Thc Zhb Zbb Tsc Pcc"),
  ("Comparison with a quote", "Porównanie z cytatem", "m", "Zhb Zbb Tqc Pcc"),
  ("Slow reveal", "Powolne odsłonięcie", "m", "Khb Ebb Pcc"),
 ],
 "opinions": [
  ("One quote", "Jeden cytat", "m", "Zpb Tqc Pcc"),
  ("Three opinions", "Trzy opinie", "m", "Tqc Tqc Tqc Pcc"),
  ("Customer speaks", "Klient mówi", "v", "Mqb Zpb Pcc"),
  ("Quote on a photo", "Cytat na zdjęciu", "-", "Sqc Pcc"),
  ("Opinion and product", "Opinia i produkt", "v", "Kqb Zpb Pcc"),
  ("Opinions with photos", "Opinie ze zdjęciami", "m", "Zqb Zqb Zqb Pcc"),
  ("Quote and price", "Cytat i cena", "m", "Tqc Zpb Trc Pcc"),
  ("Recorded opinion", "Nagrana opinia", "v", "Nqb Pcc"),
  ("Two voices", "Dwa głosy", "v", "Mqb Mqb Pcc"),
  ("What customers say", "Co mówią klienci", "v", "Thc Zqb Zqb Pcc"),
  ("Quote card", "Plansza z cytatem", "-", "Tqc"),
  ("Opinion in video", "Opinia w wideo", "v", "Wqb Zpb Pcc"),
 ],
 "guide": [
  ("Three steps", "Trzy kroki", "v", "Thc Zsb Zsb Zsb Pcc"),
  ("Step by step in video", "Krok po kroku w wideo", "v", "Wsb Wsb Wsb Pcc"),
  ("Cards with steps", "Plansze z krokami", "m", "Tsc Tsc Tsc Pcc"),
  ("How it works", "Jak to działa", "v", "Zhc Ksb Ksb Pcc"),
  ("Quick tip", "Szybka porada", "v", "Zhb Zsb Pcc"),
  ("Five steps", "Pięć kroków", "v", "Thc Zsb Zsb Zsb Zsb Zsb Pcc"),
  ("Recorded guide", "Nagrany poradnik", "v", "Thc Nsb Pcc"),
  ("Steps on photos", "Kroki na zdjęciach", "-", "Sst Sst Sst Pcc"),
  ("Expert explains", "Ekspert wyjaśnia", "v", "Mhb Zsb Zsb Pcc"),
  ("Problem, steps, result", "Problem, kroki, efekt", "v", "Whc Zsb Zsb Zbb Pcc"),
  ("Two steps", "Dwa kroki", "m", "Zsb Zsb Pcc"),
  ("Guide with the price", "Poradnik z ceną", "v", "Zhb Zsb Zsb Trc Pcc"),
 ],
 "list": [
  ("Top 5", "Top 5", "m", "Thc Zbb Zbb Zbb Zbb Zbb Pcc"),
  ("Benefits carousel", "Karuzela korzyści", "-", "Sbb Sbb Sbb Sbb"),
  ("Top 3 with voice", "Top 3 z lektorem", "v", "Zhc Kbb Zbb Kbb Pcc"),
  ("Three reasons", "Trzy powody", "m", "Thc Tbc Tbc Tbc Pcc"),
  ("List on cards", "Lista na planszach", "-", "Tbc Tbc Tbc Tbc"),
  ("Four features", "Cztery cechy", "v", "Zbl Zbl Zbl Zbl Pcc"),
  ("Top 5 in video", "Top 5 w wideo", "v", "Thc Wbb Wbb Wbb Wbb Wbb Pcc"),
  ("Carousel with the price", "Karuzela z ceną", "-", "Spb Sbb Sbb Trc"),
  ("Seven things", "Siedem rzeczy", "m", "Thc Zbb Zbb Zbb Zbb Zbb Zbb Zbb Pcc"),
  ("Top 3 short", "Top 3 krótko", "m", "Zbb Zbb Zbb Pcc"),
  ("List with a quote", "Lista z cytatem", "m", "Zbb Zbb Tqc Pcc"),
  ("Countdown list", "Lista z odliczaniem", "v", "Thc Kbb Kbb Kbb Tdc Pcc"),
 ],
 "event": [
  ("Invitation", "Zaproszenie", "m", "Ehc Tdc Pcc"),
  ("Video announcement", "Zapowiedź wideo", "v", "Whb Zbb Tdc Pcc"),
  ("Poster", "Plakat", "-", "Shc"),
  ("Date and place", "Data i miejsce", "-", "Shb Tdc"),
  ("Programme", "Program", "v", "Zhb Ksb Ksb Tdc Pcc"),
  ("Last tickets", "Ostatnie bilety", "m", "Zhc Tdc Trc Pcc"),
  ("Organiser invites", "Organizator zaprasza", "v", "Mhb Zbb Tdc Pcc"),
  ("Photos from last year", "Zdjęcia z poprzedniej edycji", "m", "Zhb Zbb Zbb Tdc Pcc"),
  ("Countdown to the event", "Odliczanie do wydarzenia", "m", "Tdc Tdc Pcc"),
  ("Recorded invitation", "Nagrane zaproszenie", "v", "Nhb Tdc Pcc"),
  ("Three attractions", "Trzy atrakcje", "v", "Thc Kbb Kbb Kbb Tdc Pcc"),
  ("Invitation with the price", "Zaproszenie z ceną", "m", "Ehc Trc Tdc Pcc"),
 ],
 "local_business": [
  ("Services and contact", "Usługi i kontakt", "v", "Zhb Kbb Tcc"),
  ("Business card", "Wizytówka", "-", "Spb Tcc"),
  ("Owner speaks", "Właściciel mówi", "v", "Mhb Zbb Tcc"),
  ("Three services", "Trzy usługi", "v", "Thc Zbb Zbb Zbb Tcc"),
  ("Place in photos", "Miejsce w zdjęciach", "m", "Zpb Zpb Zpb Tcc"),
  ("Opening hours", "Godziny otwarcia", "-", "Spb Tbc Tcc"),
  ("Price list", "Cennik", "-", "Spb Trc Trc Tcc"),
  ("Walk through the place", "Spacer po lokalu", "v", "Kpb Kbb Kbb Tcc"),
  ("Recorded at the place", "Nagrane na miejscu", "v", "Npb Tcc"),
  ("Customer opinion and contact", "Opinia klienta i kontakt", "m", "Zpb Tqc Tcc"),
  ("New in the neighbourhood", "Nowość w okolicy", "v", "Whb Zbb Tdc Tcc"),
  ("Offer of the week", "Oferta tygodnia", "m", "Zpb Trc Tcc"),
 ],
 "brand_story": [
  ("Brand story", "Historia marki", "v", "Khb Zbb Wpb Kbb Pcc"),
  ("Values", "Wartości", "m", "Zhb Tbc Zbb Tbc Pcc"),
  ("Founder speaks", "Założyciel mówi", "v", "Mhb Kbb Pcc"),
  ("How it is made", "Jak to powstaje", "v", "Whb Wsb Wsb Pcc"),
  ("From the beginning", "Od początku", "v", "Thc Khb Kbb Kbb Pcc"),
  ("People behind the brand", "Ludzie marki", "v", "Zhb Zbb Zbb Pcc"),
  ("Manifesto", "Manifest", "m", "Thc Tbc Tbc Tcc"),
  ("Quiet story", "Cicha opowieść", "m", "Khb Kbb Kbb Pcc"),
  ("Recorded story", "Nagrana historia", "v", "Nhb Zbb Pcc"),
  ("Brand in three photos", "Marka w trzech zdjęciach", "-", "Shb Sbb Pcc"),
  ("Promise", "Obietnica", "v", "Zhc Kbb Tqc Pcc"),
  ("Tradition and today", "Tradycja i dziś", "v", "Khb Wbb Pcc"),
 ],
 "app_screen": [
  ("Screen recording", "Nagranie ekranu", "v", "Npb Tbc Pcc"),
  ("Three functions", "Trzy funkcje", "v", "Thc Nbb Nbb Nbb Pcc"),
  ("Screenshots", "Zrzuty ekranu", "-", "Spb Sbb Sbb Pcc"),
  ("One function", "Jedna funkcja", "v", "Zhc Nbb Pcc"),
  ("Before download", "Zanim pobierzesz", "v", "Thc Nsb Nsb Pcc"),
  ("Game trailer", "Zwiastun gry", "m", "Nhb Npb Nbb Tcc"),
  ("Screens with zoom", "Ekrany z zoomem", "m", "Zpb Zbb Zbb Pcc"),
  ("Problem and app", "Problem i aplikacja", "v", "Whc Nbb Pcc"),
  ("Free trial", "Darmowy okres próbny", "v", "Npb Trc Pcc"),
  ("Website tour", "Spacer po stronie", "v", "Npb Nbb Tcc"),
  ("User opinion", "Opinia użytkownika", "m", "Npb Tqc Pcc"),
  ("What is new in the update", "Co nowego w aktualizacji", "v", "Thc Nbb Nbb Tcc"),
 ],
 "announcement": [
  ("Announcement", "Ogłoszenie", "-", "Thc Sbb Tcc"),
  ("We are hiring", "Szukamy ludzi", "v", "Zhb Kbb Tbc Tcc"),
  ("Team speaks", "Zespół mówi", "v", "Mhb Zbb Tcc"),
  ("Important change", "Ważna zmiana", "-", "Thc Tbc Tcc"),
  ("New opening hours", "Nowe godziny otwarcia", "-", "Spb Tbc"),
  ("Job offer on cards", "Oferta pracy na planszach", "m", "Thc Tbc Tbc Tcc"),
  ("Why work with us", "Dlaczego warto u nas pracować", "v", "Zhb Zbb Zbb Zbb Tcc"),
  ("Recorded announcement", "Nagrane ogłoszenie", "v", "Nhb Tcc"),
  ("We are moving", "Przenosimy się", "m", "Zhb Tdc Tcc"),
  ("Thank you", "Podziękowanie", "m", "Zhc Tqc"),
  ("Recruitment in video", "Rekrutacja w wideo", "v", "Whb Wbb Tbc Tcc"),
  ("Short notice", "Krótki komunikat", "-", "Thc"),
 ],
}
MOVING = set("ZKWMNE")


def main() -> None:
    out = ROOT / "data" / "presets"
    total = 0
    for category, rows in PRESETS.items():
        assert len(rows) == 12, (category, len(rows))
        for n, (en, pl, sound, seq) in enumerate(rows, 1):
            tokens = seq.split()
            scenes = [{"block": BLOCK[t[1]], "layout": LAYOUT[t[2]], "kind": KIND[t[0]]} for t in tokens]
            ad_type = "video" if sound != "-" or any(t[0] in MOVING for t in tokens) else "static"
            preset_id = f"{category}_{n:02d}"
            data = {"format": 1, "id": preset_id, "name": {"en": en, "pl": pl}, "category": category, "ad_type": ad_type,
                    "scenes": scenes, "transition": "cut", "sound": SOUND[sound],
                    "cards": presets.cards_for(SOUND[sound], scenes, ad_type)}
            problems = presets.validate(presets.Preset.model_validate(data))
            assert not problems, (preset_id, problems)
            (out / preset_id).mkdir(parents=True, exist_ok=True)
            (out / preset_id / "preset.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            total += 1
    print(f"{total} presets in {len(PRESETS)} categories")


if __name__ == "__main__":
    main()
