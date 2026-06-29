# Promotion Relational Tiers — Design Spec
**Date:** 2026-05-28
**Status:** Approved

---

## Problem

The `promotions` table stores tier rules and applicable products as JSON blobs (`config TEXT`, `product_ids TEXT`). This means:

- No referential integrity — phantom product IDs are silently accepted
- No DB-level validation — malformed payloads from the frontend go straight in
- Hard to query per-tier data without parsing JSON in Python
- A single `gift_product_id` column shared across all tiers — impossible to give different gift products at different thresholds
- `buy_gift` engine uses "best tier wins" — buying more doesn't stack rewards

---

## Goals

1. Replace `config` JSON (tiers + mix_match) with a `promotion_tiers` relational table
2. Replace `product_ids` JSON with a `promotion_products` relational table
3. Support per-tier different gift products (each tier can specify its own gift product)
4. Change `buy_gift` engine from "best tier wins" to **cumulative** — all qualifying tiers fire when a threshold is met
5. Migrate existing promotion data at startup without data loss

---

## Non-Goals

- Changes to `tiered_price` stacking logic (already correct — greedy largest-first)
- Changes to promotion list UI layout or filter behaviour
- Changes to how `mix_match` behaves conceptually

---

## Database Schema Changes

### `promotions` table (modified)

Add one new column; stop writing the three JSON columns (kept as nullable legacy):

```sql
ALTER TABLE promotions ADD COLUMN mix_match INTEGER NOT NULL DEFAULT 0;
-- promotions.config, promotions.product_ids, promotions.gift_product_id
-- are kept as nullable columns but no longer written after migration
```

After migration these legacy columns are ignored by all application code.

### New `promotion_products` table

Replaces `promotions.product_ids` JSON array.

```sql
CREATE TABLE IF NOT EXISTS promotion_products (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    promotion_id  INTEGER NOT NULL REFERENCES promotions(id) ON DELETE CASCADE,
    product_id    INTEGER NOT NULL REFERENCES products(id)   ON DELETE CASCADE,
    UNIQUE (promotion_id, product_id)
);
CREATE INDEX IF NOT EXISTS idx_promo_products_promotion ON promotion_products(promotion_id);
CREATE INDEX IF NOT EXISTS idx_promo_products_product   ON promotion_products(product_id);
```

### New `promotion_tiers` table

Replaces both `config.tiers` JSON and `promotions.gift_product_id`.

```sql
CREATE TABLE IF NOT EXISTS promotion_tiers (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    promotion_id     INTEGER NOT NULL REFERENCES promotions(id) ON DELETE CASCADE,
    sort_order       INTEGER NOT NULL DEFAULT 0,
    trigger_qty      INTEGER NOT NULL,          -- "buy X" threshold (both types)
    bundle_price     REAL,                      -- total bundle price (tiered_price only; NULL for buy_gift)
    gift_qty         INTEGER,                   -- free units to inject (buy_gift only; NULL for tiered_price)
    gift_product_id  INTEGER REFERENCES products(id),
                                                -- NULL = same product as purchased (buy_gift only)
    CONSTRAINT chk_type CHECK (
        (bundle_price IS NOT NULL AND gift_qty IS NULL)   -- tiered_price row
        OR
        (bundle_price IS NULL AND gift_qty IS NOT NULL)   -- buy_gift row
    )
);
CREATE INDEX IF NOT EXISTS idx_promo_tiers_promotion ON promotion_tiers(promotion_id);
```

**Row semantics:**

| Promotion type | `trigger_qty` | `bundle_price` | `gift_qty` | `gift_product_id` |
|---|---|---|---|---|
| `tiered_price` | buy threshold | total price for that bundle | NULL | NULL |
| `buy_gift` | buy threshold | NULL | units to give free | NULL = same product; integer = specific product |

---

## Migration (in `init_db()`)

Runs idempotently on every app startup:

1. `ALTER TABLE promotions ADD COLUMN mix_match ...` (no-op if already exists)
2. Create `promotion_products` and `promotion_tiers` tables (`IF NOT EXISTS`)
3. For each existing promotion where no rows exist yet in `promotion_tiers`:
   - Parse `config` JSON → insert `promotion_tiers` rows
   - Copy `config.mix_match` → `promotions.mix_match`
   - For `buy_gift` rows: set `gift_product_id` from the promotion-level `gift_product_id` (all tiers inherit the same value — preserves existing behaviour)
4. For each existing promotion where no rows exist yet in `promotion_products`:
   - Parse `product_ids` JSON → insert `promotion_products` rows

The old JSON columns are never written again but remain in the schema as nullable/unused to avoid a destructive `DROP COLUMN`.

---

## Backend Logic Changes

### `_serialize_promotion(row)`

Join `promotion_tiers` and `promotion_products` from DB instead of parsing JSON columns. Returns:

```json
{
  "id": 1,
  "name": "...",
  "type": "buy_gift",
  "mix_match": false,
  "products": [{ "id": 5, "name": "Toothbrush" }],
  "tiers": [
    { "id": 1, "sort_order": 0, "trigger_qty": 2, "gift_qty": 1, "gift_product_id": 7 },
    { "id": 2, "sort_order": 1, "trigger_qty": 4, "gift_qty": 1, "gift_product_id": 9 }
  ],
  "start_time": null,
  "end_time": null,
  "is_active": true
}
```

### `_validate_promotion_payload()`

Updated validation:
- `mix_match`: boolean, defaults false
- `product_ids`: list of integers; each must exist in `products` table
- `tiers`: non-empty list; each tier validated per type:
  - `tiered_price`: `trigger_qty > 0`, `bundle_price >= 0`
  - `buy_gift`: `trigger_qty > 0`, `gift_qty > 0`, optional `gift_product_id` must exist in `products`

### `POST /api/promotions` and `PUT /api/promotions/<id>`

Write flow:
1. Validate payload
2. Insert/update `promotions` row (with `mix_match` column, no JSON columns written)
3. Delete + re-insert `promotion_products` rows
4. Delete + re-insert `promotion_tiers` rows

### `DELETE /api/promotions/<id>`

`ON DELETE CASCADE` on both new tables handles cleanup automatically.

### `_apply_promotions_to_order(conn, resolved_items)`

Read `promotion_tiers` and `promotion_products` from DB (no JSON parsing).

**`buy_gift` engine change — cumulative tiers:**

Current behaviour (replaced):
```python
best = next((t for t in sorted_tiers if qty >= t['buy_qty']), None)
if best:
    _inject_gift(...)  # only one gift per promotion
```

New behaviour — **milestone style, fire once per qualifying tier**:
```python
for tier in sorted_tiers:
    if qty >= tier['trigger_qty']:
        _inject_gift(conn, tier['gift_product_id'], tier['gift_qty'], items, [i])
```

Each tier fires **at most once** when its threshold is met. Buying 4 units with tiers at 2 and 4 gives exactly 1 toothpaste (tier 1) + 1 cup (tier 2), not 2 toothpastes + 1 cup.

This means tier design is intentional: admins set thresholds as milestones, not per-unit multipliers. If a repeating gift is needed (e.g. "every 2 units"), a single tier with a low threshold handles that via the existing `tiered_price` type instead.

`tiered_price` stacking logic (`_calc_tiered_bundle_total`) is unchanged.

### `_inject_gift(conn, gift_product_id, gift_qty, items, source_indices)`

Already accepts `gift_product_id=None` (falls back to source product). No change needed.

---

## Frontend Changes (`package.html`)

### `buy_gift` tier rows

Each tier row gains an inline gift selector alongside the existing qty inputs:

```
买 [2] 件，送 [1] 件  [同款 ▼ / 选择商品]  [×]
```

- Default: "同款" (same product, `gift_product_id = null`)
- Click "选择商品" → opens the existing product picker modal in single-select mode
- Selected product shown as a chip inline in the tier row

### Save payload shape

Tiers sent as an array on the promotion object:

```json
{
  "name": "...",
  "type": "buy_gift",
  "mix_match": false,
  "product_ids": [5],
  "tiers": [
    { "trigger_qty": 2, "gift_qty": 1, "gift_product_id": null },
    { "trigger_qty": 4, "gift_qty": 1, "gift_product_id": 9 }
  ]
}
```

For `tiered_price`:
```json
{
  "tiers": [
    { "trigger_qty": 3, "bundle_price": 20.00 },
    { "trigger_qty": 6, "bundle_price": 35.00 }
  ]
}
```

### Prefill (edit mode)

`prefillFromServer` reads the `tiers` array and reconstructs tier rows with gift product chips populated.

### List table — `fmtTiers()`

Updated to render per-tier gift product names from the `tiers` array instead of a single promotion-level `gift_product_id`.

---

## Acceptance Criteria

- [ ] `promotion_tiers` and `promotion_products` tables created on startup
- [ ] Existing promotions migrated — no data loss, old JSON columns ignored
- [ ] `POST /PUT /api/promotions` writes to new tables, not JSON columns
- [ ] `GET /api/promotions` and `GET /api/promotions/<id>` read from new tables
- [ ] `buy_gift` order engine fires all qualifying tiers (cumulative)
- [ ] Each `buy_gift` tier can have its own gift product or fall back to same product
- [ ] Frontend tier rows for `buy_gift` show per-tier gift product picker
- [ ] Saving and reloading a promotion round-trips correctly through new tables
- [ ] Invalid product IDs in tiers are rejected by backend validation
