# XBPM UDM (Universal Device Manager)

Dodatek do [XBPM](https://github.com/XCalibrum/abpm). Pokazuje urządzenia podłączone do serwera XBPM, AI proponuje
dla wybranego urządzenia operacje, a zatwierdzone dostają agenci jako serwer MCP. Komunikaty z urządzenia mogą też
uruchamiać procesy.

**Wymaga XBPM 0.4.4 lub nowszego.** Wyzwalacze potrzebują XBPM z formularzem dodatku w usługach wyzwalających (nowszego niż 0.5.4).

## Wymagania

XBPM z obsługą dodatków (w Ustawieniach jest zakładka **Dodatki**). Widoczne są urządzenia komputera, na którym
działa XBPM.

## Instalacja

1. W XBPM otwórz **Ustawienia → Dodatki** i kliknij **Zainstaluj UDM**. Bez Internetu pobierz gdzie indziej
   [xbpm-udm.zip](https://github.com/XCalibrum/xbpm-udm/releases/latest/download/xbpm-udm.zip) i użyj
   **Zainstaluj z pliku ZIP**.
2. W menu pojawi się **MCP → UDM**. Restart nie jest potrzebny.

Instaluje dodatek i zarządza urządzeniami tylko administrator serwera. W tej samej zakładce wybierasz model, który
generuje operacje.

## Praca

1. Otwórz **MCP → UDM**. Widać porty szeregowe, urządzenia USB, myszy, klawiatury i drukarki systemowe ze stanem online. Urządzenia
   sieciowe dodajesz po adresie albo znajdujesz skanem sieci lokalnej `/24`.
2. Otwórz urządzenie, opcjonalnie je opisz (model, firmware, potrzeby) i kliknij **Generuj operacje**.
3. Sprawdź, co trafi do urządzenia, zaznacz operacje i zapisz. UDM doda serwer MCP urządzenia.
4. W skillu dodaj serwer MCP urządzenia. Agenci z tym skillem dostają jego narzędzia. Inne
   osoby dostają dostęp, gdy udostępnisz im skill w zwykły sposób.
5. Operacje możesz przegenerować albo usunąć. Zanim coś zniknie, zobaczysz skille i agentów, których to dotyczy.

## Ramię robota i kamera

Gotowe operacje dla ramienia 4 osiowego (sprawdzone na symulatorze, ze wzorem **ACEBOTT QD022**) i dla kamery.
**Generuj operacje** daje je od razu, bez AI: wystarczy przejrzeć, zostawić zaznaczone i zapisać. Dla innych urządzeń
operacje nadal proponuje AI.

### Od razu, bez sprzętu

1. **MCP → UDM → Dodaj symulator ramienia**.
2. **Generuj operacje**, potem **Zapisz wybrane**.
3. Włącz **Zezwól na zapis do urządzenia**.
4. W sekcji **Kamera i kalibracja** kliknij **Kalibruj**. Dla każdego punktu: **Ustaw ramię i zrób zdjęcie**, klik na
   końcu chwytaka (czarny kwadrat), **Następny**. Na koniec **Oblicz i zapisz**.
5. Przy operacji **Przenieś klocek** kliknij trójkąt i uruchom na przykład `{"color": "red", "x": 130, "y": -5}`.
6. Dla agenta: w skillu dodaj serwer MCP symulatora i wpisz instrukcję, na przykład: „Do przenoszenia klocków używaj
   move_object. Położenie podawaj w mm: x do przodu od podstawy ramienia, y w lewo. Przed chwytaniem sprawdź
   find_objects, przy błędzie przerwij i zgłoś go”. Potem poproś agenta o przeniesienie czerwonego klocka.

### Co przygotować do prawdziwego ramienia ACEBOTT QD022

- **Nic nie trzeba wgrywać.** UDM steruje firmware producenta (przykład APP albo Web) przez Wi-Fi.
- **Zasilanie z ogniw 18650** (według producenta zasilacz 5 V tylko je ładuje). Ogniwa naładuj wcześniej.
- **Sieć.** Płytka tworzy własne Wi-Fi `Robot_Arm` (hasło `12345678`, adres `192.168.4.1`). Serwer XBPM musi być w tej
  sieci i nadal mieć Internet dla modelu AI, więc na przykład kabel do Internetu i Wi-Fi do ramienia. Druga droga to
  zmiana w szkicu producenta, żeby płytka łączyła się z domowym Wi-Fi (`WiFi.mode(WIFI_STA); WiFi.begin("sieć",
  "hasło");` zamiast `WiFi.softAP(...)`), a w UDM podajesz wtedy jej nowy adres.
- **Kamera** około 40 do 50 cm nad blatem, patrząca w dół, nieruchoma. W kadrze ma być cały obszar od 7 do 17 cm
  wokół podstawy. Może to być kamera USB w serwerze XBPM albo sieciowa (RTSP). Potrzebny jest
  [ffmpeg](https://ffmpeg.org).
- **Klocek**: kostka 2 do 3 cm w jednym mocnym kolorze (czerwony, zielony, niebieski, żółty), lekka. Blat matowy,
  jasny albo czarny, bez rzeczy w tych kolorach, światło równe.

Potem: **Dodaj sieciowe** z adresem `192.168.4.1` → **Generuj operacje** → **Zapisz wybrane** → zezwolenie na zapis →
w sekcji **Kamera i kalibracja** wybierz kamerę → **Kalibruj**.

**Ostrożnie przy pierwszym uruchomieniu.** Firmware producenta po włączeniu ustawia serwa skokowo. UDM przed każdym
ruchem dojeżdża płynnie do ostatniej znanej pozycji (płytka nie podaje swojej), więc po użyciu joysticka ramię
najpierw tam wróci. Trzymaj rękę przy wyłączniku i nie zostawiaj nic wysokiego w zasięgu.

### Założenia do sprawdzenia po złożeniu

Wzięte z przykładów producenta, do poprawienia w sekcji **Wymiary i wysokości**:

| Co | Przyjęte | Jak sprawdzić |
|---|---|---|
| oś barku nad blatem, ramię, przedramię z chwytakiem | 80, 70, 120 mm | linijką od osi do osi |
| serwo podstawy patrzące na wprost | 98° | ramię po **Pozycji spoczynkowej** ma patrzeć prosto |
| chwytak otwarty i zamknięty | 170° i 100° | zamknięty ma trzymać klocek, a serwo nie może buczeć z wysiłku |
| wysokość klocka, chwytania, przejazdu | 25, 15, 80 mm | dopasuj do klocka |
| zakres barku i łokcia | 20 do 160° i 10 do 170° | stałe w `acebott.py`, jeśli coś o coś ociera |
| budowa ramienia | serwa szeregowo, jak we wzorach producenta | gdy wysokość wyraźnie się nie zgadza |

Kalibracja kamery mierzy położenia tak, jak rozumie je ramię, więc niewielkie błędy długości w poziomie się w niej
znoszą. Błąd wysokości się nie znosi.

### Szkic XBPM (opcjonalnie)

Dla innego ramienia 4 osiowego na ESP32 albo gdy chcesz sterować po USB, z limitami kątów i płynnym ruchem w samej
płytce: w Arduino IDE zainstaluj płytki **esp32**, otwórz `firmware/xbpm_arm/xbpm_arm.ino`, popraw `config.h` (piny,
długości, zakresy), wybierz płytkę i port, wgraj. W UDM otwórz port szeregowy i kliknij **Generuj operacje**: płytka
odpowiada na `id`, więc dostaniesz gotowy zestaw. Komendy (115200): `id`, `config`, `state`,
`move base= shoulder= elbow= [speed=]`, `grip 0..100`, `open`, `close`, `home`, `stop`. Uwaga: szkic zastępuje
firmware producenta, a jego domyślne piny i wymiary są inne niż w QD022 (tam serwa na pinach 5, 16, 17, 18).

Symulator można też uruchomić osobno jak urządzenie w sieci: `python python/udm_addon/sim.py --http 8080` (udaje
płytkę producenta), `--tcp 4520` (udaje szkic XBPM), `--serial COM7` (port wirtualny).

### Jak działa i czego nie robi

- Model nie liczy pikseli ani kątów: kamera daje milimetry, ruch liczy UDM. Cel poza zasięgiem jest odrzucany przed
  pierwszym ruchem, a poziomo chwytak jedzie tylko na bezpiecznej wysokości.
- Ruch wymaga zezwolenia na zapis do ramienia. **Zatrzymaj** działa zawsze.
- Ramię nie czuje, czy trzyma klocek. **Przenieś klocek** sprawdza wynik kamerą.
- **Zdjęcie blatu** wysyła obraz do modelu AI, który o nie poprosił. UDM klatek nie zapisuje.
- Zdjęcie dla agenta działa z wykonawcami, którzy obsługują serwery MCP przez stdio (np. Claude CLI).

## Wyzwalacze: proces uruchamiany przez urządzenie

Na stronie urządzenia sekcja **Wyzwalacze** pokazuje, na co można nasłuchiwać (tylko do odczytu). **Sprawdź, czy są inne**
prosi AI o dalsze odczyty, a **Zaproponuj wyzwalacze** o gotowe propozycje, które po dodaniu wybierasz w usłudze.

1. W **Usługach wyzwalających** dodaj usługę i wybierz rodzaj **Urządzenie (UDM)**.
2. Wybierz urządzenie i to, na co nasłuchiwać. Dla odczytów i podłączenia ustaw, co ile sekund sprawdzać.
3. Opcjonalnie dodaj warunki albo zrób **Próbny nasłuch**: widać komunikaty i dokładnie to, co dostanie proces.
4. Podaj nazwę i nazwę zdarzenia i zapisz. Włączona usługa nasłuchuje.
5. W procesie wybierz start **Zdarzenie** o tej nazwie i zaprojektuj obsługę.

| Urządzenie | Źródła |
|---|---|
| port szeregowy | wiersze wysyłane przez urządzenie, zmiana stanu |
| sieć | zmiana stanu, wiersze TCP, ruch w kamerze (RTSP albo HTTP bez hasła) |
| mysz | przyciski i kółko |
| klawiatura, czytnik kodów lub kart | zeskanowany kod, pojedynczy klawisz |
| kamera USB | ruch |
| drukarka systemowa | zmiana stanu |
| każde | podłączenie i odłączenie |

- Gdy nasłuch albo operacja się nie uda, kliknij **Zapytaj AI, co zrobić**. AI wyjaśni przyczynę i poda kroki. Brakujący
  ffmpeg w Windows doinstaluje się z Internetu jednym kliknięciem (winget) i nasłuch ruszy sam. Bez Internetu i w innych
  systemach widać, co zainstalować. Sterowników i innych programów wskazanych przez AI UDM sam nie instaluje.
- Tu też AI nie pisze kodu: wyzwalacz to źródło, wzór wiersza, np. `T:{temp} H:{hum}`, i warunki.
- **Tylko w chwili spełnienia** daje jedno zdarzenie przy przekroczeniu progu, a **Najmniejszy odstęp** ogranicza
  częstość. Jeden wyzwalacz daje do 60 zdarzeń na minutę, reszta przepada.
- Nasłuch klawiszy jest wyłączony, dopóki administrator nie zezwoli na niego dla danego urządzenia. Nie zezwalaj dla
  klawiatury, na której ktoś pisze, bo hasła trafiłyby do dziennika zdarzeń.
- Ruch w kamerze wymaga programu [ffmpeg](https://ffmpeg.org) na serwerze XBPM. Klatki są porównywane w pamięci, nie są
  zapisywane ani wysyłane do AI.
- Mysz i klawisze działają w Windows, gdy XBPM działa w sesji użytkownika (nie jako usługa), oraz w Linuksie, gdy
  użytkownik XBPM jest w grupie `input`.
- Gdy wyzwalacz nasłuchuje portu szeregowego, port jest zajęty i operacje na nim nie działają do zatrzymania wyzwalacza.

## Co da się wykonać

AI nie pisze i nie uruchamia kodu. Operacja to dane dla jednego z gotowych wykonawców:

| Urządzenie | Operacje |
|---|---|
| port szeregowy | komenda z odpowiedzią, odczyt |
| sieć | żądanie HTTP, wymiana TCP, stan i kolejka drukarki IPP |
| drukarka systemowa | stan, kolejka, druk tekstu, anulowanie zadania |
| każde | informacje o urządzeniu (urządzenia USB mają tylko to) |

Zabezpieczenia:

- Operacje **sterowanie** i **krytyczna** są odrzucane, dopóki administrator nie zezwoli na zapis do urządzenia.
- Parametry mają typy i granice, nie mogą dodać drugiej komendy ani zmienić adresu.
- Urządzenie sieciowe musi mieć adres lokalny (prywatny). Przekierowania HTTP nie są śledzone.
- Poziom operacji proponuje AI. Przeczytaj komendę przed zatwierdzeniem, bo stała komenda dla portu albo TCP może
  coś zmienić, nawet gdy ma etykietę odczytu.

Sprawdzone testami automatycznymi, na udawanych urządzeniach sieciowych i na prawdziwej drukarce biurowej w Windows
(stan i kolejka). Urządzeń szeregowych, drukowania oraz Linuksa i macOS nie próbowano na sprzęcie.
Wyzwalacze sprawdzono na udawanym urządzeniu TCP i syntetycznym obrazie kamery, a w Windows nasłuch podłączono do
prawdziwej myszy. Prawdziwych kamer, czytników i urządzeń szeregowych nie próbowano.

Ramię i kamerę sprawdzono tylko na symulatorze (także udającym protokół płytki ACEBOTT po HTTP, napisanym na
podstawie kodu producenta) i na sztucznym obrazie. Szkic XBPM kompiluje się dla ESP32, ale nie był wgrywany. Prawdziwego
ramienia i kamery nie próbowano.

Licencja: [Apache 2.0](LICENSE).
