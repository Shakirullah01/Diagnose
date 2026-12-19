"""Survey category codes and Russian display labels (KID / RCDI)."""

KID_CATEGORY_CODES = ("F", "COG", "MOT", "LAN", "SEL", "SOC")

RCDI_CATEGORY_CODES = ("SO", "SE", "GR", "FI", "EX", "LA")

KID_CATEGORY_LABELS: dict[str, str] = {
    "F": "Сводный показатель",
    "COG": "Когнитивное развитие",
    "MOT": "Двигательное развитие",
    "LAN": "Развитие речи",
    "SEL": "Самообслуживание",
    "SOC": "Социальное взаимодействие",
}

RCDI_CATEGORY_LABELS: dict[str, str] = {
    "SO": "Социальная сфера",
    "SE": "Самообслуживание",
    "GR": "Крупная моторика",
    "FI": "Мелкая моторика",
    "EX": "Экспрессивная речь",
    "LA": "Понимание речи",
}

STATUS_NORMAL = "норма"
STATUS_BORDERLINE = "пограничное состояние"
STATUS_RISK = "зона риска"
