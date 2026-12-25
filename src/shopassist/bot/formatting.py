"""HTML formatting and inline keyboard builders for ShopAssist Telegram messages."""

from __future__ import annotations

import html
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from shopassist.core.urls import http_url

PHOTO_CAPTION_LIMIT = 1024
TEXT_MESSAGE_LIMIT = 4096
NEW_PRODUCT_CALLBACK = "new_product"

_OUTCOME_BADGES = {
    "needs_clarification": "❓ <b>Clarification Needed</b>",
    "insufficient_evidence": "ℹ️ <b>Limited Evidence</b>",
    "answered": "✅ <b>ShopAssist Answer</b>",
}


def _esc(value: object) -> str:
    return html.escape(str(value or ""), quote=False)


def _format_inr(amount: float | int | None) -> str | None:
    if amount is None:
        return None
    value = float(amount)
    if value <= 0:
        return None
    if value.is_integer():
        return f"₹{int(value):,}"
    return f"₹{value:,.2f}"


def format_price_line(product: dict) -> str | None:
    """Return formatted price string with optional strikethrough retail price and discount %."""
    discounted = product.get("discounted_price")
    retail = product.get("retail_price")
    disc_str = _format_inr(discounted)
    if not disc_str:
        return None
    if retail is not None and discounted is not None and float(retail) > float(discounted) > 0:
        retail_str = _format_inr(retail)
        pct = round((float(retail) - float(discounted)) / float(retail) * 100)
        if pct > 0:
            return f"{disc_str} <s>{retail_str}</s> (-{pct}%)"
        return f"{disc_str} <s>{retail_str}</s>"
    return disc_str


def _format_rating(product: dict) -> str | None:
    rating = product.get("rating")
    if rating is None:
        return None
    return f"⭐ {float(rating):.1f}/5"


def format_product_card(product: dict, *, prompt: str | None = None, max_length: int = PHOTO_CAPTION_LIMIT) -> str:
    """Format a rich HTML product summary card."""
    name = product.get("product_name") or "Selected Product"
    lines = [f"🛍 <b>{_esc(name)}</b>"]

    meta_parts = []
    if category := product.get("category"):
        meta_parts.append(_esc(category))
    if brand := product.get("brand"):
        meta_parts.append(_esc(brand))
    if meta_parts:
        lines.append("🏷 " + " · ".join(meta_parts))

    stat_parts = []
    if price := format_price_line(product):
        stat_parts.append(f"💰 {price}")
    if rating := _format_rating(product):
        stat_parts.append(rating)
    if stat_parts:
        lines.append("  |  ".join(stat_parts))

    if prompt:
        lines.append(f"\n<i>{_esc(prompt)}</i>")

    rendered = "\n".join(lines)
    if len(rendered) <= max_length:
        return rendered

    # Fallback: truncate product name before escaping so HTML tags stay valid
    overhead = len(rendered) - len(_esc(name)) + 3
    budget = max(20, max_length - overhead)
    short_name = _esc(str(name)[:budget].rstrip() + "...")
    lines[0] = f"🛍 <b>{short_name}</b>"
    return "\n".join(lines)[:max_length]


def format_comparison_card(products: list[dict], *, prompt: str | None = None) -> str:
    """Format a numbered HTML summary card for 2 to 5 products."""
    lines = [f"⚖️ <b>Comparing {len(products)} Products</b>"]
    for idx, product in enumerate(products, 1):
        name = _esc(product.get("product_name") or f"Product {idx}")
        price = format_price_line(product)
        rating = _format_rating(product)
        extras = [part for part in (price, rating) if part]
        suffix = f" — {' · '.join(extras)}" if extras else ""
        lines.append(f"{idx}. <b>{name}</b>{suffix}")
    if prompt:
        lines.append(f"\n<i>{_esc(prompt)}</i>")
    return "\n".join(lines)[:TEXT_MESSAGE_LIMIT]


def format_album_caption(index: int, product: dict) -> str:
    """Format a concise HTML caption for a comparison album photo."""
    name = str(product.get("product_name") or f"Product #{index}")
    price = format_price_line(product)
    suffix = f"\n💰 {price}" if price else ""
    header_prefix = f"<b>#{index} "
    header_suffix = "</b>"
    max_name_len = max(20, PHOTO_CAPTION_LIMIT - len(header_prefix) - len(header_suffix) - len(suffix) - 10)
    short_name = name if len(name) <= max_name_len else name[:max_name_len].rstrip() + "..."
    return f"{header_prefix}{_esc(short_name)}{header_suffix}{suffix}"


def _format_body_text(raw_text: str) -> str:
    """Escape body text and polish bullet points for Telegram HTML."""
    lines = []
    for line in raw_text.strip().splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("- ", "* ")):
            lines.append("• " + _esc(stripped[2:]))
        else:
            lines.append(_esc(line))
    return "\n".join(lines)


def deduplicate_source_ids(turn: dict) -> list[str]:
    """Extract unique non-empty fact/rubric citation IDs preserving order."""
    citations = turn.get("citations") or []
    return list(
        dict.fromkeys(
            str(citation.get("fact") or citation.get("rubric"))
            for citation in citations
            if citation.get("fact") or citation.get("rubric")
        )
    )


def format_advice_reply(turn: dict, *, comparison: bool = False, max_length: int = TEXT_MESSAGE_LIMIT) -> str:
    """Format an advisory turn reply with status badge, clean body, and collapsible sources."""
    outcome = turn.get("outcome") or "answered"
    if comparison and outcome == "answered":
        badge = "⚖️ <b>Comparison</b>"
    else:
        badge = _OUTCOME_BADGES.get(outcome, _OUTCOME_BADGES["answered"])

    source_ids = deduplicate_source_ids(turn)
    sources_block = ""
    if source_ids:
        codes = ", ".join(f"<code>{_esc(sid)}</code>" for sid in source_ids)
        sources_block = f"\n\n<blockquote expandable>📚 <b>Sources ({len(source_ids)})</b>\n{codes}</blockquote>"

    raw_reply = str(turn.get("reply_text") or "")
    body = _format_body_text(raw_reply)
    full = f"{badge}\n\n{body}{sources_block}"
    if len(full) <= max_length:
        return full

    # Truncate raw reply text before escaping so HTML tags are never split
    overhead = len(badge) + 2 + len(sources_block) + 4
    body_budget = max(40, max_length - overhead)
    truncated_raw = raw_reply[:body_budget].rstrip()
    # Account for HTML entity expansion (& -> &amp;, etc.)
    while truncated_raw and len(_format_body_text(truncated_raw)) + overhead > max_length:
        truncated_raw = truncated_raw[:-20].rstrip()
    body = _format_body_text(truncated_raw) + "..."
    result = f"{badge}\n\n{body}{sources_block}"
    if len(result) <= max_length:
        return result
    # If sources_block itself pushed over limit, drop sources_block rather than breaking HTML
    return f"{badge}\n\n{body}"[:max_length]


def format_one_shot_caption(product: dict, turn: dict) -> str | None:
    """Combine compact product header and advice reply if it fits Telegram's 1024-char photo caption."""
    header = format_product_card(product, max_length=320)
    advice = format_advice_reply(turn, comparison=False, max_length=PHOTO_CAPTION_LIMIT)
    combined = f"{header}\n\n{advice}"
    if len(combined) <= PHOTO_CAPTION_LIMIT:
        return combined
    return None


def format_welcome_message() -> str:
    """Return HTML welcome instructions for /start."""
    return (
        "👋 <b>Welcome to ShopAssist</b>\n\n"
        "I provide grounded product advice, compatibility checks, and side-by-side comparisons "
        "for <b>Computers</b>, <b>Mobiles &amp; Accessories</b>, and <b>Watches</b>.\n\n"
        "<b>How to start:</b>\n"
        "• Send a <b>product ID or URL</b> (with or without a question)\n"
        "• <code>/select &lt;product ID or URL&gt;</code> — select a product\n"
        "• <code>/compare &lt;ref1&gt; &lt;ref2&gt; [ref3...] [-- question]</code> — compare 2–5 products\n"
        "• <code>/new</code> — clear the current product and start fresh"
    )


def format_error_message(title: str, detail: str | None = None) -> str:
    """Return an HTML-safe error notice."""
    if detail:
        clean = re.sub(r"\s+", " ", detail).strip()[:300]
        return f"⚠️ <b>{_esc(title)}</b>\n{_esc(clean)}"
    return f"⚠️ <b>{_esc(title)}</b>"


def build_product_keyboard(products: list[dict]) -> InlineKeyboardMarkup:
    """Build inline action buttons for selected product(s) and starting a new session."""
    url_buttons: list[InlineKeyboardButton] = []
    valid_products = [
        (idx, p, http_url(p.get("product_url")))
        for idx, p in enumerate(products, 1)
    ]
    valid_links = [(idx, p, url) for idx, p, url in valid_products if url]

    if len(products) == 1 and valid_links:
        _, _, url = valid_links[0]
        url_buttons.append(InlineKeyboardButton("🔗 View Product", url=url))
    elif len(products) > 1 and valid_links:
        for idx, _, url in valid_links[:5]:
            url_buttons.append(InlineKeyboardButton(f"🔗 #{idx}", url=url))

    new_button = InlineKeyboardButton("🔄 New Product", callback_data=NEW_PRODUCT_CALLBACK)
    if len(products) == 1 and len(url_buttons) == 1:
        return InlineKeyboardMarkup([[url_buttons[0], new_button]])
    rows = []
    if url_buttons:
        rows.append(url_buttons)
    rows.append([new_button])
    return InlineKeyboardMarkup(rows)
