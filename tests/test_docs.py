import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import docs_check

ROOT = os.path.dirname(HERE)


class DocsTest(unittest.TestCase):
    def test_docs_name_only_what_the_code_has(self):
        problems = docs_check.check(ROOT)
        self.assertEqual(problems, [], "Docs drift from the code:\n" + "\n".join(problems))
