"""Counting the words of a text, the same way for every check that has a length limit."""
from __future__ import annotations

import re

_L = "A-Za-zÀ-ÖØ-öø-ÿ"


def word_count(text: str) -> int:
    return len(re.findall(rf"[{_L}0-9]+", text))
