# buy_gift Greedy Stacking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers-extended-cc:subagent-driven-development (recommended) or superpowers-extended-cc:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix two bugs in the `buy_gift` promotion system — the engine fires each tier only once instead of repeating per set, and the checkout preview only shows the top-tier gift — and add a per-promotion `lower_tier_stacking` toggle (`once_per_set` vs `proportional`) with a radio button in the admin modal.

**Architecture:** One new DB column (`lower_tier_stacking` on `promotions`) drives a fork in both the Python order engine and the JavaScript checkout preview. The admin modal gets a radio to set the mode; the serializer exposes it in the API response so the preview can mirror the engine exactly. Three independent tasks: backend first, then admin UI and checkout preview in parallel.

**Tech Stack:** Python/Flask, SQLite, plain HTML + vanilla JS + Tailwind CDN.

**Spec:** `docs/superpowers/specs/2026-05-29-buy-gift-greedy-stacking-design.md`

---

## File Map

| File | What changes |
|---|---|
| `app.py` | `init_db()` — add `lower_tier_stacking` column; `_serialize_promotion` — expose field; `_validate_promotion_payload` — accept field; `create_promotion` / `update_promotion` — write field; `_apply_promotions_to_order` — replace milestone with greedy stacking |
| `templates/package.html` | `giftConfig` HTML — add stacking radio; `openPromoModal` reset — reset radio; save handler — include field in payload; `prefillFromServer` — set radio from API |
| `templates/customer/checkout.html` | `_buildPromoDisplayItems` — replace best-tier-only JS with greedy stacking |

---

## Task 1: DB Column + Backend Greedy Engine

**Goal:** Add `lower_tier_stacking` column to `promotions`, expose it in the serializer and validation, write it in create/update routes, and replace the milestone `buy_gift` engine with greedy stacking plus hierarchical lower-tier gift inclusion.

**Files:**
- Modify: `app.py` (init_db around line 918, _serialize_promotion ~3903, _validate_promotion_payload ~4061, create_promotion ~4169, update_promotion ~4216, _apply_promotions_to_order ~3097)

**Acceptance Criteria:**
- [ ] `promotions.lower_tier_stacking` column exists after app restart, defaults to `'once_per_set'`
- [ ] `GET /api/promotions` includes `"lower_tier_stacking": "once_per_set"` in every promotion object
- [ ] Buying 9 units with T3→B and T6→C (once_per_set) injects 2B + 1C into the order
- [ ] Buying 12 units with T3→B and T6→C (once_per_set) injects 2B + 2C into the order
- [ ] Buying 12 units with T3→B and T6→C (proportional, 6÷3=2) injects 4B + 2C into the order
- [ ] Buying 3 units (below T6 threshold) injects only 1B, not 1C
- [ ] `tiered_price` promotions are unaffected

**Verify:** Start app, create a buy_gift promotion with T3→B and T6→C. Place an order of 9 units → order detail shows 2 gift lines (1B + 1C). Place order of 12 units → shows 2B + 2C.

**Steps:**

- [ ] **Step 1: Add `lower_tier_stacking` column in `init_db()`**

Find the `mix_match` column migration block (around line 918 in app.py — it looks like this):
```python
    try:
        cursor.execute('ALTER TABLE promotions ADD COLUMN mix_match INTEGER NOT NULL DEFAULT 0')
    except Exception:
        pass  # column already exists
```

Immediately after that block, add:
```python
    try:
        cursor.execute("ALTER TABLE promotions ADD COLUMN lower_tier_stacking TEXT NOT NULL DEFAULT 'once_per_set'")
    except Exception:
        pass  # column already exists
```

- [ ] **Step 2: Expose `lower_tier_stacking` in `_serialize_promotion` (app.py ~3903)**

Find `_serialize_promotion`. In the returned dict, after the `"mix_match"` line, add:
```python
        "mix_match":             bool(row['mix_match']),
        "lower_tier_stacking":   row['lower_tier_stacking'] or 'once_per_set',
```

- [ ] **Step 3: Accept `lower_tier_stacking` in `_validate_promotion_payload` (app.py ~4061)**

Find `_validate_promotion_payload`. After the line `mix_match = bool(data.get('mix_match', False))`, add:
```python
    lower_tier_stacking = data.get('lower_tier_stacking', 'once_per_set')
    if lower_tier_stacking not in ('once_per_set', 'proportional'):
        lower_tier_stacking = 'once_per_set'
```

In the returned dict (at the end of the function), add `lower_tier_stacking` after `mix_match`:
```python
    return None, {
        "name": name,
        "type": promo_type,
        "mix_match": 1 if mix_match else 0,
        "lower_tier_stacking": lower_tier_stacking,
        "product_ids": product_ids,
        "tiers": normalized_tiers,
        "start_time": normalize_dt(start_time),
        "end_time": normalize_dt(end_time),
    }
```

- [ ] **Step 4: Write `lower_tier_stacking` in `create_promotion` (app.py ~4186)**

Find the INSERT in `create_promotion`. Replace:
```python
            cursor.execute('''
                INSERT INTO promotions (name, type, mix_match, start_time, end_time,
                                        is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            ''', (payload['name'], payload['type'], payload['mix_match'],
                  payload['start_time'], payload['end_time'], now, now))
```
With:
```python
            cursor.execute('''
                INSERT INTO promotions (name, type, mix_match, lower_tier_stacking,
                                        start_time, end_time, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            ''', (payload['name'], payload['type'], payload['mix_match'],
                  payload['lower_tier_stacking'],
                  payload['start_time'], payload['end_time'], now, now))
```

- [ ] **Step 5: Write `lower_tier_stacking` in `update_promotion` (app.py ~4235)**

Find the UPDATE in `update_promotion`. Replace:
```python
            conn.execute('''
                UPDATE promotions
                SET name=?, type=?, mix_match=?, start_time=?, end_time=?, updated_at=?
                WHERE id=?
            ''', (payload['name'], payload['type'], payload['mix_match'],
                  payload['start_time'], payload['end_time'], now, promo_id))
```
With:
```python
            conn.execute('''
                UPDATE promotions
                SET name=?, type=?, mix_match=?, lower_tier_stacking=?,
                    start_time=?, end_time=?, updated_at=?
                WHERE id=?
            ''', (payload['name'], payload['type'], payload['mix_match'],
                  payload['lower_tier_stacking'],
                  payload['start_time'], payload['end_time'], now, promo_id))
```

- [ ] **Step 6: Replace the `buy_gift` branch in `_apply_promotions_to_order` (app.py ~3097)**

Find and replace the entire `elif promo['type'] == 'buy_gift':` block (lines 3097–3112). Replace:
```python
        elif promo['type'] == 'buy_gift':
            # Milestone-style: all tiers whose trigger_qty is met fire once each
            # tiers are already sorted ASC by trigger_qty from the DB query
            if mix_match:
                total_qty = sum(items[i]['qty'] for i in matching)
                for tier in tiers:
                    if total_qty >= tier['trigger_qty']:
                        _inject_gift(conn, tier['gift_product_id'],
                                     tier['gift_qty'], items, matching)
            else:
                for i in matching:
                    qty = items[i]['qty']
                    for tier in tiers:
                        if qty >= tier['trigger_qty']:
                            _inject_gift(conn, tier['gift_product_id'],
                                         tier['gift_qty'], items, [i])
```
With:
```python
        elif promo['type'] == 'buy_gift':
            # Greedy stacking (largest tier first). Each high-tier set also fires
            # all lower tiers — once_per_set (1×) or proportional (high÷low ×).
            stacking_mode = promo['lower_tier_stacking'] or 'once_per_set'
            sorted_tiers = sorted(tiers, key=lambda t: t['trigger_qty'], reverse=True)

            def _apply_buy_gift(qty, src):
                remaining = qty
                for idx, tier in enumerate(sorted_tiers):
                    n = remaining // tier['trigger_qty']
                    if n == 0:
                        continue
                    _inject_gift(conn, tier['gift_product_id'],
                                 n * tier['gift_qty'], items, src)
                    for lower in sorted_tiers[idx + 1:]:
                        if stacking_mode == 'proportional':
                            mult = tier['trigger_qty'] // lower['trigger_qty']
                        else:
                            mult = 1
                        _inject_gift(conn, lower['gift_product_id'],
                                     n * mult * lower['gift_qty'], items, src)
                    remaining -= n * tier['trigger_qty']

            if mix_match:
                total_qty = sum(items[i]['qty'] for i in matching)
                _apply_buy_gift(total_qty, matching)
            else:
                for i in matching:
                    _apply_buy_gift(items[i]['qty'], [i])
```

- [ ] **Step 7: Commit**

```bash
git add app.py
git commit -m "feat: greedy stacking buy_gift engine with lower_tier_stacking mode"
```

---

## Task 2: Admin UI Stacking Mode Toggle

**Goal:** Add a `赠品叠加模式` radio button group to the `buy_gift` config section in `package.html`, wired to the save payload and prefilled when editing an existing promotion.

**Files:**
- Modify: `templates/package.html` (HTML ~line 169, JS reset ~line 480, save handler ~line 683, prefillFromServer ~line 730)

**Acceptance Criteria:**
- [ ] The `giftConfig` panel shows a "赠品叠加模式" section with two radio options below the mix_match checkbox
- [ ] New promotion modal defaults to `once_per_set` selected
- [ ] Saving a promotion includes `"lower_tier_stacking"` in the POST/PUT payload
- [ ] Editing an existing promotion pre-selects the correct radio from `p.lower_tier_stacking`

**Verify:** Open `/package.html` → create a new buy_gift promotion → modal shows the stacking radio defaulted to "每档计一次". Save, then re-open the promotion → same radio is still selected. Switch to "按比例叠加", save, reopen → radio shows proportional.

**Steps:**

- [ ] **Step 1: Add stacking radio HTML inside `giftConfig`**

In `templates/package.html`, find the mix_match label block (around line 166):
```html
                            <label class="mt-4 flex items-start gap-2 cursor-pointer">
                                <input id="giftMixMatch" type="checkbox" class="mt-0.5 rounded text-blue-600 focus:ring-blue-500">
                                <span class="text-sm text-slate-700">允许跨商品凑单 <span class="text-xs text-slate-500 block">勾选后,任意商品组合达到总数即可享受买赠</span></span>
                            </label>
                            <div class="mt-4 pt-4 border-t border-slate-200">
```

Between the closing `</label>` and the existing `<div class="mt-4 pt-4 border-t...">赠品设置`, insert:
```html
                            <div class="mt-4 pt-4 border-t border-slate-200">
                                <div class="text-xs font-medium text-slate-500 mb-2">赠品叠加模式</div>
                                <div class="flex flex-col gap-2">
                                    <label class="flex items-center gap-2 text-sm cursor-pointer">
                                        <input type="radio" name="giftStacking" value="once_per_set" class="text-blue-600" checked>
                                        <span>每档计一次 <span class="text-xs text-slate-400">（高档套装含一份低档赠品）</span></span>
                                    </label>
                                    <label class="flex items-center gap-2 text-sm cursor-pointer">
                                        <input type="radio" name="giftStacking" value="proportional" class="text-blue-600">
                                        <span>按比例叠加 <span class="text-xs text-slate-400">（高档套装按倍数含低档赠品）</span></span>
                                    </label>
                                </div>
                            </div>
```

So the final structure is: mix_match checkbox → stacking radio div → 赠品设置 div.

- [ ] **Step 2: Reset the radio in `openPromoModal`**

Find the reset block in `openPromoModal` (around line 480). After:
```javascript
            document.getElementById('giftMixMatch').checked = false;
```
Add:
```javascript
            document.querySelector('input[name="giftStacking"][value="once_per_set"]').checked = true;
```

- [ ] **Step 3: Add `lower_tier_stacking` to the save payload**

Find the `buy_gift` branch in the save handler. After:
```javascript
                payload.mix_match = document.getElementById('giftMixMatch').checked;
```
Add:
```javascript
                payload.lower_tier_stacking = document.querySelector('input[name="giftStacking"]:checked').value;
```

- [ ] **Step 4: Prefill the radio in `prefillFromServer`**

Find the buy_gift prefill block in `prefillFromServer`. After:
```javascript
                    document.getElementById('giftMixMatch').checked = !!p.mix_match;
```
Add:
```javascript
                    const stackingVal = p.lower_tier_stacking || 'once_per_set';
                    const stackingRadio = document.querySelector(`input[name="giftStacking"][value="${stackingVal}"]`);
                    if (stackingRadio) stackingRadio.checked = true;
```

- [ ] **Step 5: Commit**

```bash
git add templates/package.html
git commit -m "feat: add lower_tier_stacking radio to buy_gift admin modal"
```

---

## Task 3: Checkout Preview Greedy Stacking Fix

**Goal:** Replace the "best-tier-only" JavaScript in `_buildPromoDisplayItems` with a greedy stacking function that mirrors the Python engine exactly, using `promo.lower_tier_stacking` from the API response.

**Files:**
- Modify: `templates/customer/checkout.html` (buy_gift block ~lines 526–553)

**Acceptance Criteria:**
- [ ] Checkout preview shows one gift line per qualifying tier, not just the top tier
- [ ] Buying 9 units with T3→B and T6→C shows two gift lines: 1×B and 1×C
- [ ] Buying 12 units with T3→B and T6→C (once_per_set) shows 2×B and 2×C
- [ ] Buying 12 units with proportional mode shows 4×B and 2×C
- [ ] Buying 3 units (below T6) shows only 1×B

**Verify:** Customer cart page with a buy_gift promo active. Add 9 of a qualifying product to cart and open checkout → preview shows two gift rows. Add 12 → shows correct quantities per mode.

**Steps:**

- [ ] **Step 1: Replace the `buy_gift` block in `_buildPromoDisplayItems`**

Find the `buy_gift` block in `checkout.html` (around line 526). The current code is:
```javascript
    } else if (promo.type === 'buy_gift') {
      const sorted = [...tiers].sort((a, b) => (b.trigger_qty || 0) - (a.trigger_qty || 0));
      const addGift = (giftQty, srcIdx, tier) => {
        if (giftQty <= 0) return;
        let giftName, giftImg;
        if (tier && tier.gift_product_id && tier.gift_product) {
          giftName = tier.gift_product.name;
          giftImg = tier.gift_product.image_url || '';
        } else if (tier && tier.gift_product_id) {
          giftName = `商品 #${tier.gift_product_id}`;
          giftImg = '';
        } else {
          const src = display[srcIdx[0]];
          giftName = src.name;
          giftImg = src.img || '';
        }
        display.push({ sku: '-', name: giftName, img: giftImg, price: 0, displayPrice: 0, qty: giftQty, isGift: true, promoLabel: '赠品', promoDetail: null, product_id: null });
      };
      if (mixMatch) {
        const totalQty = matchIdx.reduce((s, i) => s + display[i].qty, 0);
        const best = sorted.find(t => totalQty >= (t.trigger_qty || 0));
        if (best) addGift(Math.floor(totalQty / best.trigger_qty) * best.gift_qty, matchIdx, best);
      } else {
        matchIdx.forEach(i => {
          const best = sorted.find(t => display[i].qty >= (t.trigger_qty || 0));
          if (best) addGift(Math.floor(display[i].qty / best.trigger_qty) * best.gift_qty, [i], best);
        });
      }
    }
```

Replace the entire block with:
```javascript
    } else if (promo.type === 'buy_gift') {
      const stackingMode = promo.lower_tier_stacking || 'once_per_set';
      const sortedDesc = [...tiers].sort((a, b) => (b.trigger_qty || 0) - (a.trigger_qty || 0));
      const addGift = (giftQty, srcIdx, tier) => {
        if (giftQty <= 0) return;
        let giftName, giftImg;
        if (tier && tier.gift_product_id && tier.gift_product) {
          giftName = tier.gift_product.name;
          giftImg = tier.gift_product.image_url || '';
        } else if (tier && tier.gift_product_id) {
          giftName = `商品 #${tier.gift_product_id}`;
          giftImg = '';
        } else {
          const src = display[srcIdx[0]];
          giftName = src.name;
          giftImg = src.img || '';
        }
        display.push({ sku: '-', name: giftName, img: giftImg, price: 0, displayPrice: 0, qty: giftQty, isGift: true, promoLabel: '赠品', promoDetail: null, product_id: null });
      };
      const applyGifts = (qty, srcIdx) => {
        let remaining = qty;
        for (let idx = 0; idx < sortedDesc.length; idx++) {
          const tier = sortedDesc[idx];
          const tQty = tier.trigger_qty || 1;
          const n = Math.floor(remaining / tQty);
          if (n === 0) continue;
          addGift(n * tier.gift_qty, srcIdx, tier);
          for (let j = idx + 1; j < sortedDesc.length; j++) {
            const lower = sortedDesc[j];
            const mult = stackingMode === 'proportional'
              ? Math.floor(tQty / (lower.trigger_qty || 1))
              : 1;
            addGift(n * mult * lower.gift_qty, srcIdx, lower);
          }
          remaining -= n * tQty;
        }
      };
      if (mixMatch) {
        const totalQty = matchIdx.reduce((s, i) => s + display[i].qty, 0);
        applyGifts(totalQty, matchIdx);
      } else {
        matchIdx.forEach(i => applyGifts(display[i].qty, [i]));
      }
    }
```

- [ ] **Step 2: Commit**

```bash
git add templates/customer/checkout.html
git commit -m "fix: checkout preview uses greedy stacking for buy_gift, mirrors engine"
```
