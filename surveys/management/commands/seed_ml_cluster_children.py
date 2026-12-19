"""
Генерирует родителей с детьми и сессиями KID/RCDI для ML-кластеризации.

  python manage.py seed_ml_cluster_children
  python manage.py seed_ml_cluster_children --replace
  python manage.py seed_ml_cluster_children --mode mixed --per-parent 100 --replace
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from datetime import date, timedelta
from typing import Literal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Min, Sum
from django.utils import timezone

from accounts.models import User
from children.models import ChildProfile
from surveys.constants import STATUS_BORDERLINE, STATUS_NORMAL, STATUS_RISK
from surveys.kid_scoring import score_kid_session
from surveys.models import (
    Answer,
    KidNorm,
    Question,
    RCDINorm,
    SurveyScaleOption,
    SurveySession,
    SurveyType,
)
from surveys.rcdi_scoring import score_rcdi_session
from surveys.scoring_utils import pick_closest_by_age

ClusterKind = Literal["above", "below", "mixed"]

# --- Учётные данные родителей (логин = email) ---
PARENT_ABOVE = {
    "email": "petrov.alexandr@diagnose.local",
    "password": "PetrovNorma2026!",
    "first_name": "Александр",
    "last_name": "Петров",
}
PARENT_BELOW = {
    "email": "smirnova.elena@diagnose.local",
    "password": "SmirnovaRisk2026!",
    "first_name": "Елена",
    "last_name": "Смирнова",
}
PARENT_MIXED = {
    "email": "kozlov.dmitry@diagnose.local",
    "password": "KozlovMixed2026!",
    "first_name": "Дмитрий",
    "last_name": "Козлов",
}

BOY_NAMES = [
    "Иван", "Артём", "Максим", "Александр", "Михаил", "Даниил", "Дмитрий", "Кирилл",
    "Андрей", "Егор", "Никита", "Илья", "Алексей", "Роман", "Сергей", "Владимир",
    "Тимофей", "Ярослав", "Фёдор", "Лев", "Матвей", "Глеб", "Денис", "Павел",
    "Константин", "Степан", "Вячеслав", "Георгий", "Богдан", "Захар",
]
GIRL_NAMES = [
    "Мария", "Анна", "София", "Полина", "Алиса", "Виктория", "Елизавета", "Варвара",
    "Анастасия", "Дарья", "Екатерина", "Милана", "Василиса", "Ксения", "Арина",
    "Вероника", "Ульяна", "Кира", "Валерия", "Александра", "Ева", "Злата", "Таисия",
    "Ольга", "Наталья", "Юлия", "Ирина", "Светлана", "Татьяна", "Любовь",
]
PATRONYMICS_M = [
    "Иванович", "Александрович", "Сергеевич", "Дмитриевич", "Андреевич", "Михайлович",
    "Алексеевич", "Владимирович", "Николаевич", "Павлович", "Евгеньевич", "Олегович",
    "Викторович", "Романович", "Максимович", "Артёмович", "Игоревич", "Юрьевич",
]
PATRONYMICS_F = [
    "Ивановна", "Александровна", "Сергеевна", "Дмитриевна", "Андреевна", "Михайловна",
    "Алексеевна", "Владимировна", "Николаевна", "Павловна", "Евгеньевна", "Олеговна",
    "Викторовна", "Романовна", "Максимовна", "Артёмовна", "Игоревна", "Юрьевна",
]

MOSCOW_STREETS = [
    "ул. Тверская", "ул. Арбат", "Ленинский проспект", "ул. Профсоюзная", "ул. Вавилова",
    "пр-т Мира", "ул. Сходненская", "ул. Академика Королёва", "ул. Большая Полянка",
    "ул. Новослободская", "ул. Сущевский Вал", "ул. Красная Пресня", "ул. Пятницкая",
    "ул. Ордынка", "ул. Покровка", "ш. Энтузиастов", "ул. Молодёжная", "ул. Садовая",
]


def _birth_date_for_age_months(age_months: float, rng: random.Random) -> date:
    """Дата рождения с небольшим дробным сдвигом (не меняет целый месяц цели)."""
    jitter = rng.uniform(-0.05, 0.05)
    days = int(round((float(age_months) + jitter) * (365.25 / 12)))
    days = max(1, days)
    return date.today() - timedelta(days=days)


def _phone(rng: random.Random) -> str:
    return f"+7 (9{rng.randint(10, 99)}) {rng.randint(100, 999)}-{rng.randint(10, 99)}-{rng.randint(10, 99)}"


def _address(rng: random.Random) -> str:
    street = rng.choice(MOSCOW_STREETS)
    return f"г. Москва, {street}, д. {rng.randint(1, 120)}, кв. {rng.randint(1, 250)}"


def _child_full_name(sex: Literal["M", "F"], used: set[str], rng: random.Random) -> str:
    for _ in range(200):
        if sex == "M":
            name = f"{rng.choice(BOY_NAMES)} {rng.choice(PATRONYMICS_M)}"
        else:
            name = f"{rng.choice(GIRL_NAMES)} {rng.choice(PATRONYMICS_F)}"
        if name not in used:
            used.add(name)
            return name
    suffix = rng.randint(1, 999)
    return f"{name} {suffix}"


def _anketa_defaults(*, cluster: ClusterKind, sex: Literal["M", "F"], rng: random.Random) -> dict:
    """Реалистичные поля анкеты; кластер «ниже» чуть чаще с осложнениями/рисками."""
    gender = "Мужской" if sex == "M" else "Женский"
    if cluster == "above":
        birth_conditions = rng.choices(
            ["normal", "mother_complications", "child_complications"],
            weights=[0.82, 0.12, 0.06],
        )[0]
        child_health = rng.choices(
            ["healthy", "recovered", "weakened"],
            weights=[0.78, 0.15, 0.07],
        )[0]
        birth_week = rng.randint(38, 41)
        economic = rng.choices(["good", "average", "poor"], weights=[0.45, 0.45, 0.1])[0]
        mother_edu = rng.choices([3, 4, 5], weights=[0.25, 0.25, 0.5])[0]
        father_edu = rng.choices([3, 4, 5], weights=[0.3, 0.25, 0.45])[0]
        seizures = False
        mood = rng.choices(["cheerful", "calm", "irritated"], weights=[0.4, 0.5, 0.1])[0]
    elif cluster == "mixed":
        birth_conditions = rng.choices(
            ["normal", "mother_complications", "child_complications", "both_complications"],
            weights=[0.55, 0.2, 0.15, 0.1],
        )[0]
        child_health = rng.choices(
            ["healthy", "recovered", "weakened", "ill"],
            weights=[0.45, 0.25, 0.22, 0.08],
        )[0]
        birth_week = rng.choice([rng.randint(35, 37), rng.randint(38, 41)])
        economic = rng.choices(["good", "average", "poor"], weights=[0.3, 0.5, 0.2])[0]
        mother_edu = rng.choices([2, 3, 4, 5], weights=[0.15, 0.35, 0.25, 0.25])[0]
        father_edu = rng.choices([2, 3, 4, 5], weights=[0.2, 0.35, 0.25, 0.2])[0]
        seizures = rng.random() < 0.06
        mood = rng.choices(["cheerful", "calm", "irritated", "depressed"], weights=[0.25, 0.4, 0.25, 0.1])[0]
    else:
        birth_conditions = rng.choices(
            ["normal", "child_complications", "mother_complications", "both_complications"],
            weights=[0.35, 0.3, 0.2, 0.15],
        )[0]
        child_health = rng.choices(
            ["healthy", "recovered", "weakened", "ill"],
            weights=[0.25, 0.25, 0.35, 0.15],
        )[0]
        birth_week = rng.choice([rng.randint(32, 37), rng.randint(38, 40)])
        economic = rng.choices(["good", "average", "poor", "very_poor"], weights=[0.1, 0.35, 0.4, 0.15])[0]
        mother_edu = rng.choices([1, 2, 3, 4, 5], weights=[0.1, 0.25, 0.35, 0.15, 0.15])[0]
        father_edu = rng.choices([1, 2, 3, 4, 5], weights=[0.15, 0.3, 0.3, 0.15, 0.1])[0]
        seizures = rng.random() < 0.12
        mood = rng.choices(["cheerful", "calm", "irritated", "depressed"], weights=[0.15, 0.35, 0.3, 0.2])[0]

    mother_age = rng.randint(23, 38) if cluster == "above" else rng.randint(19, 42)
    father_age = mother_age + rng.randint(-3, 8)
    father_age = max(20, min(50, father_age))

    return {
        "gender": gender,
        "address": _address(rng),
        "phone": _phone(rng),
        "filled_by": rng.choices(
            ["mother", "father", "grandmother", "other_family"],
            weights=[0.7, 0.18, 0.08, 0.04],
        )[0],
        "birth_week": birth_week,
        "birth_conditions": birth_conditions,
        "child_health": child_health,
        "seizures": seizures,
        "where_child_grows": rng.choices(
            ["family", "family_nursery", "nursery_24"],
            weights=[0.55, 0.4, 0.05],
        )[0],
        "family_language": rng.choices(["russian_only", "russian_other"], weights=[0.88, 0.12])[0],
        "children_count": rng.choices([1, 2, 3, 4], weights=[0.45, 0.35, 0.15, 0.05])[0],
        "main_caregiver": rng.choices(
            ["mother", "father", "grandmother", "nanny"],
            weights=[0.75, 0.1, 0.1, 0.05],
        )[0],
        "caregiver_mood": mood,
        "caregiver_values": rng.choice(["obedience", "sociability", "curiosity"]),
        "economic_status": economic,
        "mother_age": mother_age,
        "father_age": father_age,
        "caregiver_age": mother_age + rng.randint(-1, 2),
        "mother_education": mother_edu,
        "father_education": father_edu,
        "caregiver_education": mother_edu,
    }


def _target_pass_count(
    *,
    n_questions: int,
    normal: float,
    warning: float,
    low: float,
    cluster: Literal["above", "below"],
    rng: random.Random,
) -> int:
    """Сколько ответов с баллом 1 нужно в категории (не 0 при below)."""
    if n_questions <= 0:
        return 0
    if cluster == "above":
        # score >= normal; берём ceil(normal) и небольшой запас вверх.
        need = int(math.ceil(float(normal)))
        if need >= n_questions:
            return n_questions
        room = n_questions - need
        boost = rng.randint(0, max(0, min(room, max(2, int(room * 0.4)))))
        return min(n_questions, need + boost)

    # Ниже порога warning (зона риска), но не 0.
    hi = max(1, int(math.floor(float(warning))) - 1)
    lo = max(1, int(math.floor(float(low))) if low > 0 else 1)
    if lo > hi:
        lo = 1
        hi = max(1, min(n_questions - 1, hi))
    hi = min(hi, n_questions - 1) if n_questions > 1 else 1
    lo = min(lo, hi)
    return rng.randint(lo, hi)


def _pick_mixed_domain_plan(categories: list[str], rng: random.Random) -> dict[str, Literal["above", "below"]]:
    """Часть сфер — выше нормы, часть — ниже (хотя бы по одной)."""
    cats = list(categories)
    if len(cats) < 2:
        return {c: "above" for c in cats}
    n_weak = rng.randint(1, max(1, len(cats) // 2))
    n_weak = min(n_weak, len(cats) - 1)
    weak = set(rng.sample(cats, n_weak))
    return {c: ("below" if c in weak else "above") for c in cats}


def _assign_yes_no(n: int, n_yes: int, rng: random.Random) -> list[bool]:
    n_yes = max(0, min(n, n_yes))
    flags = [True] * n_yes + [False] * (n - n_yes)
    rng.shuffle(flags)
    return flags


class Command(BaseCommand):
    help = (
        "Создать родителей с детьми KID/RCDI для ML: "
        "выше нормы / ниже нормы / смешанный профиль по сферам."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--replace",
            action="store_true",
            help="Удалить ранее созданных детей этих родителей перед генерацией",
        )
        parser.add_argument("--seed", type=int, default=42, help="Seed RNG")
        parser.add_argument("--per-parent", type=int, default=50, help="Детей на родителя")
        parser.add_argument(
            "--mode",
            choices=("all", "above", "below", "mixed"),
            default="all",
            help="all=выше+ниже; mixed=100 детей со смешанными сферами (по умолчанию 100 при --mode mixed)",
        )

    def handle(self, *args, **options):
        rng = random.Random(options["seed"])
        mode = options["mode"]
        per_parent = options["per_parent"]
        if mode == "mixed" and per_parent == 50:
            per_parent = 100

        for slug in ("kdi", "rcdi"):
            if not SurveyType.objects.filter(slug=slug).exists():
                raise SystemExit(f"Нет SurveyType {slug}. Сначала: python manage.py import_survey_data")
            if not Question.objects.filter(survey_type__slug=slug, is_active=True).exclude(category="").exists():
                raise SystemExit(f"Нет вопросов для {slug}. Сначала: python manage.py import_survey_data")
            if SurveyScaleOption.objects.filter(survey_type__slug=slug).count() < 3:
                raise SystemExit(f"Нет шкалы для {slug}. Сначала: python manage.py import_survey_data")

        parents_to_run: list[tuple[dict, ClusterKind]] = []
        if mode in ("all", "above"):
            parents_to_run.append((PARENT_ABOVE, "above"))
        if mode in ("all", "below"):
            parents_to_run.append((PARENT_BELOW, "below"))
        if mode in ("all", "mixed"):
            parents_to_run.append((PARENT_MIXED, "mixed"))
            if mode == "all" and options["per_parent"] == 50:
                # в режиме all смешанный кластер тоже по 50, если не задали иначе
                pass

        ensured: list[tuple[User, ClusterKind, dict]] = []
        for info, cluster in parents_to_run:
            user = self._ensure_parent(info)
            ensured.append((user, cluster, info))

        if options["replace"]:
            for user, _cluster, info in ensured:
                n_sess = SurveySession.objects.filter(user=user).count()
                SurveySession.objects.filter(user=user).delete()
                n = ChildProfile.objects.filter(parent=user).count()
                ChildProfile.objects.filter(parent=user).delete()
                self.stdout.write(f"Udaleno u {info['email']}: anket={n}, sessiy={n_sess}")

        # KID: до 11 мес. (при 12.2+ порог LAN=34 > 33 вопросов домена).
        kid_ages = self._spread_ages(2.0, 11.0, per_parent // 2, rng)
        rcdi_ages = self._spread_ages(14.0, 42.0, per_parent - len(kid_ages), rng)

        stats_all = []
        with transaction.atomic():
            for i, (user, cluster, info) in enumerate(ensured):
                count = per_parent
                if mode == "all" and cluster == "mixed" and options["per_parent"] == 50:
                    count = 50
                k_ages = self._spread_ages(2.0, 11.0, count // 2, random.Random(options["seed"] + 10 + i))
                r_ages = self._spread_ages(14.0, 42.0, count - len(k_ages), random.Random(options["seed"] + 20 + i))
                stats = self._seed_parent(
                    parent=user,
                    cluster=cluster,
                    kid_ages=k_ages,
                    rcdi_ages=r_ages,
                    rng=random.Random(options["seed"] + 100 + i),
                )
                stats_all.append((cluster, info, stats))

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("=== Gotovo ==="))
        for cluster, info, stats in stats_all:
            label = {"above": "VYSHE normy", "below": "NIZHE normy", "mixed": "SMESHANNYE sfery"}[cluster]
            self.stdout.write(f"{label}: {stats}")
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Loginy (email / parol):"))
        for cluster, info, _stats in stats_all:
            self.stdout.write(f"  [{cluster}] {info['email']}  /  {info['password']}")
        self.stdout.write("Vhod: /accounts/login/  -> lichnyy kabinet /parent/")

    def _ensure_parent(self, info: dict) -> User:
        user, created = User.objects.get_or_create(
            email=info["email"],
            defaults={
                "first_name": info["first_name"],
                "last_name": info["last_name"],
                "role": User.ROLE_PARENT,
            },
        )
        user.first_name = info["first_name"]
        user.last_name = info["last_name"]
        user.role = User.ROLE_PARENT
        user.set_password(info["password"])
        user.save()
        if created:
            self.stdout.write(self.style.SUCCESS(f"Создан родитель {info['email']}"))
        else:
            self.stdout.write(f"Обновлён родитель {info['email']} (пароль сброшен)")
        return user

    def _spread_ages(self, lo: float, hi: float, n: int, rng: random.Random) -> list[float]:
        if n <= 0:
            return []
        if n == 1:
            return [round((lo + hi) / 2, 1)]
        step = (hi - lo) / (n - 1)
        ages = [round(lo + i * step + rng.uniform(-step * 0.15, step * 0.15), 1) for i in range(n)]
        return [max(lo, min(hi, a)) for a in ages]

    def _seed_parent(
        self,
        *,
        parent: User,
        cluster: ClusterKind,
        kid_ages: list[float],
        rcdi_ages: list[float],
        rng: random.Random,
    ) -> dict:
        used_names: set[str] = set()
        n_kid = n_rcdi = 0
        bad = 0

        for age in kid_ages:
            sex = rng.choice(["M", "F"])
            ok = self._create_child_with_session(
                parent=parent,
                cluster=cluster,
                survey_slug="kdi",
                age_months=age,
                sex=sex,
                used_names=used_names,
                rng=rng,
            )
            n_kid += 1
            if not ok:
                bad += 1

        for age in rcdi_ages:
            sex = rng.choice(["M", "F"])
            ok = self._create_child_with_session(
                parent=parent,
                cluster=cluster,
                survey_slug="rcdi",
                age_months=age,
                sex=sex,
                used_names=used_names,
                rng=rng,
            )
            n_rcdi += 1
            if not ok:
                bad += 1

        return {
            "email": parent.email,
            "children": n_kid + n_rcdi,
            "KID": n_kid,
            "RCDI": n_rcdi,
            "status_mismatch": bad,
        }

    def _create_child_with_session(
        self,
        *,
        parent: User,
        cluster: ClusterKind,
        survey_slug: str,
        age_months: float,
        sex: Literal["M", "F"],
        used_names: set[str],
        rng: random.Random,
    ) -> bool:
        profile = ChildProfile.objects.create(
            parent=parent,
            child_name=_child_full_name(sex, used_names, rng),
            birth_date=_birth_date_for_age_months(age_months, rng),
            **_anketa_defaults(cluster=cluster, sex=sex, rng=rng),
        )
        # Возраст сессии = целевой (стабильные нормы); дата рождения близка к нему
        real_age = float(age_months)

        st = SurveyType.objects.get(slug=survey_slug)
        scale_by_value = {
            o.value: o for o in SurveyScaleOption.objects.filter(survey_type=st).order_by("value")
        }
        pass_opt = rng.choice([scale_by_value[1], scale_by_value[2]])
        fail_opt = scale_by_value[3]

        session = SurveySession.objects.create(
            user=parent,
            child_profile=profile,
            survey_type=st,
            child_age_months=float(real_age),
            completed_at=timezone.now() - timedelta(days=rng.randint(0, 45)),
            consent_to_send=True,
            queue_intake={"birth_week": profile.birth_week, "birth_conditions": profile.birth_conditions,
                          "gender": profile.gender},
        )

        if survey_slug == "kdi":
            self._fill_kid_answers(session, st, real_age, cluster, pass_opt, fail_opt, rng)
            answers_db = list(session.answers.select_related("question"))
            pack = score_kid_session(session, answers_db)
        else:
            self._fill_rcdi_answers(session, st, real_age, sex, cluster, pass_opt, fail_opt, rng)
            answers_db = list(session.answers.select_related("question"))
            pack = score_rcdi_session(session, answers_db)

        total = session.answers.aggregate(s=Sum("score"))["s"] or 0
        session.total_score = float(total)
        session.per_category_scores = pack["per_category_scores"]
        session.per_category_status = pack["per_category_status"]
        session.result_text = pack["final_conclusion"]
        session.save(
            update_fields=[
                "total_score",
                "per_category_scores",
                "per_category_status",
                "result_text",
            ]
        )

        statuses = [s for s in (session.per_category_status or {}).values() if s]
        scores = session.per_category_scores or {}
        no_zero = all(float(v) > 0 for v in scores.values()) if scores else False
        if cluster == "above":
            return bool(statuses) and all(s == STATUS_NORMAL for s in statuses)
        if cluster == "mixed":
            # Исключаем сводный F из проверки «есть сильные и слабые»
            domain_statuses = [
                s
                for cat, s in (session.per_category_status or {}).items()
                if s and str(cat).upper() != "F"
            ]
            has_high = any(s == STATUS_NORMAL for s in domain_statuses)
            has_low = any(s in (STATUS_RISK, STATUS_BORDERLINE) for s in domain_statuses)
            return no_zero and has_high and has_low
        # ниже: хотя бы половина категорий в зоне риска, ни один балл категории не 0
        risk_n = sum(1 for s in statuses if s == STATUS_RISK)
        return no_zero and risk_n >= max(2, len(statuses) // 2)

    def _fill_kid_answers(
        self,
        session: SurveySession,
        st: SurveyType,
        age: float,
        cluster: ClusterKind,
        pass_opt: SurveyScaleOption,
        fail_opt: SurveyScaleOption,
        rng: random.Random,
    ) -> None:
        """Ответы только на канонические вопросы (как в UI): один на order."""
        base_qs = Question.objects.filter(survey_type=st, is_active=True).exclude(category="")
        canonical_ids = base_qs.values("order").annotate(min_id=Min("id")).values_list("min_id", flat=True)
        questions = list(base_qs.filter(id__in=canonical_ids).order_by("order", "id"))

        # order → доменная категория (не F)
        domain_by_order: dict[int, str] = {}
        for q in (
            Question.objects.filter(survey_type=st, is_active=True)
            .exclude(category="")
            .exclude(category__iexact="F")
            .order_by("order", "id")
        ):
            o = int(q.order)
            if o not in domain_by_order:
                domain_by_order[o] = (q.category or "").strip().upper()

        by_domain: dict[str, list[Question]] = defaultdict(list)
        for q in questions:
            dom = domain_by_order.get(int(q.order), (q.category or "").strip().upper())
            if dom == "F":
                continue
            by_domain[dom].append(q)

        domain_plan: dict[str, Literal["above", "below"]] = {}
        if cluster == "mixed":
            domain_plan = _pick_mixed_domain_plan(sorted(by_domain.keys()), rng)
        elif cluster == "above":
            domain_plan = {c: "above" for c in by_domain}
        else:
            domain_plan = {c: "below" for c in by_domain}

        yes_ids: set[int] = set()
        for cat, qs in by_domain.items():
            cat_cluster = domain_plan.get(cat, "above" if cluster != "below" else "below")
            norm = pick_closest_by_age(KidNorm.objects.filter(category=cat), age)
            if not norm:
                n_yes = len(qs) if cat_cluster == "above" else max(1, len(qs) // 3)
            else:
                n_yes = _target_pass_count(
                    n_questions=len(qs),
                    normal=float(norm.normal),
                    warning=float(norm.warning),
                    low=float(norm.low),
                    cluster=cat_cluster,
                    rng=rng,
                )
            for q, is_yes in zip(qs, _assign_yes_no(len(qs), n_yes, rng)):
                if is_yes:
                    yes_ids.add(q.id)

        # Добиваем «сильные» домены до порога нормы
        for cat, qs in by_domain.items():
            if domain_plan.get(cat) != "above":
                continue
            norm = pick_closest_by_age(KidNorm.objects.filter(category=cat), age)
            if not norm:
                continue
            need = min(len(qs), int(math.ceil(float(norm.normal))))
            have = sum(1 for q in qs if q.id in yes_ids)
            if have < need:
                pool = [q for q in qs if q.id not in yes_ids]
                rng.shuffle(pool)
                for q in pool[: need - have]:
                    yes_ids.add(q.id)

        # F-порог только для полностью «выше»; для mixed F складывается сам
        f_norm = pick_closest_by_age(KidNorm.objects.filter(category="F"), age)
        if f_norm and cluster == "above":
            need_f = int(math.ceil(float(f_norm.normal)))
            if len(yes_ids) < need_f:
                pool = [q for q in questions if q.id not in yes_ids]
                rng.shuffle(pool)
                for q in pool[: need_f - len(yes_ids)]:
                    yes_ids.add(q.id)
        elif f_norm and cluster == "below":
            max_f = max(1, int(float(f_norm.warning)) - 1)
            # минимум 1 «да» на домен, чтобы не было нулей по категориям
            must_keep: set[int] = set()
            for qs in by_domain.values():
                present = [q.id for q in qs if q.id in yes_ids]
                if present:
                    must_keep.add(rng.choice(present))
                elif qs:
                    must_keep.add(qs[0].id)
            if len(yes_ids) > max_f:
                extra = [i for i in yes_ids if i not in must_keep]
                rng.shuffle(extra)
                budget = max(0, max_f - len(must_keep))
                yes_ids = set(must_keep) | set(extra[:budget])
            yes_ids |= must_keep
            if not yes_ids and questions:
                yes_ids.add(rng.choice(questions).id)
        elif cluster == "mixed":
            # Гарантируем минимум 1 «да» в каждом домене
            for qs in by_domain.values():
                if qs and not any(q.id in yes_ids for q in qs):
                    yes_ids.add(qs[0].id)

        scale_yes = {
            o.value: o
            for o in SurveyScaleOption.objects.filter(survey_type=st, value__in=[1, 2])
        }
        answers = []
        for q in questions:
            if q.id in yes_ids:
                opt = scale_yes[rng.choice([1, 2])]
            else:
                opt = fail_opt
            answers.append(
                Answer(
                    session=session,
                    question=q,
                    selected_scale_option=opt,
                    score=float(opt.score),
                )
            )
        Answer.objects.bulk_create(answers)

    def _fill_rcdi_answers(
        self,
        session: SurveySession,
        st: SurveyType,
        age: float,
        sex: Literal["M", "F"],
        cluster: ClusterKind,
        pass_opt: SurveyScaleOption,
        fail_opt: SurveyScaleOption,
        rng: random.Random,
    ) -> None:
        questions = list(
            Question.objects.filter(survey_type=st, is_active=True)
            .exclude(category="")
            .order_by("order", "id")
        )
        by_cat: dict[str, list[Question]] = defaultdict(list)
        for q in questions:
            by_cat[(q.category or "").strip().upper()].append(q)

        if cluster == "mixed":
            cat_plan = _pick_mixed_domain_plan(sorted(by_cat.keys()), rng)
        elif cluster == "above":
            cat_plan = {c: "above" for c in by_cat}
        else:
            cat_plan = {c: "below" for c in by_cat}

        yes_ids: set[int] = set()
        for cat, qs in by_cat.items():
            cat_cluster = cat_plan.get(cat, "above" if cluster != "below" else "below")
            norm = pick_closest_by_age(RCDINorm.objects.filter(sex=sex, category=cat), age)
            if not norm:
                n_yes = len(qs) if cat_cluster == "above" else max(1, len(qs) // 4)
            else:
                n_yes = _target_pass_count(
                    n_questions=len(qs),
                    normal=float(norm.normal),
                    warning=float(norm.warning),
                    low=float(norm.low),
                    cluster=cat_cluster,
                    rng=rng,
                )
            for q, is_yes in zip(qs, _assign_yes_no(len(qs), n_yes, rng)):
                if is_yes:
                    yes_ids.add(q.id)

        # Для смешанного: добрать сильные сферы до нормы
        if cluster == "mixed":
            for cat, qs in by_cat.items():
                if cat_plan.get(cat) != "above":
                    continue
                norm = pick_closest_by_age(RCDINorm.objects.filter(sex=sex, category=cat), age)
                if not norm:
                    continue
                need = min(len(qs), int(math.ceil(float(norm.normal))))
                have = sum(1 for q in qs if q.id in yes_ids)
                if have < need:
                    pool = [q for q in qs if q.id not in yes_ids]
                    rng.shuffle(pool)
                    for q in pool[: need - have]:
                        yes_ids.add(q.id)
            for qs in by_cat.values():
                if qs and not any(q.id in yes_ids for q in qs):
                    yes_ids.add(qs[0].id)

        answers = []
        for q in questions:
            if q.id in yes_ids:
                opt = SurveyScaleOption.objects.get(survey_type=st, value=rng.choice([1, 2]))
            else:
                opt = fail_opt
            answers.append(
                Answer(
                    session=session,
                    question=q,
                    selected_scale_option=opt,
                    score=float(opt.score),
                )
            )
        Answer.objects.bulk_create(answers)
