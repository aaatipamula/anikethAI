import pytest

from ext.html_parser import HtmlToMarkdown

parse = HtmlToMarkdown.parse_html


@pytest.mark.parametrize(
    "html, expected",
    [
        ("plain text", "plain text"),
        ("", ""),
        ("<b>bold</b>", "**bold**"),
        ("<strong>bold</strong>", "**bold**"),
        ("<i>it</i> and <em>em</em>", "*it* and *em*"),
        ("<s>a</s><strike>b</strike><del>c</del>", "~~a~~~~b~~~~c~~"),
        ("<u>under</u>", "__under__"),
        ("<code>x = 1</code>", "`x = 1`"),
        ("<pre>line1\nline2</pre>", "```\nline1\nline2\n```"),
        ("<h1>Title</h1>", "# Title"),
        ("<h2>Sub</h2>", "## Sub"),
        ("<h3>Third</h3>", "### Third"),
        ("<h5>Deep</h5>", "### Deep"),
        ("a<br>b", "a\nb"),
        ("a<br/>b", "a\nb"),
        ("<hr>", "---"),
        ("<blockquote>quoted</blockquote>", "> quoted"),
        ("&amp; &lt;tag&gt; &quot;", '& <tag> "'),
        ("<span>unknown</span> <div>tags</div>", "unknown tags"),
    ],
)
def test_inline_conversion(html, expected):
    assert parse(html) == expected


class TestLinks:
    def test_link_with_text(self):
        assert parse('<a href="https://x.com">X</a>') == "[X](https://x.com)"

    def test_link_text_equal_to_href_is_bare(self):
        assert parse('<a href="https://x.com">https://x.com</a>') == "https://x.com"

    def test_link_with_formatted_text(self):
        assert parse('<a href="/u"><b>bold</b> link</a>') == "[**bold** link](/u)"

    def test_link_without_href(self):
        assert parse("<a>text</a>") == "[text]()"

    def test_link_inside_paragraph(self):
        html = '<p>See <a href="https://e.com/a">this</a> now</p>'
        assert parse(html) == "See [this](https://e.com/a) now"


class TestLists:
    def test_unordered(self):
        assert parse("<ul><li>a</li><li>b</li></ul>") == "- a\n- b"

    def test_ordered(self):
        assert parse("<ol><li>a</li><li>b</li><li>c</li></ol>") == "1. a\n2. b\n3. c"

    def test_nested_ordered_counters_are_independent(self):
        html = "<ol><li>a<ol><li>x</li><li>y</li></ol></li><li>b</li></ol>"
        assert parse(html) == "1. a\n1. x\n2. y\n2. b"

    def test_list_item_outside_list(self):
        assert parse("<li>lonely</li>") == "- lonely"


class TestWhitespace:
    def test_paragraphs_collapse_blank_lines(self):
        assert parse("<p>one</p><p>two</p>") == "one\n\ntwo"

    def test_many_breaks_collapse_to_one_blank_line(self):
        assert parse("a<br><br><br><br>b") == "a\n\nb"

    def test_strips_surrounding_whitespace(self):
        assert parse("\n\n  <p>x</p>  \n") == "x"


def test_hacker_news_style_description():
    html = (
        '<p>Article URL: <a href="https://example.com/post">https://example.com/post</a></p>'
        '<p>Comments URL: <a href="https://news.ycombinator.com/item?id=1">'
        "https://news.ycombinator.com/item?id=1</a></p><p>Points: 120</p>"
    )
    assert parse(html) == (
        "Article URL: https://example.com/post\n\n"
        "Comments URL: https://news.ycombinator.com/item?id=1\n\n"
        "Points: 120"
    )


def test_parser_instances_are_independent():
    assert parse("<b>a") == "**a"
    assert parse("b") == "b"
