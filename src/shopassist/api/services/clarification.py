"""Python policy for issuing and counting clarification questions."""

from __future__ import annotations

from unicodedata import combining, normalize

from shopassist.api.schemas import ClarificationDetails
from shopassist.api.services.shopping_request import MAX_CLARIFICATION_QUESTIONS, PendingQuestion, ShoppingRequest
from shopassist.llm.normalization import CATEGORY_SYNONYM_MAP
from shopassist.llm.transformation import normalize_product_input

_VAGUE_REPLIES = frozenset({
    "loại nào cũng được", "gì cũng được", "chưa rõ", "chưa biết", "không biết", "tùy bạn",
    "something nice", "anything", "anything is fine", "not sure", "i don't know",
})
_VI_GREETINGS = frozenset({"chào bạn", "xin chào", "chào shop", "chao ban", "xin chao"})
_EN_GREETINGS = frozenset({"hi", "hello", "hey", "hello there"})
_VI_GROUPS = {"Electronics": "đồ điện tử", "Accessories": "phụ kiện", "Home goods": "đồ gia dụng"}
_GROUP_EXAMPLES = {
    "Electronics": (("tai nghe", "bàn phím"), ("headphones", "a keyboard")),
    "Accessories": (("túi chống sốc laptop", "sạc dự phòng"), ("a laptop sleeve", "a power bank")),
    "Home goods": (("nồi áp suất", "gối"), ("a pressure cooker", "a pillow")),
}


def _message(text: str) -> str:
    return " ".join(normalize_product_input(text).casefold().split()).strip(" .?!")


def is_vague_reply(text: str) -> bool:
    return _message(text) in _VAGUE_REPLIES


def greeting_overview(text: str, language: str) -> str | None:
    message = _message(text)
    if message not in _VI_GREETINGS and message not in _EN_GREETINGS:
        return None
    if language == "vi" or (language == "auto" and message in _VI_GREETINGS):
        return "Chào bạn! Bạn cứ gửi tên sản phẩm bạn muốn tìm nhé."
    return "Hello! Send me the name of a product you'd like to find."


def question_language(text: str, language: str) -> str:
    text = text.casefold()
    return "vi" if language == "vi" or (
        language == "auto" and ("đ" in text or any(combining(c) for c in normalize("NFD", text)))
    ) else "en"


def clarify_request(request: ShoppingRequest, language: str, *, wording: str | None = None) -> tuple[
    ShoppingRequest, ClarificationDetails, str,
]:
    """Choose a question for a grounded blocker and apply the shared turn limit."""
    field = request.unresolved_field
    if field is None:
        raise ValueError("Clarification requires an unresolved field")
    source = request.clarification_source or request.evidence.get("use_case")
    vietnamese = question_language(source.text if source else "", language) == "vi"
    first, second, waiting = _messages(request, vietnamese)
    if request.questions_asked >= MAX_CLARIFICATION_QUESTIONS:
        updated = request.model_copy(update={
            "lifecycle": "waiting_for_input", "clarification_field": field, "pending_question": None,
        })
        return updated, ClarificationDetails(
            mode="waiting_for_input", field=field, questions_asked=request.questions_asked, questions_this_turn=0,
        ), waiting

    question = wording or (first if request.questions_asked == 0 else second)
    updated = request.model_copy(update={
        "lifecycle": "clarifying", "clarification_field": field,
        "pending_question": PendingQuestion(field=field, text=question),
        "questions_asked": request.questions_asked + 1,
    })
    return updated, ClarificationDetails(
        mode="ask", field=field, question=question, questions_asked=updated.questions_asked, questions_this_turn=1,
    ), question


def _messages(request: ShoppingRequest, vietnamese: bool) -> tuple[str, str, str]:
    if request.unresolved_field == "audience":
        if vietnamese:
            return (
                "Bạn muốn xem sản phẩm dành cho ai?",
                "Bạn có thể chọn đối tượng hoặc trả lời ‘loại nào cũng được’.",
                "Khi sẵn sàng, gửi đối tượng hoặc trả lời ‘loại nào cũng được’.",
            )
        return (
            "Who are you shopping for?",
            "Choose an audience or reply ‘any’.",
            "When ready, send an audience or reply ‘any’.",
        )
    if request.unresolved_field == "max_price":
        if vietnamese:
            return (
                "Bạn muốn đặt trần ngân sách theo cách nào?",
                "Giá đúng bằng ngân sách có được tính không? Trả lời ‘tối đa’ nếu có hoặc ‘dưới’ nếu muốn giá thấp hơn.",
                "Khi sẵn sàng, bạn có thể gửi ‘dưới’, ‘tối đa’ hoặc một mức trần mới kèm cách tính.",
            )
        return (
            "How should I apply your price ceiling?",
            "Should the exact amount count? Reply ‘up to’ to include it or ‘under’ for a strictly lower price.",
            "When ready, send ‘under’, ‘up to’, or a new price ceiling with its boundary.",
        )
    if request.fields.use_case == "sports":
        if vietnamese:
            return (
                "Bạn muốn tìm loại đồ thể thao nào, chẳng hạn giày hay dụng cụ tập?",
                "Bạn muốn giày thể thao nam, giày thể thao nữ hay dụng cụ như tạ tay?",
                "Khi sẵn sàng, bạn có thể gửi loại đồ thể thao cụ thể, ví dụ giày thể thao nam.",
            )
        return (
            "What kind of sports gear are you looking for, such as shoes or training equipment?",
            "Are you looking for men's sports shoes, women's sports shoes, or equipment such as dumbbells?",
            "When ready, send the exact type of sports gear, for example men's sports shoes.",
        )

    group = request.clarification_group or "products"
    examples = _GROUP_EXAMPLES.get(group)
    if examples:
        a, b = examples[0 if vietnamese else 1]
    else:
        products = tuple(name for name, category in CATEGORY_SYNONYM_MAP.items() if category == group)
        a, b = products[:2] if len(products) >= 2 else ("a product type", "a specific product name")
    if vietnamese:
        return (
            f"Bạn muốn tìm loại {_VI_GROUPS.get(group, 'sản phẩm')} nào?",
            f"Bạn muốn tìm {a}, {b} hay một sản phẩm cụ thể khác?",
            f"Khi sẵn sàng, hãy gửi tên loại sản phẩm, ví dụ {a}.",
        )
    return (
        f"What type of product are you looking for in {group}?",
        f"Are you looking for {a}, {b}, or another specific product?",
        f"When ready, send the specific product type, for example {a}.",
    )
