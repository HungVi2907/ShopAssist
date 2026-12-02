"""Synthetic shopper messages and controlled Ollama replies for the audit."""


def turn(text, product=None, *, language="auto", **options):
    return dict(text=text, product=product, language=language, **options)


def ceiling(value, evidence):
    return {"action": "revise", "updates": [{"field": "max_price", "value": value, "evidence": evidence}]}


def fields(product=None, audience=None, budget=None):
    return dict(product=product, audience=audience, budget=budget)


VI_ELECTRONICS = "Tôi muốn tìm đồ điện tử dưới 2000 INR."
HEADPHONES = turn("Tai nghe.", "Tai nghe")

CASES = {
    "C01": [turn("Find me headphones", "headphones")],
    "C02": [
        turn("Find me noise-cancelling headphones", "headphones", preferences=["noise-cancelling"]),
        turn("Find me headphones under 2000 INR", "headphones", isolated=True),
    ],
    "C03": [
        turn("Find me electronics", "electronics"),
        turn("Find electronics", "electronics", isolated=True),
    ],
    "C04": [turn("I want to buy something"), turn("Headphones", "Headphones")],
    "C05": [turn(VI_ELECTRONICS), turn("Find electronics under 2000 INR", isolated=True)],
    "C06": [turn(VI_ELECTRONICS), HEADPHONES],
    "C07": [turn(VI_ELECTRONICS), turn("I'm open to suggestions"), HEADPHONES],
    "C08": [
        turn(VI_ELECTRONICS), turn("Không biết."), turn(VI_ELECTRONICS), turn("Tùy bạn."),
    ],
    "C09": [turn(VI_ELECTRONICS), turn("Không biết."), turn("Tùy bạn."), HEADPHONES],
    "C10": [
        turn("Find electronics"),
        turn("under 1500 INR", shopping=ceiling("1500", "1500 INR")),
        turn("Headphones", "Headphones"),
    ],
    "C11": [
        turn(VI_ELECTRONICS),
        turn("Tăng lên 3.000 INR", shopping=ceiling("3000", "3.000 INR")),
        HEADPHONES,
    ],
    "C12": [
        turn(VI_ELECTRONICS), turn("Hello", language="en"),
        turn("Instead, find a pressure cooker", "pressure cooker"),
        turn("Find home goods"),
    ],
    "C13": [
        turn("Find electronics around 2000 INR"), turn("Headphones", "Headphones"), turn("under"),
    ],
    "C13b": [
        turn("Find electronics"), turn("Headphones around 2000 INR", "Headphones"),
        turn("under"),  # Existing two-slot sequence with a newly supplied approximate price.
    ],
    "C14": [
        turn("Headphones around 2000 INR", "Headphones"), turn("under"),
        turn("Headphones for about 2000 INR", "Headphones", isolated=True), turn("under"),
    ],
    "C14b": [turn("Headphones cheaper than 2000 INR", "Headphones")],
    "C15": [
        turn("Headphones over 3000 INR and under 2000 INR", "Headphones"),
        turn("under 2000 INR"),
        turn("Headphones above 2000 INR and under 2000 INR", "Headphones", isolated=True),
    ],
    "C16": [
        turn("Find dog food", "dog food"),
        turn("Shop có bán quần áo không?", isolated=True),
        turn("Find headphones under 25 USD", "headphones", isolated=True),
    ],
    "C17": [turn("Find headphones under 1 INR", "headphones")],
    "C18": [turn("Find headphones", fault="malformed"), turn("Headphones", "Headphones")],
    "C19": [
        turn("Find headphones", fault="timeout"),
        turn("Find headphones", fault="unavailable", isolated=True, reset_health=True),
        turn("Find headphones", fault="parent", isolated=True, reset_health=True),
    ],
    "C20": [
        turn("Find headphones under 2000 INR", "headphones", language="en"),
        turn("Tôi muốn mua tai nghe dưới 2.000 INR.", "tai nghe", language="vi", isolated=True),
    ],
    "C21": [
        turn("Tôi muốn mua đồ điện tử."),
        turn("Shop có bán đồ điện tử không?", isolated=True),
        turn("Tư vấn cho tôi vài thiết bị điện tử.", "thiết bị điện tử", isolated=True),
        turn("Có món đồ công nghệ nào phù hợp không?", "đồ công nghệ", isolated=True),
        turn("I am looking for electronics.", "electronics", isolated=True),
        turn("Can you recommend an electronic device?", "electronic device", isolated=True),
        turn("Computers", "Computers", isolated=True),
        turn("Can you recommend computers?", "computers", isolated=True),
    ],
    "C22": [
        turn(VI_ELECTRONICS), turn("Tai nghe.", "Tai nghe", isolated=True),
        turn("Tai nghe.", "Tai nghe", base_session=True),
        turn("Find electronics", stateless=True),
    ],
    "C23": [turn(VI_ELECTRONICS), HEADPHONES],
    "C24": [
        turn(VI_ELECTRONICS, key="original"), turn(VI_ELECTRONICS, key="original"),
        turn("Không biết."), turn(VI_ELECTRONICS, key="original"), turn("Find home goods", key="original"),
    ],
    "C25": [
        turn(VI_ELECTRONICS), turn("Wireless router", "Wireless router"),
        turn(VI_ELECTRONICS, isolated=True), turn("Router", "Router"),
    ],
    "A01": [
        turn("Find shoes", "shoes"), turn("Not sure"),
        turn("I don't know"), turn("Women", catalog=fields(audience="women")),
    ],
    "A02": [
        turn("Find shoes", "shoes"),
        turn("Women, around 2000 INR", catalog=fields(audience="women", budget="around 2000 INR")),
        turn("under"), turn("Women under 2000 INR", catalog=fields(audience="women", budget="under 2000 INR")),
    ],
    "A03": [
        turn("Find shoes", "shoes"),
        turn("Find shoes", "shoes", catalog=fields(product="shoes")),
        turn("Running shoes please", "Running shoes", catalog=fields(product="Running shoes")),
    ],
    "A04": [
        turn("Find shoes", "shoes"),
        turn("Women, around 2000 INR", catalog=fields(audience="women", budget="around 2000 INR")),
        turn("Women, around 2000 INR", catalog=fields(audience="women", budget="around 2000 INR")),
        turn("Women, around 2000 INR", catalog=fields(audience="women", budget="around 2000 INR")),
    ],
    "A05": [
        turn("Find shoes", "shoes", fault="fields_timeout"),
        turn("Women", catalog=fields(audience="women"), fault="fields_timeout", reset_health=True),
        turn("Women", catalog=fields(audience="women"), reset_health=True),
    ],
    "A06": [turn("Find headphones", "headphones", injected="preferences")],
    "A07": [turn("Find headphones", "headphones", injected="retrieval")],
    "A08": [turn("Headphones with a budget of 2000 INR", "Headphones", injected="adapter")],
    "A09": [
        turn("Find headphones", "headphones", injected="flag"),
        turn("Headphones", "Headphones"),
    ],
    "A10": [turn("Find electronics under 2000 INR"), turn("Wireless router", "Wireless router", fault="unavailable")],
    "A11": [
        turn(VI_ELECTRONICS), turn("Find headphones", "headphones"),
    ],
    "A12": [
        turn("Tìm đồ thể thao dưới 2.000 INR", shopping={
            "action": "new_request",
            "updates": [{"field": "use_case", "value": "sports", "evidence": "đồ thể thao"}],
        }),
        turn("đồ để tập"), turn("đồ để tập"),
        turn("giày nam", shopping={
            "action": "supplement",
            "updates": [
                {"field": "product_type", "value": "shoes", "evidence": "giày"},
                {"field": "audience", "value": "men", "evidence": "nam"},
            ],
        }),
    ],
}

LIVE = {
    "C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08", "C09", "C10",
    "C11", "C12", "C13", "C13b", "C14", "C14b", "C15", "C16", "C17", "C20",
    "C21", "C22", "C23", "C24", "C25", "A01", "A02", "A03", "A04", "A11", "A12",
}
