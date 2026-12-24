import unittest
from inline_presentation import editorial_html, inline_blocks, restore_inline, equivalent_rich
from newsroom import sanitize, editorial_draft_html, editorial_body_changed, text_from_html
from stage_copy import render_body, BodyPolicy

CARD = ('<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_START -->'
        '<aside class="tct-related-inline" data-tct-recirculation="inline" aria-label="Related local reporting">'
        '<span class="tct-related-inline-label">ALSO READ</span>'
        '<a href="/articles/2026-12-01-related.html" data-tct-recirculation-link="inline">Related article'
        '<span aria-hidden="true"> &rarr;</span></a></aside>'
        '<!-- TCT_ARTICLE_INLINE_RECOMMENDATION_END -->')
BODY = '<p>First paragraph.</p>\n' + CARD + '\n<p>Second paragraph.</p>'
PAGE = '<div class="article-body">' + BODY + '</div>'

class InlinePresentationTests(unittest.TestCase):
    def test_legacy_headline_only_saved_body(self):
        legacy = '<p>First paragraph.</p>' + sanitize(CARD) + '<p>Second paragraph.</p>'
        article = {"source_html": PAGE, "body": text_from_html(BODY)}
        draft = {"body_html": legacy, "body": text_from_html(legacy)}
        self.assertNotIn("ALSO READ", sanitize(PAGE, extract=True))
        self.assertNotIn("ALSO READ", article["body"])
        self.assertNotIn("ALSO READ", editorial_draft_html(article, draft))
        self.assertFalse(editorial_body_changed(article, draft))

    def test_actual_body_edit_preserves_card_outside_paragraph(self):
        edited = '<p>First paragraph, updated.</p><p>Second paragraph.</p>'
        rendered = render_body(BODY, edited, False)
        self.assertEqual(inline_blocks(rendered), [CARD])
        self.assertEqual(editorial_html(rendered), edited)
        self.assertEqual(rendered, restore_inline(BODY, edited))
        self.assertEqual(rendered, '<p>First paragraph, updated.</p>' + CARD + '<p>Second paragraph.</p>')
        BodyPolicy(editorial_html(rendered))

    def test_unknown_comments_and_forged_card_stay_blocked(self):
        for bad in ('<!-- real editorial marker -->',
                    CARD.replace('data-tct-recirculation="inline"', 'data-tct-recirculation="unknown"')):
            self.assertEqual(editorial_html(bad), bad)
            with self.assertRaises(ValueError):
                render_body('<p>Before</p>'+bad+'<p>After</p>', '<p>Changed</p>', False)

    def test_inline_spaces_are_not_insignificant(self):
        self.assertFalse(equivalent_rich('<p><b>A</b> <b>B</b></p>', '<p><b>A</b><b>B</b></p>'))

if __name__ == "__main__":
    unittest.main()
