# RB48 Glicko-2 – Analyse- & Modell-Backlog

Dieses Dokument sammelt statistische Experimente, Modell-Hypothesen und potenzielle Erweiterungen für die RB48 Glicko-2 Engine, die bewusst **erst bei einer größeren Datenbasis** (ab ca. $60\text{–}100+$ Spielen) sauber empirisch evaluiert werden sollen, um Overfitting auf kleine Stichproben zu vermeiden.

> **Referenz-Datenstand bei Anlage (07.12.2026):** $35$ Spiele über $21$ Spieltage ($47$ Spieler, `DEFAULT_SIGMA = 0.09`, $\sqrt{k}$-Team-Skalierung aktiv, Option A\* Rekalibrierung bei $15$ Spielen).

---

## 1. Pfadabhängigkeits- & Permutationsanalyse (`Glicko*` vs. `Option A*`)

- **Trigger / Mindest-Datenmenge:** $\ge 60\text{–}100$ Spiele (mindestens 15–20 Spieler mit $\ge 25$ Spielen).
- **Hintergrund:**  
  Ein erster 50-Permutationen-Test auf 35 Live-Spielen (07.12.2026) zeigte im *naiven* chronologischen Glicko-2 eine erhebliche Pfadabhängigkeit ($\mathrm{SD} = 34.1$ Pkt., durchschnittliche Spanne $154.1$ Pkt., maximaler Einzel-Bias $-124.6$ Pkt. bei Mo).  
  Die bestehende **Option A\* Rekalibrierung (15 Spiele)** fing bereits 80–95 % dieses Reihenfolge-Bias ab (z. B. Kevin: $-64.5 \to -3.5$ Pkt.; Mo: $-124.6 \to -19.8$ Pkt.). Im prequentialen Backtest der zweiten Saisonhälfte ($n = 17$) lag `Glicko*` ($\text{Brier} = 0.1945$, $\text{Log-Loss} = 0.6995$) leicht vor dem rein chronologischen Modell ($\text{Brier} = 0.1963$, $\text{Log-Loss} = 0.7032$).
- **Konkrete Prüffragen:**
  1. **Pfadrandomisierter Pass 1 für Option A\*:** Verbessert es die prequentiale Vorhersagegüte (Brier & Log-Loss), wenn der Start-Prior bei Spiel 15 nicht aus einem einzelnen chronologischen Pass 1, sondern aus dem Mittelwert von $K = 50$ zufälligen Permutationen (`Glicko*`) berechnet wird – während ab Spiel 16+ streng chronologisch weitergerechnet wird?
  2. **Zweite Prüfung bei 30 / 45 Spielen:** Bringt ein erneuter pfadrandomisierter Abgleich bei 30 oder 45 Spielen einen messbaren Vorteil bei Brier/Log-Loss, oder verwässert er echte zeitliche Form-Entwicklungen?
  3. **UI-Option:** Soll `Glicko*` als optionales Vergleichsmodell in der Modellanalyse angezeigt werden, um Spielern ihren aktuellen Reihenfolge-Bias transparent zu machen?

---

## 2. Langzeit-Kalibrierung der Volatilität (`DEFAULT_SIGMA = 0.09`)

- **Trigger / Mindest-Datenmenge:** $\ge 80\text{–}100$ Spiele (mindestens 1 volles Spieljahr).
- **Hintergrund:**  
  Am 07.12.2026 wurde `DEFAULT_SIGMA` von `0.03` auf `0.09` angehoben, damit langjährige Stammspieler nicht bei $\mathrm{RD} \approx 49$ ($+2.8$ Pkt./Sieg) einbetoniert werden, sondern bei einem agileren Gleichgewichts-Boden von $\mathrm{RD} \approx 78$ ($+6.9$ Pkt./Sieg) bleiben.
- **Konkrete Prüffragen:**
  - Parameter-Sweep im streng prequentialen Backtest für $\sigma_0 \in \{0.03, 0.06, 0.09, 0.12\}$: Welcher Wert minimiert Brier-Score und Log-Loss im eingeschwungenen Zustand (Spiele 40+)?
  - Bleibt die Populations-Streuung $\mathrm{Var}(z_{50})$ im Idealbereich nahe $1.00$?

---

## 3. Change-Point Detection / Adaptive Covariance Inflation (Rolling $z$-Score)

- **Trigger / Mindest-Datenmenge:** $\ge 100$ Spiele (Veteranen mit $\ge 40$ Spielen).
- **Hintergrund:**  
  Naive Miniserien-Booster (z. B. 6 Siege aus 8 Spielen über 4 Wochen) würden rein zufällig bei ~29 % aller perfekt kalibrierten Spieler pro Monat auslösen und das System destabilisieren. Falls Veteranen nach langen Phasen echte Leistungssprünge (z. B. Training, Verletzungsrückkehr) zeigen und `sigma = 0.09` noch zu langsam reagiert, ist ein statistisch signifikanter Change-Point-Trigger die saubere Alternative.
- **Konkrete Prüffragen:**
  - Test eines gleitenden Residuen-Fensters über die letzten $W = 10\text{–}12$ Spiele: Bei $|z_{\text{recent}}| > 2.0$ ($p < 0.05$) einmalige moderate $\mathrm{RD}$-Aufweitung (z. B. $+20\text{–}30$ RD-Punkte).
  - Verbessert das die Vorhersagequalität im Backtest oder führt es zu Oszillationen?

---

## 4. Überprüfung der $\sqrt{k}$-Team-Skalierung im Steady State

- **Trigger / Mindest-Datenmenge:** $\ge 60\text{–}80$ Spiele (sobald $\mathrm{RD}$-Werte und Rating-Abstände konvergiert sind).
- **Hintergrund:**  
  Die $\sqrt{k}$-Skalierung in der Gewinnwahrscheinlichkeits-Funktion hat die anfängliche Underconfidence (zu steile Kalibrierungskurve) deutlich reduziert. Da ein Teil der anfänglichen Steilheit auch aus noch nicht konvergierten Ratings resultieren kann, sollte der Skalierungsfaktor im eingeschwungenen Zustand überprüft werden.
- **Konkrete Prüffragen:**
  - Liegt die Trendlinie im Tab *Aggregierte Spieler-Kalibrierung* langfristig sauber auf der $45^\circ$-Diagonalen (Steigung $\approx 1.0$), oder ist ein leicht angepasster Exponent $k^{\alpha}$ (z. B. $\alpha \in [0.35, 0.50]$) optimal?

---

## 5. Burn-In- & Zeitfenster-Filter in der Spieler-Mikroanalyse

- **Trigger / Mindest-Datenmenge:** $\ge 60$ Spiele (Stammspieler mit $\ge 20\text{–}30$ Spielen).
- **Hintergrund:**  
  In der Spieler-Perspektive (`model_analysis`) mischen sich frühe Einstufungsspiele und aktuelle Form.
- **Konkrete Idee:**  
  Optionaler UI-Filter auf der Analyse-Seite: *„Alle Spiele“* vs. *„Erst ab Spiel 5 (ohne Einlaufphase)“* vs. *„Nur die letzten $N$ Spiele“*, um den aktuellen Bewertungszustand unabhängig von der frühen Historie zu prüfen.
