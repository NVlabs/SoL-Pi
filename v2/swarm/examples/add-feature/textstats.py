"""Small text statistics library used by the example task."""
import re


def words(text):
    """Lowercase words in order of appearance."""
    return re.findall(r"[a-z']+", text.lower())


def word_count(text):
    return len(words(text))
