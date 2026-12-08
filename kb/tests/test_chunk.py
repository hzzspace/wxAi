import unittest

from wxai_kb.chunk import chunk_text, html_to_text


class TestHtml(unittest.TestCase):
    def test_strips_script_and_entities(self):
        raw = "<div>退款 <b>7</b> 天&amp;到账</div><script>alert(1)</script><p>第二段</p>"
        text = html_to_text(raw)
        self.assertIn("退款 7 天&到账", text)
        self.assertIn("第二段", text)
        self.assertNotIn("alert", text)
        self.assertNotIn("<div>", text)

    def test_br_and_list(self):
        text = html_to_text("<p>A</p><br/><li>B</li><li>C</li>")
        self.assertIn("A", text)
        self.assertIn("- B", text)
        self.assertIn("- C", text)


class TestChunk(unittest.TestCase):
    def test_basic_chunking_and_meta(self):
        text = "\n".join(f"第{i}段内容，包含一些说明文字。" for i in range(10))
        chunks = chunk_text(text, "doc1", {"title": "t"}, max_chars=60, overlap=10)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0].id, "doc1_c0")
        self.assertEqual(chunks[0].meta["title"], "t")
        for c in chunks:
            self.assertLessEqual(len(c.text), 80)

    def test_ids_unique(self):
        chunks = chunk_text("段落一。\n段落二。\n段落三。", "d", max_chars=8, overlap=0)
        ids = [c.id for c in chunks]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
