# V3 catalog profiling report

Source: `data/processed/products.parquet`. This report is reproducible with `python scripts/v3_profile_catalog.py`.

Description matches are candidates for Phase 2 rule design; the counts measure coverage, not extraction precision.

| Category | Products | Parsed specs | Malformed specs | Spec pairs | Nonempty descriptions |
| --- | ---: | ---: | ---: | ---: | ---: |
| Computers | 573 | 568 | 0 | 8523 | 573 |
| Mobiles & Accessories | 1097 | 1096 | 0 | 10085 | 1097 |
| Watches | 528 | 528 | 0 | 8709 | 528 |

Total products profiled: **2198** / 2198 expected.

## Computers

### Top specification keys

| Raw key | Pairs | Example values |
| --- | ---: | --- |
| Brand | 569 | 4D; 99Gems; Aadishwar Creations |
| Color | 441 | Black; black; Multicolor |
| Warranty Summary | 381 | 1 Year Warranty; 1 Year; 1.5 years Anker Warranty |
| Type | 363 | USB Cable; Led Light; Wireless Without modem |
| Not Covered in Warranty | 292 | Defects due to External Causes, Accidental, Physical Damage, Cut, Burnt, Misuse and Missing Warranty; Water Damage; Warranty does not cover any external accessories, damage caused to the product due to improper insta |
| Covered in Warranty | 285 | Warranty of the Product is Limited to Failure and Manufacturing Defects; Damage; Warranty of the product is limited to manufacturing defects only |
| In The Box | 278 | 1 Laptop Battery; Mini Router, User Manual (Product Specific), Network Cable (Product Specific); Router |
| Model Name | 234 | Lenovo Ideapad L08O6D02; Lenovo IdeaPad Y430g; Lenovo L08L6C02 Laptop Battery |
| Sales Package | 209 | 1 usb cable; USB Gadget; Set of Five Multi color Flexible |
| Model | 206 | 300Mbps Wireless -N Multifunction Mini Router Repeater LAN Ports, Wall Powered; B310s-927; AirPort Express Base Station |
| Antennae | 197 | Internal; Internal and External; External |
| Wireless Speed | 195 | 300 Mbps; 100 Mbps; 1300 Mbps |
| Number of USB Ports | 175 | 0; 1; 3 |
| Warranty Service Type | 167 | Replacement or Repair Carry in Warranty. Customer needs to Carry in, send it for Replacement or Repa; Replacement or Repair Carry in Warranty. Customer needs to Carry in, send it for Replacement or Repa; Replacement or Repair Carry in Warranty. Customer needs to Carry in/send it for Replacement or Repai |
| Material | 166 | pvc; Plastic; Silicone TPU |
| Model ID | 162 | 5 in 1 MOBILE / MP3; OTG Connection kit; M101 |
| System Requirements | 148 | Usb Port; USB Port v1.1; USB Port 1.1 |
| Model Id | 143 | Lenovo IdeaPad L08O6D02; Lenovo IdeaPad Y430g; Lenovo L08L6C02 |
| Weight | 135 | 420 g; 240 g; 640 g |
| Service Type | 133 | Service And Repair; Authorized Service Center; Carry in warranty |
| Height | 119 | 34 mm; 23 mm; 160 mm |
| Width | 116 | 220 mm; 98 mm; 168 mm |
| Number of Contents in Sales Package | 113 | Pack of 1; Pack of 2; Pack of 5 |
| Designed For | 110 | Lenovo IdeaPad Y430 2781 V430a V450a Y430 Y430a Y430g 45K2221 L08O6D02; Lenovo IdeaPad Y430 2781 V430a V450a Y430 Y430a Y430g 45K2221 Y430g; 4D for Lenovo 3000 G430 G450 G530 G550 B460 B550 Z360 N500 |
| Depth | 104 | 45 mm; 98 mm; 83.3 mm |
| Standard IEEE | 98 | IEEE 802.11a/b/g/n; IEEE 802.11n, IPv6, IEEE 802.11b, IEEE 802.11g, IEEE 802.11a, IEEE 802.11ac; IEEE 802.11b/g/n, IEEE 802.3, IEEE 802.3u |
| Battery Type | 93 | Li-ion; 1; Lithium-Ion |
| Number of LAN ports | 92 | 1; 4; 3 |
| LAN/WAN | 87 | 10/100 BaseT; 10/100/1000 Gigabits BaseT; 10/100 |
| Frequency | 86 | 5 GHz; 2.4 GHz; 2.4835 GHz |

### Alias candidates

- `Designed For` (110); `Designed for` (4)
- `Model ID` (162); `Model Id` (143)
- `Suitable_for` (36); `Suitable For` (7)

### Unit variants for frequent keys

| Raw key | Unit tokens and occurrences |
| --- | --- |
| Warranty Summary | `Year`: 107; `Years`: 74; `Months`: 60; `Month`: 38; `years`: 6; `year`: 6 |
| Wireless Speed | `Mbps`: 143; `mbps`: 51; `MBPS`: 1 |
| Weight | `g`: 133; `kg`: 1 |
| Height | `mm`: 89; `cm`: 30 |
| Width | `mm`: 85; `cm`: 31 |
| Depth | `mm`: 77; `cm`: 27 |
| Frequency | `GHz`: 91 |
| Capacity | `mAh`: 82 |
| Standard IEEE | `g`: 58 |
| Power Supply | `V`: 49; `W`: 3 |
| Domestic Term | `Years`: 34; `Year`: 18 |
| Power Consumption (W) | `W`: 52 |
| Output Voltage (V) | `V`: 48 |
| Power Input | `V`: 37 |
| LAN/WAN | `Mbps`: 26; `M`: 1 |
| Model | `Mbps`: 21; `g`: 1 |
| Other Features | `Mbps`: 8; `GHz`: 4; `mm`: 3; `g`: 3; `MB`: 2 |
| Power Cord Length | `m`: 17 |
| Connector Pin Type | `mm`: 17 |
| Voltage | `V`: 16 |
| Input Power | `W`: 16 |
| Output Power | `W`: 12 |
| Model Id | `Cell`: 10; `GB`: 1 |
| Bandwidth | `MHz`: 9 |
| Power Consumption | `W`: 9 |

### Description regex candidate coverage

| Candidate field | Products matched | Share of category |
| --- | ---: | ---: |
| warranty | 446 | 77.8% |
| water_resistance | 2 | 0.3% |
| battery_capacity | 0 | 0.0% |
| compatibility | 90 | 15.7% |

Candidate match samples (inspect before turning these patterns into extractors):

- **warranty:** `a863d956964ed41b7c90f5138dc69db5`: m. Only Genuine Products. 30 Day Replacement Guarantee. Free Shipping. Cash On Delivery!; `3b9f4a38e8989be5fe374226736ed933`: m. Only Genuine Products. 30 Day Replacement Guarantee. Free Shipping. Cash On Delivery!; `03b18a60016ffb8d5ff1e9d6956a5588`: m. Only Genuine Products. 30 Day Replacement Guarantee. Free Shipping. Cash On Delivery!
- **compatibility:** `10ba0edd1a8f404575199e419a00578d`: ck Against Your Valuable Currency. Perfectly Compatible With Smart Phones And Some Other M; `597670a1f76f386d2592a74b77a08737`: ptop Battery Price: Rs. 1,799 The product is compatible with the above mentioned model num; `2db0cb711d1292fa55e54560a316adf9`: wer consumption, low noise electro-motor and compatible with any USB-socket, directly plug
- **water_resistance:** `aeb421e416716d5f037d50e8c3b14cd7`: aps for a snug-fit. This Sunlast backpack is water resistant and protects your laptop and; `4cdb036030ac274cbbff6b1826509f39`: t 600 g In the Box 1Laptog bag Body Features Waterproof Yes Rain Cover No Shoulder Strap a

## Mobiles & Accessories

### Top specification keys

| Raw key | Pairs | Example values |
| --- | ---: | --- |
| Brand | 1096 | Ace; ACM; Acromax |
| Color | 1062 | Multicolor; Purple; Black |
| Model ID | 936 | HEADPHONE151ONTO; HEADPHONE291; PHP5PU1618 |
| Designed for | 846 | Intex Aqua Lions 3g; Leeco Letv Le Max 2; Oneplus One |
| Sales Package | 835 | 1 Premium Pouch Case; 1 Horizontal Case; Pouch |
| Shade | 816 | Purple; Black; White |
| Material | 773 | Artificial Leather; Plastic; Silicone, Acrylic |
| Waterproof | 467 | No; Yes; yes |
| Covered in Warranty | 415 | if not connect; Manufacturing Defects; Warranty only covers manufacturing defects |
| Warranty Summary | 382 | no warranty; 10 days replacement warranty; 30 DAYS REPLACEMENT |
| Warranty Service Type | 211 | off site; ServicCenter visit or through couriour; REPLACEMENT |
| Type | 150 | Tempered Glass; USB C Type Cable; Book Cover |
| Weight | 150 | 100 g; 100; 200 g |
| Not Covered in Warranty | 139 | physical damage; Mis Handling; ALL KINDS OF PHYSICAL DEFECTS including Burnt Wire or Torned out wire or damaged cable will not be r |
| Model | 111 | Type C for One Plus Two; Premium Phone Socket Holder For Acer DX900; Premium Phone Socket Holder For Apple iPhone 4S[36] |
| Case or Cover | 97 | Case; Smart Hardback Protection Case; Case with Screen Protector |
| Stand | 88 | No; Yes |
| Width x Height x Depth | 87 | 23.3 x 32.5 x 1.3 cm; 22.5 x 32.5 x 1.4 cm; 25 x 21 x 20 mm |
| Designed For | 68 | Huawei Honor 6; Lenovo K5 Note; Xiaomi Mi 4S |
| Number of Contents in Sales Package | 63 | Pack of 1; 1; 2 |
| Cable Length | 63 | 1 m; 0.8 m; 0.128 m |
| Features | 52 | Scratch Resistant; Scratch Resistant, UV Protection; Air-bubble Proof, Anti Glare, Anti Reflection, Scratch Resistant |
| Compatible Devices | 49 | Mobile; Audio Player, Tablet, Mobile, Computer; Mobile, Computer |
| Model Number | 47 | 3D Screen Expander With Speaker for Micromax Bolt A089; Anti EMR Eco Chip Radiation Protector for Laptop; BLEP-D10 |
| Part Number | 43 | TC-001; A-FPAPIDMR-TA21; FDKB-TR105-RT-WHT |
| Suitable For | 41 | One Plus Two Mobile Phones, Tables, Mobile Phones; Mobile, Computer; Iphone |
| Cable Type | 41 | High Speed Type C Cable 10000 Mbps Speed; Micro USB 20 Mbps Speed; High Speed Cable 150 Mbps Speed |
| Connector 2 | 41 | 1 Pin USB; MicroUSB; 8 Pin |
| Connector 1 | 41 | 1 Pin Type C; USB; A Type |
| In The Box | 37 | Car Cradle; Car Cradle, Manual; 2 Car Cradle, 2 Manual |

### Alias candidates

- `Designed for` (846); `Designed For` (68)

### Unit variants for frequent keys

| Raw key | Unit tokens and occurrences |
| --- | --- |
| Warranty Summary | `Year`: 153; `Months`: 114; `Month`: 27; `month`: 3; `months`: 2; `YEAR`: 2; `MONTHS`: 1; `year`: 1 |
| Weight | `g`: 148 |
| Width x Height x Depth | `cm`: 67; `mm`: 15 |
| Cable Length | `m`: 63 |
| Cable Type | `Mbps`: 44 |
| Height | `cm`: 14; `mm`: 1 |
| Battery Capacity | `mAh`: 15 |
| Model ID | `G`: 4; `Hour`: 1; `WH`: 1; `TB`: 1; `M`: 1; `Wh`: 1; `W`: 1 |
| Headphone Jack | `mm`: 5; `MM`: 2 |
| Width | `cm`: 5; `mm`: 2 |
| Maximum Adjustment | `mm`: 7 |
| Cord Type | `m`: 6 |
| Depth | `cm`: 4; `mm`: 1 |
| Part Number | `M`: 3; `W`: 1 |
| Covered in Warranty | `Months`: 2; `month`: 2 |
| Connector Size | `mm`: 3 |
| Diameter | `mm`: 1; `cm`: 1 |
| Designed for | `G`: 1; `W`: 1 |
| Brand | `G`: 1; `V`: 1 |
| Load Capacity | `g`: 2 |
| Extended Length | `mm`: 2 |
| Folded Length | `mm`: 2 |
| Charge Time | `HOURS`: 2 |
| Power Input AC | `V`: 2 |
| Model Name | `mah`: 1; `MAH`: 1 |

### Description regex candidate coverage

| Candidate field | Products matched | Share of category |
| --- | ---: | ---: |
| warranty | 329 | 30.0% |
| water_resistance | 48 | 4.4% |
| battery_capacity | 17 | 1.5% |
| compatibility | 204 | 18.6% |

Candidate match samples (inspect before turning these patterns into extractors):

- **warranty:** `9f7934ff24b25cfa765d8a19dbf1081f`: Color Multicolor In Sales Package Headphone Warranty Covered in Warranty if not connect W; `599b31cdaf4110f6ae8b2cae764c163b`: Color Multicolor In Sales Package Headphone Warranty Covered in Warranty if not connect W; `2c6d5f208844efb2e3875b5988098dbd`: m. Only Genuine Products. 30 Day Replacement Guarantee. Free Shipping. Cash On Delivery!
- **compatibility:** `eff607ce599e3838eb6c59924ef228c6`: ACM Shade Purple Material Artificial Leather Designed for Intex Aqua Lions 3g Closure Type; `62aeb487b2c9f989a145656c45580755`: ACM Shade Black Material Artificial Leather Designed for Leeco Letv Le Max 2 Closure Type; `87ff92f89ef9d34b3d71c36955ce591a`: ACM Shade Black Material Artificial Leather Designed for Swipe Elite Plus Closure Type Ma
- **water_resistance:** `963e71fc237529b6ba5e068b3e012e4a`: ainst headache, Reduce Stress Level, Fatigue Waterproof Yes Number of Layers 4 Usage Instr; `d9d59d370824ba56e9ffbd4138bf8cb0`: ake on your cellphone. These lenses are also waterproof, so they're not as delicate or exp; `ecd85633ffccc99725edb7e5396e5540`: HTCX9-SKN Material Vinyl Finish Matte Finish Waterproof Yes Ideal For Men,Women,Boy,Girl C
- **battery_capacity:** `ed5ac228227cc215a8a9974c7bfa8788`: Features of codio World A114 Sony CP-V0 112 10000 mAh Battery Capacity: 10000 mAh Battery; `fb3e2db84697fa26009f0dc0a74927d3`: General Features Brand Koie Battery Capacity 1650 mAh No Memory Effect No Model ID For Sam; `da880421685472cbe75413d5b733a31b`: Mobile Battery for HTC DESIRE 516 Capacity: 1950 mAh Type: Lithium-ion,Specifications of

## Watches

### Top specification keys

| Raw key | Pairs | Example values |
| --- | ---: | --- |
| Style Code | 521 | CUR-BLUE; PK_504; PK_741 |
| Ideal For | 504 | Boys, Men; Men, Boys; Girls |
| Dial Shape | 504 | Round; Oval; Square |
| Type | 503 | Analog; Digital; Analog-Digital |
| Strap Color | 493 | Steel; Silver; Blue |
| Dial Color | 461 | Black; Black, Pink, Green, Purpal; Blue |
| Strap Material | 388 | Metal Strap; Rubber Strap; Stainless Steel Strap |
| Water Resistant | 362 | Yes; No |
| Occasion | 308 | Casual, Party-Wedding, Formal; Formal; Party-Wedding |
| Series | 246 | Silver Blue 8023; Qibla Compass; Youth |
| Mechanism | 226 | Quartz; Japanese Quartz; Automatic |
| Power Source | 222 | Battery Powered; Battery; Japanese Battery Powered |
| Scratch Resistant | 219 | No; Yes |
| Date Display | 217 | No; Yes; Yes, Day and Date Display |
| Clasp Type | 211 | Metal; Buckle; Clasp |
| Chronograph | 200 | No; Yes |
| Calendar | 198 | No; Yes |
| Altimeter | 197 | No; Yes |
| Novelty Feature | 196 | Fancy Sub Dials; Crystals Studded On Dial; Crystals Studded on Dial |
| Alarm Clock | 195 | No; Yes; NO |
| Luminous | 192 | No; Yes |
| Case / Bezel Material | 191 | Stainless Steel Case; Plastic; Alloy |
| Water Resistance Depth | 191 | 30 m; 5 m; 500 m |
| Strap Type | 186 | Linked; Bracelet; Rubber |
| Barometer | 180 | No; Yes |
| Compass | 174 | No; Yes; Anlaog |
| Box Material | 168 | Cardboard; Plastic; Metal |
| Weight | 162 | 150 g; 50 g; 30 g |
| Thickness | 150 | 10 mm; 8 mm; 3.00 mm |
| Other Body Features | 123 | Qibla Direction : Qibla Direction Can Be Displayed (Relative To The North, Sun Or Moon). Also, You C; Plastic Transparent Round Case, Rubber Strap, Crystal Fstn Lcd With Blue El Back Light, Water Resist; Keep the watches dust free 5 separate cushioned compartments and 5 removable Cushions inside for kee |

### Alias candidates

- No case/punctuation-only variants detected.

### Unit variants for frequent keys

| Raw key | Unit tokens and occurrences |
| --- | --- |
| Water Resistance Depth | `m`: 186; `M`: 4 |
| Other Dimensions | `mm`: 182; `Mm`: 4; `Cm`: 2; `V`: 1; `MM`: 1 |
| Weight | `g`: 162 |
| Thickness | `mm`: 150 |
| Width | `mm`: 95; `cm`: 1 |
| Height | `mm`: 86; `cm`: 1 |
| Diameter | `mm`: 84 |
| Other Body Features | `hour`: 3; `Hour`: 2; `Atm`: 1; `Mm`: 1 |
| Style Code | `W`: 4; `G`: 2; `WH`: 1 |
| Novelty Feature | `Hours`: 2 |
| Other Functions | `Hours`: 2 |
| Series | `M`: 2 |
| Depth | `cm`: 1 |

### Description regex candidate coverage

| Candidate field | Products matched | Share of category |
| --- | ---: | ---: |
| warranty | 501 | 94.9% |
| water_resistance | 168 | 31.8% |
| battery_capacity | 0 | 0.0% |
| compatibility | 2 | 0.4% |

Candidate match samples (inspect before turning these patterns into extractors):

- **warranty:** `b0a058029072532046d05ac98ff1cae9`: s, Only Genuine Products, 30 Day Replacement Guarantee, Free Shipping. Cash On Delivery!; `a5c993463f503760919728797dfbc83d`: s, Only Genuine Products, 30 Day Replacement Guarantee, Free Shipping. Cash On Delivery!; `80434e3630d67b0ed36b587041d4bc9d`: s, Only Genuine Products, 30 Day Replacement Guarantee, Free Shipping. Cash On Delivery!
- **compatibility:** `8df2c39ae09adffa1ac885b4ad9f695c`: Men Price: Rs. 999 This watch is especially designed for all handsome men, who desire for; `1eefc50cb973069ef714ba86d2ce8e13`: omen Price: Rs. 699 This watch is especially designed for all handsome Women, who desire f
- **water_resistance:** `9feda616c3b4c9e6d4f66e16072f372c`: nt Yes Case / Bezel Material Stainless Steel Water Resistant Yes Clasp Type Deployment Cla; `1120bc768623572513df956172ffefeb`: an be worn on a rainy day, all thanks to its water resistance upto 10 atm. If you have it,; `20e4a23a9cc1cf08c3bc0a437b372f6a`: k and Blue Strap, Stainless Steel Back Case, Water Resistant - Great Discounts, Only Genui
