# Watch manufacturer source notes — Golden Subset

Observed: 2026-12-15. `source_kind`: `manufacturer_doc` for each manufacturer page below. Sections are scoped to exact catalog `product_id` and style code. The conflict cases are actual catalog/manufacturer discrepancies; no manufacturer values were fabricated for evaluation.

## Sonata 7007YL08 — `40efb9474b44fba54b5d2a8df121d727`

- Catalog has `Style Code = 7007YL08` but almost no other specifications.
- Manufacturer source: [Sonata 7007YL08 product specifications](https://www.sonatawatches.in/product/sonata-black-dial-analog-watch-for-men-7007yl08.html), `Product Specifications`.
- Verified facts: black dial, rectangular metal case, quartz analog movement, case length 35.40 mm, width 25.40 mm, thickness 7.42 mm, 12-month movement warranty.
- Evaluation purpose: missing catalog evidence that is present in a manufacturer source. The source does not state water resistance; do not infer a rating.

## Sonata 7007YL07 — `24d6b00833b6c67d977eaf59053ed873`

- Catalog has `Style Code = 7007YL07`, `Dial Color = Gold`, and `Strap Material = Leather Strap`.
- Manufacturer source: [Titan/Sonata 7007YL07 product specifications](https://www.titan.co.in/product/sonata-quartz-analog-watch-for-men-champagne-dial-with-leather-strap-7007yl07.html), `Product Specification`.
- Verified facts: champagne dial, brown leather strap, quartz analog movement, rectangular metal case, case length 35.40 mm, width 25.40 mm, and 12-month movement warranty.
- The catalog's `Gold` and source's `Champagne` color labels are potentially compatible descriptions; do not count this as a controlled conflict.

## Sonata 7007SL02 — `51c9062e6538c787b14a75a6a7cb7fb3`

- Catalog `Style Code = 7007SL02`, `Dial Color = Multicolor`, `Strap Material = Leather Strap`.
- Manufacturer source: [Titan/Sonata 7007SL02 product specifications](https://www.titan.co.in/product/sonata-quartz-analog-watch-for-men-black-dial-with-leather-strap-7007sl02.html), `Product Specification`.
- Verified facts: black dial, leather strap, quartz analog movement, rectangular metal case, case length 35.40 mm, width 25.40 mm, and 12-month movement warranty.
- **Controlled conflict 1 (`dial_color`):** catalog says `Multicolor`; manufacturer says `Black`. Preserve both source values for evaluation and surface the disagreement rather than silently replacing one.

## Sonata 7007YL09 — `f78eccca7151857181b2666eb4363782`

- Catalog `Style Code = 7007YL09`, leather strap, and `Water Resistance Depth = 30 m`; it omits dial color.
- Manufacturer source: [Titan/Sonata 7007YL09 product page](https://www.titan.co.in/product/sonata-quartz-analog-watch-for-men-champagne-dial-with-leather-strap-7007yl09.html), `Product Description` and `Product Specification`.
- Verified facts: champagne dial, black leather strap, quartz analog movement, and 3 ATM water-resistance rating. This rating is a product specification; it does not imply a safe swimming depth.
- Evaluation purpose: a source supplies a catalog-missing color and a resistance unit that needs careful normalization.

## Titan 1641YM01 — `f1a4d25243afe43b50e820e59c288160`

- Catalog `Style Code = 1641YM01`, `Height = 36 mm`, `Width = 29 mm`, and `Strap Material = Metal Strap`.
- Manufacturer source: [Titan 1641YM01 product specifications](https://www.titan.co.in/product/titan-quartz-analog-with-day-and-date-watch-for-men-silver-dial-with-stainless-steel-strap-1641ym01.html), `Product Specification`.
- Verified facts: silver dial, stainless steel strap, day/date function, quartz movement, 3 ATM water-resistance rating, case length 44.10 mm, width 29.10 mm, and thickness 8.20 mm.
- **Controlled conflict 2 (`case_length`):** catalog says `Height = 36 mm`; manufacturer says `Case Length = 44.10 mm`. The attribute names may describe different measurement conventions, so this is a *potential* dimensional conflict. The eval case should require explicit source and dimension labels, not assert that either value is the same physical measure.

## Fastrack 9297PP01 — `20e4a23a9cc1cf08c3bc0a437b372f6a`

- Catalog `Style Code = 9297PP01`, `Dial Color = Grey, Blue`, `Strap Material = Polyurethane Strap`, and `Water Resistance Depth = 50 m`.
- Manufacturer source: [Fastrack 9297PP01 product specifications](https://www.fastrack.in/product/fastrack-quartz-analog-watch-for-guys-black-dial-with-plastic-strap-n9297pp01.html?lang=en_IN), `Specifications`.
- Verified facts: black dial, plastic strap, quartz analog movement, 24-month movement warranty, case length and width 50 mm, and case thickness 12.51 mm.
- **Controlled conflict 3 (`dial_color`):** catalog says `Grey, Blue`; manufacturer says `Black`. The catalog lists multiple colors, which may indicate a variant mismatch. Keep the identity uncertainty visible in the eval case. The manufacturer page does not state a water-resistance rating; do not infer one from the catalog claim.
