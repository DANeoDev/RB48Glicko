# The RB48 Team-Based Glicko-2 Engine: Technical & Conceptual Documentation

> 🔄 **Dynamic Documentation Notice:** All values, formulas, and parameters in this document are automatically derived from the active system constants in [`scripts/glicko/glicko2.py`](../scripts/glicko/glicko2.py) and [`scripts/matches/match_entry.py`](../scripts/matches/match_entry.py).

## Table of Contents
1. [Introduction: Why Glicko-2 for Recreational Football?](#1-introduction-why-glicko-2-for-recreational-football)
2. [What Are the Numbers? (The Core Parameters)](#2-what-are-the-numbers-the-core-parameters)
   - [Rating (\(r\) / \(\mu\)): Expected Skill](#rating-r--mu-expected-skill)
   - [Rating Deviation (\(\text{RD}\) / \(\phi\)): Uncertainty](#rating-deviation-rd--phi-uncertainty)
   - [Volatility (\(\sigma\)): Erratic Performance vs. Consistency](#volatility-sigma-erratic-performance-vs-consistency)
   - [Conservative Rating (\(C\)): The Leaderboard Standard](#conservative-rating-c-the-leaderboard-standard)
3. [What Are the Numbers Good For?](#3-what-are-the-numbers-good-for)
4. [The RB48 Team Dilemma & The "Sieve" Philosophy](#4-the-rb48-team-dilemma--the-sieve-philosophy)
5. [How the Numbers Are Derived: Mathematical Architecture](#5-how-the-numbers-are-derived-mathematical-architecture)
   - [Scale Conversion (Standard to Glicko-2)](#step-0-scale-conversion)
   - [Step 1: Team Uncertainty & Quadratic Mean Pooling](#step-1-team-uncertainty--quadratic-mean-pooling)
   - [Step 2: Expected Win Probabilities, Team Scaling (\(\sqrt{k}\)) & Opponent Impact](#step-2-expected-win-probabilities--opponent-impact)
   - [Step 3: Bayesian Teammate Clarity Dampening (\(w_{\text{team}}\))](#step-3-bayesian-teammate-clarity-dampening-w_textteam)
   - [Step 4: Session (Same-Day) Batching](#step-4-session-same-day-batching)
   - [Step 5: Updating Volatility (\(\sigma\)) via the Illinois Method](#step-5-updating-volatility-sigma-via-the-illinois-method)
   - [Step 6: Final Rating & RD Update](#step-6-final-rating--rd-update)
   - [Step 7: Inactivity Decay](#step-7-inactivity-decay)
6. [Special Features of RB48](#6-special-features-of-rb48)
   - [Multi-Track Engine (TOTAL, BOX, HF)](#multi-track-engine-total-box-hf)
   - [Anonymous / Ignored Guest Players (\(\text{IGNORED\_RD} = 480\))](#anonymous--ignored-guest-players-ignored_rd--480)
   - [New Player Entry Certainty Calibration (5-Step Prior)](#new-player-entry-certainty-calibration-5-step-prior)
   - [Retrospective Prior Recalibration (Option A* Surgical Split)](#retrospective-prior-recalibration-option-a-surgical-split)
   - [Order Invariance Proof](#order-invariance-proof)
   - [Sliding-Window Form Ratings (Last X Games)](#sliding-window-form-ratings-last-x-games)
7. [Empirical Model Validation & Diagnostic Methodology](#7-empirical-model-validation--diagnostic-methodology)
   - [Classical Macro Calibration (Favourite Perspective, 50%?100%)](#classical-macro-calibration-favourite-perspective-50100)
   - [The Matchmaker Dilemma (Why 50/50 Matches Carry Zero Diagnostic Information in Macro Views)](#the-matchmaker-dilemma-why-5050-matches-carry-zero-diagnostic-information-in-macro-views)
   - [Player-Perspective Calibration & Standardized Residuals (Breaking Symmetry via "Heads")](#player-perspective-calibration--standardized-residuals-breaking-symmetry-via-heads)
   - [The Omission Test (Leave-One-Out ? Log-Loss)](#the-omission-test-leave-one-out--log-loss)
   - [Aggregated Population Calibration & Dispersion Analysis](#aggregated-population-calibration--dispersion-analysis)
8. [Glossary & Reference Formulas](#8-glossary--reference-formulas)

---

## 1. Introduction: Why Glicko-2 for Recreational Football?

In recreational sports, measuring individual skill is notoriously difficult:
- **Raw Win Rate is Deceptive:** Win Rate is a decent measure of a players success over time, but it loses crucial information about the games difficulty. Two players of similair strength might have different winrates due to different **perceived strength** which resulted in a bias in matchmaking. Glicko2 offers a more sophisticated measure of how successfull a player has been.
- **The Elo Problem:** The classical Elo system (used in chess) tracks a single number. If an established player stops playing for 9 months, Elo assumes their skill is frozen with 100% confidence. Furthermore, if a brand-new player wins their first game, Elo updates their rating with the exact same rigid step size as a veteran with 200 games.

To solve this, **Professor Mark Glickman** invented **Glicko** (1995) and **Glicko-2** (2001). Glicko treats a player's skill not as a fixed number, but as a **probability distribution** (a Bell curve).

The RB48 engine takes Glickman's mathematical foundation—originally designed for 1-on-1 games like chess—and expands it into a **full Bayesian team rating engine** specifically tailored for multi-player recreational football (5v5 / 6v6).

---

## 2. What Are the Numbers? (The Core Parameters)

Every player in the RB48 database has three fundamental numbers per track:

```
                  Player Skill Distribution
                            μ (Rating)
                               │
                       ┌───────┴───────┐
                      ╱        │        ╲
                     ╱         │         ╲
                    ╱          │          ╲
                   ╱           │           ╲
     ─────────────┴────────────┼────────────┴─────────────
                  ◄────────────┼────────────►
                      -2·RD          +2·RD
                     (95% Confidence Interval)
```

### Rating (\(r\) / \(\mu\)): Expected Skill
- **Default:** `1500`
- **What it represents:** The center of the player's skill distribution.


### Rating Deviation (\(\text{RD}\) / \(\phi\)): Uncertainty
- **Default:** `348` (uncalibrated newcomer) down to `~ 50.0 - 70.0` (established veteran).
- **What it represents:** The standard deviation (spread) of the skill curve.
- **Mathematical meaning:** There is a **95% probability** that the player's true skill lies within:
  $$\\left[ \text{Rating} - 2 \cdot \text{RD}, \quad \text{Rating} + 2 \cdot \text{RD} \\right]$$
  - A newcomer with \(r = 1500, \text{RD} = 348\) has a 95% confidence interval of \([804, 2196]\) (the system knows almost nothing).
  - A veteran with \(r = 1600, \text{RD} = 60\) has an interval of \([1480, 1720]\) (the system is confident).
- **Analogy:** The stiffness of the anchor. A high RD makes the player's rating responsive like a feather in a breeze. A low RD acts like a 10-ton ship anchor embedded in rock.

### Volatility (\(\sigma\)): Erratic Performance vs. Consistency
- **Default:** `0.09` (with \(\tau = 1\)).
- **What it represents:** How erratically a player's skill is expected to fluctuate over time.
- **Why it matters:** It acts as an **automatic circuit breaker**. If a veteran with \(\text{RD} = 60\) suddenly starts beating top-tier squads or losing to rookies, their volatility \(\sigma\) will spike. In Glicko-2, higher volatility **forces RD to expand**, allowing the player to quickly move to a new rating tier rather than being permanently trapped by a small RD.

### Conservative Rating (\(C\)): The Leaderboard Standard
- **Formula:**
  $$C = \text{Rating} - 3 \cdot \text{RD}$$
- **What it represents:** The statistical **99.7% lower bound** of the player's ability.
- **Why we use it for the Leaderboard:**
  If a new player joins, wins their first two games, and jumps to \(r = 1780\) with \(\text{RD} = 270\), their Conservative Rating is only:
  $$C = 1780 - 3(270) = 970$$
  They cannot claim the #1 spot on the leaderboard by being lucky. To climb the leaderboard, **you must prove consistency over time to shrink your RD**.

---

## 3. What Are the Numbers Good For?

| Application | How the numbers are used |
| :--- | :--- |
| **Match Outcome Prediction** | Using team ratings and opponent RD, the engine computes the exact win probability \(E \\in (0, 1)\). |
| **Combinatorial Matchmaker** | Evaluates all \(\binom{N}{N/2}\) combinations of available players to generate teams as close to a 50/50 win probability as possible, balanced by positions. |
| **Individual Skill Attribution** | Separates a player's genuine contribution from their teammates' quality over time. |
| **Fair Inactivity Management** | Automatically expands uncertainty (\(\text{RD}\) by `+0.218034` per date) when players miss games, without artificially altering their rating. |

---

## 4. The RB48 Team Dilemma & The "Sieve" Philosophy

A common misconception in team rating models is to break down a 6v6 match into 36 individual 1v1 duels:
> *"If player A is on Team 1 and player B is on Team 2, treat it as player A playing against player B."*

**This approach is fundamentally flawed in team sports.**
In football, an individual with a rating of 2000 playing with five complete beginners (rating 100) will lose against a balanced team of 1400s almost every single time. An individual 1v1 decomposition would falsely penalize the 2000 player as having lost 1v1 duels against 1400 players.

### The "Sieve" Philosophy:
1. **The Game is Played by Teams:** The contest is evaluated exclusively at the **team level** (Team A vs. Team B).
2. **Personal Information Emerges Over Time:** In any single match, the team outcome is a noisy signal of an individual's skill. But over 10, 20, or 50 games, players are reshuffled into different squads, playing with and against different teammates.
3. Like shaking gravel through a sieve, the shared team noise gradually falls away, leaving behind each player's true individual skill level.

---

## 5. How the Numbers Are Derived: Mathematical Architecture

Here is the exact step-by-step pipeline executed when a matchday session is processed:

```
 ┌────────────────────────┐       ┌────────────────────────┐
 │   Team A Composition   │       │   Team B Composition   │
 │   {r_i, RD_i, σ_i}     │       │   {r_j, RD_j, σ_j}     │
 └───────────┬────────────┘       └───────────┬────────────┘
             │                                │
             ▼                                ▼
 ┌────────────────────────┐       ┌────────────────────────┐
 │      Team A Rating     │       │      Team B Rating     │
 │  r_A = mean(r_i)       │       │  r_B = mean(r_j)       │
 │  RD_A = quad_mean(RD)  │       │  RD_B = quad_mean(RD)  │
 └───────────┬────────────┘       └───────────┬────────────┘
             │                                │
             └────────────────┬───────────────┘
                              │
                              ▼
 ┌─────────────────────────────────────────────────────────┐
 │               Expected Outcome Calculation              │
 │          E = expected_score(r_A, r_B, RD_B)             │
 └────────────────────────────┬────────────────────────────┘
                              │
                              ▼
 ┌─────────────────────────────────────────────────────────┐
 │       Teammate Clarity Dampening (Bayesian Weight)      │
 │          w_team = g(phi_teammates)                      │
 └────────────────────────────┬────────────────────────────┘
                              │
                              ▼
 ┌─────────────────────────────────────────────────────────┐
 │               Session Batch Accumulation                │
 │       Precision = Σ w_m · g_opp² · E · (1 - E)          │
 │       Surprise  = Σ w_m · g_opp  · (score - E)          │
 └────────────────────────────┬────────────────────────────┘
                              │
                              ▼
 ┌─────────────────────────────────────────────────────────┐
 │           Illinois Secant Root Finding for σ'           │
 └────────────────────────────┬────────────────────────────┘
                              │
                              ▼
 ┌─────────────────────────────────────────────────────────┐
 │            Joint Rating & RD Update (New r, RD)         │
 └─────────────────────────────────────────────────────────┘
```

---

### Step 0: Scale Conversion
Glicko-2 converts traditional ratings into an internal scale (\(\mu, \phi\)) centered at \(0.0\) using the scaling constant:
$$c = \rac{400}{\\ln(10)} \pprox 173.7178$$

$$\mu = \rac{r - 1500}{173.7178}, \qquad \phi = \rac{\text{RD}}{173.7178}$$

---

### Step 1: Team Uncertainty & Quadratic Mean Pooling

For a team of \(N\) players, where \(M\) players are anonymous guests:
1. **Team Rating (\(r_{\text{team}}\)):** The simple arithmetic mean of the known active players:
   $$r_{\text{team}} = \rac{1}{K} \\sum_{i=1}^K r_i$$
2. **Team Uncertainty (\(\text{RD}_{\text{team}}\)):** Calculated via **quadratic mean (root-mean-square) pooling**:
   $$\text{RD}_{\text{team}} = \\sqrt{\rac{\\sum_{i=1}^K \text{RD}_i^2 + M \cdot 480^2}{N}}$$

#### Why Quadratic Mean?
In probability theory, independent variances add linearly (\(\text{Var}_{\text{sum}} = \\sum \sigma_i^2\)). If you have five seasoned veterans with \(\text{RD} = 60\) and one wild newcomer with \(\text{RD} = 348\):
- Arithmetic mean: \(\rac{5 \times 60 + 348}{6} = 108.0\)
- Quadratic mean: \(\\sqrt{\rac{5 \times 60^2 + 348^2}{6}} = 152.3\)

The quadratic mean correctly reflects that **a single unknown wildcard makes the entire team's performance significantly more volatile and harder to predict**.

---

### Step 2: Expected Win Probabilities, Team Scaling (\(\sqrt{k}\)) & Opponent Impact

Glicko defines an impact function \(g(\phi)\) that shrinks the weight of an outcome if the opponent's skill is uncertain:
$$g(\phi_{	ext{opp}}) = rac{1}{\sqrt{1 + rac{3 \phi_{	ext{opp}}^2}{\pi^2}}}$$

In 1v1 duels, the win probability is governed solely by the skill difference. In multi-player team sports (such as 5v5 recreational soccer played to 10 goals), however, match outcomes represent the collective accumulation of dozens of micro-duels. Following the principles of paired-comparison team models (such as Microsoft TrueSkill), the team's expected win probability scales with the square root of team size \(\sqrt{k}\):

$$E = rac{1}{1 + \exp\left( -\sqrt{k} \cdot g(\phi_{	ext{opp}}) \cdot (\mu_{	ext{own}} - \mu_{	ext{opp}}) ight)}$$

- **Why \(\sqrt{k}\) team scaling?** If Team A has a mean rating advantage of \(+60\) points in a 5v5 match, the total collective advantage across all 5 players is \(+300\) points. While a 1v1 chess formula sees only \(+60\) points and outputs a timid \(\sim 56\%\) win chance, on a small-sided football pitch with 10 goals the superior team prevails substantially more often (\(pprox 70\%\)). Multiplying by \(\sqrt{k} pprox 2.24\) eliminates link-function underconfidence.
- If the opponent team has \(	ext{RD} 	o 0\), \(g(\phi) 	o 1.0\), and the win curve has full steepness.
- If the opponent team is highly uncalibrated (\(	ext{RD} 	o \infty\)), \(g(\phi) 	o 0\), and \(E 	o 0.50\) (the match approaches a coin toss in information content).

---

### Step 3: Bayesian Teammate Clarity & Team Dilution (\(w_{\text{match}} = \rac{1}{\\sqrt{N}} \cdot w_{\text{team}}\))

A central innovation of the RB48 model is **decoupling personal RD from team RD** while accounting for team size dilution.

In older, naive implementations, an individual's rating update used a combined virtual RD:
$$\text{virtual\_RD} = \\sqrt{\rac{\text{RD}_{\text{player}}^2 + \text{RD}_{\text{team}}^2}{2}}$$
This had a disastrous flaw: if an established veteran with \(\text{RD} = 60\) played on a team with five rookies (\(\text{RD} = 348\)), the veteran's virtual RD was inflated to \(\pprox 250\), causing their rating to swing wildly by 60–80 points from a single casual match!

#### The Bayesian Teammate Clarity & Central Limit Dilution:
1. **Teammate Clarity (\(w_{\text{team}}\)):** We calculate the root-mean-square RD of the player's **teammates**:
   $$\text{RD}_{\text{teammates}} = \\sqrt{\rac{\\sum_{j \neq i} \text{RD}_j^2 + M \cdot 480^2}{N - 1}}$$
   We then apply Glicko's native information clarity function:
   $$w_{\text{team}} = g(\phi_{\text{teammates}}) = \rac{1}{\\sqrt{1 + \rac{3 \phi_{\text{teammates}}^2}{\pi^2}}}$$
2. **Team Dilution (\(\rac{1}{\\sqrt{N}}\)):**
   Under the Central Limit Theorem, the signal-to-noise ratio of an individual's contribution within a team of \(N\) players scales with \(\rac{1}{\\sqrt{N}}\).
   - **1v1 Singles (\(N=1\)):** \(1/\\sqrt{1} = 1.0\) (100% full duel credit)
   - **5v5 Soccerbox (\(N=5\)):** \(1/\\sqrt{5} \pprox 0.447\) (44.7% credit)
   - **6v6 Half-Pitch (\(N=6\)):** \(1/\\sqrt{6} \pprox 0.408\) (40.8% credit)
   - **9v9 Large Match (\(N=9\)):** \(1/\\sqrt{9} \pprox 0.333\) (33.3% credit)

The composite match weighting factor is:
$$w_{\text{match}} = \rac{1}{\\sqrt{N}} \cdot w_{\text{team}}$$

---

### Step 4: Session (Same-Day) Batching

In RB48, players typically play 2 (sometimes 3) games in a single evening session.

#### The Problem with Match-by-Match Sequential Updating:
If Game 1 is processed immediately before Game 2:
1. **Order Dependence:** A player winning Game 1 and losing Game 2 gets a different rating than if they lost Game 1 and won Game 2!
2. **Cold-Start Tracksetter Bias:** For new players, Game 1 caused a massive shift from 1500 to 1690. When Game 2 began, the model falsely believed the player was an established 1690 player, distorting the expectations for Game 2.

#### The Session Batching Formula:
All matches played on the same calendar date are batched into a single rating period. For each match \(m \\in \text{Session}\), we compute:
$$\text{match\_precision}_m = g(\phi_{\text{opp}, m})^2 \cdot E_m \cdot (1 - E_m)$$
$$\text{match\_difference}_m = g(\phi_{\text{opp}, m}) \cdot (s_m - E_m)$$

We accumulate effective precision and surprise across all games of the evening, weighted by teammate clarity and team dilution:
$$I = \text{total\_effective\_precision} = \\sum_{m} \rac{1}{\\sqrt{N_m}} \cdot w_{\text{team}, m} \cdot \text{match\_precision}_m$$
$$\\Delta = \text{total\_effective\_difference} = \\sum_{m} \rac{1}{\\sqrt{N_m}} \cdot w_{\text{team}, m} \cdot \text{match\_difference}_m$$

The estimated session variance is \(v = \rac{1}{I}\), and the normalized performance difference is \(\rac{\\Delta}{I}\).

---

### Step 5: Updating Volatility (\(\sigma\)) via the Illinois Method

Glicko-2 updates volatility \(\sigma\) by finding the root of an objective function \(f(x)\):
$$f(x) = \rac{e^x (\\Delta^2 / I^2 - \phi^2 - v - e^x)}{2 (\phi^2 + v + e^x)^2} - \rac{x - \\ln(\sigma^2)}{\tau^2}$$
where \(\tau = 1\) governs the system volatility limit.

The engine solves \(f(x) = 0\) using the **Illinois algorithm** (an improved false-position root-finding technique with bracket halving) down to a convergence tolerance of \(\epsilon = 1e-06\). The new volatility is:
$$\sigma' = e^{A / 2}$$

---

### Step 6: Final Rating & RD Update

1. **Pre-Rating Uncertainty Expansion:**
   $$\phi^* = \\sqrt{\phi^2 + (\sigma')^2}$$
2. **Posterior Uncertainty Update:**
   $$\phi' = \rac{1}{\\sqrt{\rac{1}{(\phi^*)^2} + I}}$$
3. **Posterior Skill Mean Update:**
   $$\mu' = \mu + (\phi')^2 \cdot \\Delta$$
4. **Scale Conversion Back to Traditional Scale:**
   $$r' = \mu' \cdot 173.7178 + 1500$$
   $$\text{RD}' = \phi' \cdot 173.7178$$

---

### Step 7: Inactivity Decay

When a player does not participate on a matchday date, their skill uncertainty naturally increases (their form becomes less certain).
The RB48 engine applies an **inactivity RD tick once per matchday date**:
$$\text{RD}_{\text{new}} = \text{RD}_{\text{old}} + 0.2180339$$
Over months of absence, an inactive player's RD slowly creeps upward back toward `348`, reflecting growing uncertainty without arbitrarily lowering their rating.

---

## 6. Special Features of RB48

### Multi-Track Engine (TOTAL, BOX, HF)
Recreational football dynamics change radically depending on the pitch:
- **`BOX` (Indoor enclosed pitch):** Small-sided (4v4 / 5v5), high goal count, rapid wall rebounds, favours quick footwork and high-tempo endurance.
- **`HF` (Half-pitch outdoor):** 6v6 / 7v7, larger spatial tactics, crossing, longer sprints, off-ball positioning.
- **`TOTAL`:** The unified multi-format composite skill rating.

The engine maintains three independent rating triples \((r, \text{RD}, \sigma)\) for each player. Matches played on a `box` pitch update both `BOX` and `TOTAL`, while `hf` fixtures update `HF` and `TOTAL`.

---

### Anonymous / Ignored Guest Players (\(\text{IGNORED\_RD} = 480\))
Often, recreational groups invite a guest or substitute player who is not registered in the league.
- In RB48, external players are assigned:
  $$\text{IGNORED\_RD} = 480$$
- **Why 480?**
  In Glicko's scaled units, \(\phi = 480 / 173.7178 \pprox 2.763\).
  The clarity factor for an external player is:
  $$g(2.763) = \rac{1}{\\sqrt{1 + \rac{3(2.763^2)}{\pi^2}}} \pprox 0.55$$
  This ensures that guest players absorb noise and widen team variance without artificially inflating or collapsing the ratings of permanent league members.

---

### New Player Entry Certainty Calibration (5-Step Prior)
When onboarding a newcomer, the match organizer is prompted with:
> *"How certain are you about the strength of this player?"*

| Level | Initial RD | 95% Confidence Interval | Typical Single-Game Delta | Practical Usage |
| :--- | :---: | :---: | :---: | :--- |
| **Uncertain (standard — 350 RD)** | **`348`** | ± 700 pts | ± 80 to ± 180 pts | Complete unknown; never seen them play. |
| **Somewhat uncertain (250 RD)** | **`250`** | ± 500 pts | ± 45 to ± 90 pts | Heard about them, or seen 1 casual match. |
| **Moderately certain (180 RD)** | **`180`** | ± 360 pts | ± 25 to ± 50 pts | Played with them a few times before. |
| **Very certain (120 RD)** | **`120`** | ± 240 pts | ± 15 to ± 30 pts | Known player with established baseline. |
| **Extremely certain (80 RD)** | **`80`** | ± 160 pts | ± 8 to ± 15 pts | Fully verified veteran entering a new track. |

This transforms new player creation from an arbitrary default into a **true Bayesian prior**.

---

### Retrospective Prior Recalibration (Option A* Surgical Split)
In multi-player team sports, uncalibrated newcomers entering at default values ($r = 1500, \\mathrm{RD} = 348$) cause **Newcomer Bleed**:
1. Their high RD inflates the pooled team RD, which depresses teammate update clarity $w_{\\mathrm{team}}$ and penalizes established teammates.
2. Opponents face an inaccurately evaluated squad.

To eliminate Newcomer Bleed while preventing double-counting of initial games, the RB48 engine executes a **Two-Pass Retrospective Prior Recalibration**:
- **Dual-Criterion Threshold ($T$):**
  - Active players: $T = 15$ games.
  - Historical players inactive for $> 365$ days: $T = \max(1, K)$ (calibrated at their career match count $K$).
- **Pass 1 (Discovery):** Simulates chronological history from initial priors, recording each player's emergent latent skill $(r_T, \\mathrm{RD}_T, \sigma_T)$ at their exact $T$-th match.
- **Pass 2 (Option A* Surgical Split):** Re-runs chronological history with calibrated priors loaded from match 1. For each calibrated player:
  - Games $1 \dots T$: Frozen at the calibrated prior (preventing double counting while protecting teammates from newcomer inflation).
  - Transition sessions: Matches up to $T$ are anchored; only matches strictly $> T$ update dynamically.
  - Games $> T$: Normal dynamic updates.
  - Provisional players ($< 15$ games): Update dynamically from default priors and carry the provisional indicator (⏳).

---

### Order Invariance Proof
Because session updates compute total precision \(I = \\sum w_m I_m\) and total difference \(\\Delta = \\sum w_m \\Delta_m\) by summing over games, addition is commutative:
$$I_1 + I_2 = I_2 + I_1 \qquad \text{and} \qquad \\Delta_1 + \\Delta_2 = \\Delta_2 + \\Delta_1$$

Swapping the chronological order of two matches on the same date produces the **identical final rating and RD down to 9 decimal places**.

---

### Sliding-Window Form Ratings (Last X Games)
While the primary leaderboard reflects a player's full career trajectory, the `/stats` page also provides a **Last $X$ Games** sliding-window selector (`All`, `Last 25`, `Last 15` for Glicko-2 users; `Last 15` [default], `Last 10`, `Last 25`, `Last 50`, `All` for non-Glicko statistics) to capture **current form** independently per pitch track (`TOTAL`, `BOX`, `HF`).

For a player with career match history $H$ in a given track and selected window $X \in \{15, 25\}$:
1. **Window Selection:** Only the player's most recent chronological matches $H_{-X:}$ up to a cumulative weight of $X$ effective games are retained (standard matches count as $1.0$, tournament matches count as $0.5$).
2. **Soft-Reset Entry Prior ($\alpha = 0.67$):** Let $(r_{\mathrm{entry}}, \mathrm{RD}_{\mathrm{entry}}, \sigma_{\mathrm{entry}})$ denote the player's stored historical rating snapshot at the start of the window. If $|H| > X$ (matches outside the window are "forgotten"), the starting prior is pulled $67\%$ toward the neutral baseline $(1500, 348)$:

$$
r_{\mathrm{start}} = 1500 + (1 - \alpha)(r_{\mathrm{entry}} - 1500)
$$

$$
\mathrm{RD}_{\mathrm{start}} = \min\!\left(348,\; \mathrm{RD}_{\mathrm{entry}} + \alpha(348 - \mathrm{RD}_{\mathrm{entry}})\right)
$$

   with $\alpha = 0.67$ and $\sigma_{\mathrm{start}} = \sigma_{\mathrm{entry}}$. If $|H| \le X$, no matches are forgotten and the player starts directly from their actual entry snapshot.
3. **Anchored Replay:** The $X$ matches in $H_{-X:}$ are re-simulated chronologically in same-day session batches using the player's evolving form rating while teammates and opponents retain their recorded historical `match_ratings` snapshots for each match. This avoids full-ecosystem re-simulation ($O(N_{\mathrm{players}} \times X)$) while accurately measuring how the player performed relative to the actual opposition strength in those recent games.
4. **Default Ranking by E-Rating ($r$) in Form Windows:** While the full-career (`All`) leaderboard sorts by Conservative Rating ($C = r - 3\,\mathrm{RD}$) to prevent low-sample players from topping the table, sliding-window views (`Last 25`, `Last 15`) sort by **E-Rating ($r$)** by default. In short windows, strong unexpected win streaks increase volatility ($\sigma$) and thus temporarily inflate $\mathrm{RD}$ via $\phi^* = \sqrt{\phi^2 + \sigma'^2}$; sorting by $C$ would therefore penalize players in top form, whereas the minimum-games filter already guards against tiny sample sizes.
5. **Privacy & Deltas:** Career interval deltas ($\Delta$) are hidden while a sliding window is active, and players with Glicko-2 opt-out or non-Glicko permissions never receive window rating values.

---

## 7. Empirical Model Validation & Diagnostic Methodology

Evaluating whether skill ratings reflect real player capability in team sports requires rigorous statistical validation. However, evaluating probabilistic team models presents a fundamental symmetry challenge: the **Matchmaker's Paradox**.

This section outlines the diagnostic building blocks implemented in RB48 to evaluate model accuracy, detect individual rating discrepancies, and measure population calibration.

> [!NOTE]
> For the complete formal proofs, asymptotic normality derivations, and game-theoretic analysis, see the working paper: [`paper/PAPER_DRAFT.md`](../paper/PAPER_DRAFT.md).

---

### Building Block 1: Classical Macro Calibration ($[0.5, 1.0]$)
In standard model analysis, every match is oriented toward the **predicted favourite**:
- Matches are grouped into quantile probability bins (e.g. 50%–55%, 55%–60%, etc.).
- The average predicted probability $\bar{P}_k$ is compared against the observed win rate $\bar{y}_k$.
- **Key Metrics:**
  - **Expected Calibration Error (ECE):** $\mathrm{ECE} = \sum_{k=1}^{K} \frac{n_k}{N} \left| \bar{P}_k - \bar{y}_k \right|$
  - **Brier Score:** $\mathrm{Brier} = \frac{1}{N} \sum (P_i - y_i)^2$
  - **Log-Loss:** $\mathrm{LogLoss} = -\frac{1}{N} \sum \left[ y_i \ln(P_i) + (1 - y_i) \ln(1 - P_i) \right]$

---

### Building Block 2: The Matchmaker Dilemma
While macro calibration evaluates unbalanced games, it suffers from a structural paradox in balanced fixtures:
1. **Arbitrary Labels:** In an exact 50:50 game, assigning "Team A" or "Team B" as the favourite is an arbitrary coin toss.
2. **Zero Invalidation Potential:** A 50% forecast yields identical Brier score ($0.25$) and Log-Loss ($-\ln(0.50) \approx 0.6931$) whether Team A wins or loses. Single-game outcomes cannot challenge the forecast.
3. **Information Starvation:** The matchmaker's ultimate goal is to create **balanced 50:50 games**. Yet these exact games—which yield the highest Bayesian update gradient in Glicko-2—carry zero diagnostic value in favourite-oriented macro calibration.

---

### Building Block 3: Player-Perspective Residual Tracking ("Heads" Anchor)
To break symmetry and make 50:50 games falsifiable, the engine re-anchors match outcomes to individual player reference frames:
- **Perspective Anchor:** For each match played by player $X$, "Heads" is defined as Team $X$.
- **Standardized Cumulative Residual ($z_X$):**
  $$R_X = \sum_{i=1}^{N_X} (s_{X,i} - E_{X,i}), \qquad z_X = \frac{R_X}{\sqrt{\sum_{i=1}^{N_X} E_{X,i}(1 - E_{X,i})}}$$
  Under the null hypothesis that $X$'s rating is accurate, $z_X \sim \mathcal{N}(0, 1)$. Values $|z_X| > 1.96$ indicate statistically significant deviation ($p < 0.05$).

---

### Building Block 4: The Adaptive 50/50 Equilibrium Zone (\(\delta(N_i) \sim 1/\sqrt{N_i}\))
In practice, global $z$-scores correlate strongly with rating ($r pprox 0.99$) due to **rating ascent lag** (players climbing from default priors leave positive residuals in their wake).

Isolating the **50/50 Equilibrium Band** removes rating ascent slope and tail compression distortions, measuring pure player influence in competitively balanced games.

To resolve the bias-variance tradeoff across varying player attendance, RB48 employs an **Adaptive Equilibrium Window** that narrows non-linearly according to the central limit theorem standard error scaling (\(\mathrm{SE} \sim 1/\sqrt{N}\)):

$$\delta(N_i) = \max\left(0.005, \, \min\left(0.050, \, rac{0.10}{\sqrt{N_i}}ight)ight)$$

$$[0.50 - \delta(N_i), \, 0.50 + \delta(N_i)]$$

- **Small samples (\(N \le 4\) games):** Wide band \(\pm 5.0\%\) (\([45.0\%, 55.0\%]\)) to gather initial balanced trials.
- **Moderate samples (\(N = 25\) games):** Core band \(\pm 2.0\%\) (\([48.0\%, 52.0\%]\)).
- **Large longitudinal samples (\(N \ge 400\) games):** Ultra-tight coin-toss band \(\pm 0.5\%\) (\([49.5\%, 50.5\%]\)).
- The quadratic requirement (\(N \propto 1/\delta^2\)) ensures the band only contracts when sufficient statistical power exists to distinguish true equilibrium drift from binomial noise.

---

### Building Block 5: The Counterfactual Omission Test (Leave-One-Out)
Measures whether incorporating player $X$'s rating improves overall predictive accuracy compared to an unrated replacement:
$$\Delta \mathrm{LogLoss}_X = \mathrm{LogLoss}_{\mathrm{with\ } X} - \mathrm{LogLoss}_{\mathrm{without\ } X}$$
- $\Delta \mathrm{LogLoss}_X < 0$: Player $X$'s rating sharpens predictions (informative signal).
- $\Delta \mathrm{LogLoss}_X > 0$: Player $X$'s rating degrades predictions (miscalibrated noise).

---

### Building Block 6: Aggregated Population Calibration & Dispersion Test
By pooling player-anchored forecasts across all qualified players ($\ge 5$ games), the engine constructs a full $[0.0, 1.0]$ calibration curve:
- **Full Domain:** Evaluates performance both when playing as underdogs ($< 50\%$) and favourites ($> 50\%$).
- **Dispersion Test ($\mathrm{Var}(z) \approx 1.00$):**
  - $\mathrm{Var}(z) \gg 1.0$: Ratings are rigid or lag behind true performance drift.
  - $\mathrm{Var}(z) \ll 1.0$: Ratings overreact or suffer from excessive volatility.
  - $\mathrm{Var}(z) \approx 1.0$: Empirical residual variance matches theoretical binomial noise, confirming optimal population calibration.

---

## 8. Glossary & Reference Formulas

| Term | Symbol | Meaning / Current Active Value |
| :--- | :---: | :--- |
| **Rating** | \(r, \mu\) | Center of estimated skill distribution (default `1500`). |
| **Rating Deviation** | \(\text{RD}, \phi\) | Uncertainty / standard deviation of skill distribution (default `348`). |
| **Volatility** | \(\sigma\) | Consistency parameter measuring degree of erratic performance (default `0.09`). |
| **Conservative Rating** | \(C\) | \(r - 3\text{RD}\). Lower bound for leaderboard ranking. |
| **Scaling Constant** | \(c\) | `173.7178`. Converts between 1500-scale and Glicko-2 \(\mu\)-scale. |
| **Opponent Impact** | \(g(\phi)\) | \(\left(1 + \frac{3\phi^2}{\pi^2}\right)^{-1/2}\). Dampens weight of uncertain opponents. |
| **Teammate Clarity** | \(w_{\text{team}}\) | \(g(\phi_{\text{teammates}})\). Dampens weight when playing with uncalibrated teammates. |
| **System Constant** | \(\tau\) | `1`. Constrains volatility changes over time. |
| **Inactivity Tick** | — | `+0.2180339` RD per missed matchday date. |
| **Guest RD** | \(\text{IGNORED\_RD}\) | `480`. Assigned to unregistered external players. |
| **Calibration Threshold** | \(T\) | `15` matches (dual-criterion with `365` days retirement). |
