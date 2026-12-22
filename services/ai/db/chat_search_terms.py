"""Which words of a chat search have to appear in a chat's title."""

import re

# Titles are indexed as 2-3 letter n-grams, so a word shorter than that matches nothing.
_MIN_WORD_CHARS = 2
# A search gets slower with every word.
_MAX_WORDS = 16
# Titles match inside words, so these would match "Weather" or "Forecast".
_STOPWORDS = frozenset(
    "a about an and are as at be but by can did do does for from had has have how i in "
    "is it me my of on or our should that the their them then there these they this to "
    "us was we were what when where which who why will with would you your".split()
)
_SEPARATORS = re.compile(r"""[\s.,;:!?()\[\]{}<>"'`“”‘’/\\|_-]+""")


def title_search_words(query: str) -> list[str]:
    words = list(
        dict.fromkeys(
            word
            for word in _SEPARATORS.split(query.lower())
            if len(word) >= _MIN_WORD_CHARS
        )
    )
    meaningful = [word for word in words if word not in _STOPWORDS]
    return (meaningful or words)[:_MAX_WORDS]
