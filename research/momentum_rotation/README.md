# Momentum-Rotation Research (18.12.2026)

Reihenfolge (Pfade in den Skripten zeigen auf /tmp/bdata und /tmp/research, bei Bedarf anpassen):

1. `dl.sh` lädt stündliche Binance-Kerzen 2020–2026 (data.binance.vision).
2. `load.py` baut daraus `hourly.pkl`.
3. `bt.py` testet alle 38 Varianten (Training 06/2020–12/2023, Test 01/2024–11/2026).
4. `bt2.py` prüft Wochentag-Abhängigkeit, Jahreswerte und Test ohne PEPE/SOL.
5. `bt3.py` rechnet die 7-Tranchen-Version und die Nachbarparameter.
6. `bt4.py` Mischung mit Donchian, `bt5.py` Jahreswerte der Tranchen-Version.

Kosten: Taker 0,40 % + 0,05 % Slippage pro Seite, Maker 0,25 % + 0,05 %.
