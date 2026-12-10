"""Gene symbols that a spreadsheet turned into dates (#438).

Excel reads ``SEPT2`` as 2 September and stores a date; the file then shows
``2-Sep`` (or ``Sep-02``, ``2006-09-02``, ``9/2/2006`` once re-saved). About 31% of
papers with Excel gene lists carry such names (Abeysooriya et al., PLoS Comput Biol
2021, doi:10.1371/journal.pcbi.1008984). The affected symbols are those that start
with a month abbreviation and end in a number: SEPT1-14, MARCH1-11, DEC1-2, OCT1-11
and similar.

``date_symbol_candidates`` maps such a date back to the symbols that could have
produced it. The weaver offers those for review; it never picks one.
"""

from __future__ import annotations

import re

# Month -> the symbol prefixes Excel turns into that month: SEPT (septins, now
# SEPTIN) and SEP (SEP15, now SELENOF), MARCH (now MARCHF), OCT (POU factors
# OCT1-11), NOV (now CCN3), DEC (DEC1, DEC2). Other months have no gene family of
# that shape.
MONTH_PREFIXES: dict[int, tuple[str, ...]] = {
    3: ("MARCH",),
    9: ("SEPT", "SEP"),
    10: ("OCT",),
    11: ("NOV",),
    12: ("DEC",),
}
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "march": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
_MON = r"(?P<mon>[A-Za-z]{3,5})"
_DAY = r"(?P<day>\d{1,2})"
_PATTERNS = [
    re.compile(rf"^{_DAY}[-/ ]{_MON}(?:[-/ ]\d{{2,4}})?$"),  # 2-Sep, 02-Sep-2006
    re.compile(rf"^{_MON}[-/ ]{_DAY}$"),  # Sep-02, Sep 2
    re.compile(r"^(?P<year>\d{4})[-/](?P<m>\d{1,2})[-/](?P<day>\d{1,2})$"),  # 2006-09-02
]
_SLASHED = re.compile(r"^(?P<a>\d{1,2})/(?P<b>\d{1,2})/(?P<year>\d{2,4})$")  # 9/2/2006


def _symbols(month: int, day: int) -> list[str]:
    if not 1 <= day <= 31:
        return []
    return [f"{prefix}{day}" for prefix in MONTH_PREFIXES.get(month, ())]


def date_symbol_candidates(text: str) -> list[str]:
    """The gene symbols a spreadsheet could have turned into ``text``; [] if none.

    >>> date_symbol_candidates("2-Sep")
    ['SEPT2', 'SEP2']
    >>> date_symbol_candidates("1-Mar")
    ['MARCH1']
    >>> date_symbol_candidates("TP53")
    []
    """
    value = text.strip()
    for pattern in _PATTERNS:
        match = pattern.match(value)
        if not match:
            continue
        groups = match.groupdict()
        month = int(groups["m"]) if groups.get("m") else _MONTHS.get(groups["mon"].lower())
        if month is None:
            return []
        return _symbols(month, int(groups["day"]))
    match = _SLASHED.match(value)
    if match:
        a, b = int(match["a"]), int(match["b"])
        # US (month/day) and day/month orders are both in use; offer both readings.
        out = _symbols(a, b) + _symbols(b, a)
        return list(dict.fromkeys(out))
    return []
