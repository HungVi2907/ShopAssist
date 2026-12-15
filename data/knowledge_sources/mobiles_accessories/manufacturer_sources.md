# Mobile accessory source notes — Golden Subset

Observed: 2026-12-15. Each section applies only to its catalog `product_id`. Only the Logitech section contains verified `manufacturer_doc` facts. The other sections record source gaps for missing-evidence and compatibility evaluation; they must not be ingested as manufacturer facts.

## Logitech AnyAngle for iPad Air 2 — `7a620d67c1514bf522c353d369f01183`

- Catalog name: Logitech Book Cover for Apple iPad Air2; catalog `Model ID = Anyangle` and `Designed for = Apple iPad Air2`.
- Manufacturer source: [Logitech AnyAngle announcement](https://news.logitech.com/press-releases/news-details/2014/The-New-Logitech-AnyAngle-Brings-Flexibility-and-Protection-to-the-iPad-Air-2-and-iPad-mini/default.aspx), opening product description; [Logitech AnyAngle user manual](https://www.logitech.com/assets/52909/2/anyangle-protective-case-with-any-angle-stand.pdf), cover and setup instructions.
- Source kind: `manufacturer_doc`. Logitech identifies AnyAngle as a protective case with an adjustable stand for iPad Air 2 and iPad mini models. For this catalog entry, the iPad Air 2 compatibility claim is supported. Do not infer compatibility with later iPad Air generations.
- Identity limit: the catalog lacks a color-specific Logitech part number; source facts about colors or dimensions must not be transferred to this catalog variant without a matching SKU.

## Nillkin Amazing H for HTC Desire 516 — `3c5e34dc7e1f1169f4364aa52d65938f`

- Catalog `Designed For = Htc Desire 516`; the name says Amazing H tempered glass.
- [Nillkin.org Desire 516 listing](https://nillkin.org/smartphone-accessories/htc-phones-accessories/htc-desire-516-accessories/steclo-nillkin-htc-desire-516) is a vendor listing. Its relationship to the manufacturer is unverified, and the page was not reliably accessible during this review.
- Source status: `retailer_only`. Keep the compatibility claim as `catalog_record` evidence only until a manufacturer source with a matching model is located.

## Nillkin G09 for Samsung Galaxy A3 (A300) — `2974746679c23e8ce1091d74ce2bc366`

- Catalog `Designed For = Samsung Galaxy A3(A300)`; `Model ID = G09`.
- A [vendor listing for Galaxy A3 accessories](https://nillkin.org/smartphone-accessories/samsung-phones-accessories/samsung-galaxy-a3-accessories/nillkin-samsung-galaxy-a3-a300) does not establish that catalog SKU `G09` is the item on that page. It was not reliably accessible during this review.
- Source status: `sku_unverified`. Do not import this listing's product facts or treat a generic A3 fit claim as confirmation for `G09`.

## Nillkin NKL-1282 for Sony Xperia T3 — `4bea023fa7ea97f0b498737bb87d5ae2`

- Catalog `Designed For = Sony Xperia T3`; `Model ID = NKL-1282`.
- A [vendor listing for Xperia T3 accessories](https://nillkin.org/smartphone-accessories/sony-phones-accessories/sony-xperia-t3-accessories/nillkin-sony-xperia-t3) does not link the listed item to catalog SKU `NKL-1282`. It was not reliably accessible during this review.
- Source status: `sku_unverified`. No `manufacturer_doc` fact is approved for this product.

## Samsung pouch for Galaxy Note 510 — `1809e7d5323129665c057c799d7e19f2`

- Catalog `Designed for = Samsung Galaxy Note 510`; `Model ID = EF-SN510BGEGIN`.
- No matching Samsung manufacturer specification was verified. Retail listings with shorter `EF-SN510BGE` identifiers cannot establish exact `EF-SN510BGEGIN` identity.
- Source status: `retailer_only`. Preserve catalog compatibility as catalog evidence, with external confirmation missing.

## ACM TEM1161 for Huawei Honor 6 — `2c6d5f208844efb2e3875b5988098dbd`

- Catalog `Designed For = Huawei Honor 6`; `Model ID = TEM1161`.
- No exact manufacturer specification or reliable external source was located.
- Source status: `no_external_source`. This is an intentional missing-evidence case; do not create an external compatibility claim.
