import unittest

from bench.prefix import Probe, byte_split, experiment


class PrefixReplay(unittest.TestCase):
    def test_prefixes(self):
        checker = Probe("fn int twice int a return + a a fn bool main int x return ?")
        for example in (b"<", b"<=", b"<= (t", b"<= (twice x", b"<= (twice x) -", b"== 1 1"):
            self.assertTrue(checker.potential(example), example)
        self.assertFalse(checker.accepts(b"<= (twice x) -"))
        self.assertTrue(checker.accepts(b"<= (twice x) -7"))
        self.assertFalse(checker.potential(b"<= (twice true "))
        self.assertTrue(checker.potential(b"<= (twice true ", typed=False))
        self.assertFalse(checker.potential(b"true test"))
        self.assertFalse(checker.potential(b"== 0 1 # comment"))

    def test_replay(self):
        result = experiment(byte_split)
        self.assertEqual((result["accepted"], result["rejected"]), (15, 45))
        self.assertGreater(result["typed"], result["syntax"])
        self.assertGreater(result["typed_suffix"], result["syntax_suffix"])
