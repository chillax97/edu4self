import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
PROTOCOL = os.path.join(ENGINE, "docs", "PROTOCOL.md")
CHECK_INBOX_PROTOCOL = os.path.join(ENGINE, "plugin", "skills", "check-inbox", "PROTOCOL.md")
WRITE_LESSON = os.path.join(ENGINE, "plugin", "skills", "write-lesson", "SKILL.md")


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def bullets(text):
    return [part for part in re.split(r"(?m)^(?=\s*-\s)", text) if part.strip()]


def step(text, start_marker, end_marker):
    return text.split(start_marker, 1)[1].split(end_marker, 1)[0]


class WriteLessonStep4FadingTest(unittest.TestCase):
    def setUp(self):
        self.step4 = step(read_text(WRITE_LESSON), "4. **Write the page**", "5. **Branches**")

    def fading_bullet(self):
        found = [b for b in bullets(self.step4) if re.search(r"fad(?:e|ing)", b, re.I)]
        self.assertEqual(len(found), 1, "expected one worked-example fading bullet in Step 4")
        return found[0]

    def test_fading_moves_through_three_steps_before_closed_book_exercises(self):
        chunk = self.fading_bullet().lower()
        self.assertIn("worked example", chunk)
        self.assertRegex(chunk, r"complete\s+worked\s+example")
        self.assertRegex(chunk, r"partial\s+completion")
        self.assertIn("closed-book", chunk)

    def test_partial_step_uses_existing_quiz_or_trace_predict_step(self):
        chunk = self.fading_bullet()
        lower = chunk.lower()
        self.assertIn(".quiz", lower)
        self.assertIn("predict", lower)
        self.assertRegex(lower, r"never\s+(?:a\s+)?new\s+widget|no\s+new\s+widget")

    def test_fading_is_skipped_without_a_multi_step_procedure(self):
        lower = self.fading_bullet().lower()
        self.assertIn("skip", lower)
        self.assertIn("multi-step procedure", lower)
        self.assertRegex(lower, r"skip[^.]*multi-step|no\s+multi-step")


class WriteLessonStep4TransferExerciseTest(unittest.TestCase):
    def setUp(self):
        self.step4 = step(read_text(WRITE_LESSON), "4. **Write the page**", "5. **Branches**")

    def exercises_bullet(self):
        found = [b for b in bullets(self.step4)
                 if "Exercises (submit these from the dashboard)" in b]
        self.assertEqual(len(found), 1, "expected one Exercises bullet in Step 4")
        return found[0]

    def test_exercises_include_one_transfer_problem_on_the_same_skill(self):
        lower = self.exercises_bullet().lower()
        self.assertIn("transfer", lower)
        self.assertIn("same skill", lower)
        self.assertRegex(lower, r"not\s+an?\s+extra")

    def test_transfer_reverses_calculation_only_when_taught_or_practised(self):
        lower = self.exercises_bullet().lower()
        self.assertIn("reverse", lower)
        self.assertRegex(lower, r"reverse[^.]{0,400}(?:teach|practis|practic)")
        self.assertRegex(lower, r"(?:only\s+when|when\s+(?:the\s+page\s+)?(?:teach|practis|practic))")

    def test_transfer_stays_inside_teach_before_you_test(self):
        lower = self.exercises_bullet().lower()
        self.assertIn("teach before you test", lower)


class WriteLessonStep5RedoTest(unittest.TestCase):
    def setUp(self):
        self.step5 = step(read_text(WRITE_LESSON), "5. **Branches**", "6. **Write the answer key**")

    def redo_bullet(self):
        found = [b for b in bullets(self.step5) if re.search(r"\*\*Redo\*\*", b)]
        self.assertEqual(len(found), 1, "expected one Redo bullet in Step 5")
        return found[0]

    def test_redo_checks_grade_errors_missing_and_profile(self):
        lower = self.redo_bullet().lower()
        self.assertIn("questions[].errors", lower)
        self.assertIn("questions[].missing", lower)
        self.assertIn("profile.json", lower)

    def test_redo_refutes_recorded_wrong_belief_on_a_different_concrete_case(self):
        lower = self.redo_bullet().lower()
        self.assertIn("refut", lower)
        self.assertRegex(lower, r"different concrete case")
        self.assertRegex(lower, r"wrong (?:belief|model)")
        self.assertRegex(lower, r"when[^.]{0,300}record|record[^.]{0,300}(?:wrong|misconception)")

    def test_redo_never_invents_a_misconception(self):
        lower = self.redo_bullet().lower()
        self.assertRegex(lower, r"never invent|do not invent|never fabricat")
        self.assertIn("misconception", lower)

    def test_redo_never_quotes_original_question_answers_or_key_points(self):
        lower = self.redo_bullet().lower()
        self.assertIn("quote", lower)
        self.assertIn("original question", lower)
        self.assertIn("answers", lower)
        self.assertRegex(lower, r"key points?")


class ProtocolLessonPracticeTest(unittest.TestCase):
    def setUp(self):
        text = read_text(PROTOCOL)
        self.section = text.split("## 7. Answer keys", 1)[1].split("## 8.", 1)[0]

    def paragraphs(self):
        return [p.strip() for p in self.section.split("\n\n") if p.strip()]

    def test_taught_before_tested_paragraph_remains_intact(self):
        taught = [p for p in self.paragraphs() if "**Taught before tested.**" in p]
        self.assertEqual(len(taught), 1)
        self.assertIn("A lesson exercise may only need what the learner was taught:", taught[0])
        self.assertIn("Probes are exempt: they test before teaching on purpose.", taught[0])

    def test_lesson_practice_paragraph_sits_right_after_taught_before_tested(self):
        paras = self.paragraphs()
        taught_idx = [i for i, p in enumerate(paras) if "**Taught before tested.**" in p][0]
        practice_idx = [i for i, p in enumerate(paras) if p.startswith("**Lesson practice.**")]
        self.assertEqual(len(practice_idx), 1, "expected one **Lesson practice.** paragraph")
        held_idx = [i for i, p in enumerate(paras) if "**A held-back task.**" in p][0]
        self.assertEqual(practice_idx[0], taught_idx + 1)
        self.assertLess(practice_idx[0], held_idx)

    def test_lesson_practice_paragraph_is_two_or_three_sentences(self):
        para = [p for p in self.paragraphs() if p.startswith("**Lesson practice.**")][0]
        plain = para.replace("*", "").strip()
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", plain) if s.strip()]
        self.assertIn(len(sentences), (2, 3), plain)

    def test_lesson_practice_covers_fading_transfer_and_redo(self):
        para = [p for p in self.paragraphs() if p.startswith("**Lesson practice.**")][0].lower()
        self.assertRegex(para, r"fad(?:e|ing)")
        self.assertIn("worked example", para)
        self.assertIn("partial completion", para)
        self.assertRegex(para, r"\.quiz|predict")
        self.assertIn("closed-book", para)
        self.assertIn("changed setting", para)
        self.assertIn("taught before tested", para)
        self.assertIn("different concrete case", para)
        self.assertIn("misconception", para)
        self.assertIn("questions[].errors", para)
        self.assertIn("questions[].missing", para)
        self.assertIn("invent", para)


class CheckInboxProtocolCopyTest(unittest.TestCase):
    def test_check_inbox_protocol_is_byte_identical_to_protocol(self):
        with open(PROTOCOL, "rb") as fh:
            doc = fh.read()
        with open(CHECK_INBOX_PROTOCOL, "rb") as fh:
            inbox = fh.read()
        self.assertEqual(doc, inbox)


if __name__ == "__main__":
    unittest.main()
