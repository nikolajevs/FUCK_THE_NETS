# Latvia supermarket offers aggregator

Static site and collectors for promotional offers from Latvian supermarket chains.

Currently supported:

| Store   | Scraper                    | Data file               | Status                        |
|---------|----------------------------|-------------------------|-------------------------------|
| Maxima  | `scripts/scrape_maxima.py` | `data/offers.json`      | Production (daily GH Actions) |
| Mego    | `scripts/scrape_mego.py`   | `data/mego-offers.json` | Production (booklet vision)   |
| Vesko   | `scripts/scrape_vesko.py`  | `data/vesko-offers.json`| Production (booklet vision)   |
| Aibe    | `scripts/scrape_aibe.py`   | `data/aibe-offers.json` | Production (SSR cards)        |
| Citro   | `scripts/scrape_citro.py`  | `data/citro-offers.json`| Production (hybrid newspaper) |
| Spar    | `scripts/scrape_spar.py`   | `data/spar-offers.json` | Production (booklet vision)   |
| Beta    | `scripts/scrape_beta.py`   | `data/beta-offers.json` | Production (booklet vision)   |
| Top!    | `scripts/scrape_top.py`    | `data/top-offers.json`  | Production (daily GH Actions) |
| Lidl    | `scripts/scrape_lidl.py`   | `data/lidl-offers.json` | Production (hybrid booklets)  |
| Rimi    | `scripts/scrape_rimi_booklets.py` | `data/rimi-offers.json` | Production (hybrid booklets)  |
| Rimi e-veikals | `scripts/scrape_rimi.py` | `data/rimi-eveikals-offers.json` | Production (daily GH Actions) |
| Elvi    | `scripts/scrape_elvi.py`   | `data/elvi-offers.json` | Production (daily GH Actions) |
| LaTS    | `scripts/scrape_latts.py`  | `data/latts-offers.json`| Production (daily GH Actions) |

### Store registry

`scripts/stores.py` is the one list of stores. Each entry names the store id
(the feed's `store` value), the label shown on the site, the scraper script,
the feed file, the runner lane, whether a failure fails the daily job, the
secrets the scraper may see and how its booklets are read (`extractor`:
`parser`, `hybrid` or `vision`, see [Booklet vision engine](#booklet-vision-engine)).
Everything else is derived from it:

- `scripts/run_scrapers.py` builds its parallel lanes from it;
- `data/stores.json` — the manifest the site (`app.js`) and the admin panel
  (`admin.js`) load their feeds from — is generated from it
  (`python scripts/stores.py`; the daily runner rewrites it too);
- the workflow compiles `scripts/*.py` and commits everything under `data/`.

Adding a store therefore means writing its scraper and adding one `Store(...)`
line, then running `python scripts/stores.py`. `tests/test_stores.py` checks
that each script writes the feed it is registered with and that the committed
manifest is current.

### Feed contract

Every feed reaches `data/` through `write_feed()` in `scripts/common.py`, which
applies the contract in `scripts/feed_schema.py` and writes atomically:

- the feed must be an object with an `offers` list and name its store (the
  registry id is filled in when missing); otherwise nothing is written and the
  published feed stays as it was;
- a published offer without a name, `offerId`, a positive price below
  10 000 €, ISO `validFrom`/`validUntil` (from ≤ until) or boolean
  `requiresCard`/`onlyInApp` is moved to `reviewOffers` with
  `reviewReason: "contract:<rule>"`;
- a `regularPrice` that is not above the sale price is dropped, and repeated
  `offerId`s keep their first offer.

`common.py` also holds the helpers chains share: `fold`, the name-based
`is_alcohol_name` filter (Vesko, Citro, Spar, Beta) and the Europe/Riga date
functions (`riga_date`, `riga_today`, `is_expired`).

---

## Maxima

Collects:

- Weekly offers — https://www.maxima.lv/piedavajumi/
- Well Done Premium — https://www.maxima.lv/premium
- Full PALDIES-card catalogue (AJAX pagination)
- All active brochures from https://www.maxima.lv/bukleti/ (PDF + store scope)

Campaign pages and the PALDIES catalogue are read from their HTML. Product identity is conservative (normalized tokens + package size, no fuzzy merge).

The brochure PDFs are read by the [booklet vision engine](#booklet-vision-engine) alone (`extractor="vision"`; the old PDF parser is gone). Page metadata gives each page its campaign — by heading (Well Done Premium) or by a related campaign's title printed on the page (e.g. the weekend campaign "Maximāli izdevīgas brīvdienas" inside the weekly PDF) — and its printed dates; the weekly PDF's duplicate Black Friday pages are skipped. Maxima's `vision_hint` describes its stacked PALDIES prices (red "paldies" price over a blue regular price). Vision offers get Maxima's fields (`sourceId`, `requiresPaldies`/`paldiesPrice`/`priceWithoutPaldies`, store formats, city, `quality.priceStatus`) so PALDIES reconciliation and the fail-closed review partition apply to them, and their product photos are saved to `data/maxima-img/`. A page the engine has not read yet adds nothing until the free Gemini quota or the local Qwen step reaches it; each catalogue entry records `pdfPages`, `pageCount`, `visionPages` and `visionComplete`, and is `complete` only once its PDF is read in full.

```bash
python scripts/scrape_maxima.py
```

---

## Mego

Collects active PDF booklets from https://mego.lv/akcijas-un-piedavajumi/ (WordPress page + DFLIP embeds).

- Discovers current weekly / campaign PDFs and date ranges
- The [booklet vision engine](#booklet-vision-engine) reads the pages
  (`extractor="vision"`); unclear cards go to `reviewOffers`
- Product photos are recovered from the PDF's embedded images (see
  [Booklet product photos](#booklet-product-photos)) into `data/mego-img/`

```bash
python scripts/scrape_mego.py
```

Output: `data/mego-offers.json` (refreshed daily by the same workflow as Maxima).

---

## Vesko, Aibe, Citro and Spar

Four more Latvian chains, each read from its own published source:

- **Vesko** (`veskoveikals.lv`) — the monthly booklet linked from the home
  page (`/booklets/<id>/lv/pdf_download`); the scraper finds it and its
  period, and the [booklet vision engine](#booklet-vision-engine) reads the
  pages (`extractor="vision"`).
- **Aibe** (`aibe.lv/akcijas/`) — server-rendered WordPress cards grouped by
  category, with euro+cent sale price, regular price, discount, photo and a
  `Product, Brand, size` name. The akciju avīze (DearPDF flipbook) is recorded
  as a catalogue link and supplies the campaign year.
- **Citro** (`citro.lv/akcijas/`) — the "Citro Avīze" PDF (the sister-chain
  ELDO avīze and the lottery booklet on the same page are skipped). Cards are
  anchored on the large cent sale price; the ALL-CAPS name sits to the right
  (standard cards) or below (fruit & vegetable cards). Regular-price ranges
  keep their lower bound.
- **Spar** (`spar.lv/akcijas/`) — the DearPDF newspaper keeps names, sizes and
  the validity period as text but renders **prices as images**. The scraper
  finds the newspaper, its period and each page's campaign; the
  [booklet vision engine](#booklet-vision-engine) reads the pages. The registry
  marks Spar's prices as artwork (`prices_in_text=False`), so the engine checks
  each card's name against the text layer under it but not its price, and its
  `vision_hint` explains the "2.00 PAR 2" bundle badges. A newspaper whose
  printed period has ended is not read at all (SPAR often leaves it on the page
  for days).

All four drop alcoholic products (matching LaTS/Rimi/top!) and send ambiguous
cards to `reviewOffers`. The site shows a **"Akciju bukleti"** strip listing
every chain's current booklet/avīze with its period, so catalogue-only stores
like Spar stay visible.

```bash
python scripts/scrape_vesko.py
python scripts/scrape_aibe.py
python scripts/scrape_citro.py
python scripts/scrape_spar.py
```

---

## Beta

Beta has no public structured product feed; its current monthly booklet is an
image-only catalogue listed on MazaCena.lv. The scraper finds the booklet, its
period and its page images; the [booklet vision engine](#booklet-vision-engine)
reads them. Only products with a legible sale price and high confidence are
published; unclear cards stay in `reviewOffers`.

```bash
python scripts/scrape_beta.py
```

Output: `data/beta-offers.json` (refreshed daily by the same workflow as Maxima;
the shared Gemini daily budget applies).

---

## Booklet vision engine

`scripts/booklet_vision.py` reads booklet pages for any chain; a scraper only
discovers its booklets and hands the engine `Page`s — from a PDF
(`open_pdf_pages`: the rendered page plus its text layer, rendered only when a
model needs it) or from page images (`image_page`). Spar, Beta, Maxima, Mego
and Vesko are read by it alone (`vision`); Lidl, Rimi and Citro are
[hybrid](#hybrid-chains).

- **One prompt** for every chain asks for each priced card's name, brand, pack
  size, price, crossed-out price, `-NN%` badge, "N for X" bundle (a total) or
  "buy N or more" condition (a per-item price), loyalty-card condition, the
  card's box (`box_2d`, 0–1000) and a confidence; a card that prints only a
  badge must get no price. A chain's quirks are one line in its registry entry
  (`vision_hint`, e.g. Maxima's PALDIES badge), not code.
- **Layout-free checks**: price range, crossed-out price above the price, badge
  agrees with the price pair (±5 points), bundle totals divided locally,
  alcohol dropped, the pack size appended to the name when missing. On pages
  with a text layer the card's name must appear in the words under its box,
  and — for chains whose prices are text (`prices_in_text`, the default) — so
  must the price (`1,29`, `1.29`, `129`, `099` or `1` + `29`), looked for
  around the box and then a little wider, since model boxes are sometimes
  tight or shifted. Models also return boxes off the card (a rough grid, a
  box in several pieces): when the name is not under the box, the place where
  the name is printed stands in for it, and the price must then be printed
  next to that name — and not nearer to another card that claims the same
  price. A card price the model swapped with the regular price is
  put back (a loyalty-card price is the lower one). A card confirmed by
  the text layer or by a price, crossed-out price and `-NN%` badge that agree
  is published from confidence 0.5, any other card from 0.8 (a missing
  confidence counts as 0.5). Everything else goes to `reviewOffers` with
  `percent_only` (only a "līdz -NN%" badge, no price), `missing_price`,
  `price_mismatch`, `unit_price_suspected` (a "cenas no" or "€/kg" price was
  read), `price_not_in_text`, `name_not_in_text` or `low_confidence`.
- **Cache per page** in `data/vision-cache/<store>.json`, keyed by the page
  content (its text layer when that carries the prices, so a booklet the chain
  uploads again is not read anew; else PDF sha256 + page number, or the
  image's sha256) and the chain's
  `prompt_id` (`PROMPT_VERSION` plus a hash of the prompt with its hint);
  entries unused for 45 days are pruned. Each new answer is saved at once
  (written aside, then swapped in), so a scraper the runner kills on its
  timeout keeps what it paid quota for. Unchanged booklets cost no requests;
  changing the prompt or a chain's hint re-reads its pages on purpose, page by
  page as the quota allows — until a page is read again, its answer to the
  previous prompt stands in, so a prompt change never empties a booklet. A reply
  Gemini cut short is asked for once more before the page is left for Qwen.
- **Free Gemini quota first, local Qwen after.** Each scraper reserves a
  share of `BOOKLET_VISION_MAX_REQUESTS` (default 40) requests from the shared
  daily budget in `data/gemini-usage.json` under a file lock and gives back
  what it did not use, so scrapers in parallel lanes never overspend it. A
  chain with more new pages than its share then takes what the others left,
  10 requests at a time, always leaving one share for scrapers that start
  later and only during the first `BOOKLET_VISION_TOP_UP_MINUTES` (default 8)
  of its run, so it still ends inside `run_scrapers.py`'s 20-minute job
  timeout. Requests from all of them are also spaced 4.5 s apart (`GEMINI_MIN_INTERVAL`), the
  free tier's per-minute limit. Pages Gemini could not read are written to
  `BOOKLET_VISION_PENDING_DIR`; the workflow's single Qwen step
  (`python scripts/booklet_vision.py --qwen-pending DIR`) reads them with the
  local Qwen3-VL build into the same cache, taking turns between chains for
  at most `BOOKLET_VISION_QWEN_MINUTES` (default 45; CPU Qwen needs minutes
  per page), and re-runs the affected scrapers with
  `run_scrapers.py --only <ids>` from the cache (no Gemini). A page Qwen read
  with a median confidence below 0.6 is read again by Gemini on a later day
  with quota left. A new booklet may therefore take a few days to be read.

### Hybrid chains

Chains whose PDF has a text layer and a working parser (Lidl, Rimi, Citro)
are `hybrid`: the parser still runs, and `HybridReader.merge` hands each
booklet to the engine. Every page the engine has an answer for (cache,
today's quota or the last Qwen run) replaces the parser's offers *and* review
items on that page; pages not read yet keep the parser's. The site therefore
never loses a booklet while the free quota reads it, and once a booklet is
read the parser's layout quirks no longer matter — don't patch the parser
for a new layout, the engine reads it. `vision` chains call
`HybridReader.read` instead and have no parser to fall back on. Vision
offers get the product photo embedded inside their card box (`cardBox`) when
the PDF has one. Catalogue entries record `pageCount`, `visionPages` and
`visionComplete`; Lidl reuses an unchanged booklet from the previous feed
only once vision has read all of it. Maxima, Mego and Vesko moved from
`hybrid` to `vision` after their first week; the rest follow once
[the golden pages](#measuring-the-vision-engine) and a week of shadow runs
agree.

## Measuring the vision engine

`tests/golden/<store>/` keeps real booklet pages for every chain with a
booklet (two or three each today): the page image, its text layer, what the chain's
text parser published for it (`parser`), the priced offers actually printed
on it (`expected`, checked against the image or where parser and vision
agreed card for card) and the model's answer per `prompt_id` (`answers`).
`scripts/eval_vision.py` works with them:

```bash
python scripts/eval_vision.py add --store lidl --name weekly-p3 --page 3 \
    --pdf <booklet url or file> --feed data/lidl-offers.json   # capture a page
python scripts/eval_vision.py read      # Gemini answers for unanswered pages
python scripts/eval_vision.py score     # offline report: vision vs parser
python scripts/eval_vision.py score --write-baseline
```

`score` matches offers by name and reports per chain how many printed offers
each side found (recall), how many of its offers are real (precision), how
many prices are right, pack-size coverage and the review queue. Scoring is
free, so `tests/test_eval_vision.py` runs it on every change and fails when a
chain's recall, precision or price accuracy drops more than two points below
`tests/golden/baseline.json`, or when the prompt changed and the golden pages
were not read again. The manual workflow *Measure the booklet vision engine*
prints the report to the job summary and can read new pages with the
repository's Gemini secret (the answers come back as an artifact to commit).

On the first 15 pages (prompt v2):

| Chain | Printed | Vision recall | Vision precision | Vision price ok | Parser recall | Parser precision |
|---|---|---|---|---|---|---|
| Beta | 55 | 98% | 98% | 100% | 100% | 78% |
| Citro | 27 | 100% | 100% | 100% | 100% | 100% |
| Lidl | 24 | 100% | 100% | 100% | 100% | 100% |
| Maxima | 30 | 100% | 100% | 100% | 97% | 100% |
| Mego | 32 | 100% | 100% | 100% | 100% | 100% |
| Rimi | 20 | 100% | 100% | 100% | 100% | 100% |
| Vesko | 31 | 100% | 100% | 100% | 87% | 100% |

Beta's "parser" is its previous vision prompt, which published prices it took
from neighbouring cards for badge-only cards; on Vesko the text parser missed
four cards in layouts it does not know. Maxima's third page (a weekly page
with stacked PALDIES prices) was added after the first week, when the model
read the regular price as the card price; its `vision_hint` now describes
that layout.

## Top! (etop.lv)

Collects the full promotion catalogue of the top! chain from the public JSON API
behind its Angular storefront — no PDF parsing required:

- `GET https://etop.lv/v1/Promotions/GetActivePromotions` — active booklets
  (weekly `top! buklets` and `Lielo veikalu top! buklets`) with direct PDF links
  and validity periods;
- `POST https://etop.lv/v1/Products/GetPromotionProducts` with
  `{"page": N, "pageSize": 200}` — every discounted product with prices, brand,
  EAN, product image and per-product validity dates (paged until `hasMore=false`).

Price handling:

- regular discounts (`discountType 3`): sale price + the lower bound of the
  regular-price range (`regPriceMin`, prices vary by store format);
- `top! cena` (`discountType 9`): the loyalty price becomes the sale price, the
  non-card price becomes the regular price, and the offer is flagged
  `requiresCard` with `cardName: "mans top!"`;
- everyday low prices (`Zemā cena`, private label) and the lowest-price
  guarantee (`Zemākā cena`) are kept without a crossed-out regular price.

Validity dates are converted from UTC instants to Europe/Riga local dates
(EU DST rules, no external tz database); the API end instant is exclusive.
Alcoholic products are not part of the feed (only 0% beer/cider variants are).
Offers are matched to booklets by local validity dates; `top! cena`, `Zemā cena`
and `Zemākā cena` form their own campaigns.

```bash
python scripts/scrape_top.py
```

Output: `data/top-offers.json` (refreshed daily by the same workflow as Maxima).

---

## Lidl (lidl.lv)

Lidl's Latvian storefront has no structured product feed (the leaflet API returns
`products: []`), so offers are read from the weekly booklet **PDF text layer** with
word coordinates — the same approach as Mego.

- Booklet discovery: the landing page
  `https://www.lidl.lv/c/lv-LV/akciju-bukleti/s10024390` links to every active
  leaflet viewer `/l/lv/akciju-buklets/<slug>/ar/0`.
- Metadata + PDF: `GET https://endpoints.leaflets.schwarz/v4/flyer?flyer_identifier=<slug>&region_id=0&region_code=0`
  returns the booklet name, offer validity dates and a direct `pdfUrl`.

Extraction per page:

- Lidl's sale-price font identifies the actual price separately from large
  crossed-out regular prices; titles are assigned to price anchors by block
  distance, with page-specific mappings for headings shared by several variants;
- leading A/B/C variant markers that leak from the booklet layout are removed;
  pages with a single sale-price anchor are still parsed;
- the crossed-out regular price is the small `LidlFontPro-Book` decimal over the
  right half of the sale price; when a `-NN%` badge sits just above the price
  the pair must agree with it, and `discountPercent` is set from the pair. A
  badge alone never creates a discount (Lidl also prints "2. precei -61%"
  second-item badges). Unit prices (`1 kg = 16,14 €`) live inside the name block
  and are ignored;
- the pack line under the title ("200 g", "36 x 13 g", "400 g vai 500 g") is
  appended to the name, so product identity keeps sizes apart; leading all-caps
  words ("DELUXE", "J.D. GROSS") become `brand`;
- a big "3 gab." printed before the price ("Ietaupi vairāk") sets
  `multiBuy: "3"`, shown as "Pērkot 3" — the price is per piece when buying 3;
- the same product repeated on several pages of one booklet is kept once;
- `Ar Lidl Plus` near the card sets `requiresCard` with `cardName: "Lidl Plus"`.

Lidl publishes every booklet issue under a new PDF URL and the seasonal
catalogues are over 100 MB. A booklet whose PDF URL and parser code
(`scrape_lidl.py`, `booklet_images.py`, `product_identity.py`, hashed into
`parserVersion` on each catalogue entry) are unchanged is not downloaded again,
unless a HEAD request shows the PDF itself was uploaded again under the same
URL (its `ETag` or `Last-Modified`, kept as `pdfVersion`);
its offers are carried over from the previous feed, so a quiet day takes seconds
and any parser change re-parses everything. The wine catalogue ("Garšu
atklājumi") is recognised by its statutory alcohol notice and not listed
(`skippedBooklets`), matching the project's no-alcohol rule.

Quality gate: only cards with a readable title and a finite sale price are promoted
to `offers`; empty/generic names, oversized title blocks, marketing copy and date
banners go to `reviewOffers` and are **not shown**. Regular
prices are kept only when confidently detected, otherwise `null`, so a discount is
never derived from a unit price. Template pages (`Product name`, `XXX`) are skipped.
Evergreen catalogues with placeholder validity windows longer than a year are
skipped during discovery.

```bash
python scripts/scrape_lidl.py
```

Output: `data/lidl-offers.json` (refreshed daily by the same workflow as Maxima).
Product photos are recovered from the PDF's embedded images into `data/lidl-img/`
(see [Booklet product photos](#booklet-product-photos)).

---

## Booklet product photos

Maxima and top! supply product images through their APIs. Mego and Lidl only
publish PDF booklets, but those PDFs keep a real text layer **and** place each
product photo as a separate embedded image, so clean photos (no printed text) can
be recovered without OCR or vision models.

For offers read by the vision engine, the embedded image inside the card's
box (`cardBox`) is used. For cards from a text parser (Lidl, Rimi, Citro
pages not read by vision yet), `scripts/booklet_images.py` matches an
embedded image's placement rectangle to a product card:

- the rectangle must stay inside the card's brochure column (page-wide banners and
  background art span several columns and are rejected);
- its bottom edge must sit at the sale-price block and its top inside the card's
  vertical band;
- tiny logos/badges are rejected by minimum dimensions; the largest qualifying
  image wins.

Matched photos are written to `data/mego-img/` / `data/lidl-img/` as
`<offerId>.jpg|png` and referenced by `offer.image`; files no longer referenced by
the feed are pruned on each run. Cards without a confident match simply keep no
image (the frontend falls back to a letter placeholder).

---

## Rimi (physical stores)

Rimi's official [booklets and offers page](https://www.rimi.lv/akcijas-un-bukleti)
links to the active weekly, Mini and store-specific in-store booklets. The
booklets are hosted in Rimi's iPaper viewer and can be downloaded as PDFs
without a login. Product names and prices are read from the PDFs' positioned
text layer:

- large sale prices anchor each product card; a nearby smaller price is used as
  the regular price;
- products with a clear discount but an incomplete name, or a price without a
  verifiable regular price or discount, are sent to `reviewOffers` instead of
  being shown as confirmed discounts;
- if an active booklet fails to refresh, still-valid offers from its previous
  feed are kept and marked stale; expired offers are dropped;
- alcoholic products are excluded, matching the project's Rimi e-veikals feed.

```bash
python scripts/scrape_rimi_booklets.py
```

Output: `data/rimi-offers.json`. It includes the parsed offers and links to the
source booklets.

---

## Rimi e-veikals (rimi.lv)

Rimi's online store server-renders its full promotion catalogue, so offers are
collected from the HTML listing — no PDF parsing and no login required:

- `GET https://www.rimi.lv/e-veikals/lv/akcijas-piedavajumi?currentPage=N&pageSize=100`
  — every product that currently carries a price label (100 cards per page is
  the server maximum; the last page number is read from the pagination).

A page that fails (Rimi answers 502 for a minute or so at times) is tried five
times with waits of 5, 15, 45 and 90 s. If it still fails, the scrape fails and
the previous feed stays: a listing with a hole in it is never published.

Two kinds of promotion cards are recognized:

- **Mans Rimi card price** — the `price-label` block ("Piedāvājums spēkā tikai
  MansRimi kartes lietotājiem") holds the loyalty price, the plain `card__price`
  is the regular price; flagged `requiresCard` with `cardName: "Mans Rimi"`,
  campaign "Mans Rimi cena";
- **Regular discount** — `card__price` is the sale price and `old-price-tag`
  ("Regulārā cena: …") the crossed-out regular price; campaign "Akcija".

Sale prices use dot decimals, regular prices comma decimals — both are
normalized; unit prices are ignored. Alcoholic products are excluded by the
GTM category code embedded in each card (top-level `SH-1` Alkoholiskie dzērieni
and `SH-18` Vīns un šampanietis); non-alcoholic beer/cider/wine (`SH-5-1`)
stay in the feed. The listing has no per-product validity dates, so
`validFrom`/`validUntil` are `null` instead of guessing a booklet period.

```bash
python scripts/scrape_rimi.py
```

Output: `data/rimi-eveikals-offers.json` (refreshed daily by the same workflow as Maxima).

---

## Elvi (elvi.lv)

ELVI publishes its weekly newspaper ("Akcijas avīze") as an image-only issuu
flipbook, but the promoted products are also server-rendered on the site:

- `GET https://elvi.lv/akcijas-avize/` — first batch of product cards plus the
  campaign validity header ("Spēkā no … līdz …"), applied to every offer;
- `POST https://elvi.lv/wp-admin/admin-ajax.php` with `action=loadMore`,
  `offset=N` (steps of 16) and empty `cat` — the remaining cards, same markup,
  until the response only hides the load-more button.

Card variants:

- **default** — struck-through regular price (a range such as `3.19€ - 3.39€`
  keeps its lower bound, like top!) and the sale price; a lone `p.single`
  price is kept without a regular price;
- **two-plus** — per-unit price valid when buying 2+; kept with a `multiBuy`
  field that the site renders as a "Pērkot 2+" condition tag;
- **percent** — only a percentage, no absolute price → `reviewOffers`;
- `tooltip card` / `tooltip card_plus3` icons set `requiresCard` with
  `cardName: "ELVI Klienta karte"` / `"3+ karte"`.

The detail span ("Brand; 400 g; 5,98 €/kg") supplies brand and package size;
the package is appended to the name when missing so identity keeps sizes
apart. Unit prices and deposit notes are stripped. The issuu flipbook is
recorded as a catalogue link (no public PDF, no text layer). ELVI does not
publish alcohol in the online newspaper, so no alcohol filter is needed.

```bash
python scripts/scrape_elvi.py
```

Output: `data/elvi-offers.json` (refreshed daily by the same workflow as Maxima).

---

## LaTS (latts.lv / e-latts.lv)

LaTS publishes its monthly newspaper ("Akciju avīze"), the charity low-price
list ("Zīļuka zemās cenas") and the loyalty-card list ("Ar Draugu karti lētāk!")
as image-only flipbooks on https://www.latts.lv/akciju-avize — the linked PDFs
have no text layer, so they are recorded as catalogue links with the campaign
period (the same approach Elvi uses for its issuu flipbook).

The promoted products themselves are server-rendered by the chain's online
store, which is the structured source:

- `GET https://www.e-latts.lv/products.sale.ppl` — the "Akcijas" listing,
  40 product cards per page, paginated with `?p=N` (highest page linked from
  the first page).

Each card (`div.-oProduct -id="…"`) supplies the full name (`a.-oTitle`, size
and brand already included), the product URL and image, the sale price
(`-price` attribute), the struck-through regular price (`div.-eOld`) and the
category path (`th.-oGroupPath`). The unit price (`-ePerUnit`) and the
refundable container deposit (`-iDepozit`) are never used as the product price.
Alcoholic products (top-level category "Alkoholiskie dzērieni") are dropped;
non-alcoholic beer/cider/wine are kept.

The listing publishes general online sale prices: it carries no per-card
loyalty marker and no per-product dates, so offers keep `requiresCard=False`
and `validFrom/validUntil=None`; the newspaper period is attached to the
catalogue links instead. A lone sale price without a reference price is kept
(the site simply shows no discount percentage). Brand comes from the hidden
`-brand` label, falling back to the trailing name segment ("Product, Brand")
while rejecting package sizes and descriptors such as "sveramas".

```bash
python scripts/scrape_latts.py
```

Output: `data/latts-offers.json` (refreshed daily by the same workflow as Maxima).

---

## Product identity and grouping

Shared logic in `scripts/product_identity.py`:

- Latvian diacritics and punctuation normalized
- Word order / capitalization ignored
- Package sizes normalized (1 kg ≡ 1000 g)
- Different sizes and flavours stay separate

Output shapes:

- `offers` — flat source-level variants, each carrying `identityKey` /
  `canonicalProductId` / `packageSize`
- `reviewOffers` — needs manual check

The feeds do not store a grouped `products` array: the site groups offers by
`identityKey` across all chains itself, and the grouped copy more than doubled
the JSON every visitor had to parse. `summary.uniqueProducts` keeps the count.

## Expired offers

The site compares each offer's and booklet's `validUntil` (inclusive last day)
with today's date in Europe/Riga and hides anything that has ended, so a feed
that failed to refresh never shows finished promotions. Items without a
`validUntil` (Rimi e-veikals, LaTS, part of Maxima) are always shown. A chain
whose feed contains no current offers drops out of the store filter.

## Local preview

```bash
python3 -m http.server 8000
```

Open http://localhost:8000

## Admin panel

Open `http://localhost:8000/admin.html` to review ambiguous offers and inspect the
Gemini / Qwen review statistics. Gemini's daily usage comes from
`data/gemini-usage.json` (the configured default budget is 200 requests/day;
the counter uses UTC dates). Qwen runs locally and has no API request quota, so
the panel reports suggestions saved in the feeds and the remaining Maxima/Spar
review queue instead.

The overview also charts per-day model usage for the last 1 / 3 / 7 / 30 days
from `data/usage-history.json`: Gemini API requests mirror the daily ledger on
every save (`scripts/usage_history.py`), while the local Qwen steps record card
suggestions (`qwen_pdf_review.py`) and booklet pages (`booklet_vision.py`).
Days older than 45 are pruned. The file was bootstrapped from the git history of
`data/gemini-usage.json` and the Qwen answers in `data/vision-cache/`; rebuild or
repair it with `python scripts/build_usage_history.py`. Qwen card counts start
on 2026-12-02 (suggestions in the feeds carry no timestamps).

The site is static, so edits are stored in the browser's local IndexedDB draft
store. Use **Download changes** to export one edited feed as JSON or several as a
ZIP, then replace the matching files in `data/` and commit them. Imported feeds
can also be edited when the panel is opened without a local server. Approving a
card moves it from `reviewOffers` to `offers`; rejecting it archives it under
`rejectedOffers` in the exported feed. After publishing exported data, use
**Reset** to clear the browser's cached drafts and load the updated feed files.

## Scraper journal

`logs.html` (linked from the admin sidebar) lists every workflow run: per-store
health status, offer counts, notes and the scraper's own output. Full logs come
from `data/scraper-log.json`, which `run_scrapers.py` appends to via
`scripts/scraper_log.py` (last 30 runs; per store the first 5 and last 115 output
lines, 400 chars each, file capped at ~3 MB). Runs from before the journal
existed are reconstructed on the page from the per-store history in
`data/health.json` — with statuses and metrics but without output lines.

## Tests

```bash
python -m unittest discover -s tests -v
```

## GitHub Pages

Settings → Pages → source **GitHub Actions**.  
Workflow `.github/workflows/maxima.yml` refreshes every store feed listed in
`scripts/stores.py` daily, commits `data/` and deploys.  
The scrapers are started by `scripts/run_scrapers.py`, which runs independent
ones in parallel lanes taken from the registry (the Gemini budget is
reserved under a file lock, so Gemini users may run in any lane), prints
each scraper's log as a collapsible group and adds a duration
table to the job summary. A failing store only warns; a failing required store
(Maxima) fails the job. Run it locally with `python scripts/run_scrapers.py`.  
Trigger manually: Actions → Update Maxima offers and deploy → Run workflow.

### Feed health

After the scrapers finish, `scripts/feed_health.py` compares every new feed
with the one it replaced (the runner keeps the old bytes):

| Status | When | What happens |
|---|---|---|
| `restored` | the new feed is unreadable or breaks the contract, its offers fell below 40 % of the previous feed's still-valid offers (feeds of 20+ offers), or it is empty while a booklet is current | the previous feed is written back with `"health": {"status": "stale"}`; photos the scraper pruned come back from git |
| `failed` | the scraper exited with an error | its feed stays as it was |
| `degraded` | the share of offers with a regular price, pack size or photo fell by more than half, the review queue took most cards, or the feed has no valid offers and nothing to restore (booklet misread, expired, or no new one published yet) | the feed is published, the problem is reported |
| `ok` | none of the above | — |

Expired offers do not count, so a weekly booklet switch is not a collapse.
Each run is appended to `data/health.json` (60 runs per store, with the
current status, since when and how many runs in a row), printed as a table in
the job summary and shown in the admin panel's sources table.

The workflow then runs `python scripts/feed_health.py --sync-issues`, which
keeps one GitHub issue per unhealthy store (label `feed-health`, title
`Feed health: <store>`): opened at once for `restored`, after two runs in a
row for `failed` or `degraded`, updated while the problem lasts and closed
when the store is `ok` again. `python scripts/feed_health.py` prints the
current statuses locally.
