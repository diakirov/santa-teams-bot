"""Жеребкування кільцем: ніхто не дарує собі, кожен отримує рівно один подарунок."""

import random


def make_pairs(player_ids: list[int]) -> list[tuple[int, int]]:
    """Повертає список (хто дарує, кому дарує). Потрібно щонайменше 2 учасники."""
    if len(player_ids) < 2:
        raise ValueError("Для жеребкування потрібно щонайменше 2 учасники")
    shuffled = list(player_ids)
    random.shuffle(shuffled)
    return [
        (shuffled[i], shuffled[(i + 1) % len(shuffled)])
        for i in range(len(shuffled))
    ]


def order_as_chain(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Ті самі пари, але ланцюжком: А→Б, Б→В, В→А. Лише для показу.

    Починає з першої пари списку. Якщо кілець кілька або ланцюжок обірваний —
    іде далі з першої ще не показаної пари, жодну не губить.
    """
    receiver_of = dict(pairs)
    ordered: list[tuple[int, int]] = []
    for start, _ in pairs:
        giver = start
        while giver in receiver_of:
            receiver = receiver_of.pop(giver)
            ordered.append((giver, receiver))
            giver = receiver
    return ordered
