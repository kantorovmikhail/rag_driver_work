from __future__ import annotations

import hashlib
from uuid import UUID


GIVEN_NAMES = (
    "Илья", "Максим", "Никита", "Артём", "Михаил", "Денис", "Павел", "Андрей",
    "Роман", "Егор", "Кирилл", "Данияр", "Тимур", "Нурлан", "Арман", "Аян",
    "Руслан", "Азамат", "Ерлан", "Олжас", "Айгерим", "Алия", "Динара", "Мадина",
    "Анастасия", "Мария", "Ольга", "Екатерина", "София", "Елена", "Виктория", "Диана",
)

FAMILY_NAMES = (
    "Кузнецов", "Соколов", "Попов", "Лебедев", "Козлов", "Новиков", "Морозов",
    "Волков", "Захаров", "Павлов", "Семёнов", "Голубев", "Виноградов", "Богданов",
    "Воробьёв", "Фёдоров", "Михайлов", "Беляев", "Тарасов", "Комаров", "Орлов",
    "Андреев", "Макаров", "Николаев", "Ахметов", "Жумабаев", "Садыков", "Омаров",
    "Ким", "Тлеубаев", "Нуртаев", "Алиев", "Байжанов", "Каримов", "Исабаев",
    "Абдрахманов", "Есенов", "Мусин", "Жаксылыков", "Турсынов",
)


def assign_synthetic_names(driver_ids: list[UUID] | tuple[UUID, ...]) -> dict[UUID, tuple[str, str]]:
    """Assign deterministic fictional names, avoiding duplicates within each batch."""
    combinations = len(GIVEN_NAMES) * len(FAMILY_NAMES)
    identities: dict[UUID, tuple[str, str]] = {}
    used: set[tuple[str, str]] = set()

    for driver_id in sorted(set(driver_ids), key=lambda value: value.hex):
        digest = hashlib.sha256(
            f"gps-track-rag.synthetic-driver-identity.v1/{driver_id}".encode("utf-8")
        ).digest()
        start = int.from_bytes(digest[:8], "big") % combinations
        selected = start
        for offset in range(combinations):
            candidate = (start + offset) % combinations
            name = (
                GIVEN_NAMES[candidate // len(FAMILY_NAMES)],
                FAMILY_NAMES[candidate % len(FAMILY_NAMES)],
            )
            if name not in used:
                selected = candidate
                used.add(name)
                break
        else:
            name = (
                GIVEN_NAMES[selected // len(FAMILY_NAMES)],
                FAMILY_NAMES[selected % len(FAMILY_NAMES)],
            )
        identities[driver_id] = name
    return identities


def format_driver_code(number: int) -> str:
    if number < 1:
        raise ValueError("Driver code numbers start at 1.")
    return f"DR-{number:03d}"
