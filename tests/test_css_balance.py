import os
import re
import unittest

CSS = os.path.join(os.path.dirname(__file__), "..", "web", "src", "tokens.css")


class CssBalanceTest(unittest.TestCase):
    def test_every_block_is_closed(self):
        with open(CSS, encoding="utf-8") as fh:
            css = re.sub(r"/\*.*?\*/", "", fh.read(), flags=re.S)
        depth = 0
        for number, line in enumerate(css.splitlines(), 1):
            depth += line.count("{") - line.count("}")
            self.assertGreaterEqual(depth, 0, "extra } at line %d" % number)
        self.assertEqual(depth, 0, "a block is never closed")


if __name__ == "__main__":
    unittest.main()
