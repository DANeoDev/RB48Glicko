"""
Glicko-2 rating system implementation.

This module contains only the mathematical Glicko-2 engine.
It does not know anything about players, CSV files, teams,
aliases, or match history.
"""

from dataclasses import dataclass
import math
from typing import Any


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_RATING = 1500.0
DEFAULT_RD = 348
IGNORED_RD = 480
DEFAULT_SIGMA = 0.09
INACTIVITY_RD_TICK = 0.2180339

DEFAULT_TAU = 1.0
DEFAULT_EPSILON = 0.000001

GLICKO2_SCALE = 173.7178

TOTAL = "total"
BOX = "box"
HF = "hf"

WIN = 1.0
DRAW = 0.5
LOSS = 0.0


# ---------------------------------------------------------------------------
# Rating object
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class Rating:
    """
    Represents a player's Glicko-2 rating.

    rating:
        The player's rating value.

    rd:
        Rating deviation (uncertainty).

    sigma:
        Rating volatility.
    """

    rating: float = DEFAULT_RATING
    rd: float = DEFAULT_RD
    sigma: float = DEFAULT_SIGMA

@dataclass(slots=True)
class _GlickoRating:
    mu: float
    phi: float
    sigma: float


# ---------------------------------------------------------------------------
# Glicko-2 Engine
# ---------------------------------------------------------------------------

class Glicko2:

    def __init__(
        self,
        default_rating: float = DEFAULT_RATING,
        default_rd: float = DEFAULT_RD,
        default_sigma: float = DEFAULT_SIGMA,
        tau: float = DEFAULT_TAU,
        epsilon: float = DEFAULT_EPSILON,
    ):
        self.default_rating = default_rating
        self.default_rd = default_rd
        self.default_sigma = default_sigma

        self.tau = tau
        self.epsilon = epsilon


    def create_rating(
        self,
        rating: float | None = None,
        rd: float | None = None,
        sigma: float | None = None,
    ) -> Rating:

        return Rating(
            rating=self.default_rating if rating is None else rating,
            rd=self.default_rd if rd is None else rd,
            sigma=self.default_sigma if sigma is None else sigma,
        )


    # -----------------------------------------------------------------------
    # Scale conversion
    #
    # Glicko-2 internally works with a transformed scale.
    # These methods isolate that conversion.
    # -----------------------------------------------------------------------

    def _scale_down(self, player: Rating) -> _GlickoRating:

        return _GlickoRating(
            mu=(player.rating - DEFAULT_RATING) / GLICKO2_SCALE,
            phi=player.rd / GLICKO2_SCALE,
            sigma=player.sigma,
        )


    def _scale_up(self, player: _GlickoRating) -> Rating:
        return Rating(
            rating=player.mu * GLICKO2_SCALE + DEFAULT_RATING,
            rd=player.phi * GLICKO2_SCALE,
            sigma=player.sigma,
        )

    # -----------------------------------------------------------------------
    # Glicko-2 mathematical helpers
    # -----------------------------------------------------------------------

    def _reduce_impact(self, opponent: _GlickoRating) -> float:
        """
        Calculate the impact of an opponent's rating deviation.

        Higher uncertainty in the opponent means their result influences
        your rating less.
        """
        return 1 / math.sqrt(
            1 + (3 * opponent.phi ** 2) / (math.pi ** 2)
        )

    def _expected_score(
        self,
        player: _GlickoRating,
        opponent: _GlickoRating,
        impact: float,
        team_size: int = 1,
    ) -> float:
        """
        Calculate expected score against an opponent or opponent team.
        When team_size > 1, scales the skill difference by sqrt(team_size) to account for
        collective multi-duel advantage accumulation.
        """
        scale = math.sqrt(max(1, team_size))
        return 1 / (
            1 + math.exp(
                -scale * impact * (player.mu - opponent.mu)
            )
        )

    def _determine_sigma(
        self,
        player: _GlickoRating,
        difference: float,
        variance: float,
    ) -> float:
        """
        Determine new volatility (sigma).

        This is the iterative step of the Glicko-2 algorithm.
        """

        phi = player.phi

        difference_squared = difference ** 2

        alpha = math.log(player.sigma ** 2)


        def f(x):

            temp = (
                phi ** 2
                + variance
                + math.exp(x)
            )

            a = (
                math.exp(x)
                * (difference_squared - temp)
                / (2 * temp ** 2)
            )

            b = (x - alpha) / (self.tau ** 2)

            return a - b


        a = alpha


        if difference_squared > phi ** 2 + variance:

            b = math.log(
                difference_squared
                - phi ** 2
                - variance
            )

        else:

            k = 1

            while f(alpha - k * math.sqrt(self.tau ** 2)) < 0:
                k += 1

            b = alpha - k * math.sqrt(self.tau ** 2)


        f_a = f(a)
        f_b = f(b)


        while abs(b - a) > self.epsilon:

            c = (
                a
                + (a - b)
                * f_a
                / (f_b - f_a)
            )

            f_c = f(c)


            if f_c * f_b < 0:

                a = b
                f_a = f_b

            else:

                f_a /= 2


            b = c
            f_b = f_c


        return math.exp(a / 2)

        # -----------------------------------------------------------------------
    # Public rating update
    # -----------------------------------------------------------------------

    def update_rating(
        self,
        player: Rating,
        series: list[tuple[float, Rating]],
    ) -> Rating:
        """
        Update a player's rating after one rating period.

        series contains:
            (actual_score, opponent_rating)

        Example:
            [
                (WIN, opponent),
                (LOSS, opponent),
            ]
        """

        player = self._scale_down(player)


        if not series:

            new_phi = math.sqrt(
                player.phi ** 2
                + player.sigma ** 2
            )

            return self._scale_up(
                _GlickoRating(
                    mu=player.mu,
                    phi=new_phi,
                    sigma=player.sigma,
                )
            )


        variance_inverse = 0
        difference = 0


        for score, opponent in series:

            opponent = self._scale_down(opponent)


            impact = self._reduce_impact(opponent)

            expected = self._expected_score(
                player,
                opponent,
                impact,
            )


            variance_inverse += (
                impact ** 2
                * expected
                * (1 - expected)
            )


            difference += (
                impact
                * (score - expected)
            )


        variance = 1 / variance_inverse

        difference /= variance_inverse


        sigma = self._determine_sigma(
            player,
            difference,
            variance,
        )


        # Update RD

        phi_star = math.sqrt(
            player.phi ** 2
            + sigma ** 2
        )


        # Update rating

        new_phi = 1 / math.sqrt(
            1 / phi_star ** 2
            + 1 / variance
        )


        new_mu = (
            player.mu
            + new_phi ** 2
            * (difference/variance)
        )


        return self._scale_up(
            _GlickoRating(
                mu=new_mu,
                phi=new_phi,
                sigma=sigma,
            )
        )

    def teammate_impact(self, teammates_rd: float | None) -> float:
        """
        Calculate the information clarity impact factor g(phi_teammates).

        Higher uncertainty in teammates means the match outcome provides less
        information about individual contributions, dampening both rating and RD changes.
        Returns 1.0 if teammates_rd is None (e.g. in a 1v1 match).
        """
        if teammates_rd is None:
            return 1.0
        teammates_phi = teammates_rd / GLICKO2_SCALE
        return self._reduce_impact(_GlickoRating(mu=0.0, phi=teammates_phi, sigma=0.0))

    def update_player_rd(
        self,
        player: Rating,
        opponent_team: Rating,
        team_rating: Rating,
        teammates_rd: float | None = None,
        team_size: int = 1,
    ) -> float:
        """
        Calculate updated Rating Deviation (RD) for an individual player in a team match.

        Instead of directly applying an additive virtual team delta (which collapses
        veteran RD when playing with uncertain teammates), this updates RD based on
        the player's personal prior uncertainty and volatility, using Glicko's native
        impact function g(phi_teammates) to gracefully dampen information gain when
        teammates have high uncertainty, scaled by a 1/sqrt(N) team dilution factor.

        Parameters:
            player: The player's current Rating object.
            opponent_team: The opposing team's Rating object.
            team_rating: The player's team Rating object (used for expected match outcome).
            teammates_rd: Root-mean-square RD of teammates (None if no teammates / 1v1).
            team_size: Number of players on the player's team (default 1).

        Returns:
            The player's new rating deviation (float).
        """
        player_scaled = self._scale_down(player)
        opponent_scaled = self._scale_down(opponent_team)
        team_scaled = self._scale_down(team_rating)

        opponent_impact = self._reduce_impact(opponent_scaled)
        expected = self._expected_score(
            team_scaled,
            opponent_scaled,
            opponent_impact,
            team_size=team_size,
        )

        match_precision = (
            opponent_impact ** 2
            * expected
            * (1.0 - expected)
        )

        team_factor = 1.0 / math.sqrt(max(1, team_size))
        teammate_impact = self.teammate_impact(teammates_rd)
        effective_precision = team_factor * teammate_impact * match_precision

        phi_star = math.sqrt(
            player_scaled.phi ** 2
            + player_scaled.sigma ** 2
        )

        new_phi = 1.0 / math.sqrt(
            1.0 / (phi_star ** 2)
            + effective_precision
        )

        return new_phi * GLICKO2_SCALE

    def update_player_session(
        self,
        player: Rating,
        games: list[Any],
    ) -> Rating:
        """
        Update a player's rating after a session (batch of matches on the same date).

        Each entry in `games` is a tuple of:
            (own_team_rating, opponent_team_rating, actual_score, teammates_rd[, team_size])

        Pools observational precision and surprise across all matches in the session,
        applies teammate clarity dampening and 1/sqrt(N) team dilution, computes new
        volatility sigma, and returns the updated Rating object.

        Order of games within the session is mathematically invariant.
        """
        player_scaled = self._scale_down(player)

        if not games:
            phi_star = math.sqrt(
                player_scaled.phi ** 2
                + player_scaled.sigma ** 2
            )
            return self._scale_up(
                _GlickoRating(
                    mu=player_scaled.mu,
                    phi=phi_star,
                    sigma=player_scaled.sigma,
                )
            )

        total_effective_precision = 0.0
        total_effective_difference = 0.0

        for item in games:
            match_weight = float(item[6]) if len(item) >= 7 else 1.0
            if len(item) >= 5:
                own_team, opp_team, score, tm_rd, raw_size = item[:5]
                if isinstance(raw_size, (list, tuple)):
                    team_size = len(raw_size)
                else:
                    try:
                        team_size = int(raw_size)
                    except (ValueError, TypeError):
                        team_size = 1
            else:
                own_team, opp_team, score, tm_rd = item[:4]
                team_size = 1

            own_scaled = self._scale_down(own_team)
            opp_scaled = self._scale_down(opp_team)

            opp_impact = self._reduce_impact(opp_scaled)
            expected = self._expected_score(
                own_scaled,
                opp_scaled,
                opp_impact,
                team_size=team_size,
            )

            match_precision = (
                opp_impact ** 2
                * expected
                * (1.0 - expected)
            )
            match_diff = (
                opp_impact
                * (score - expected)
            )

            team_factor = 1.0 / math.sqrt(max(1, team_size))
            tm_weight = team_factor * self.teammate_impact(tm_rd) * match_weight

            total_effective_precision += tm_weight * match_precision
            total_effective_difference += tm_weight * match_diff

        variance = 1.0 / total_effective_precision
        difference = total_effective_difference / total_effective_precision

        sigma = self._determine_sigma(
            player_scaled,
            difference,
            variance,
        )

        phi_star = math.sqrt(
            player_scaled.phi ** 2
            + sigma ** 2
        )

        new_phi = 1.0 / math.sqrt(
            1.0 / (phi_star ** 2)
            + total_effective_precision
        )

        new_mu = (
            player_scaled.mu
            + new_phi ** 2
            * total_effective_difference
        )

        return self._scale_up(
            _GlickoRating(
                mu=new_mu,
                phi=new_phi,
                sigma=sigma,
            )
        )

    # -----------------------------------------------------------------------
    # Convenience methods
    # -----------------------------------------------------------------------

    def update_1vs1(
        self,
        player1: Rating,
        player2: Rating,
        drawn: bool = False,
    ) -> tuple[Rating, Rating]:
        """
        Update two players after a 1v1 match.

        Useful for testing the engine.
        """

        player1_result = DRAW if drawn else WIN
        player2_result = DRAW if drawn else LOSS


        new_player1 = self.update_rating(
            player1,
            [
                (player1_result, player2)
            ],
        )


        new_player2 = self.update_rating(
            player2,
            [
                (player2_result, player1)
            ],
        )


        return new_player1, new_player2



    def quality_1vs1(
        self,
        player1: Rating,
        player2: Rating,
    ) -> float:
        """
        Estimate match quality between two players.

        Returns:
            1.0 = perfectly balanced
            0.0 = completely mismatched
        """

        player1_scaled = self._scale_down(player1)
        player2_scaled = self._scale_down(player2)


        expected1 = self._expected_score(
            player1_scaled,
            player2_scaled,
            self._reduce_impact(player2_scaled),
        )


        expected2 = self._expected_score(
            player2_scaled,
            player1_scaled,
            self._reduce_impact(player1_scaled),
        )


        expected = (
            expected1
            + expected2
        ) / 2


        return 2 * (
            0.5
            - abs(0.5 - expected)
        )


# Win-Expectation


Q: float = math.log(10) / 400


def g(rd: float) -> float:
    """Glicko-2 g(RD) function."""
    return 1 / math.sqrt(1 + (3 * Q**2 * rd**2) / math.pi**2)


def expected_score(rating: float, opponent_rating: float, opponent_rd: float, team_size: int = 1) -> float:
    """Expected score against an opponent or opponent team.

    When team_size > 1, scales the rating difference by sqrt(team_size) to account for
    collective team-level multi-duel accumulation (TrueSkill-style team scaling).

    Returns a value between 0 and 1:
    1.0 = expected win
    0.5 = expected draw
    0.0 = expected loss
    """
    g_value = g(opponent_rd)
    scale = math.sqrt(max(1, team_size))

    return 1 / (
        1 + 10 ** (-scale * g_value * (rating - opponent_rating) / 400)
    )
