# Computer manufacturer source notes — Golden Subset

Observed: 2026-12-15. `source_kind`: `manufacturer_doc` for the five sources below. Each section is scoped to its exact catalog `product_id`; do not apply a model's facts to a similarly named variant. These are concise, attributed notes, not copies of manufacturer documents.

## Asus RT-AC68U — `cb0afa31d9ca796908fde019cd64044d`

- Catalog name: Asus RT-AC68U Dual-band Wireless-AC1900 Gigabit Router.
- Manufacturer source: [ASUS RT-AC68U technical specifications](https://www.asus.com/networking-iot-servers/wifi-routers/asus-wifi-routers/rtac68u/techspec/), sections `Model`, `WiFi Data Rate`, and `I/O Ports`.
- Verified model: `RT-AC68U`. It is a dual-band Wi-Fi 5 router. ASUS lists up to 1300 Mbps on 5 GHz and up to 600 Mbps for TurboQAM on 2.4 GHz; these are band-specific theoretical rates, not measured throughput. ASUS lists four Gigabit LAN ports, one Gigabit WAN port, one USB 2.0 port, and one USB 3.0 port.
- Catalog limitation: `Wireless Speed = 600 Mbps` does not specify a band. It can represent the 2.4 GHz theoretical rate; do not treat it as the total or as a confirmed conflict without that context.

## Asus DSL-AC68U — `dc530e4d9ad668006e37a1d5ee631f06`

- Catalog name: Asus DSL-AC68U Dual Band Wireless AC1900 VDSL / ADSL Modem Router.
- Manufacturer source: [ASUS DSL-AC68U technical specifications](https://www.asus.com/au/networking-iot-servers/modem-routers/all-series/dslac68u/techspec/), sections `Model`, `WiFi Data Rate`, and `xDSL Data Rate`.
- Verified model: `DSL-AC68U`. ASUS lists VDSL2/ADSL2+/ADSL2/ADSL multimode and theoretical dual-band rates up to 1300 Mbps on 5 GHz and 600 Mbps with TurboQAM on 2.4 GHz.
- Do not apply these modem facts to the similarly named RT-AC68U, which is a different product.

## Netgear DGND3700 — `10a46f055c0932edd551740b1e984788`

- Catalog name: Netgear N600 Wireless Dual Band Gigabit ADSL2 Modem Router (DGND3700).
- Manufacturer source: [NETGEAR DGND3700 user manual](https://www.downloads.netgear.com/files/DGND3700_UM_21June11.pdf), title page and Appendix A `Technical Specifications`.
- Verified model: `DGND3700`. The manual identifies it as an N600 wireless dual-band Gigabit ADSL2+ modem router. Appendix A gives physical dimensions approximately 6.80 × 5.03 × 1.28 inches. Retain the source's unit rather than silently converting it.
- Revision note: model-level manual; check the hardware revision before using revision-sensitive facts.

## TP-Link Archer C20i — `702ddbdf7bb80b3db3868145614c630a`

- Catalog name: TP-LINK Archer C20i AC750 Wireless Dual Band Router.
- Manufacturer source: [TP-Link Archer C20i product information](https://www.tp-link.com/nordic/home-networking/wifi-router/archer-c20i/), `Overview` and `Specifications`.
- Verified model: `Archer C20i`. TP-Link describes dual-band wireless, with theoretical rates up to 433 Mbps on 5 GHz and 300 Mbps on 2.4 GHz.
- Catalog limitation: `Wireless Speed = 750 Mbps` is an AC750 class label, not a measured single-band rate.

## TP-Link Archer C2 — `4cd57b9250ee11b7d828431ab0e36032`

- Catalog name: TP-LINK Archer C2 AC750 Wireless Dual Band Gigabit Router.
- Manufacturer source: [TP-Link Archer C2 V1 datasheet](https://static.tp-link.com/resources/document/Archer_C2_V1_Datasheet.pdf), `Specifications`, `Hardware Features`, and `Wireless Features`.
- Verified model: `Archer C2`, manufacturer document revision V1. It lists four Gigabit LAN ports, one Gigabit WAN port, one USB 2.0 port, two detachable dual-band antennas, and theoretical rates up to 433 Mbps at 5 GHz plus 300 Mbps at 2.4 GHz.
- Revision limitation: the catalog does not identify the hardware revision. Use V1-only details as conditional until a label or manufacturer identifier confirms the revision.
