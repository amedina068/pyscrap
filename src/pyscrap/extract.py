"""ScrapingBee `extract_rules`, run locally.

Callers send the rules that ScrapingBee documents at
https://www.scrapingbee.com/documentation/data-extraction/ and read the JSON
result. This module must return the same JSON shape:

- A string rule is a shortcut: "h1" is the text of the first match, and
  "a@href" is the href attribute of the first match.
- A dict rule has `selector`, `selector_type` (auto, css, xpath), `type`
  (item, list), `output` (text, html, @attr, or a nested dict of rules) and
  `clean` (default true).
- `html` is the outer HTML of the element.
- `text` does not include the contents of <script> and <style>. To read
  ld+json, use `output: html`.
- An item with no match is null. A list with no match is [].
- A nested rule can match the element that holds it. For example, a list of
  "a" elements with the nested rule {"anchor": "a"} gives the text of each "a".
"""

import re
from collections.abc import Iterator
from typing import Any

from lxml import etree
from parsel import Selector
from parsel.csstranslator import HTMLTranslator

_SKIP_TEXT = {"script", "style", "noscript", "template"}
_WS = re.compile(r"\s+")
_translator = HTMLTranslator()


class RuleError(ValueError):
    """The extract_rules value is not valid."""


class _Selector(Selector):
    """A parsel Selector with no EXSLT prefixes.

    parsel binds the `re` and `set` prefixes by default. The EXSLT regex
    functions run a backtracking regex that can take minutes and holds the
    GIL, so one rule can stop the server. Without the prefixes, an XPath that
    uses them is not valid. XPath 1.0 cannot bind a prefix in the expression.
    """

    _default_namespaces: dict[str, str] = {}  # noqa: RUF012 - parsel reads this class attribute


def extract(html: str, rules: dict[str, Any], base_url: str | None = None) -> dict[str, Any]:
    if not isinstance(rules, dict):
        raise RuleError("extract_rules must be a JSON object")
    root = _Selector(text=html, base_url=base_url or "")
    try:
        return _apply(root, rules)
    except RecursionError:
        raise RuleError("extract_rules is nested too deeply") from None


def _apply(node: Selector, rules: dict[str, Any]) -> dict[str, Any]:
    return {name: _rule(node, name, rule) for name, rule in rules.items()}


def _normalize(name: str, rule: Any) -> dict[str, Any]:
    if isinstance(rule, str):
        selector, output = rule, "text"
        # "a@href" is the attribute shortcut. An "@" inside brackets belongs
        # to the selector, for example a[href*="@"].
        at = rule.rfind("@")
        if at > 0 and "]" not in rule[at:] and not rule.startswith("/"):
            selector, output = rule[:at], rule[at:]
        return {"selector": selector, "output": output, "type": "item", "clean": True}
    if isinstance(rule, dict):
        if "selector" not in rule:
            raise RuleError(f"rule {name!r} has no selector")
        for field in ("selector", "selector_type", "type"):
            if field in rule and not isinstance(rule[field], str):
                raise RuleError(f"rule {name!r} has a {field} that is not a string")
        return {
            "selector": rule["selector"],
            "selector_type": rule.get("selector_type", "auto"),
            "output": rule.get("output", "text"),
            "type": rule.get("type", "item"),
            "clean": rule.get("clean", True),
        }
    raise RuleError(f"rule {name!r} must be a string or an object")


def _rule(node: Selector, name: str, raw: Any) -> Any:
    rule = _normalize(name, raw)
    if rule["type"] not in ("item", "list"):
        raise RuleError(f"rule {name!r} has an unknown type {rule['type']!r}")

    matches = _select(node, rule["selector"], rule.get("selector_type", "auto"))
    if rule["type"] == "item":
        return _output(matches[0], rule) if matches else None
    return [_output(m, rule) for m in matches]


def _select(node: Selector, selector: str, selector_type: str) -> list[Selector]:
    is_xpath = selector_type == "xpath" or (selector_type == "auto" and selector.startswith("/"))
    try:
        if is_xpath:
            return list(node.xpath(selector))
        found = list(node.css(selector))
    except RecursionError:
        raise
    except Exception as exc:  # parsel raises several exception types for a bad selector
        raise RuleError(f"selector {selector!r} is not valid: {exc}") from exc

    if not found and _matches_self(node, selector):
        return [node]
    return found


def _matches_self(node: Selector, css: str) -> bool:
    if not isinstance(node.root, etree._Element):
        return False
    try:
        return bool(node.root.xpath(_translator.css_to_xpath(css, prefix="self::")))
    except Exception:  # noqa: BLE001 - a selector that cannot match the element alone
        # A selector with a combinator ("div a") cannot match the element alone.
        return False


def _output(el: Selector, rule: dict[str, Any]) -> Any:
    output = rule["output"]
    if isinstance(output, dict):
        return _apply(el, output)
    if not isinstance(output, str):
        raise RuleError(f"output {output!r} is not supported")
    if output.startswith("@"):
        return el.attrib.get(output[1:])
    if output == "html":
        return el.get()
    if output == "text":
        return _text(el, clean=rule["clean"])
    raise RuleError(f"output {output!r} is not supported")


def _text(el: Selector, *, clean: bool) -> str:
    root = el.root
    text = "".join(_itertext(root)) if isinstance(root, etree._Element) else str(root)
    return _WS.sub(" ", text).strip() if clean else text


def _itertext(element: etree._Element) -> Iterator[str]:
    tag = element.tag if isinstance(element.tag, str) else ""
    if tag.lower() in _SKIP_TEXT:
        return
    if isinstance(element.tag, str) and element.text:
        yield element.text
    for child in element:
        yield from _itertext(child)
        if child.tail:
            yield child.tail
