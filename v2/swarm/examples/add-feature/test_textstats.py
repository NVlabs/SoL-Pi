import unittest

from textstats import word_count, words


class Existing(unittest.TestCase):
    def test_words(self):
        self.assertEqual(words("It's a test. A TEST!"), ["it's", 'a', 'test', 'a', 'test'])

    def test_word_count(self):
        self.assertEqual(word_count('one two  three'), 3)


if __name__ == '__main__':
    unittest.main()
