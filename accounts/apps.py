from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"
    verbose_name = "Пользователи"

    def ready(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        field_labels = {
            "is_staff": "Доступ к админ-панели",
            "is_active": "Активен",
            "date_joined": "Дата регистрации",
            "last_login": "Последний вход",
            "is_superuser": "Суперпользователь",
            "first_name": "Имя",
            "last_name": "Фамилия",
            "password": "Пароль",
            "groups": "Группы",
            "user_permissions": "Права доступа",
        }
        for name, label in field_labels.items():
            try:
                User._meta.get_field(name).verbose_name = label
            except Exception:
                pass
