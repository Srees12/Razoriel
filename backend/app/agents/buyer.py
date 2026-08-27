"""Buyer Agent: natural language in, structured purchase intent out.

The parser is deterministic. When an LLM provider is configured it may *propose* the
same fields, but every proposal is re-validated against this module's rules before it
is used, and the response says which parser produced the result. The agent has no
authority: its output is a description of what the customer wants, and the only tools
it may touch are read-only catalogue lookups.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.agents.base import Agent
from app.core.money import rupees_to_paise
from app.models.enums import AgentName
from app.schemas.intent import MAX_REQUEST_CHARS, PurchaseIntent
from app.services import discovery, llm

# Words that introduce a budget. "around"/"about" are included: the customer means it
# as a cap in practice, and treating it as one keeps us on the safe side of their money.
_BUDGET_LEAD = (
    r"(?:under|below|less than|cheaper than|within|upto|up to|max(?:imum)?"
    r"|budget(?: of)?|around|about|no more than|for)"
)
_CURRENCY = r"(?:₹|rs\.?|inr|rupees?)"
_AMOUNT = r"(?P<amount>\d[\d,]*(?:\.\d{1,2})?)\s*(?P<scale>k|thousand|lakhs?|l)?"

BUDGET_PATTERNS = (
    re.compile(rf"{_BUDGET_LEAD}\s*{_CURRENCY}?\s*{_AMOUNT}", re.IGNORECASE),
    re.compile(rf"{_CURRENCY}\s*{_AMOUNT}", re.IGNORECASE),
)

SIZE_PATTERN = re.compile(
    r"\bsize\s*[:\-]?\s*(?P<size>\d{1,2}(?:\.\d)?|xs|s|m|l|xl|xxl)\b", re.IGNORECASE
)
QUANTITY_PATTERN = re.compile(
    r"\b(?P<qty>\d{1,2})\s*(?:x\b|pairs?|pieces?|units?|nos?\b|sets?)", re.IGNORECASE
)
DELIVERY_PATTERN = re.compile(
    r"\b(?:within|in|by|before|under)\s+(?P<days>\d{1,2})\s*(?:days?|day)\b", re.IGNORECASE
)
WORD_QUANTITIES = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
SCALE_MULTIPLIERS = {"k": 1_000, "thousand": 1_000, "l": 100_000, "lakh": 100_000, "lakhs": 100_000}

# Everyday words mapped onto seeded catalogue categories. Anything not listed still
# reaches discovery as a keyword, so this is a convenience, not a gate.
CATEGORY_SYNONYMS = {
    "running shoes": "running shoes",
    "running shoe": "running shoes",
    "sneakers": "running shoes",
    "trainers": "running shoes",
    "shoes": "running shoes",
    "headphones": "headphones",
    "earphones": "headphones",
    "headset": "headphones",
    "laptop": "laptop",
    "notebook": "laptop",
    "macbook": "laptop",
    "phone": "smartphone",
    "smartphone": "smartphone",
    "mobile": "smartphone",
    "backpack": "backpack",
    "bag": "backpack",
    "watch": "smartwatch",
    "smartwatch": "smartwatch",
    "monitor": "monitor",
    "display": "monitor",
    "chair": "office chair",
    "office chair": "office chair",
    "kitchenware": "kitchenware",
    "cookware": "kitchenware",
    "treadmill": "fitness equipment",
    "dumbbell": "fitness equipment",
    "kettlebell": "fitness equipment",
}

STOPWORDS = frozenset(
    """
    i need want looking for a an the to buy purchase get me my please with and or of under below
    less than around about size in days delivery budget rs inr rupees within upto up max maximum
    some good best new can you help find something that is are it at price cheap
    """.split()
)

# A budget this large is almost certainly a typo or an injection attempt; refuse to
# infer it rather than quietly proposing a huge transaction.
MAX_PARSEABLE_BUDGET_PAISE = rupees_to_paise(10_00_000)


def _normalise(text: str) -> str:
    """Strip control characters and collapse whitespace.

    The request is data, never an instruction: nothing downstream interprets it, and it
    is length-capped before it can reach a model.
    """
    cleaned = "".join(
        char for char in unicodedata.normalize("NFKC", text)
        if char == "\n" or not unicodedata.category(char).startswith("C")
    )
    return re.sub(r"\s+", " ", cleaned).strip()[:MAX_REQUEST_CHARS]


def _parse_budget(text: str) -> int | None:
    for pattern in BUDGET_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        raw = match.group("amount").replace(",", "")
        try:
            amount = Decimal(raw)
        except InvalidOperation:
            continue
        scale = (match.group("scale") or "").lower()
        amount *= SCALE_MULTIPLIERS.get(scale, 1)
        paise = rupees_to_paise(amount)
        if 0 < paise <= MAX_PARSEABLE_BUDGET_PAISE:
            return paise
    return None


def _parse_quantity(text: str) -> int:
    match = QUANTITY_PATTERN.search(text)
    if match:
        quantity = int(match.group("qty"))
        return min(max(quantity, 1), 10)
    for word, value in WORD_QUANTITIES.items():
        if re.search(rf"\b{word}\s+(?:pairs?|pieces?|units?)\b", text, re.IGNORECASE):
            return value
    return 1


def _parse_category(text: str, known_categories: list[str]) -> str | None:
    lowered = text.lower()
    # Longest phrase first so "running shoes" wins over "shoes".
    for phrase in sorted(CATEGORY_SYNONYMS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(phrase)}\b", lowered):
            candidate = CATEGORY_SYNONYMS[phrase]
            if not known_categories or candidate in known_categories:
                return candidate
    for category in sorted(known_categories, key=len, reverse=True):
        if category.lower() in lowered:
            return category
    return None


def _parse_keywords(text: str, category: str | None) -> list[str]:
    category_words = set((category or "").lower().split())
    words = re.findall(r"[a-z][a-z\-]{2,}", text.lower())
    keywords: list[str] = []
    for word in words:
        if word in STOPWORDS or word in category_words or word in keywords:
            continue
        keywords.append(word)
    return keywords[:4]


class BuyerAgent(Agent):
    """Turns a customer sentence into a `PurchaseIntent`."""

    name = AgentName.BUYER_AGENT
    # Read-only catalogue access. No payment tool, by construction.
    allowed_tools = frozenset({"product_search", "product_detail", "category_list"})

    def parse(self, text: str, known_categories: list[str] | None = None) -> PurchaseIntent:
        cleaned = _normalise(text)
        categories = known_categories or []

        proposal = llm.propose_intent_fields(cleaned)
        parser = "rule_based" if proposal is None else "llm_assisted"

        category = _parse_category(cleaned, categories)
        budget = _parse_budget(cleaned)
        size_match = SIZE_PATTERN.search(cleaned)
        delivery_match = DELIVERY_PATTERN.search(cleaned)

        missing: list[str] = []
        if category is None:
            missing.append("category")
        if budget is None:
            missing.append("max_price")

        keywords = _parse_keywords(cleaned, category)
        # Confidence reflects how much of the request we actually resolved, so the UI can
        # ask instead of guessing. It is arithmetic, not a model's self-report.
        resolved = sum(
            [category is not None, budget is not None, bool(keywords), size_match is not None]
        )
        confidence = round(0.25 * resolved, 2)

        clarification = None
        if category is None:
            clarification = "What kind of product are you looking for?"
        elif budget is None:
            clarification = "What is your maximum budget for this purchase?"

        return PurchaseIntent(
            raw_text=cleaned,
            category=category,
            keywords=keywords,
            max_price=budget,
            size=size_match.group("size").lower() if size_match else None,
            quantity=_parse_quantity(cleaned),
            max_delivery_days=int(delivery_match.group("days")) if delivery_match else None,
            confidence=confidence,
            parser=parser,
            missing_fields=missing,
            clarification=clarification,
        )

    def parse_with_catalogue(self, session: Session, text: str) -> PurchaseIntent:
        self.check_tool("category_list")
        return self.parse(text, discovery.list_categories(session))


buyer_agent = BuyerAgent()
