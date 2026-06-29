# Bundling Promotions — Where & How It Works

This document explains which files and lines are responsible for **bundling items to
different prices/sets** and **"buy N free N" sets**. All logic lives in the Flask
backend `app.py`, built around two promotion types:

- `tiered_price` — bundle pricing / sets at a different price
- `buy_gift` — buy N get N free

---

## 1. Data Model (Schema) — `app.py:900-1010`

Promotion definitions are stored across four tables:

| Table | Lines | Purpose |
|---|---|---|
| `promotions` | `app.py:902-916` | Campaign header: `type` (`tiered_price` \| `buy_gift`), `mix_match` flag (`app.py:920`), `lower_tier_stacking` (`once_per_set` \| `proportional`, `app.py:924`) |
| `promotion_products` | `app.py:978-986` | Which products a promotion applies to |
| `promotion_tiers` | `app.py:990-1000` | Each "set" rule: `trigger_qty` (the N), `bundle_price` (special set price) |
| `promotion_tier_gifts` | `app.py:1003-1010` | Gifts per buy-gift tier: `gift_qty` (free N) + `gift_product_id`. Allows multiple different free items per tier |

---

## 2. The Pricing / Bundling Engine — `app.py:3044-3181`

`_apply_promotions_to_order(conn, resolved_items)` is the core. It loads active
promotions, matches cart items to each promotion's product set (`app.py:3122-3123`),
then branches on type.

### Bundle to different prices / sets — `tiered_price` (`app.py:3127-3146`)

- `_calc_tiered_bundle_total` (`app.py:3023-3041`) does **greedy set stacking**:
  applies the largest qualifying set first
  (e.g. 9 units → 1×(6-set) + 1×(3-set), leftovers at regular price).
- Back-solves an effective unit price (`bundle_total / qty`) at `app.py:3146`
  so the line total reflects the bundle price.
- `mix_match` (`app.py:3129-3138`) decides whether quantities across different
  products in the promotion are pooled toward one set, or each product is
  bundled on its own (`app.py:3139-3146`).

### Buy N free N sets — `buy_gift` (`app.py:3148-3176`)

- Inner `_apply_buy_gift` (`app.py:3154-3169`) greedily applies the largest tier
  first; each completed set injects that tier's gifts, and also fires lower tiers —
  once per set or proportionally, controlled by `lower_tier_stacking`
  (`app.py:3151`, `app.py:3163-3168`).
- `_inject_gift` (`app.py:2990-3020`) appends a zero-price line item — either a
  specific gift product, or more of the purchased item if no `gift_product_id` is set.

**Invocation:** during order creation at `app.py:3335`
(`resolved = _apply_promotions_to_order(conn, resolved)`), right after items are
validated/priced.

---

## 3. Configuration / Validation (Admin CRUD) — `app.py:4181-4288`

`_validate_promotion_payload` is what *allows* admins to define these rules:

- Restricts type to `tiered_price` / `buy_gift` (`app.py:4196`).
- `tiered_price`: requires each tier's `trigger_qty` + `bundle_price`
  (set size and set price) (`app.py:4218-4234`).
- `buy_gift`: requires a `gifts` array per tier (multiple free items per set)
  (`app.py:4235-4265`).
- Enforces unique `trigger_qty` so set sizes don't collide (`app.py:4267-4269`).

CRUD endpoints that persist these:

| Endpoint | Line |
|---|---|
| `create_promotion` | `app.py:4304` |
| `update_promotion` | `app.py:4359` |
| `toggle_promotion` | `app.py:4420` |
| `list_promotions` | `app.py:3988` |
| `get_promotion` | `app.py:4101` |

Admin editor UI: Marketing Center inside `templates/settings.html`.

---

## 4. Cross-Item Gifting — "Buy N Apples, Get N Oranges"

Yes, this is supported — it's the `buy_gift` path:

- The **"buy" items** come from `promotion_products` (e.g. apples), matched at
  `app.py:3122-3123`.
- The **free items** come from each tier's `gifts`, where `gift_product_id` can point
  to **any product** (e.g. oranges), injected by `_inject_gift` at `app.py:2994-3009`.

So "buy N apples → get N oranges" = a `buy_gift` promotion with apples as the
applicable products, and a tier with `trigger_qty = N` and a gift of `gift_qty = N`,
`gift_product_id = orange`. The orange is added as a zero-price line (`app.py:3005`).

Additional behaviors:

- **Multiple different gifts per tier** — `gifts` is an array (`app.py:4236-4257`), so
  buy N apples → get 2 oranges + 1 banana is valid.
- **Gift = same item** — leave `gift_product_id` empty to give more of the purchased
  item instead (`app.py:3010-3020`); the classic "buy 10 get 1 free (same)" case.
- **Multiple buy items** — list several trigger products; `mix_match` (`app.py:3171-3176`)
  controls whether their quantities pool toward N, or each is counted separately.
- **Gift scales with sets** — buy 2N apples → get 2N oranges via greedy stacking
  (`app.py:3156-3169`).

> Note: `tiered_price` (bundle pricing) only charges a special set price and **cannot**
> hand out a different product. Cross-item gifting is strictly the `buy_gift` path.

---

## Summary

| Feature | Type | Key code |
|---|---|---|
| Items bundled to different prices / sets | `tiered_price` | `_calc_tiered_bundle_total` (`app.py:3023`), engine (`app.py:3127-3146`) |
| Buy N free N sets | `buy_gift` | `_apply_buy_gift` (`app.py:3154-3176`), `_inject_gift` (`app.py:2990`) |
| Buy N apples → get N oranges (cross-item) | `buy_gift` | `_inject_gift` (`app.py:2994-3009`), gifts validation (`app.py:4236-4257`) |
