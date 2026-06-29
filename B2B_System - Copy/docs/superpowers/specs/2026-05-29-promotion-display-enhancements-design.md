# Promotion Display Enhancements Design

**Date:** 2026-05-29

## Goal

Three customer-facing promotion display improvements:
1. Per-tier custom badge labels (admin-configurable, falls back to auto-generated text)
2. Clickable promotion badge → detail modal on the customer product catalog page
3. Gift row consolidation on the checkout page (same product_id gift rows merged into one)

## Architecture

All changes use Approach A: targeted minimal edits per feature, no new files, no new API endpoints. The customer product page already fetches `/api/promotions?status=active` at load time so all promotion data is available on-page for the modal with zero extra round-trips. Gift consolidation is a pure JS post-processing pass in checkout with no backend involvement. The only backend change is a single `ALTER TABLE` DB migration for the new `custom_label` column.

**Tech Stack:** Flask + SQLite (backend), Vanilla JS + Tailwind CSS (frontend), existing template patterns.

---

## Feature 1: Per-Tier Custom Label

### DB

Add nullable `custom_label TEXT` column to `promotion_tiers`:

```sql
ALTER TABLE promotion_tiers ADD COLUMN custom_label TEXT;
```

Wrapped in an idempotent try/except block in `init_db()` (same pattern as `mix_match` and `lower_tier_stacking` migrations).

### Backend (`app.py`)

- **`_serialize_promotion()`**: include `custom_label` in each tier dict alongside existing fields (`trigger_qty`, `gift_qty`, etc.)
- **`_validate_promotion_payload()`**: accept optional `custom_label` string per tier (no validation beyond type check — empty string treated same as absent)
- **`create_promotion()` / `update_promotion()`**: write `custom_label` to `promotion_tiers` INSERT/UPDATE

### Admin UI (`templates/package.html`)

In `addGiftTierRow()`, add a compact text input after the qty fields:

```html
<input type="text" class="tier-custom-label" placeholder="自定义标签 (可选)"
       style="width:140px; font-size:12px; padding:2px 6px; border:1px solid #e2e8f0; border-radius:4px;">
```

Save handler: include `custom_label: row.querySelector('.tier-custom-label').value.trim() || null` in each tier object.

`prefillFromServer`: set `.tier-custom-label` value from `t.custom_label` when editing an existing promotion.

### Customer Display (`templates/customer/product.html`)

Badge text fallback rule:
- If `t.custom_label` is non-empty → use it as the full badge text
- Else for `buy_gift` → `买${t.trigger_qty}送${t.gift_qty}`
- Else for `tiered_price` → `买${t.trigger_qty}件=RM${t.bundle_price}`

The per-tier badge text is joined with ` / ` as before, but now each tier segment is independently customisable.

---

## Feature 2: Clickable Badge → Promotion Detail Modal

### Data availability

The existing `promoByProductId` fetch (`/api/promotions?status=active`) already returns full promotion objects including `name`, `type`, `mix_match`, `tiers` (with `gift_product` sub-objects and `custom_label`). We store these in a module-level `promoMap = {}` (keyed by `pr.id`) while building `promoByProductId`, making them accessible to click handlers.

### Badge markup

Each badge `<span>` gets `onclick="openPromoModal(${pr.id})"` and `style="cursor:pointer;"` added. No other structural change.

### Modal HTML

A single hidden overlay `<div id="promoDetailModal">` appended once to the page body:

```
┌──────────────────────────────────┐
│ [Promotion Name]        [组合价] ×│
│ ─────────────────────────────── │
│ [tier badge text]                │
│   🖼 Gift product image + name   │
│   (repeated per tier)            │
│ ─────────────────────────────── │
│ 支持混搭  (if mix_match=true)    │
└──────────────────────────────────┘
```

Styled with Tailwind utilities consistent with existing modals on the page. Fixed-center positioning, semi-transparent overlay backdrop. Click outside or × closes.

### JS functions

- **`openPromoModal(promoId)`**: looks up `promoMap[promoId]`, fills modal content (title, type chip, tier rows, mix_match note), removes `hidden` class
- **`closePromoModal()`**: adds `hidden` class back
- Overlay click listener: calls `closePromoModal()` when clicking the backdrop (not the card itself)

### Tier row rendering inside modal

For each tier (sorted ascending by `trigger_qty`):
- Label: `t.custom_label || auto-generated text`
- Gift product: if `t.gift_product` exists → small `<img>` (24×24) + name; else → "同款商品"
- Gift qty: shown as `× N`

For `tiered_price` tiers: label + `RM ${bundle_price}` per set, no gift product.

---

## Feature 3: Gift Row Consolidation in Checkout

### Change 1 — Tag gift rows with product_id

In `addGift()` inside `_buildPromoDisplayItems` (`checkout.html`), set `product_id` on pushed gift rows:

```js
// Before
display.push({ ..., product_id: null });

// After
display.push({ ..., product_id: tier?.gift_product_id ?? null });
```

"Same product as purchased" gifts (where `tier.gift_product_id` is absent/null) keep `product_id: null` and are excluded from consolidation.

### Change 2 — Post-processing consolidation pass

After `_buildPromoDisplayItems` returns the display array, before the render loop:

```js
// Consolidate gift rows with same non-null product_id
const giftMap = new Map();
const consolidated = [];
for (const row of display) {
  if (row.isGift && row.product_id !== null) {
    if (giftMap.has(row.product_id)) {
      giftMap.get(row.product_id).qty += row.qty;
    } else {
      giftMap.set(row.product_id, row);
      consolidated.push(row);
    }
  } else {
    consolidated.push(row);
  }
}
// use `consolidated` for rendering
```

Non-gift rows and null-product-id gift rows pass through unchanged. Order in the display array is preserved: the first occurrence of each gift product keeps its position.

---

## Error Handling

- `custom_label`: backend accepts null/empty string, frontend falls back gracefully — no validation needed beyond type check
- Modal: if `promoMap[id]` is missing (race condition on fetch), `openPromoModal` returns early without showing the modal
- Consolidation: if `tier` is undefined in `addGift()` (defensive), `tier?.gift_product_id ?? null` safely returns null

---

## Files Changed

| File | Change |
|---|---|
| `app.py` | `init_db` ALTER TABLE, `_serialize_promotion`, `_validate_promotion_payload`, `create_promotion`, `update_promotion` |
| `templates/package.html` | `addGiftTierRow`, save handler, `prefillFromServer` |
| `templates/customer/product.html` | badge text logic, badge onclick, `promoMap`, modal HTML + JS |
| `templates/customer/checkout.html` | `addGift` product_id tagging, consolidation pass |
