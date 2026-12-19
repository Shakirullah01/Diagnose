from datetime import date
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from children.models import ChildProfile
from surveys.constants import STATUS_BORDERLINE, STATUS_NORMAL, STATUS_RISK
from surveys.kid_scoring import score_kid_session
from surveys.models import Answer, KidNorm, Question, RCDINorm, SurveyScaleOption, SurveySession, SurveyType
from surveys.queue_recovery import AUDIT_KEY, DOMAINS, prepare_queue_sessions
from surveys.rcdi_scoring import score_rcdi_session


class QueueRecoveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.kid = SurveyType.objects.get(slug="kdi")
        cls.rcdi = SurveyType.objects.get(slug="rcdi")
        for code in DOMAINS["kdi"] + ("F",):
            KidNorm.objects.create(category=code, age_months=8, normal=2, warning=1, low=0)
            KidNorm.objects.create(category=code, age_months=10, normal=3, warning=2, low=0)
        for code in DOMAINS["rcdi"]:
            for sex, normal in [("F", 1), ("M", 2)]:
                RCDINorm.objects.create(category=code, sex=sex, age_months=24, normal=normal, warning=1, low=0)

    def session(self, st=None, **data):
        st = st or self.kid
        defaults = {
            "consent_to_send": True, "completed_at": timezone.now(),
            "child_age_months": 8 if st == self.kid else 24,
        }
        return SurveySession.objects.create(survey_type=st, **(defaults | data))

    def catalogue(self, st):
        canonical = []
        for order, code in enumerate(DOMAINS[st.slug], 1):
            if st == self.kid:
                canonical.append(Question.objects.create(survey_type=st, category="F", order=order))
            domain = Question.objects.create(survey_type=st, category=code, order=order)
            if st == self.rcdi:
                canonical.append(domain)
        return canonical

    def scores(self, slug="kdi", n=1):
        return dict.fromkeys(DOMAINS[slug], n)

    def test_saved_scores_nearest_age_and_f_unchanged(self):
        scores = self.scores() | {"MOT": 2, "LAN": 0, "F": 5}
        s = self.session(child_age_months=8.2, per_category_scores=scores,
                         per_category_status={"F": STATUS_NORMAL, "MOT": ""})
        prepare_queue_sessions([s])
        self.assertIsNone(s.priority_score)
        self.assertEqual(s.queue_recovery_source, "saved_scores")
        self.assertEqual(s.queue_domain_status, self.scores(n=STATUS_BORDERLINE) |
                         {"MOT": STATUS_NORMAL, "LAN": STATUS_RISK, "F": STATUS_NORMAL})
        self.assertEqual(s.per_category_status, {"F": STATUS_NORMAL, "MOT": ""})
        self.assertEqual(SurveySession.objects.get(pk=s.pk).per_category_status, s.per_category_status)
        # Preparing a reused object after the consent/input changes cannot leak stale annotations.
        s.consent_to_send = False
        prepare_queue_sessions([s])
        self.assertFalse(hasattr(s, "queue_domain_status"))

    def test_both_answer_instruments_match_completion_scorers(self):
        for st, scorer in [(self.kid, score_kid_session), (self.rcdi, score_rcdi_session)]:
            with self.subTest(method=st.slug):
                questions = self.catalogue(st)
                s = self.session(st, guest_gender="female")
                for i, q in enumerate(questions):
                    Answer.objects.create(session=s, question=q, score=i % 2)
                answers = list(s.answers.select_related("question"))
                expected = scorer(s, answers)["per_category_status"]
                prepare_queue_sessions([s])
                self.assertEqual(s.queue_domain_status, {c: expected[c] for c in DOMAINS[st.slug]})
                self.assertEqual(s.queue_recovery_source, "answers")
                self.assertIsNone(s.per_category_scores)

    def test_scale_only_answers_require_consistent_historical_option(self):
        qs = self.catalogue(self.kid)
        opt = SurveyScaleOption.objects.get(survey_type=self.kid, value=1)
        s = self.session(per_category_scores={"F": len(qs)})
        for q in qs:
            Answer.objects.create(session=s, question=q, selected_scale_option=opt)
        prepare_queue_sessions([s])
        self.assertEqual(s.queue_domain_status, self.scores(n=STATUS_BORDERLINE))
        # A recorded 0 contradicts a selected pass, and a cross-method scale is not valid.
        first = s.answers.first()
        for changes in ({"score": 0}, {"score": None, "selected_scale_option":
                                        SurveyScaleOption.objects.get(survey_type=self.rcdi, value=1)}):
            s.answers.filter(pk=first.pk).update(**changes)
            prepare_queue_sessions([s])
            self.assertFalse(hasattr(s, "queue_domain_status"))

    def test_refuses_partial_or_invalid_answers_and_mismatched_scores(self):
        qs = self.catalogue(self.kid)
        extra = Question.objects.create(survey_type=self.kid, category="MOT", order=20)
        s = self.session()
        for q in qs:
            Answer.objects.create(session=s, question=q, score=1)
        # Every domain is represented, but a second motor item is unanswered.
        prepare_queue_sessions([s])
        self.assertFalse(hasattr(s, "queue_domain_status"))
        a = Answer.objects.create(session=s, question=extra, score=None)
        for value in (None, -1, 0.5, 2):
            Answer.objects.filter(pk=a.pk).update(score=value)
            prepare_queue_sessions([s])
            self.assertFalse(hasattr(s, "queue_domain_status"))
        Answer.objects.filter(pk=a.pk).update(score=1)
        s.per_category_scores = {"COG": 0}
        prepare_queue_sessions([s])
        self.assertFalse(hasattr(s, "queue_domain_status"))
        s.per_category_scores = {}
        partner = Question.objects.get(survey_type=self.kid, category="COG")
        Answer.objects.create(session=s, question=partner, score=1)
        prepare_queue_sessions([s])
        self.assertFalse(hasattr(s, "queue_domain_status"))

    def test_requires_matching_recorded_sex_for_each_rcdi_visit(self):
        parent = get_user_model().objects.create_user(email="recovery@example.org")
        profile = ChildProfile.objects.create(parent=parent, birth_date=date(2020, 1, 1), gender="male")
        common = {"per_category_scores": self.scores("rcdi")}
        male = self.session(self.rcdi, queue_intake={"gender": "Мужской"}, child_profile=profile, **common)
        female = self.session(self.rcdi, guest_gender="female", **common)
        bad = [
            self.session(self.rcdi, guest_gender="unknown", **common),
            self.session(self.rcdi, **common),
            self.session(self.rcdi, guest_gender="M", guest_child_profile_data={"gender": "F"}, **common),
            self.session(self.rcdi, child_profile=profile, guest_gender="M", **common),
            self.session(self.rcdi, child_profile=profile, child_age_months=None,
                         queue_intake={"gender": "female"}, **common),
        ]
        prepare_queue_sessions([male, female, *bad])
        self.assertEqual(male.queue_domain_status, self.scores("rcdi", STATUS_BORDERLINE))
        self.assertEqual(female.queue_domain_status, self.scores("rcdi", STATUS_NORMAL))
        self.assertFalse(any(hasattr(s, "queue_domain_status") for s in bad))

    def test_partial_surviving_answers_must_not_contradict_complete_scores(self):
        qs = self.catalogue(self.kid)
        s = self.session(per_category_scores=self.scores())
        answer = Answer.objects.create(session=s, question=qs[0], score=1)
        prepare_queue_sessions([s])
        self.assertEqual(s.queue_recovery_source, "saved_scores")
        Answer.objects.filter(pk=answer.pk).update(score=0)
        prepare_queue_sessions([s])
        self.assertFalse(hasattr(s, "queue_domain_status"))

    def test_no_repair_of_existing_unsupported_incomplete_or_corrupt_results(self):
        defaults = {"per_category_scores": self.scores()}
        changes = [
            {"consent_to_send": False}, {"completed_at": None}, {"child_age_months": -1},
            {"child_age_months": None}, {"child_age_months": 22}, {"per_category_status": {"SOC": STATUS_RISK}},
            {"per_category_status": {"SOC": "unknown"}}, {"per_category_status": []},
            {"per_category_scores": {"F": 5}}, {"per_category_scores": {"COG": 1}},
            {"per_category_scores": self.scores() | {"LAN": None}},
            {"per_category_scores": self.scores() | {"LAN": False}},
            {"per_category_scores": self.scores() | {"LAN": "bad"}},
            {"per_category_scores": self.scores() | {"LAN": -1}},
            {"per_category_scores": self.scores() | {"LAN": 1.5}},
            {"per_category_scores": self.scores() | {"LAN": 1000}},
            {"per_category_scores": self.scores() | {"F": 8}}, {"total_score": 4},
        ]
        bad = [self.session(**(defaults | patch)) for patch in changes]
        bad.append(self.session(SurveyType.objects.create(name="Other", slug="other"), **defaults))
        prepare_queue_sessions(bad)
        self.assertFalse(any(hasattr(s, "queue_domain_status") for s in bad))

    def test_missing_conflicting_or_invalid_norm_cannot_yield_a_partial_profile(self):
        s = self.session(per_category_scores=self.scores())
        KidNorm.objects.filter(category="MOT").delete()
        prepare_queue_sessions([s])
        self.assertFalse(hasattr(s, "queue_domain_status"))
        first = KidNorm.objects.create(category="MOT", age_months=8, normal=2, warning=1, low=0)
        KidNorm.objects.create(category="MOT", age_months=8, normal=0, warning=1, low=0)
        prepare_queue_sessions([s])
        self.assertFalse(hasattr(s, "queue_domain_status"))
        first.delete()
        prepare_queue_sessions([s])
        self.assertFalse(hasattr(s, "queue_domain_status"))

    def test_full_mixed_queue_uses_four_read_queries_after_join(self):
        for st in (self.kid, self.rcdi):
            qs = self.catalogue(st)
            for _ in range(10):
                self.session(st, guest_gender="F", per_category_scores=self.scores(st.slug))
                s = self.session(st, guest_gender="M")
                Answer.objects.bulk_create([Answer(question=q, session=s, score=0) for q in qs])
        rows = list(SurveySession.objects.select_related("survey_type"))
        with CaptureQueriesContext(connection) as queries:
            prepare_queue_sessions(rows)
        self.assertEqual(len(queries), 4, queries.captured_queries)
        self.assertTrue(all(q["sql"].lstrip().startswith("SELECT") for q in queries))
        self.assertTrue(all(hasattr(s, "queue_recovery_reason") for s in rows))

    def test_command_dry_run_apply_and_rerun_preserve_existing_data(self):
        original = {"F": STATUS_RISK, "COG": ""}
        detail = {"other": ["untouched"]}
        s = self.session(per_category_scores=self.scores(), per_category_status=original,
                         dynamics_detail=detail, result_text="Historical", priority_score=20)
        independent = self.session(per_category_status={"SOC": STATUS_RISK}, per_category_scores=self.scores())
        malformed = self.session(per_category_scores=self.scores(), dynamics_detail=["older", "format"])
        def run(*options):
            out = StringIO()
            call_command("recover_queue_domains", *options, stdout=out)
            return out.getvalue()
        self.assertIn("DRY RUN: scanned=3, recoverable=1, written=0", run())
        s.refresh_from_db()
        self.assertEqual(s.per_category_status, original)
        self.assertEqual(s.dynamics_detail, detail)
        self.assertIn("written=1", run("--apply"))
        s.refresh_from_db()
        self.assertEqual(s.per_category_status, self.scores(n=STATUS_BORDERLINE) | {"F": STATUS_RISK})
        self.assertEqual(s.dynamics_detail["other"], detail["other"])
        self.assertEqual(s.dynamics_detail[AUDIT_KEY]["previous_status"], original)
        self.assertEqual(s.per_category_scores, self.scores())
        self.assertEqual((s.result_text, s.priority_score), ("Historical", 20))
        prepare_queue_sessions([s])
        self.assertEqual(s.queue_recovery_source, "saved_scores")
        self.assertIn("written=0", run("--apply"))
        independent.refresh_from_db()
        malformed.refresh_from_db()
        self.assertEqual(independent.per_category_status, {"SOC": STATUS_RISK})
        self.assertIsNone(malformed.per_category_status)

