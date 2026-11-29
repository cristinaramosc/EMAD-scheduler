"""Utilitats compartides per al concepte de quadrimestre (1Q/2Q).

Aquest mòdul substitueix la lògica que abans vivia només dins
`constraints/group_conflict.py`, perquè ara també la necessita el CRUD
(per construir l'etiqueta d'assignatura que arriba al motor) i qualsevol
altre punt que hagi de saber si un grup/assignatura pertany a un
quadrimestre concret.

Col·loca aquest fitxer a `backend/scheduler_engine/quarter_utils.py`
(o on tingueu la resta d'utilitats de domini) i actualitza els imports
a `group_conflict.py` per apuntar-hi, en lloc de mantenir una còpia.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Optional, Tuple

_QUARTER_1Q = "1q"
_QUARTER_2Q = "2q"


@lru_cache(maxsize=1024)
def quarter_suffix(text: Optional[str]) -> Optional[str]:
    """Retorna '1q' o '2q' si el text conté aquest marcador com a paraula
    sencera (independent de majúscules/minúscules), tant si hi és al final
    ("Metodologia 2Q") com al principi ("1Q Proj UF1"), o None en cas
    contrari. Es fa servir un límit de paraula perquè no confongui codis
    com "UF1" amb el marcador "1Q"."""
    value = (text or "").strip().lower()
    if not value:
        return None
    if re.search(r"(?:^|\s)1q(?:\s|$)", value):
        return _QUARTER_1Q
    if re.search(r"(?:^|\s)2q(?:\s|$)", value):
        return _QUARTER_2Q
    return None


@lru_cache(maxsize=1024)
def strip_quarter_suffix(text: Optional[str]) -> str:
    """Retorna el text sense el marcador 1Q/2Q (si en té, al principi o al
    final), amb espais nets."""
    value = (text or "").strip()
    if not value:
        return value
    without_suffix = re.sub(r"(?i)(?:^|\s)([12]q)(?:\s|$)", " ", value)
    return re.sub(r"\s+", " ", without_suffix).strip()


@lru_cache(maxsize=1024)
def normalize_group_name(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


@lru_cache(maxsize=1024)
def group_names(text: Optional[str]) -> Tuple[str, ...]:
    """Retorna els noms de grup individuals d'un camp que pot contenir
    diversos grups separats per coma (p.ex. 'GI, GP'), normalitzats.
    Igual que `teacher_names`, però per a grups."""
    if not text:
        return ()
    parts = [normalize_group_name(part) for part in str(text).split(",")]
    unique: list[str] = []
    seen = set()
    for part in parts:
        if part and part not in seen:
            seen.add(part)
            unique.append(part)
    return tuple(unique)


def with_quarter_suffix(base_name: str, quarter: Optional[str]) -> str:
    """Construeix l'etiqueta d'assignatura que ha de veure el motor de
    col·locació, a partir del nom net (vingui del CRUD, amb el seu ID
    propi) i el periode ('1Q', '2Q' o None per anual).

    Fes servir això quan construeixis el `metadata["subject"]` que
    s'envia al TeachingBlock/ScheduledActivity, perquè el motor pugui
    seguir detectant parelles 1Q/2Q pel sufix del text sense necessitat
    que `subject_id` deixi de ser un identificador net.
    """
    base = (base_name or "").strip()
    if not quarter:
        return base
    normalized = quarter.strip().upper()
    if normalized not in {"1Q", "2Q"}:
        raise ValueError("quarter must be '1Q', '2Q' or falsy for anual")
    return f"{base} {normalized}"


@lru_cache(maxsize=1024)
def parent_and_quarter(group: Optional[str], subject: Optional[str]) -> Tuple[str, Optional[str]]:
    """Retorna (grup_pare, marcador_de_quadrimestre) per a una combinació
    de grup + assignatura. El marcador es dedueix primer del nom del grup
    (compatibilitat amb dades antigues on encara porti el sufix); si el
    grup no en té, es dedueix del nom de l'assignatura — que és el cas
    esperat per a dades noves creades pel CRUD."""
    group_text = (group or "").strip()
    group_quarter = quarter_suffix(group_text)
    if group_quarter is not None:
        return normalize_group_name(strip_quarter_suffix(group_text)), group_quarter

    return normalize_group_name(group_text), quarter_suffix(subject)


@lru_cache(maxsize=4096)
def is_valid_quarter_pair(
    first_group: Optional[str],
    first_subject: Optional[str],
    second_group: Optional[str],
    second_subject: Optional[str],
) -> bool:
    """Dues activitats poden coexistir a la mateixa franja horària si una
    és 1Q i l'altra 2Q, i comparteixen ALGUN grup pare — no cal que els
    grups siguin idèntics: p.ex. 'GI' (1Q) i 'GI, GP' (2Q) són vàlids
    perquè GI és comú a totes dues, encara que a la segona també hi
    assisteixi GP. Poden ser assignatures completament diferents
    (p.ex. 'FOL 1Q' i 'Anglès 2Q'), ja que en un grup no hi ha mai
    classe simultània de 1Q i 2Q: només compten com la mateixa franja.
    """
    parent_a, quarter_a = parent_and_quarter(first_group, first_subject)
    parent_b, quarter_b = parent_and_quarter(second_group, second_subject)
    if not (quarter_a is not None and quarter_b is not None and quarter_a != quarter_b):
        return False

    names_a = set(group_names(parent_a)) or {parent_a}
    names_b = set(group_names(parent_b)) or {parent_b}
    return bool(names_a & names_b)


def quarter_pair_indexes(items):
    """Parelles 1Q/2Q que han d'anar alineades.

    `items` és una llista de (grup, assignatura, professors, durada); els
    elements amb durada `None` s'ignoren. Retorna parelles d'índexs (a, b), a < b.

    Criteri (el mateix per al solver i per a l'alineació posterior):
      1. Un 1Q i un 2Q amb algun professor en comú i algun grup en comú.
      2. Per a cada grup, els 1Q i 2Q que hi han quedat sense parella (dins
         d'aquell grup) s'aparellen encara que tinguin un altre professor,
         preferint la mateixa durada. Dins d'un grup una activitat només té
         una parella; però una 2Q compartida (GI+GP) pot quedar alineada
         alhora amb la 1Q de cada grup."""
    info = []
    for group, subject, teachers, duration in items:
        parent, quarter = parent_and_quarter(group, subject)
        names = set(group_names(parent)) or {parent}
        info.append((quarter if duration is not None else None, names, set(teachers or ()), duration))

    pairs = []
    seen = set()
    matched = set()  # (índex, grup) ja aparellat dins d'aquell grup

    def add(a, b, groups):
        key = (min(a, b), max(a, b))
        if key not in seen:
            seen.add(key)
            pairs.append(key)
        for name in groups:
            matched.add((a, name))
            matched.add((b, name))

    for a in range(len(info)):
        for b in range(a + 1, len(info)):
            quarter_a, names_a, teachers_a, _ = info[a]
            quarter_b, names_b, teachers_b, _ = info[b]
            if quarter_a is None or quarter_b is None or quarter_a == quarter_b:
                continue
            shared = names_a & names_b
            if shared and teachers_a & teachers_b:
                add(a, b, shared)

    for group in sorted({name for _q, names, _t, _d in info for name in names}):
        ones = [i for i, x in enumerate(info) if x[0] == "1q" and group in x[1] and (i, group) not in matched]
        twos = [i for i, x in enumerate(info) if x[0] == "2q" and group in x[1] and (i, group) not in matched]
        for one in ones:
            if not twos:
                break
            two = min(twos, key=lambda t: (info[t][3] != info[one][3], t))
            twos.remove(two)
            add(one, two, (group,))
    return pairs

