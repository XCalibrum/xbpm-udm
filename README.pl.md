# XBPM UDM (Universal Device Manager)

Dodatek do [XBPM](https://github.com/XCalibrum/abpm). Pokazuje urządzenia podłączone do serwera XBPM, AI proponuje
dla wybranego urządzenia operacje, a zatwierdzone dostają agenci jako serwer MCP. Komunikaty z urządzenia mogą też
uruchamiać procesy.

**Wymaga XBPM 0.4.4 lub nowszego.** Wyzwalacze potrzebują wersji ze zdarzeniami z dodatków, inaczej ich karta o tym mówi.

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
4. W karcie **Skille z dostępem** dodaj urządzenie do skilla. Agenci z tym skillem dostają jego narzędzia. Inne
   osoby dostają dostęp, gdy udostępnisz im skill w zwykły sposób.
5. Operacje możesz przegenerować albo usunąć. Zanim coś zniknie, zobaczysz skille i agentów, których to dotyczy.

## Wyzwalacze: proces uruchamiany przez urządzenie

1. Otwórz urządzenie, w karcie **Wyzwalacze** wybierz źródło i kliknij **Nasłuchuj**. Użyj urządzenia: kliknij myszą,
   zeskanuj kod, porusz się przed kamerą. Każdy komunikat pojawia się w formacie, w jakim przyszedł.
2. Kliknij **Utwórz wyzwalacz** przy komunikacie albo opisz potrzebę i kliknij **Zaproponuj wyzwalacze**. AI korzysta z
   odebranych komunikatów. Widzisz, ile z nich pasuje i co dokładnie dostanie proces.
3. Zapisz. Wyzwalacz to zwykła usługa wyzwalająca XBPM (dziennik, start i stop, testowe zdarzenie), a komunikat jest
   już jej przykładem.
4. W procesie wybierz start **Zdarzenie** o tej nazwie i zaprojektuj obsługę.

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

Licencja: [Apache 2.0](LICENSE).
