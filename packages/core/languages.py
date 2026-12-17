"""Supported project languages in their default presentation order."""

from typing import Literal, get_args

Language = Literal["ko", "en", "ja"]
LANGUAGES = get_args(Language)
LANGUAGE_NAMES = {
    "ko": ("Korean", "한국어"),
    "en": ("English", "영어"),
    "ja": ("Japanese", "일본어"),
}
