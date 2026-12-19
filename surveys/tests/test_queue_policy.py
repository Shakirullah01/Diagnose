"""Synthetic queue profiles, not an expert ranking. The ≥2 and strict majority
thresholds are the working assumptions of the map and remain subject to agreement.
SimpleTestCase forbids database access: no hidden lookups of parents, past visits,
current age or norms are possible anywhere in these policy decisions.
"""

from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from surveys.clustering import KID_TO_CLUSTER, RCDI_TO_CLUSTER, annotate_session_clusters
from surveys.constants import STATUS_BORDERLINE as B, STATUS_NORMAL as N, STATUS_RISK as H
from surveys.models import SurveySession, SurveyType
from surveys.queue_policy import evaluate_child


ORIGIN = datetime(2026, 1, 1, tzinfo=timezone.utc)


def kid(**changes):
    return dict.fromkeys(KID_TO_CLUSTER, N) | changes


def rcdi(**changes):
    return dict.fromkeys(RCDI_TO_CLUSTER, N) | changes


def visit(pk=1, statuses=None, slug="kdi", **kwargs):
    # Unpersisted model objects with real FK descriptors and a cached method only.
    method = SurveyType(pk={"kdi": 1, "rcdi": 2, "ezhs": 3, "m-chat": 4}.get(slug, 5), slug=slug)
    s = SurveySession(**(dict(pk=pk, completed_at=ORIGIN + timedelta(days=pk), child_profile_id=21,
                              survey_type=method, consent_to_send=True, per_category_status=statuses) | kwargs))
    return s


class SyntheticQueuePolicyTests(SimpleTestCase):
    def assert_decision(self, visits, route, level="", high=0, affected=0, attention=False, **facts):
        d = evaluate_child(visits, facts)
        self.assertEqual((d["route"], d["level"], d["high"], d["affected"], d["attention"]),
                         (route, level, high, affected, attention), d)
        self.assertTrue(d["label"] and d["codes"] and d["reasons"])
        return d

    def test_strict_majority_of_affected_not_all_examined(self):
        for profile, route, level, high, affected in (
            (kid(COG=H, SEL=H), "active", "urgent", 2, 2),
            (kid(COG=H, SEL=H, MOT=B), "active", "urgent", 2, 3),
            (kid(COG=H, SEL=H, MOT=B, SOC=B), "review", "", 2, 4),
            (kid(COG=H, SEL=B, MOT=B), "review", "", 1, 3),
            (kid(COG=B, SEL=B), "active", "soon", 0, 2),
            (kid(COG=B), "review", "", 0, 1),
        ):
            with self.subTest(profile=profile):
                d = self.assert_decision([visit(statuses=profile)], route, level, high, affected)
                self.assertEqual("multi" in d["clusters"], affected >= 2)

    def test_sole_high_non_speech_only_suggests_planned(self):
        d = self.assert_decision([visit(statuses=kid(SEL=H))], "review", high=1, affected=1)
        self.assertIn("Возможно планово", " ".join(d["reasons"]))

    def test_full_normal_and_summary_F_never_counts(self):
        d = self.assert_decision([visit(statuses=kid(F=H))], "normal")
        self.assertEqual(d["clusters"], ["ok"])
        self.assertIn("Динамика неизвестна", " ".join(d["sources"]))
        d = self.assert_decision([visit(statuses={"F": H})], "review")
        self.assertNotIn("ok", d["clusters"])

    def test_malformed_partial_and_unknown_values_are_not_norm_or_risk(self):
        for raw in ([], [N], "строка", 4, True, None, {}, {"unrecognized": H},
                    kid(MOT=[]), kid(MOT="пропуск"), kid(MOT=None)):
            with self.subTest(raw=raw):
                s = visit(statuses=raw)
                d = self.assert_decision([s], "review")
                self.assertIn("incomplete_kdi", d["codes"])
                annotate_session_clusters(s)  # Legacy badge rendering is safe too.
        d = self.assert_decision([visit(statuses={"SOC": H, "MOT": H})], "review", high=2, affected=2)
        self.assertIn("multi", d["clusters"])

    def test_isolated_communication_and_both_motor_components_each_count_once(self):
        for profile, route, area, high in (
            (rcdi(EX=H, LA=B), "speech", "speech", 1),
            (rcdi(EX=B, LA=B), "speech", "speech", 0),
            (rcdi(GR=H, FI=H), "review", "motor", 1),
            (rcdi(GR=B, FI=H), "review", "motor", 1),
        ):
            with self.subTest(profile=profile):
                d = self.assert_decision([visit(statuses=profile, slug="rcdi")], route, high=high, affected=1)
                self.assertEqual(d["clusters"], [area])
                self.assertEqual("consider_kid" in d["codes"], bool(high))
        d = self.assert_decision([visit(statuses=rcdi(LA=H, FI=None), slug="rcdi")],
                                 "review", high=1, affected=1)
        self.assertIn("Мелкая моторика", " ".join(d["reasons"]))

    def test_soc_speech_is_attention_within_level_not_a_fixed_level(self):
        for social, speech, route, level, high in (
            (B, B, "active", "soon", 0), (B, H, "review", "", 1), (H, H, "active", "urgent", 2),
        ):
            with self.subTest(social=social, speech=speech):
                d = self.assert_decision([visit(statuses=kid(SOC=social, LAN=speech))],
                                         route, level, high, 2, True)
                self.assertEqual(set(d["clusters"]), {"multi", "social", "speech", "soc_speech"})

    def test_concordant_profiles_deduplicate_shared_domains_with_source(self):
        d = self.assert_decision([visit(9, kid(MOT=H, SEL=H)), visit(7, rcdi(GR=H, SE=H), "rcdi")],
                                 "active", "urgent", 2, 2)
        sources = " ".join(d["sources"])
        for expected in ("КИД №9", "RCDI №7", "Двигательное развитие", "Крупная моторика", "Самообслуживание"):
            self.assertIn(expected, sources)
        self.assertNotIn("worsened_rcdi", d["codes"])

    def test_disagreement_is_review_and_preserves_known_high(self):
        for alternative in (N, B):
            with self.subTest(alternative=alternative):
                d = self.assert_decision([visit(1, kid(MOT=H, SEL=H)), visit(2, rcdi(GR=alternative, SE=H), "rcdi")],
                                         "review", high=2, affected=2)
                self.assertIn("conflict", d["codes"])
                self.assertIn("Моторика", " ".join(d["reasons"]))

    def test_significant_supplement_never_invents_domains(self):
        for slug, fields, cluster in (
            ("m-chat", {"risk_level": "medium"}, "mchat"), ("m-chat", {"risk_level": "high"}, "mchat"),
            ("ezhs", {"problematic_routines_count": 1}, "ejs"),
            ("ezhs", {"recommended_specialist_consultation": True}, "ejs"),
        ):
            with self.subTest(slug=slug, fields=fields):
                extra = visit(2, slug=slug, **fields)
                d = self.assert_decision([extra], "review", attention=True)
                self.assertEqual(d["clusters"], [cluster])
                self.assert_decision([extra, visit(1, kid())], "review", attention=True)
                self.assert_decision([extra, visit(1, kid(LAN=H))], "review", high=1, affected=1, attention=True)
                self.assert_decision([extra, visit(1, kid(MOT=B, SEL=B))], "active", "soon", 0, 2, True)

    def test_benign_supplements_and_discussion_requests_are_not_scope_wide_norms(self):
        for s in (visit(2, slug="m-chat", risk_level="low"),
                  visit(2, slug="ezhs", problematic_routines_count=0,
                        ejs_routine_analysis={"parent_discussion_requests": {"Утро": True}})):
            self.assert_decision([s], "review")
            self.assert_decision([visit(1, kid()), s], "normal")
        self.assert_decision([visit(1, kid()), visit(2, slug="m-chat", risk_level="")], "review")

    def test_latest_additional_result_supersedes_old_unless_uninterpretable(self):
        a = visit(3, slug="m-chat", risk_level="high")
        b = visit(4, slug="m-chat", risk_level="low")
        c = visit(5, slug="m-chat", risk_level="unknown")
        self.assert_decision([a, b, visit(1, kid())], "normal")
        d = self.assert_decision([a, c, visit(1, kid())], "review", attention=True)
        self.assertIn("incomplete_m-chat", d["codes"])
        self.assertIn("mchat", d["clusters"])

    def test_intake_history_is_authorized_and_default_40_is_not_evidence(self):
        # FK exists but is not cached; reading today's editable profile would query/raise.
        s = visit(1, kid(), guest_child_profile_data={"birth_week": 30})
        for raw in ({}, "bad", [], {"birth_week": 40}, {"birth_week": 37}, {"birth_week": -1},
                    {"birth_week": "NaN"}, {"birth_week": True}, {"birth_week": ["32"]},
                    {"birth_week": 20.5}, {"birth_week": 9}, {"birth_week": 99}):
            with self.subTest(intake=raw):
                s.queue_intake = raw
                self.assert_decision([s], "normal")
        s.queue_intake = {"birth_week": 36}
        second = visit(2, kid())
        second.queue_intake = {"birth_week": 40}
        d = self.assert_decision([second, s], "review", attention=True)
        self.assertIn("preterm", d["codes"])
        self.assertIn("при отправке №1", " ".join(d["sources"]))

    def test_guest_saved_json_used_only_for_guest(self):
        s = visit(1, kid(), child_profile_id=None, guest_child_profile_data={"birth_week": "32"})
        d = self.assert_decision([s], "review", attention=True)
        self.assertIn("гостя №1", " ".join(d["sources"]))
        s.guest_child_profile_data = ["32"]
        self.assert_decision([s], "normal")

    def test_only_confirmed_facts_flag_not_every_intake_field(self):
        s = visit(1, kid())
        s.queue_intake = {"birth_conditions": "mother_complications", "seizures": True, "child_health": "ill"}
        self.assert_decision([s], "normal", external_services=True, manual_choice="urgent")
        s.queue_intake["birth_conditions"] = "both_complications"
        self.assert_decision([s], "normal", birth_consequences=False)
        for value in (None, "true", 1):
            with self.subTest(value=value):
                self.assertIn("clarify_intake", self.assert_decision(
                    [s], "review", birth_consequences=value)["codes"])
        for key in ("birth_consequences", "birth_diagnosis", "skill_loss"):
            with self.subTest(key=key):
                d = self.assert_decision([s], "review", attention=True, **{key: True})
                self.assertIn(key, d["codes"])
                self.assertIn("Отметка специалиста", " ".join(d["sources"]))
                self.assert_decision([visit(1, kid(SEL=B, COG=B))], "active", "soon", 0, 2, True, **{key: True})
                self.assert_decision([visit(1, kid(LAN=B))], "review", affected=1, attention=True, **{key: True})

    def test_completion_then_pk_order_independent_of_input_preferred_fk_and_duplicates(self):
        first = visit(7, kid(COG=B, SEL=B), completed_at=ORIGIN)
        later = visit(8, kid(COG=H, SEL=B), completed_at=ORIGIN)
        future_by_id_only = visit(99, kid(), completed_at=ORIGIN - timedelta(days=1))
        first.previous_session_id = later.pk
        later.previous_session_id = 123456
        d = self.assert_decision([later, future_by_id_only, first, later], "review", high=1, affected=2, attention=True)
        self.assertIn("worsened_kdi", d["codes"])
        self.assertTrue(any("№7" in s and "№8" in s for s in d["sources"]))
        self.assertEqual(d, evaluate_child([future_by_id_only, first, later]))

    def test_other_children_guests_and_unshared_sessions_never_compared(self):
        s = visit(1, kid(SEL=H))
        hidden = visit(2, kid(SEL=B), child_profile_id=99, consent_to_send=False)
        draft = visit(3, kid(), child_profile_id=99, completed_at=None)
        s.previous_session_id = hidden.pk
        self.assert_decision([hidden, draft, s], "review", high=1, affected=1)
        with self.assertRaises(ValueError):
            evaluate_child([s, visit(4, kid(), child_profile_id=22)])
        with self.assertRaises(ValueError):
            evaluate_child([visit(1, kid(), child_profile_id=None), visit(2, kid(), child_profile_id=None)])
        self.assert_decision([hidden, draft], "review")

    def test_raw_scores_and_different_method_do_not_create_trend(self):
        a = visit(1, kid(MOT=H), per_category_scores={"MOT": 100}, priority_score=100, queue_level="urgent")
        b = visit(2, kid(MOT=H), per_category_scores={"MOT": 0}, dynamics_score=0.99)
        c = visit(3, rcdi(GR=H), "rcdi")
        self.assert_decision([a, b, c], "review", high=1, affected=1)

    def test_latest_interpretable_data_per_code_survive_partial_retest_but_route_is_review(self):
        old = visit(1, kid(SEL=H, MOT=H))
        latest = visit(2, {"MOT": N, "COG": H})
        d = self.assert_decision([old, latest], "review", high=2, affected=2, attention=True)
        self.assertIn("incomplete_kdi", d["codes"])
        self.assertNotIn("retained_level", d["codes"])
        self.assertEqual(set(d["clusters"]), {"multi", "selfcare", "cognitive"})
        self.assertTrue(any("№1" in src and "Самообслуживание" in src for src in d["sources"]))

    def test_improvement_holds_new_policy_level_until_review_not_legacy_P(self):
        old = visit(1, kid(MOT=H, COG=H), queue_level="planned", priority_score=0)
        better = visit(2, kid(MOT=B, COG=B))
        same = visit(3, kid(MOT=B, COG=B))
        for sessions in ([old, better], [same, old, better], [old, better, visit(4, slug="m-chat", risk_level="low")]):
            d = self.assert_decision(sessions, "active", "urgent", 0, 2)
            self.assertIn("retained_level", d["codes"])
            self.assertIn("улучшение", d["reasons"][0])
            self.assertIn("№1", " ".join(d["sources"]))
        normal = visit(4, kid(), queue_level="urgent", priority_score=100)
        self.assert_decision([old, better, normal], "normal")
        fresh = visit(5, kid(MOT=B, SEL=B))
        self.assert_decision([old, better, normal, fresh], "active", "soon", 0, 2, True)

    def test_retention_never_masks_incomplete_or_conflicting_latest_screenings(self):
        history = [visit(1, kid(MOT=H, SEL=H)), visit(2, kid(MOT=B, SEL=B))]
        for latest in (visit(3, {"SEL": B}), visit(3, rcdi(), "rcdi")):
            d = self.assert_decision(history + [latest], "review", affected=2)
            self.assertNotIn("retained_level", d["codes"])

    def test_norm_recovery_is_explicit_and_never_uses_legacy_priority_or_guessed_age(self):
        s = visit(1, None, queue_level="urgent", priority_score=100, per_category_scores={"MOT": 4})
        self.assert_decision([s], "review")
        s.queue_domain_status = kid(SEL=B, MOT=B)
        s.queue_recovery_reason = "Оценки восстановлены по сохранённым баллам и нормам опроса"
        d = self.assert_decision([s], "active", "soon", 0, 2)
        self.assertIn(s.queue_recovery_reason, " ".join(d["sources"]))
        self.assertIsNone(s.per_category_status)
