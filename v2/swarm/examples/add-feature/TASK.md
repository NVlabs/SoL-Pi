# Add frequency statistics and a command-line interface to textstats

1. In `textstats.py`, add `top_words(text, n=10, stopwords=None)`. It returns the `n` most frequent
   words as a list of `(word, count)` pairs, most frequent first, ties broken alphabetically.
   `stopwords` is an optional collection of words to leave out (case-insensitive).
2. Add `textstats_cli.py`: `python3 textstats_cli.py FILE [--top N] [--stopwords FILE] [--json]`
   prints the word count and the top words. With `--json` it prints one JSON object
   `{"words": <count>, "top": [[word, count], ...]}`. Reading `-` means standard input.
   It exits with status 2 and a short message when FILE does not exist.
3. Add unit tests for both, including the edge cases (empty text, n larger than the number of
   distinct words, stopwords, ties, the missing-file error).

Keep the existing functions and their behaviour unchanged. Standard library only.
