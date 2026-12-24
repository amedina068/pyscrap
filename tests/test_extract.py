import pytest

from pyscrap.extract import RuleError, extract

PAGE = """
<html><head><title>T</title>
<script type="application/ld+json">{"@type": "Product", "sku": "1"}</script></head>
<body>
  <h1 class="name">  Spider-Man
     Figure </h1>
  <ul class="cards">
    <li class="card"><a href="/p/1">One</a><span class="price">$10</span></li>
    <li class="card"><a href="/p/2">Two</a><span class="price">$20</span></li>
  </ul>
  <div class="desc">Hello <script>var x = 1;</script>world</div>
  <a class="mail" href="mailto:a@b.c">mail</a>
</body></html>
"""


def test_text_shortcut_is_clean_text():
    assert extract(PAGE, {"name": "h1.name"}) == {"name": "Spider-Man Figure"}


def test_attribute_shortcut():
    assert extract(PAGE, {"href": ".card a@href"}) == {"href": "/p/1"}


def test_at_sign_inside_brackets_is_part_of_selector():
    assert extract(PAGE, {"m": 'a[href*="@"]'}) == {"m": "mail"}


def test_list_and_missing_values():
    out = extract(
        PAGE,
        {
            "links": {"selector": ".card a", "type": "list", "output": "@href"},
            "none_item": "h9",
            "none_attr": "h9@href",
            "none_list": {"selector": "h9", "type": "list"},
        },
    )
    assert out == {"links": ["/p/1", "/p/2"], "none_item": None, "none_attr": None, "none_list": []}


def test_nested_rules():
    out = extract(
        PAGE,
        {
            "cards": {
                "selector": ".card",
                "type": "list",
                "output": {"title": "a", "url": "a@href", "price": ".price"},
            }
        },
    )
    assert out["cards"] == [
        {"title": "One", "url": "/p/1", "price": "$10"},
        {"title": "Two", "url": "/p/2", "price": "$20"},
    ]


def test_nested_rule_can_match_its_own_element():
    out = extract(
        PAGE,
        {
            "links": {
                "selector": ".card a",
                "type": "list",
                "output": {"anchor": "a", "href": "a@href"},
            }
        },
    )
    assert out["links"][0] == {"anchor": "One", "href": "/p/1"}


def test_text_skips_script_and_html_is_outer():
    out = extract(
        PAGE,
        {
            "desc": ".desc",
            "ld": {
                "selector": 'script[type="application/ld+json"]',
                "type": "list",
                "output": "html",
            },
            "ld_text": 'script[type="application/ld+json"]',
        },
    )
    assert out["desc"] == "Hello world"
    assert out["ld"][0].startswith("<script")
    assert '"sku": "1"' in out["ld"][0]
    assert out["ld_text"] == ""


def test_clean_false_keeps_whitespace():
    out = extract(PAGE, {"n": {"selector": "h1", "clean": False}})
    assert out["n"].startswith("  Spider-Man\n")


def test_xpath_selector():
    assert extract(PAGE, {"t": "//h1"}) == {"t": "Spider-Man Figure"}


def test_bad_rules():
    with pytest.raises(RuleError):
        extract(PAGE, {"x": {"output": "text"}})
    with pytest.raises(RuleError):
        extract(PAGE, {"x": {"selector": "h1", "output": "markdown"}})


@pytest.mark.parametrize(
    "selector",
    [
        '//p[re:test(., "^(a+)+$")]',
        '//p[re:match(., "(a+)+$")]',
        '//p[re:replace(., "a", "g", "b")]',
        "set:distinct(//p)",
    ],
)
def test_xpath_exslt_extensions_are_refused(selector):
    # The EXSLT regex functions run a backtracking regex that can take minutes
    # and holds the GIL. The rule must fail fast with a RuleError (400).
    page = "<p>" + "a" * 5 + "!</p>"
    with pytest.raises(RuleError, match=r"is not valid"):
        extract(page, {"x": {"selector": selector, "selector_type": "xpath"}})


def test_xpath_exslt_refused_in_nested_rules():
    rules = {"rows": {"selector": "li", "type": "list", "output": {"x": '//p[re:test(., "a")]'}}}
    with pytest.raises(RuleError, match=r"is not valid"):
        extract("<ul><li><p>a</p></li></ul>", rules)


# Synthetic store pages with the shapes that real product listings use.
PRODUCT_GRID = """
<ul class="productGrid">
  <li class="product"><a href="/p/1"><h3 class="card-title">Figure One</h3></a></li>
  <li class="product"><a href="/p/2"><h3 class="card-title">Figure Two</h3></a></li>
  <li class="product"><a href="/p/3"><h3 class="card-title"> Figure
      Three </h3></a></li>
</ul>
"""


def test_product_grid_list_of_nested_items():
    out = extract(
        PRODUCT_GRID,
        {
            "items": {
                "selector": "ul.productGrid li.product",
                "type": "list",
                "output": {"url": "a@href", "title": ".card-title"},
            }
        },
    )
    assert out["items"] == [
        {"url": "/p/1", "title": "Figure One"},
        {"url": "/p/2", "title": "Figure Two"},
        {"url": "/p/3", "title": "Figure Three"},
    ]


def test_listing_permalinks_as_attribute_list():
    page = '<div><a class="permalink" href="/a">A</a><a href="/x">X</a><a class="permalink" href="/b">B</a></div>'
    out = extract(page, {"links": {"selector": "a.permalink", "type": "list", "output": "@href"}})
    assert out["links"] == ["/a", "/b"]
