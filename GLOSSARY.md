# ShopAssist

ShopAssist helps a shopper find products in a catalog and explains the recommendations with catalog evidence.

## Shopping conversation

**Shopping session** — The conversation in which a shopper can send multiple **Shopping turns** and refine an active **Shopping request**.

**Shopping turn** — One shopper message and the corresponding recommendation, clarification, or other outcome.
_Avoid_ — Shopping request when referring to a single message.

**Shopping request** — The shopper’s active product goal and the confirmed fields accumulated across **Shopping turns**.
_Avoid_ — Session, query.

**Field evidence** — Shopper wording that supports a confirmed field on a **Shopping request**. A **Price bound** can draw its amount and operator from different **Shopping turns**.

**Pending question** — An unanswered clarification about one field of the **Shopping request**.

## Catalog and recommendation

**Catalog group** — A broad shopper label such as electronics or home goods, which may include several **Catalog categories**.

**Catalog category** — A catalog classification such as Footwear or Computers. A **Product type** gives a more specific description of what the shopper is looking for.

**Product type** — The kind of item requested, such as headphones or sports shoes.

**Audience** — The intended wearer or user, when the catalog supplies evidence that a product is suitable for them.

**Price bound** — An INR amount and an operator that establishes how the amount limits the catalog price.

**Hard constraint** — A condition every recommended product must satisfy, such as a **Price bound** or a minimum rating.

**Soft preference** — A desirable product attribute that can affect ordering among products that satisfy the **Hard constraints**.

**Catalog evidence** — A fact from the product record that supports a product match or a claim in its recommendation.
