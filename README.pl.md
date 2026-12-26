# XBPM UDM (Universal Device Manager)

Dodatek do [XBPM](https://github.com/XCalibrum/abpm). Pokazuje urządzenia podłączone do serwera XBPM, AI proponuje
dla wybranego urządzenia operacje, a zatwierdzone dostają agenci jako serwer MCP.

**Wymaga XBPM 0.4.4 lub nowszego.**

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

1. Otwórz **MCP → UDM**. Widać porty szeregowe, urządzenia USB i drukarki systemowe ze stanem online. Urządzenia
   sieciowe dodajesz po adresie albo znajdujesz skanem sieci lokalnej `/24`.
2. Otwórz urządzenie, opcjonalnie je opisz (model, firmware, potrzeby) i kliknij **Generuj operacje**.
3. Sprawdź, co trafi do urządzenia, zaznacz operacje i zapisz. UDM doda serwer MCP urządzenia.
4. W karcie **Skille z dostępem** dodaj urządzenie do skilla. Agenci z tym skillem dostają jego narzędzia. Inne
   osoby dostają dostęp, gdy udostępnisz im skill w zwykły sposób.
5. Operacje możesz przegenerować albo usunąć. Zanim coś zniknie, zobaczysz skille i agentów, których to dotyczy.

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

Licencja: [Apache 2.0](LICENSE).
