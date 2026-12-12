"""Also runnable with stdlib unittest and Pydantic alone."""
from datetime import timedelta
from unittest import TestCase

from agent.evidence import now, observe
from agent.policy import Ranking, Timeline, Verdict, proofs, timeline, validate


class Grounds(TestCase):
    def setUp(self) -> None:
        self.t = now()
        self.start = (self.t - timedelta(seconds=4)).isoformat()
        self.error = observe("metric", self.t, name="error_fraction", value=.65)
        self.log = observe("log", self.t, severity="ERROR",
                           message="pricing upstream deadline exceeded after 1250ms")
        self.release = observe("deploy", self.t, changes={"TAX_RATE": "eight_percent"})
        self.bad = observe("log", self.t, severity="ERROR",
                           message="invalid configuration: TAX_RATE must be numeric")
        self.rows = [self.log, self.error, observe("metric", self.t, name="p99_seconds", value=1.49)]
        self.pool = [
            observe("log", self.t, severity="ERROR", message="checkout pool acquisition timeout after 180ms"),
            observe("postgres", self.t, waiting=2, sessions=[{"blockers": [15]}]),
            self.error, observe("metric", self.t, name="pool_fraction", value=1.0)]
        self.config = [self.error, self.release, self.bad]

    def accepted(self, rows: list, proposal: Ranking | None = None, conflict: bool = False) -> bool:
        result = proposal or proofs(rows)
        ids = result.claims[0].citations if result.claims else []
        return validate(rows, result, Verdict(supported=True, conflicting=conflict, citations=ids), self.start)

    def test_three_grounded_causes(self) -> None:
        for rows, expected in [(self.pool, "pool_exhaustion"), (self.rows, "downstream_timeout"),
                               (self.config, "bad_configuration")]:
            self.assertTrue(self.accepted(rows))
            self.assertEqual(proofs(rows).claims[0].cause, expected)

    def test_missing_signals(self) -> None:
        for rows in [self.rows, self.pool, self.config]:
            for i in range(len(rows)):
                self.assertFalse(self.accepted(rows[:i]+rows[i+1:]))

    def test_fabricated_citation(self) -> None:
        result = proofs(self.rows)
        result.claims[0].citations.append("fabricated")
        self.assertFalse(self.accepted(self.rows, result))

    def test_wrong_real_citation(self) -> None:
        result = proofs(self.rows)
        result.claims[0].citations[0] = self.release["id"]
        self.assertFalse(self.accepted(self.rows + [self.release], result))

    def test_tampering(self) -> None:
        self.rows[1]["data"]["value"] = .9
        self.assertFalse(self.accepted(self.rows))

    def test_conflict(self) -> None:
        self.assertFalse(self.accepted(self.rows + self.config))
        self.assertFalse(self.accepted(self.rows + [self.bad]))
        self.assertFalse(self.accepted(self.rows, conflict=True))

    def test_deploy_after_failure(self) -> None:
        self.config[1] = observe("deploy", self.t + timedelta(seconds=2), changes={"TAX_RATE":"eight_percent"})
        self.assertFalse(self.accepted(self.config))

    def test_stale(self) -> None:
        self.start = (self.t + timedelta(seconds=1)).isoformat()
        self.assertFalse(self.accepted(self.rows))

    def test_untrusted_timeline(self) -> None:
        late = observe("log", self.t + timedelta(seconds=1), message="new event")
        result = timeline([late, self.log], Timeline(events=["ghost", late["id"]]))
        self.assertEqual(result.events, [self.log["id"], late["id"]])
