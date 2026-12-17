"""
Script to generate or update docs/GLICKO2_TEAM_MODEL.md dynamically
from active codebase constants in scripts/glicko/glicko2.py and scripts/matches/match_entry.py.

Whenever constants (e.g. INACTIVITY_RD_TICK, IGNORED_RD, DEFAULT_RD) are updated,
running this script (or running tests) automatically updates the documentation.
"""

import sys
from pathlib import Path
import math
import re

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.glicko.glicko2 import (  # noqa: E402
    DEFAULT_EPSILON,
    DEFAULT_RATING,
    DEFAULT_RD,
    DEFAULT_SIGMA,
    DEFAULT_TAU,
    GLICKO2_SCALE,
    IGNORED_RD,
    INACTIVITY_RD_TICK,
)
from scripts.glicko.glicko2_calculator import (  # noqa: E402
    CALIBRATION_THRESHOLD,
    INACTIVITY_RETIREMENT_DAYS,
)
from scripts.matches.match_entry import (  # noqa: E402
    CERTAINTY_LEVELS,
)

DOCS_FILE = Path(__file__).resolve().parent.parent.parent / "docs" / "GLICKO2_TEAM_MODEL.md"
HTML_DOCS_FILE = Path(__file__).resolve().parent.parent.parent / "web" / "templates" / "model_docs_content.html"


def generate_markdown() -> str:
    """Generate the complete documentation markdown dynamically using live constants."""
    ignored_phi = IGNORED_RD / GLICKO2_SCALE
    ignored_impact = 1.0 / math.sqrt(1.0 + (3.0 * (ignored_phi ** 2)) / (math.pi ** 2))

    # Build certainty table dynamically
    certainty_rows = []
    descriptions = {
        "uncertain": ("± 700 pts", "± 80 to ± 180 pts", "Complete unknown; never seen them play."),
        "somewhat_uncertain": ("± 500 pts", "± 45 to ± 90 pts", "Heard about them, or seen 1 casual match."),
        "moderate": ("± 360 pts", "± 25 to ± 50 pts", "Played with them a few times before."),
        "high": ("± 240 pts", "± 15 to ± 30 pts", "Known player with established baseline."),
        "extremely_certain": ("± 160 pts", "± 8 to ± 15 pts", "Fully verified veteran entering a new track."),
    }

    for key, (rd_val, label) in CERTAINTY_LEVELS.items():
        conf_int, delta_str, usage = descriptions.get(
            key,
            (f"± {int(rd_val * 2)} pts", "Adaptive delta", "Custom calibration setting.")
        )
        certainty_rows.append(
            f"| **{label}** | **`{rd_val:g}`** | {conf_int} | {delta_str} | {usage} |"
        )
    certainty_table_md = "\n".join(certainty_rows)

    return f"""# The RB48 Team-Based Glicko-2 Engine: Technical & Conceptual Documentation

> 🔄 **Dynamic Documentation Notice:** All values, formulas, and parameters in this document are automatically derived from the active system constants in [`scripts/glicko/glicko2.py`](../scripts/glicko/glicko2.py) and [`scripts/matches/match_entry.py`](../scripts/matches/match_entry.py).

## Table of Contents
1. [Introduction: Why Glicko-2 for Recreational Football?](#1-introduction-why-glicko-2-for-recreational-football)
2. [What Are the Numbers? (The Core Parameters)](#2-what-are-the-numbers-the-core-parameters)
   - [Rating (\\(r\\) / \\(\\mu\\)): Expected Skill](#rating-r--mu-expected-skill)
   - [Rating Deviation (\\(\\text{{RD}}\\) / \\(\\phi\\)): Uncertainty](#rating-deviation-rd--phi-uncertainty)
   - [Volatility (\\(\\sigma\\)): Erratic Performance vs. Consistency](#volatility-sigma-erratic-performance-vs-consistency)
   - [Conservative Rating (\\(C\\)): The Leaderboard Standard](#conservative-rating-c-the-leaderboard-standard)
3. [What Are the Numbers Good For?](#3-what-are-the-numbers-good-for)
4. [The RB48 Team Dilemma & The "Sieve" Philosophy](#4-the-rb48-team-dilemma--the-sieve-philosophy)
5. [How the Numbers Are Derived: Mathematical Architecture](#5-how-the-numbers-are-derived-mathematical-architecture)
   - [Scale Conversion (Standard to Glicko-2)](#step-0-scale-conversion)
   - [Step 1: Team Uncertainty & Quadratic Mean Pooling](#step-1-team-uncertainty--quadratic-mean-pooling)
   - [Step 2: Expected Win Probabilities, Team Scaling (\(\sqrt{{k}}\)) & Opponent Impact](#step-2-expected-win-probabilities--opponent-impact)
   - [Step 3: Bayesian Teammate Clarity Dampening (\\(w_{{\\text{{team}}}}\\))](#step-3-bayesian-teammate-clarity-dampening-w_textteam)
   - [Step 4: Session (Same-Day) Batching](#step-4-session-same-day-batching)
   - [Step 5: Updating Volatility (\\(\\sigma\\)) via the Illinois Method](#step-5-updating-volatility-sigma-via-the-illinois-method)
   - [Step 6: Final Rating & RD Update](#step-6-final-rating--rd-update)
   - [Step 7: Inactivity Decay](#step-7-inactivity-decay)
6. [Special Features of RB48](#6-special-features-of-rb48)
   - [Multi-Track Engine (TOTAL, BOX, HF)](#multi-track-engine-total-box-hf)
   - [Anonymous / Ignored Guest Players (\\(\\text{{IGNORED\\_RD}} = {IGNORED_RD:g}\\))](#anonymous--ignored-guest-players-ignored_rd--{IGNORED_RD:g})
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

### Rating (\\(r\\) / \\(\\mu\\)): Expected Skill
- **Default:** `{DEFAULT_RATING:g}`
- **What it represents:** The center of the player's skill distribution.


### Rating Deviation (\\(\\text{{RD}}\\) / \\(\\phi\\)): Uncertainty
- **Default:** `{DEFAULT_RD:g}` (uncalibrated newcomer) down to `~ 50.0 - 70.0` (established veteran).
- **What it represents:** The standard deviation (spread) of the skill curve.
- **Mathematical meaning:** There is a **95% probability** that the player's true skill lies within:
  $$\\\\left[ \\text{{Rating}} - 2 \\cdot \\text{{RD}}, \\quad \\text{{Rating}} + 2 \\cdot \\text{{RD}} \\\\right]$$
  - A newcomer with \\(r = {DEFAULT_RATING:g}, \\text{{RD}} = {DEFAULT_RD:g}\\) has a 95% confidence interval of \\([{DEFAULT_RATING - 2 * DEFAULT_RD:.0f}, {DEFAULT_RATING + 2 * DEFAULT_RD:.0f}]\\) (the system knows almost nothing).
  - A veteran with \\(r = 1600, \\text{{RD}} = 60\\) has an interval of \\([1480, 1720]\\) (the system is confident).
- **Analogy:** The stiffness of the anchor. A high RD makes the player's rating responsive like a feather in a breeze. A low RD acts like a 10-ton ship anchor embedded in rock.

### Volatility (\\(\\sigma\\)): Erratic Performance vs. Consistency
- **Default:** `{DEFAULT_SIGMA:g}` (with \\(\\tau = {DEFAULT_TAU:g}\\)).
- **What it represents:** How erratically a player's skill is expected to fluctuate over time.
- **Why it matters:** It acts as an **automatic circuit breaker**. If a veteran with \\(\\text{{RD}} = 60\\) suddenly starts beating top-tier squads or losing to rookies, their volatility \\(\\sigma\\) will spike. In Glicko-2, higher volatility **forces RD to expand**, allowing the player to quickly move to a new rating tier rather than being permanently trapped by a small RD.

### Conservative Rating (\\(C\\)): The Leaderboard Standard
- **Formula:**
  $$C = \\text{{Rating}} - 3 \\cdot \\text{{RD}}$$
- **What it represents:** The statistical **99.7% lower bound** of the player's ability.
- **Why we use it for the Leaderboard:**
  If a new player joins, wins their first two games, and jumps to \\(r = 1780\\) with \\(\\text{{RD}} = 270\\), their Conservative Rating is only:
  $$C = 1780 - 3(270) = 970$$
  They cannot claim the #1 spot on the leaderboard by being lucky. To climb the leaderboard, **you must prove consistency over time to shrink your RD**.

---

## 3. What Are the Numbers Good For?

| Application | How the numbers are used |
| :--- | :--- |
| **Match Outcome Prediction** | Using team ratings and opponent RD, the engine computes the exact win probability \\(E \\\in (0, 1)\\). |
| **Combinatorial Matchmaker** | Evaluates all \\(\\binom{{N}}{{N/2}}\\) combinations of available players to generate teams as close to a 50/50 win probability as possible, balanced by positions. |
| **Individual Skill Attribution** | Separates a player's genuine contribution from their teammates' quality over time. |
| **Fair Inactivity Management** | Automatically expands uncertainty (\\(\\text{{RD}}\\) by `+{INACTIVITY_RD_TICK:g}` per date) when players miss games, without artificially altering their rating. |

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
 │   {{r_i, RD_i, σ_i}}     │       │   {{r_j, RD_j, σ_j}}     │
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
Glicko-2 converts traditional ratings into an internal scale (\\(\\mu, \\phi\\)) centered at \\(0.0\\) using the scaling constant:
$$c = \\\frac{{400}}{{\\\ln(10)}} \\\approx {GLICKO2_SCALE}$$

$$\\mu = \\\frac{{r - {DEFAULT_RATING:g}}}{{{GLICKO2_SCALE}}}, \\qquad \\phi = \\\frac{{\\text{{RD}}}}{{{GLICKO2_SCALE}}}$$

---

### Step 1: Team Uncertainty & Quadratic Mean Pooling

For a team of \\(N\\) players, where \\(M\\) players are anonymous guests:
1. **Team Rating (\\(r_{{\\text{{team}}}}\\)):** The simple arithmetic mean of the known active players:
   $$r_{{\\text{{team}}}} = \\\frac{{1}}{{K}} \\\sum_{{i=1}}^K r_i$$
2. **Team Uncertainty (\\(\\text{{RD}}_{{\\text{{team}}}}\\)):** Calculated via **quadratic mean (root-mean-square) pooling**:
   $$\\text{{RD}}_{{\\text{{team}}}} = \\\sqrt{{\\\frac{{\\\sum_{{i=1}}^K \\text{{RD}}_i^2 + M \\cdot {IGNORED_RD:g}^2}}{{N}}}}$$

#### Why Quadratic Mean?
In probability theory, independent variances add linearly (\\(\\text{{Var}}_{{\\text{{sum}}}} = \\\sum \\sigma_i^2\\)). If you have five seasoned veterans with \\(\\text{{RD}} = 60\\) and one wild newcomer with \\(\\text{{RD}} = {DEFAULT_RD:g}\\):
- Arithmetic mean: \\(\\\frac{{5 \\times 60 + {DEFAULT_RD:g}}}{{6}} = {(5 * 60 + DEFAULT_RD) / 6:.1f}\\)
- Quadratic mean: \\(\\\sqrt{{\\\frac{{5 \\times 60^2 + {DEFAULT_RD:g}^2}}{{6}}}} = {math.sqrt((5 * 3600 + DEFAULT_RD ** 2) / 6):.1f}\\)

The quadratic mean correctly reflects that **a single unknown wildcard makes the entire team's performance significantly more volatile and harder to predict**.

---

### Step 2: Expected Win Probabilities, Team Scaling (\(\sqrt{{k}}\)) & Opponent Impact

Glicko defines an impact function \(g(\phi)\) that shrinks the weight of an outcome if the opponent's skill is uncertain:
$$g(\phi_{{\text{{opp}}}}) = \frac{{1}}{{\sqrt{{1 + \frac{{3 \phi_{{\text{{opp}}}}^2}}{{\pi^2}}}}}}$$

In 1v1 duels, the win probability is governed solely by the skill difference. In multi-player team sports (such as 5v5 recreational soccer played to 10 goals), however, match outcomes represent the collective accumulation of dozens of micro-duels. Following the principles of paired-comparison team models (such as Microsoft TrueSkill), the team's expected win probability scales with the square root of team size \(\sqrt{{k}}\):

$$E = \frac{{1}}{{1 + \exp\left( -\sqrt{{k}} \cdot g(\phi_{{\text{{opp}}}}) \cdot (\mu_{{\text{{own}}}} - \mu_{{\text{{opp}}}}) \right)}}$$

- **Why \(\sqrt{{k}}\) team scaling?** If Team A has a mean rating advantage of \(+60\) points in a 5v5 match, the total collective advantage across all 5 players is \(+300\) points. While a 1v1 chess formula sees only \(+60\) points and outputs a timid \(\sim 56\%\) win chance, on a small-sided football pitch with 10 goals the superior team prevails substantially more often (\(\approx 70\%\)). Multiplying by \(\sqrt{{k}} \approx 2.24\) eliminates link-function underconfidence.
- If the opponent team has \(\text{{RD}} \to 0\), \(g(\phi) \to 1.0\), and the win curve has full steepness.
- If the opponent team is highly uncalibrated (\(\text{{RD}} \to \infty\)), \(g(\phi) \to 0\), and \(E \to 0.50\) (the match approaches a coin toss in information content).

---

### Step 3: Bayesian Teammate Clarity & Team Dilution (\\(w_{{\\text{{match}}}} = \\\frac{{1}}{{\\\sqrt{{N}}}} \\cdot w_{{\\text{{team}}}}\\))

A central innovation of the RB48 model is **decoupling personal RD from team RD** while accounting for team size dilution.

In older, naive implementations, an individual's rating update used a combined virtual RD:
$$\\text{{virtual\\_RD}} = \\\sqrt{{\\\frac{{\\text{{RD}}_{{\\text{{player}}}}^2 + \\text{{RD}}_{{\\text{{team}}}}^2}}{{2}}}}$$
This had a disastrous flaw: if an established veteran with \\(\\text{{RD}} = 60\\) played on a team with five rookies (\\(\\text{{RD}} = {DEFAULT_RD:g}\\)), the veteran's virtual RD was inflated to \\(\\\approx 250\\), causing their rating to swing wildly by 60–80 points from a single casual match!

#### The Bayesian Teammate Clarity & Central Limit Dilution:
1. **Teammate Clarity (\\(w_{{\\text{{team}}}}\\)):** We calculate the root-mean-square RD of the player's **teammates**:
   $$\\text{{RD}}_{{\\text{{teammates}}}} = \\\sqrt{{\\\frac{{\\\sum_{{j \\neq i}} \\text{{RD}}_j^2 + M \\cdot {IGNORED_RD:g}^2}}{{N - 1}}}}$$
   We then apply Glicko's native information clarity function:
   $$w_{{\\text{{team}}}} = g(\\phi_{{\\text{{teammates}}}}) = \\\frac{{1}}{{\\\sqrt{{1 + \\\frac{{3 \\phi_{{\\text{{teammates}}}}^2}}{{\\pi^2}}}}}}$$
2. **Team Dilution (\\(\\\frac{{1}}{{\\\sqrt{{N}}}}\\)):**
   Under the Central Limit Theorem, the signal-to-noise ratio of an individual's contribution within a team of \\(N\\) players scales with \\(\\\frac{{1}}{{\\\sqrt{{N}}}}\\).
   - **1v1 Singles (\\(N=1\\)):** \\(1/\\\sqrt{{1}} = 1.0\\) (100% full duel credit)
   - **5v5 Soccerbox (\\(N=5\\)):** \\(1/\\\sqrt{{5}} \\\approx 0.447\\) (44.7% credit)
   - **6v6 Half-Pitch (\\(N=6\\)):** \\(1/\\\sqrt{{6}} \\\approx 0.408\\) (40.8% credit)
   - **9v9 Large Match (\\(N=9\\)):** \\(1/\\\sqrt{{9}} \\\approx 0.333\\) (33.3% credit)

The composite match weighting factor is:
$$w_{{\\text{{match}}}} = \\\frac{{1}}{{\\\sqrt{{N}}}} \\cdot w_{{\\text{{team}}}}$$

---

### Step 4: Session (Same-Day) Batching

In RB48, players typically play 2 (sometimes 3) games in a single evening session.

#### The Problem with Match-by-Match Sequential Updating:
If Game 1 is processed immediately before Game 2:
1. **Order Dependence:** A player winning Game 1 and losing Game 2 gets a different rating than if they lost Game 1 and won Game 2!
2. **Cold-Start Tracksetter Bias:** For new players, Game 1 caused a massive shift from 1500 to 1690. When Game 2 began, the model falsely believed the player was an established 1690 player, distorting the expectations for Game 2.

#### The Session Batching Formula:
All matches played on the same calendar date are batched into a single rating period. For each match \\(m \\\in \\text{{Session}}\\), we compute:
$$\\text{{match\\_precision}}_m = g(\\phi_{{\\text{{opp}}, m}})^2 \\cdot E_m \\cdot (1 - E_m)$$
$$\\text{{match\\_difference}}_m = g(\\phi_{{\\text{{opp}}, m}}) \\cdot (s_m - E_m)$$

We accumulate effective precision and surprise across all games of the evening, weighted by teammate clarity and team dilution:
$$I = \\text{{total\\_effective\\_precision}} = \\\sum_{{m}} \\\frac{{1}}{{\\\sqrt{{N_m}}}} \\cdot w_{{\\text{{team}}, m}} \\cdot \\text{{match\\_precision}}_m$$
$$\\\Delta = \\text{{total\\_effective\\_difference}} = \\\sum_{{m}} \\\frac{{1}}{{\\\sqrt{{N_m}}}} \\cdot w_{{\\text{{team}}, m}} \\cdot \\text{{match\\_difference}}_m$$

The estimated session variance is \\(v = \\\frac{{1}}{{I}}\\), and the normalized performance difference is \\(\\\frac{{\\\Delta}}{{I}}\\).

---

### Step 5: Updating Volatility (\\(\\sigma\\)) via the Illinois Method

Glicko-2 updates volatility \\(\\sigma\\) by finding the root of an objective function \\(f(x)\\):
$$f(x) = \\\frac{{e^x (\\\Delta^2 / I^2 - \\phi^2 - v - e^x)}}{{2 (\\phi^2 + v + e^x)^2}} - \\\frac{{x - \\\ln(\\sigma^2)}}{{\\tau^2}}$$
where \\(\\tau = {DEFAULT_TAU:g}\\) governs the system volatility limit.

The engine solves \\(f(x) = 0\\) using the **Illinois algorithm** (an improved false-position root-finding technique with bracket halving) down to a convergence tolerance of \\(\\epsilon = {DEFAULT_EPSILON:g}\\). The new volatility is:
$$\\sigma' = e^{{A / 2}}$$

---

### Step 6: Final Rating & RD Update

1. **Pre-Rating Uncertainty Expansion:**
   $$\\phi^* = \\\sqrt{{\\phi^2 + (\\sigma')^2}}$$
2. **Posterior Uncertainty Update:**
   $$\\phi' = \\\frac{{1}}{{\\\sqrt{{\\\frac{{1}}{{(\\phi^*)^2}} + I}}}}$$
3. **Posterior Skill Mean Update:**
   $$\\mu' = \\mu + (\\phi')^2 \\cdot \\\Delta$$
4. **Scale Conversion Back to Traditional Scale:**
   $$r' = \\mu' \\cdot {GLICKO2_SCALE} + {DEFAULT_RATING:g}$$
   $$\\text{{RD}}' = \\phi' \\cdot {GLICKO2_SCALE}$$

---

### Step 7: Inactivity Decay

When a player does not participate on a matchday date, their skill uncertainty naturally increases (their form becomes less certain).
The RB48 engine applies an **inactivity RD tick once per matchday date**:
$$\\text{{RD}}_{{\\text{{new}}}} = \\text{{RD}}_{{\\text{{old}}}} + {INACTIVITY_RD_TICK}$$
Over months of absence, an inactive player's RD slowly creeps upward back toward `{DEFAULT_RD:g}`, reflecting growing uncertainty without arbitrarily lowering their rating.

---

## 6. Special Features of RB48

### Multi-Track Engine (TOTAL, BOX, HF)
Recreational football dynamics change radically depending on the pitch:
- **`BOX` (Indoor enclosed pitch):** Small-sided (4v4 / 5v5), high goal count, rapid wall rebounds, favours quick footwork and high-tempo endurance.
- **`HF` (Half-pitch outdoor):** 6v6 / 7v7, larger spatial tactics, crossing, longer sprints, off-ball positioning.
- **`TOTAL`:** The unified multi-format composite skill rating.

The engine maintains three independent rating triples \\((r, \\text{{RD}}, \\sigma)\\) for each player. Matches played on a `box` pitch update both `BOX` and `TOTAL`, while `hf` fixtures update `HF` and `TOTAL`.

---

### Anonymous / Ignored Guest Players (\\(\\text{{IGNORED\\_RD}} = {IGNORED_RD:g}\\))
Often, recreational groups invite a guest or substitute player who is not registered in the league.
- In RB48, external players are assigned:
  $$\\text{{IGNORED\\_RD}} = {IGNORED_RD:g}$$
- **Why {IGNORED_RD:g}?**
  In Glicko's scaled units, \\(\\phi = {IGNORED_RD:g} / {GLICKO2_SCALE} \\\approx {ignored_phi:.3f}\\).
  The clarity factor for an external player is:
  $$g({ignored_phi:.3f}) = \\\frac{{1}}{{\\\sqrt{{1 + \\\frac{{3({ignored_phi:.3f}^2)}}{{\\pi^2}}}}}} \\\approx {ignored_impact:.2f}$$
  This ensures that guest players absorb noise and widen team variance without artificially inflating or collapsing the ratings of permanent league members.

---

### New Player Entry Certainty Calibration (5-Step Prior)
When onboarding a newcomer, the match organizer is prompted with:
> *"How certain are you about the strength of this player?"*

| Level | Initial RD | 95% Confidence Interval | Typical Single-Game Delta | Practical Usage |
| :--- | :---: | :---: | :---: | :--- |
{certainty_table_md}

This transforms new player creation from an arbitrary default into a **true Bayesian prior**.

---

### Retrospective Prior Recalibration (Option A* Surgical Split)
In multi-player team sports, uncalibrated newcomers entering at default values ($r = {DEFAULT_RATING:g}, \\\mathrm{{RD}} = {DEFAULT_RD:g}$) cause **Newcomer Bleed**:
1. Their high RD inflates the pooled team RD, which depresses teammate update clarity $w_{{\\\mathrm{{team}}}}$ and penalizes established teammates.
2. Opponents face an inaccurately evaluated squad.

To eliminate Newcomer Bleed while preventing double-counting of initial games, the RB48 engine executes a **Two-Pass Retrospective Prior Recalibration**:
- **Dual-Criterion Threshold ($T$):**
  - Active players: $T = {CALIBRATION_THRESHOLD}$ games.
  - Historical players inactive for $> {INACTIVITY_RETIREMENT_DAYS}$ days: $T = \\max(1, K)$ (calibrated at their career match count $K$).
- **Pass 1 (Discovery):** Simulates chronological history from initial priors, recording each player's emergent latent skill $(r_T, \\\mathrm{{RD}}_T, \\sigma_T)$ at their exact $T$-th match.
- **Pass 2 (Option A* Surgical Split):** Re-runs chronological history with calibrated priors loaded from match 1. For each calibrated player:
  - Games $1 \\dots T$: Frozen at the calibrated prior (preventing double counting while protecting teammates from newcomer inflation).
  - Transition sessions: Matches up to $T$ are anchored; only matches strictly $> T$ update dynamically.
  - Games $> T$: Normal dynamic updates.
  - Provisional players ($< {CALIBRATION_THRESHOLD}$ games): Update dynamically from default priors and carry the provisional indicator (⏳).

---

### Order Invariance Proof
Because session updates compute total precision \\(I = \\\sum w_m I_m\\) and total difference \\(\\\Delta = \\\sum w_m \\\Delta_m\\) by summing over games, addition is commutative:
$$I_1 + I_2 = I_2 + I_1 \\qquad \\text{{and}} \\qquad \\\Delta_1 + \\\Delta_2 = \\\Delta_2 + \\\Delta_1$$

Swapping the chronological order of two matches on the same date produces the **identical final rating and RD down to 9 decimal places**.

---

### Sliding-Window Form Ratings (Last X Games)
While the primary leaderboard reflects a player's full career trajectory, the `/stats` page also provides a **Last $X$ Games** sliding-window selector (`All`, `Last 25`, `Last 15` for Glicko-2 users; `Last 15` [default], `Last 10`, `Last 25`, `Last 50`, `All` for non-Glicko statistics) to capture **current form** independently per pitch track (`TOTAL`, `BOX`, `HF`).

For a player with career match history $H$ in a given track and selected window $X \\in \\{{15, 25\\}}$:
1. **Window Selection:** Only the player's most recent chronological matches $H_{{-X:}}$ up to a cumulative weight of $X$ effective games are retained (standard matches count as $1.0$, tournament matches count as $0.5$).
2. **Soft-Reset Entry Prior ($\\alpha = 0.67$):** Let $(r_{{\\mathrm{{entry}}}}, \\mathrm{{RD}}_{{\\mathrm{{entry}}}}, \\sigma_{{\\mathrm{{entry}}}})$ denote the player's stored historical rating snapshot at the start of the window. If $|H| > X$ (matches outside the window are "forgotten"), the starting prior is pulled $67\\%$ toward the neutral baseline $({DEFAULT_RATING:g}, {DEFAULT_RD:g})$:

$$
r_{{\\mathrm{{start}}}} = {DEFAULT_RATING:g} + (1 - \\alpha)(r_{{\\mathrm{{entry}}}} - {DEFAULT_RATING:g})
$$

$$
\\mathrm{{RD}}_{{\\mathrm{{start}}}} = \\min\\!\\left({DEFAULT_RD:g},\\; \\mathrm{{RD}}_{{\\mathrm{{entry}}}} + \\alpha({DEFAULT_RD:g} - \\mathrm{{RD}}_{{\\mathrm{{entry}}}})\\right)
$$

   with $\\alpha = 0.67$ and $\\sigma_{{\\mathrm{{start}}}} = \\sigma_{{\\mathrm{{entry}}}}$. If $|H| \\le X$, no matches are forgotten and the player starts directly from their actual entry snapshot.
3. **Anchored Replay:** The $X$ matches in $H_{{-X:}}$ are re-simulated chronologically in same-day session batches using the player's evolving form rating while teammates and opponents retain their recorded historical `match_ratings` snapshots for each match. This avoids full-ecosystem re-simulation ($O(N_{{\\mathrm{{players}}}} \\times X)$) while accurately measuring how the player performed relative to the actual opposition strength in those recent games.
4. **Default Ranking by E-Rating ($r$) in Form Windows:** While the full-career (`All`) leaderboard sorts by Conservative Rating ($C = r - 3\\,\\mathrm{{RD}}$) to prevent low-sample players from topping the table, sliding-window views (`Last 25`, `Last 15`) sort by **E-Rating ($r$)** by default. In short windows, strong unexpected win streaks increase volatility ($\\sigma$) and thus temporarily inflate $\\mathrm{{RD}}$ via $\\phi^* = \\sqrt{{\\phi^2 + \\sigma'^2}}$; sorting by $C$ would therefore penalize players in top form, whereas the minimum-games filter already guards against tiny sample sizes.
5. **Privacy & Deltas:** Career interval deltas ($\\Delta$) are hidden while a sliding window is active, and players with Glicko-2 opt-out or non-Glicko permissions never receive window rating values.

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
- The average predicted probability $\\bar{{P}}_k$ is compared against the observed win rate $\\bar{{y}}_k$.
- **Key Metrics:**
  - **Expected Calibration Error (ECE):** $\\mathrm{{ECE}} = \\sum_{{k=1}}^{{K}} \\frac{{n_k}}{{N}} \\left| \\bar{{P}}_k - \\bar{{y}}_k \\right|$
  - **Brier Score:** $\\mathrm{{Brier}} = \\frac{{1}}{{N}} \\sum (P_i - y_i)^2$
  - **Log-Loss:** $\\mathrm{{LogLoss}} = -\\frac{{1}}{{N}} \\sum \\left[ y_i \\ln(P_i) + (1 - y_i) \\ln(1 - P_i) \\right]$

---

### Building Block 2: The Matchmaker Dilemma
While macro calibration evaluates unbalanced games, it suffers from a structural paradox in balanced fixtures:
1. **Arbitrary Labels:** In an exact 50:50 game, assigning "Team A" or "Team B" as the favourite is an arbitrary coin toss.
2. **Zero Invalidation Potential:** A 50% forecast yields identical Brier score ($0.25$) and Log-Loss ($-\\ln(0.50) \\approx 0.6931$) whether Team A wins or loses. Single-game outcomes cannot challenge the forecast.
3. **Information Starvation:** The matchmaker's ultimate goal is to create **balanced 50:50 games**. Yet these exact games—which yield the highest Bayesian update gradient in Glicko-2—carry zero diagnostic value in favourite-oriented macro calibration.

---

### Building Block 3: Player-Perspective Residual Tracking ("Heads" Anchor)
To break symmetry and make 50:50 games falsifiable, the engine re-anchors match outcomes to individual player reference frames:
- **Perspective Anchor:** For each match played by player $X$, "Heads" is defined as Team $X$.
- **Standardized Cumulative Residual ($z_X$):**
  $$R_X = \\sum_{{i=1}}^{{N_X}} (s_{{X,i}} - E_{{X,i}}), \qquad z_X = \\frac{{R_X}}{{\\sqrt{{\\sum_{{i=1}}^{{N_X}} E_{{X,i}}(1 - E_{{X,i}})}}}}$$
  Under the null hypothesis that $X$'s rating is accurate, $z_X \\sim \mathcal{{N}}(0, 1)$. Values $|z_X| > 1.96$ indicate statistically significant deviation ($p < 0.05$).

---

### Building Block 4: The Adaptive 50/50 Equilibrium Zone (\(\delta(N_i) \sim 1/\sqrt{{N_i}}\))
In practice, global $z$-scores correlate strongly with rating ($r \approx 0.99$) due to **rating ascent lag** (players climbing from default priors leave positive residuals in their wake).

Isolating the **50/50 Equilibrium Band** removes rating ascent slope and tail compression distortions, measuring pure player influence in competitively balanced games.

To resolve the bias-variance tradeoff across varying player attendance, RB48 employs an **Adaptive Equilibrium Window** that narrows non-linearly according to the central limit theorem standard error scaling (\(\mathrm{{SE}} \sim 1/\sqrt{{N}}\)):

$$\delta(N_i) = \max\left(0.005, \, \min\left(0.050, \, \frac{{0.10}}{{\sqrt{{N_i}}}}\right)\right)$$

$$[0.50 - \delta(N_i), \, 0.50 + \delta(N_i)]$$

- **Small samples (\(N \le 4\) games):** Wide band \(\pm 5.0\%\) (\([45.0\%, 55.0\%]\)) to gather initial balanced trials.
- **Moderate samples (\(N = 25\) games):** Core band \(\pm 2.0\%\) (\([48.0\%, 52.0\%]\)).
- **Large longitudinal samples (\(N \ge 400\) games):** Ultra-tight coin-toss band \(\pm 0.5\%\) (\([49.5\%, 50.5\%]\)).
- The quadratic requirement (\(N \propto 1/\delta^2\)) ensures the band only contracts when sufficient statistical power exists to distinguish true equilibrium drift from binomial noise.

---

### Building Block 5: The Counterfactual Omission Test (Leave-One-Out)
Measures whether incorporating player $X$'s rating improves overall predictive accuracy compared to an unrated replacement:
$$\\Delta \\mathrm{{LogLoss}}_X = \\mathrm{{LogLoss}}_{{\\mathrm{{with\ }} X}} - \\mathrm{{LogLoss}}_{{\\mathrm{{without\ }} X}}$$
- $\\Delta \\mathrm{{LogLoss}}_X < 0$: Player $X$'s rating sharpens predictions (informative signal).
- $\\Delta \\mathrm{{LogLoss}}_X > 0$: Player $X$'s rating degrades predictions (miscalibrated noise).

---

### Building Block 6: Aggregated Population Calibration & Dispersion Test
By pooling player-anchored forecasts across all qualified players ($\\ge 5$ games), the engine constructs a full $[0.0, 1.0]$ calibration curve:
- **Full Domain:** Evaluates performance both when playing as underdogs ($< 50\%$) and favourites ($> 50\%$).
- **Dispersion Test ($\\mathrm{{Var}}(z) \\approx 1.00$):**
  - $\\mathrm{{Var}}(z) \\gg 1.0$: Ratings are rigid or lag behind true performance drift.
  - $\\mathrm{{Var}}(z) \\ll 1.0$: Ratings overreact or suffer from excessive volatility.
  - $\\mathrm{{Var}}(z) \\approx 1.0$: Empirical residual variance matches theoretical binomial noise, confirming optimal population calibration.

---

## 8. Glossary & Reference Formulas

| Term | Symbol | Meaning / Current Active Value |
| :--- | :---: | :--- |
| **Rating** | \\(r, \\mu\\) | Center of estimated skill distribution (default `{DEFAULT_RATING:g}`). |
| **Rating Deviation** | \\(\\text{{RD}}, \\phi\\) | Uncertainty / standard deviation of skill distribution (default `{DEFAULT_RD:g}`). |
| **Volatility** | \\(\\sigma\\) | Consistency parameter measuring degree of erratic performance (default `{DEFAULT_SIGMA:g}`). |
| **Conservative Rating** | \\(C\\) | \\(r - 3\\text{{RD}}\\). Lower bound for leaderboard ranking. |
| **Scaling Constant** | \\(c\\) | `{GLICKO2_SCALE}`. Converts between 1500-scale and Glicko-2 \\(\\mu\\)-scale. |
| **Opponent Impact** | \\(g(\\phi)\\) | \\(\\left(1 + \\frac{{3\\phi^2}}{{\\pi^2}}\\right)^{{-1/2}}\\). Dampens weight of uncertain opponents. |
| **Teammate Clarity** | \\(w_{{\\text{{team}}}}\\) | \\(g(\\phi_{{\\text{{teammates}}}})\\). Dampens weight when playing with uncalibrated teammates. |
| **System Constant** | \\(\\tau\\) | `{DEFAULT_TAU:g}`. Constrains volatility changes over time. |
| **Inactivity Tick** | — | `+{INACTIVITY_RD_TICK}` RD per missed matchday date. |
| **Guest RD** | \\(\\text{{IGNORED\\_RD}}\\) | `{IGNORED_RD:g}`. Assigned to unregistered external players. |
| **Calibration Threshold** | \\(T\\) | `{CALIBRATION_THRESHOLD}` matches (dual-criterion with `{INACTIVITY_RETIREMENT_DAYS}` days retirement). |
"""


def markdown_to_html(md: str) -> str:
    """Convert Glicko-2 model documentation Markdown into styled HTML partial."""
    lines = md.splitlines()
    html_out = []

    in_code_block = False
    code_block_lines = []
    in_table = False
    table_headers = []
    table_aligns = []
    table_rows = []
    in_list = False
    list_type = None
    in_section = False
    in_blockquote = False
    blockquote_lines = []

    def format_inline(text: str) -> str:
        # Protect LaTeX math expressions \( ... \), \[ ... \], $$ ... $$, and $ ... $ so markdown syntax doesn't corrupt them
        math_placeholders = []

        def save_math(m):
            math_placeholders.append(m.group(0))
            return f"__MATH_EXPR_{len(math_placeholders)-1}__"

        def convert_single_dollar_math(m):
            math_content = m.group(1).strip()
            math_placeholders.append(f"\\({math_content}\\)")
            return f"__MATH_EXPR_{len(math_placeholders)-1}__"

        # First protect display and inline LaTeX math \( ... \), \[ ... \], $$ ... $$
        text = re.sub(r"\\\[.+?\\\]|\\\(.+?\\\)|\$\$.+?\$\$", save_math, text)

        # Protect and normalize single dollar inline math: $expr$ -> \(expr\)
        text = re.sub(r"(?<![\$\\])\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\$)", convert_single_dollar_math, text)

        # Standard inline markdown formatting
        text = re.sub(r"`([^`]+)`", r'<span class="doc-pill">\1</span>', text)
        text = re.sub(r"\*\*([^*]+)\*\*", r'<strong>\1</strong>', text)
        text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r'<em>\1</em>', text)
        text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)

        # Restore pristine LaTeX math for KaTeX rendering
        for idx, math_str in enumerate(math_placeholders):
            text = text.replace(f"__MATH_EXPR_{idx}__", math_str)

        return text

    def slugify(text: str) -> str:
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"[^a-zA-Z0-9\s-]", "", text).strip().lower()
        return re.sub(r"[\s-]+", "-", text)

    def close_list():
        nonlocal in_list, list_type
        if in_list:
            html_out.append(f"</{list_type}>")
            in_list = False
            list_type = None

    def close_blockquote():
        nonlocal in_blockquote, blockquote_lines
        if in_blockquote:
            content = " ".join(blockquote_lines).strip()
            if content:
                html_out.append(f'<div class="doc-callout"><p style="margin:0;">{format_inline(content)}</p></div>')
            in_blockquote = False
            blockquote_lines = []

    def close_table():
        nonlocal in_table, table_headers, table_aligns, table_rows
        if in_table:
            t_html = ['<div style="overflow-x: auto;"><table class="doc-table">']
            t_html.append("<thead><tr>")
            for idx, h in enumerate(table_headers):
                align = f' style="text-align: {table_aligns[idx]};"' if idx < len(table_aligns) and table_aligns[idx] else ""
                t_html.append(f"<th{align}>{format_inline(h)}</th>")
            t_html.append("</tr></thead>")
            t_html.append("<tbody>")
            for row in table_rows:
                t_html.append("<tr>")
                for idx, c in enumerate(row):
                    align = f' style="text-align: {table_aligns[idx]};"' if idx < len(table_aligns) and table_aligns[idx] else ""
                    t_html.append(f"<td{align}>{format_inline(c)}</td>")
                t_html.append("</tr>")
            t_html.append("</tbody></table></div>")
            html_out.append("\n".join(t_html))
            in_table = False
            table_headers = []
            table_aligns = []
            table_rows = []

    i = 0
    while i < len(lines):
        line = lines[i]
        trimmed = line.strip()

        # Code block
        if trimmed.startswith("```"):
            close_list()
            close_blockquote()
            close_table()
            if in_code_block:
                code_content = "\n".join(code_block_lines)
                html_out.append(f'<pre class="doc-ascii-diagram">{code_content}</pre>')
                in_code_block = False
                code_block_lines = []
            else:
                in_code_block = True
                code_block_lines = []
            i += 1
            continue

        if in_code_block:
            code_block_lines.append(line)
            i += 1
            continue

        # Empty line
        if not trimmed:
            close_list()
            close_blockquote()
            close_table()
            i += 1
            continue

        # Math display: $$ ... $$
        if trimmed.startswith("$$"):
            close_list()
            close_blockquote()
            close_table()
            if trimmed.endswith("$$") and len(trimmed) > 4:
                formula = trimmed[2:-2].strip()
                html_out.append(f'<div class="doc-formula-box">$${formula}$$</div>')
                i += 1
                continue
            else:
                formula_lines = []
                first_line = trimmed[2:].strip()
                if first_line:
                    formula_lines.append(first_line)
                i += 1
                while i < len(lines):
                    l_trim = lines[i].strip()
                    if l_trim.endswith("$$"):
                        last_line = l_trim[:-2].strip()
                        if last_line:
                            formula_lines.append(last_line)
                        i += 1
                        break
                    formula_lines.append(lines[i].strip())
                    i += 1
                formula_combined = "\n".join(formula_lines).strip()
                html_out.append(f'<div class="doc-formula-box">$${formula_combined}$$</div>')
                continue

        # Math display: \[ ... \]
        if trimmed.startswith("\\["):
            close_list()
            close_blockquote()
            close_table()
            if trimmed.endswith("\\]") and len(trimmed) > 4:
                formula = trimmed[2:-2].strip()
                html_out.append(f'<div class="doc-formula-box">\\[{formula}\\]</div>')
                i += 1
                continue
            else:
                formula_lines = []
                first_line = trimmed[2:].strip()
                if first_line:
                    formula_lines.append(first_line)
                i += 1
                while i < len(lines):
                    l_trim = lines[i].strip()
                    if l_trim.endswith("\\]"):
                        last_line = l_trim[:-2].strip()
                        if last_line:
                            formula_lines.append(last_line)
                        i += 1
                        break
                    formula_lines.append(lines[i].strip())
                    i += 1
                formula_combined = "\n".join(formula_lines).strip()
                html_out.append(f'<div class="doc-formula-box">\\[{formula_combined}\\]</div>')
                continue

        # Horizontal rule
        if trimmed in ("---", "___", "***"):
            close_list()
            close_blockquote()
            close_table()
            i += 1
            continue

        # Blockquotes
        if trimmed.startswith(">"):
            close_list()
            close_table()
            bq_text = trimmed[1:].strip()
            if "Dynamic Documentation Notice" in bq_text:
                close_blockquote()
                html_out.append(
                    '<div class="doc-callout" style="border-left: 4px solid #7B52C5; background: rgba(123, 82, 197, 0.12); margin-bottom: 24px;">'
                    f'<p style="margin: 0; font-size: 14.5px; color: #ded6ed;">{format_inline(bq_text)}</p>'
                    '</div>'
                )
                in_blockquote = False
            else:
                in_blockquote = True
                blockquote_lines.append(bq_text)
            i += 1
            continue

        # Tables
        if trimmed.startswith("|") and trimmed.endswith("|"):
            close_list()
            close_blockquote()
            cells = [c.strip() for c in trimmed[1:-1].split("|")]
            if not in_table:
                table_headers = cells
                in_table = True
                table_rows = []
                if i + 1 < len(lines) and lines[i+1].strip().startswith("|") and "---" in lines[i+1]:
                    align_line = lines[i+1].strip()[1:-1].split("|")
                    table_aligns = []
                    for a in align_line:
                        a = a.strip()
                        if a.startswith(":") and a.endswith(":"):
                            table_aligns.append("center")
                        elif a.endswith(":"):
                            table_aligns.append("right")
                        else:
                            table_aligns.append("left")
                    i += 1
            else:
                table_rows.append(cells)
            i += 1
            continue

        # Headings
        if trimmed.startswith("#"):
            close_list()
            close_blockquote()
            close_table()

            if trimmed.startswith("# "):
                i += 1
                continue
            elif trimmed.startswith("## "):
                h2_text = trimmed[3:].strip()
                if in_section:
                    html_out.append("</section>")
                    in_section = False
                slug = slugify(h2_text)

                if "table of contents" in h2_text.lower():
                    toc_links = []
                    i += 1
                    while i < len(lines) and not lines[i].strip().startswith("## ") and not lines[i].strip().startswith("---"):
                        t_line = lines[i].strip()
                        m = re.match(r"(?:\d+\.|\-)\s*\[([^\]]+)\]\(#([^)]+)\)", t_line)
                        if m:
                            title, anchor = m.groups()
                            toc_links.append(f'<a href="#{anchor}" class="doc-toc-link"><span>&bull;</span> <span>{format_inline(title)}</span></a>')
                        i += 1
                    html_out.append(
                        '<div class="doc-toc-card">'
                        '<h3>📑 Inhaltsverzeichnis / Table of Contents</h3>'
                        '<div class="doc-toc-grid">\n        '
                        + "\n        ".join(toc_links) +
                        '\n</div></div>'
                    )
                    continue

                html_out.append(f'<section id="{slug}" class="doc-section">')
                html_out.append(f'<h2>{format_inline(h2_text)}</h2>')
                in_section = True
                i += 1
                continue
            elif trimmed.startswith("### "):
                h3_text = trimmed[4:].strip()
                slug = slugify(h3_text)
                html_out.append(f'<h3 id="{slug}">{format_inline(h3_text)}</h3>')
                i += 1
                continue
            elif trimmed.startswith("#### "):
                h4_text = trimmed[5:].strip()
                html_out.append(f'<h4>{format_inline(h4_text)}</h4>')
                i += 1
                continue

        # Lists
        m_ul = re.match(r"^[-*]\s+(.*)", trimmed)
        m_ol = re.match(r"^\d+\.\s+(.*)", trimmed)
        if m_ul or m_ol:
            close_blockquote()
            close_table()
            item_text = m_ul.group(1) if m_ul else m_ol.group(1)
            cur_type = 'ul' if m_ul else 'ol'
            if not in_list or list_type != cur_type:
                close_list()
                in_list = True
                list_type = cur_type
                html_out.append(f"<{list_type}>")
            html_out.append(f"<li>{format_inline(item_text)}</li>")
            i += 1
            continue

        # Regular paragraph
        close_list()
        close_blockquote()
        close_table()
        html_out.append(f"<p>{format_inline(trimmed)}</p>")
        i += 1

    close_list()
    close_blockquote()
    close_table()
    if in_section:
        html_out.append("</section>")

    return "\n".join(html_out)


def generate_html(md_content: str | None = None) -> str:
    """Generate the semantic HTML documentation partial dynamically from Markdown."""
    if md_content is None:
        md_content = generate_markdown()
    return markdown_to_html(md_content)


def update_docs_file() -> Path:
    """Regenerate and write both the documentation markdown and HTML partial directly."""
    content = generate_markdown()
    DOCS_FILE.parent.mkdir(parents=True, exist_ok=True)
    DOCS_FILE.write_text(content, encoding="utf-8")

    html_content = generate_html(content)
    HTML_DOCS_FILE.parent.mkdir(parents=True, exist_ok=True)
    HTML_DOCS_FILE.write_text(html_content, encoding="utf-8")

    return DOCS_FILE


if __name__ == "__main__":
    path = update_docs_file()
    print(f"Successfully generated dynamic model documentation at:\n{path}\nand\n{HTML_DOCS_FILE}")
