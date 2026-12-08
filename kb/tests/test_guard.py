import unittest

from wxai_kb.guard import check_answer, redact


class TestGuard(unittest.TestCase):
    def test_unsupported_number(self):
        v = check_answer("退款需要 99 个工作日", "退款需要 7 个工作日")
        rules = [x.rule for x in v]
        self.assertIn("numbers", rules)

    def test_supported_number_passes(self):
        v = check_answer("退款需要 7 个工作日", "退款需要 7 个工作日")
        self.assertEqual([x for x in v if x.rule == "numbers"], [])

    def test_promise_word(self):
        v = check_answer("我们保证明天一定到账", "退款将在 7 个工作日内到账")
        rules = [x.rule for x in v]
        self.assertIn("promise", rules)

    def test_entity_case_insensitive(self):
        v = check_answer("Zoho CRM 支持导入", "zoho crm 支持从 CSV 导入", entities=["Zoho CRM"])
        self.assertEqual([x for x in v if x.rule == "entities"], [])

    def test_entity_missing(self):
        v = check_answer("Zoho CRM 支持导入", "Zoho Desk 支持从 CSV 导入", entities=["Zoho CRM"])
        self.assertIn("entities", [x.rule for x in v])

    def test_privacy_redact(self):
        text = "请联系 13812345678 或身份证 110101199001011234"
        self.assertNotIn("13812345678", redact(text))
        self.assertIn("138****5678", redact(text))

    def test_length_soft(self):
        v = check_answer("啊" * 400, "啊" * 400)
        self.assertTrue(any(x.rule == "length" and x.severity == "soft" for x in v))


if __name__ == "__main__":
    unittest.main()
