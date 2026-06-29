# buy_gift Greedy Stacking & Lower-Tier Toggle — Design Spec
**Date:** 2026-05-29
**Status:** Approved

---

## Problem

Two bugs exist in the `buy_gift` promotion system after the relational-tiers migration:

### Bug 1 — Checkout preview only shows the top-tier freebie
`_buildPromoDisplayItems` in `checkout.html` uses `.find()` to locate the single best qualifying tier. Buying 6 units with tiers at 4 and 6 shows only the tier-6 gift in the preview, even though both tiers qualify and both are registered in the order.

### Bug 2 — Engine fires each tier exactly once regardless of quantity
`_apply_promotions_to_order` in `app.py` uses milestone-style logic:
- It does not repeat: buying 12A with a T6 tier gives 1 set's worth of gifts, not 2.
- It does not include lower-tier gifts in higher-tier sets: buying 6A with T3→B and T6→C gives only 1C, not 1C+1B.

---

## Goals

1. Replace milestone engine with **greedy stacking** — the same greedy-largest-first approach used by `tiered_price`.
2. When a higher-tier set fires, it also fires **all lower tiers** — mode controlled per-promotion.
3. Add a **`lower_tier_stacking` toggle** in the admin UI so admins can choose between:
   - `once_per_set` (default): each higher-tier set fires each lower tier exactly once.
   - `proportional`: each higher-tier set fires each lower tier floor(high_qty ÷ low_qty) times.
4. Fix the checkout preview JavaScript to mirror the new engine algorithm.

---

## Non-Goals

- Changes to `tiered_price` stacking logic (already correct).
- Changes to `mix_match` semantics (still applies — just uses `total_qty` instead of per-item `qty`).
- Changes to product.html badges (informational only, no algorithm involved).

---

## Worked Examples

**Setup:** T3 (every 3A → 1B), T6 (every 6A → 1C), mode = `once_per_set`

| Qty | Greedy step | Gifts |
|---|---|---|
| 3A | T6: 0 sets. T3: 1 set → 1B. | **1B** |
| 9A | T6: 1 set → 1C + 1B (lower). Remaining 3A. T3: 1 set → 1B. | **2B + 1C** |
| 12A | T6: 2 sets → 2C + 2B (lower). Remaining 0. | **2B + 2C** |

**Same setup, mode = `proportional`** (6 ÷ 3 = 2):

| Qty | Greedy step | Gifts |
|---|---|---|
| 9A | T6: 1 set → 1C + 2B (lower, 6÷3=2). Remaining 3A. T3: 1 set → 1B. | **3B + 1C** |
| 12A | T6: 2 sets → 2C + 4B (lower, 2×(6÷3=2)). | **4B + 2C** |

---

## Database Schema Change

```sql
ALTER TABLE promotions ADD COLUMN lower_tier_stacking TEXT NOT NULL DEFAULT 'once_per_set'
```

Added idempotently in `init_db()` via `try/except`. Valid values: `'once_per_set'`, `'proportional'`. Column is present for all promotion types but only read by the engine for `buy_gift`.

---

## Backend Engine (`app.py`)

### Replace `buy_gift` branch in `_apply_promotions_to_order`

Current (milestone, fires each tier once):
```python
for tier in tiers:
    if qty >= tier['trigger_qty']:
        _inject_gift(...)
```

New (greedy stacking):
```python
stacking_mode = promo['lower_tier_stacking'] or 'once_per_set'
sorted_tiers = sorted(tiers, key=lambda t: t['trigger_qty'], reverse=True)
remaining = qty

for idx, tier in enumerate(sorted_tiers):
    n = remaining // tier['trigger_qty']
    if n == 0:
        continue
    # This tier's own gift (src = [i] for per-item, or matching for mix_match)
    _inject_gift(conn, tier['gift_product_id'], n * tier['gift_qty'], items, src)
    # Lower-tier gifts included in each set
    for lower in sorted_tiers[idx + 1:]:
        if stacking_mode == 'proportional':
            multiplier = tier['trigger_qty'] // lower['trigger_qty']
        else:  # once_per_set
            multiplier = 1
        _inject_gift(conn, lower['gift_product_id'], n * multiplier * lower['gift_qty'], items, src)
    remaining -= n * tier['trigger_qty']
```

For the **non-mix_match** path: loop over each matching item index `i`, set `src = [i]`, `qty = items[i]['qty']`.
For the **mix_match** path: set `src = matching`, `qty = sum(items[i]['qty'] for i in matching)`.

### Update `_serialize_promotion`

Add `lower_tier_stacking` to the returned dict so both the admin modal and checkout preview can read it:
```python
"lower_tier_stacking": row['lower_tier_stacking'] or 'once_per_set',
```

### Update `_validate_promotion_payload`

Accept `lower_tier_stacking` in the payload:
```python
lower_tier_stacking = data.get('lower_tier_stacking', 'once_per_set')
if lower_tier_stacking not in ('once_per_set', 'proportional'):
    lower_tier_stacking = 'once_per_set'
```

Include in the normalized payload dict and write it when creating/updating a promotion.

---

## Admin UI (`package.html`)

### New radio in `giftConfig` section

Below the existing mix_match checkbox, add:

```html
<div class="mt-4 pt-4 border-t border-slate-200">
    <div class="text-xs font-medium text-slate-500 mb-2">赠品叠加模式</div>
    <div class="flex flex-col gap-2">
        <label class="flex items-center gap-2 text-sm cursor-pointer">
            <input type="radio" name="giftStacking" value="once_per_set" class="text-blue-600" checked>
            每档计一次 <span class="text-xs text-slate-400">（每组高档赠品包含一份低档赠品）</span>
        </label>
        <label class="flex items-center gap-2 text-sm cursor-pointer">
            <input type="radio" name="giftStacking" value="proportional" class="text-blue-600">
            按比例叠加 <span class="text-xs text-slate-400">（高档组内按倍数计低档赠品）</span>
        </label>
    </div>
</div>
```

### Save payload

Add to the payload object in `promoSaveBtn` handler:
```javascript
payload.lower_tier_stacking = document.querySelector('input[name="giftStacking"]:checked').value;
```

### Prefill (edit mode)

In `prefillFromServer`, set the radio after loading:
```javascript
const stackingVal = p.lower_tier_stacking || 'once_per_set';
const stackingRadio = document.querySelector(`input[name="giftStacking"][value="${stackingVal}"]`);
if (stackingRadio) stackingRadio.checked = true;
```

---

## Checkout Preview (`checkout.html`)

### Replace `buy_gift` block in `_buildPromoDisplayItems`

Current (best-tier-only):
```javascript
const best = sorted.find(t => display[i].qty >= (t.trigger_qty || 0));
if (best) addGift(..., best);
```

New (greedy stacking, mirrors engine):
```javascript
function calcGifts(qty, sortedDesc, stackingMode) {
    const gifts = [];   // [{tier, totalQty}]
    let remaining = qty;
    for (let idx = 0; idx < sortedDesc.length; idx++) {
        const tier = sortedDesc[idx];
        const n = Math.floor(remaining / tier.trigger_qty);
        if (n === 0) continue;
        gifts.push({ tier, qty: n * tier.gift_qty });
        // lower-tier gifts within each set
        for (let j = idx + 1; j < sortedDesc.length; j++) {
            const lower = sortedDesc[j];
            const multiplier = stackingMode === 'proportional'
                ? Math.floor(tier.trigger_qty / lower.trigger_qty)
                : 1;
            gifts.push({ tier: lower, qty: n * multiplier * lower.gift_qty });
        }
        remaining -= n * tier.trigger_qty;
    }
    return gifts;
}
```

Called for both mix_match (uses `totalQty`) and per-item (uses `display[i].qty`) cases. Each entry in the returned array maps to one `addGift()` call.

---

## Acceptance Criteria

- [ ] `promotions.lower_tier_stacking` column exists after app start, defaults to `'once_per_set'`
- [ ] Buying 9A with T3→B and T6→C (once_per_set) injects 2B + 1C in the order
- [ ] Buying 12A with T3→B and T6→C (once_per_set) injects 2B + 2C in the order
- [ ] Buying 12A with T3→B and T6→C (proportional) injects 4B + 2C in the order
- [ ] Buying 3A (below T6) injects only 1B, not 1C
- [ ] Checkout preview shows all gift lines matching what the engine will inject
- [ ] Admin modal shows the stacking radio; saving and reloading preserves the choice
- [ ] `tiered_price` promotions are unaffected
- [ ] `mix_match` works correctly with new stacking logic
