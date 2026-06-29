# Promotion Display Enhancements Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers-extended-cc:subagent-driven-development (recommended) or superpowers-extended-cc:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add per-tier custom badge labels, a clickable promotion detail modal on the customer product page, and gift row consolidation on the checkout page.

**Architecture:** Three targeted changes — one small DB migration + backend serialisation pass (Task 1), one admin UI tweak (Task 2), one customer product-page feature (Task 3), and one pure-JS checkout post-processing pass (Task 4). Tasks 2 and 3 both depend on Task 1 exposing `custom_label` from the API; Task 4 is fully independent.

**Tech Stack:** Flask + SQLite (backend), Vanilla JS + inline CSS (frontend), existing `app.py` / Jinja2 template patterns.

---

### Task 1: DB Migration + Backend — `custom_label` in `promotion_tiers`

**Goal:** Add `custom_label TEXT` to `promotion_tiers` and expose it through the full API pipeline so Tasks 2 and 3 can read and write it.

**Files:**
- Modify: `app.py` (init_db ~line 924, get_promotion ~line 4031, list_promotions ~line 3969, _validate_promotion_payload ~line 4124 and ~4145, create_promotion ~line 4220, update_promotion ~line 4272)

**Acceptance Criteria:**
- [ ] `GET /api/promotions` response includes `custom_label` (string or null) for every tier object
- [ ] `GET /api/promotions/<id>` response includes `custom_label` per tier
- [ ] `POST /api/promotions` with `tiers[].custom_label` persists the value; re-fetching the promotion returns it
- [ ] `PUT /api/promotions/<id>` updates `custom_label`; passing `null` or omitting it stores null
- [ ] Existing promotions without `custom_label` return `null` for each tier (no 500 errors)

**Verify:** Start the Flask app, create a `buy_gift` promotion with one tier having `custom_label: "买2送好礼"`. `GET /api/promotions` → that tier's object contains `"custom_label": "买2送好礼"`. Edit the promo with `custom_label: null` → tier returns `"custom_label": null`.

**Steps:**

- [ ] **Step 1: Add idempotent ALTER TABLE in `init_db()`**

In `app.py` after line 926 (the existing `lower_tier_stacking` ALTER block), add:

```python
    try:
        cursor.execute('ALTER TABLE promotion_tiers ADD COLUMN custom_label TEXT')
    except Exception:
        pass  # column already exists
```

- [ ] **Step 2: Update `get_promotion` tier SELECT to include `custom_label`**

At line 4031–4034, change the SELECT column list:

```python
        tier_rows = conn.execute(
            'SELECT sort_order, trigger_qty, bundle_price, gift_qty, gift_product_id, custom_label'
            ' FROM promotion_tiers WHERE promotion_id = ? ORDER BY sort_order',
            (promo_id,)
        ).fetchall()
```

- [ ] **Step 3: Update `list_promotions` tier SELECT to include `custom_label`**

At line 3969–3973, change the SELECT column list:

```python
        tier_rows = conn.execute(
            f'SELECT sort_order, trigger_qty, bundle_price, gift_qty, gift_product_id, custom_label, promotion_id'
            f' FROM promotion_tiers WHERE promotion_id IN ({placeholders}) ORDER BY sort_order',
            promo_ids
        ).fetchall()
```

- [ ] **Step 4: Accept `custom_label` in `_validate_promotion_payload` for both tier types**

In `_validate_promotion_payload`, at line 4124–4129 (the `tiered_price` `normalized_tiers.append` block), add `custom_label`:

```python
            normalized_tiers.append({
                'trigger_qty': trigger_qty,
                'bundle_price': bundle_price,
                'gift_qty': None,
                'gift_product_id': None,
                'custom_label': normalize_text(t.get('custom_label')) or None,
            })
```

At line 4145–4150 (the `buy_gift` `normalized_tiers.append` block), add `custom_label`:

```python
            normalized_tiers.append({
                'trigger_qty': trigger_qty,
                'bundle_price': None,
                'gift_qty': gift_qty,
                'gift_product_id': gid,
                'custom_label': normalize_text(t.get('custom_label')) or None,
            })
```

- [ ] **Step 5: Update `create_promotion` tier INSERT to write `custom_label`**

At line 4220–4227, update the INSERT statement and values tuple:

```python
            for sort_order, t in enumerate(payload['tiers']):
                cursor.execute('''
                    INSERT INTO promotion_tiers
                        (promotion_id, sort_order, trigger_qty, bundle_price, gift_qty, gift_product_id, custom_label)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                ''', (promo_id, sort_order,
                      t['trigger_qty'], t['bundle_price'],
                      t['gift_qty'], t['gift_product_id'], t['custom_label']))
```

- [ ] **Step 6: Update `update_promotion` tier INSERT to write `custom_label`**

At line 4272–4280, update the INSERT statement inside `update_promotion`:

```python
            conn.execute('DELETE FROM promotion_tiers WHERE promotion_id = ?', (promo_id,))
            for sort_order, t in enumerate(payload['tiers']):
                conn.execute('''
                    INSERT INTO promotion_tiers
                        (promotion_id, sort_order, trigger_qty, bundle_price, gift_qty, gift_product_id, custom_label)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                ''', (promo_id, sort_order,
                      t['trigger_qty'], t['bundle_price'],
                      t['gift_qty'], t['gift_product_id'], t['custom_label']))
```

- [ ] **Step 7: Commit**

```bash
git add app.py
git commit -m "feat: add custom_label to promotion_tiers DB and API pipeline"
```

```json:metadata
{"files": ["app.py"], "verifyCommand": "manual: start Flask app, create buy_gift promo with custom_label tier, GET /api/promotions and confirm tier has custom_label field", "acceptanceCriteria": ["GET /api/promotions includes custom_label per tier", "GET /api/promotions/<id> includes custom_label per tier", "POST with custom_label persists value", "PUT updates custom_label", "existing promos return null custom_label without errors"]}
```

---

### Task 2: Admin UI — per-tier custom label input in `package.html`

**Goal:** Add a compact text input to each buy_gift tier row so admins can set a custom display label, wired to the save payload and restored when editing.

**Files:**
- Modify: `templates/package.html` (`addGiftTierRow` ~line 572, save handler ~line 690, `prefillFromServer` ~line 740)

**Acceptance Criteria:**
- [ ] Each buy_gift tier row shows a text input with placeholder "自定义标签 (可选)"
- [ ] Saving a promotion with a filled-in custom label → `GET /api/promotions` returns that tier's `custom_label`
- [ ] Reopening an existing promotion populates each tier's custom label input from the saved value
- [ ] Saving with the field empty sends `null` (not empty string) to the API

**Verify:** Open `/package.html` → create a buy_gift promotion → set custom label "买3大礼" on tier 1 → save → reopen → field shows "买3大礼". Clear the field → save → reopen → field is empty.

**Steps:**

- [ ] **Step 1: Add `customLabel` parameter to `addGiftTierRow` and render the input**

Replace the current `addGiftTierRow` function signature at line 572 and the `row.innerHTML` block at line 582–592:

```javascript
function addGiftTierRow(triggerQty = '', giftQty = '', giftProductId = null, giftProduct = null, customLabel = '') {
    const row = document.createElement('div');
    row.className = 'flex items-center gap-2 bg-white border border-slate-200 rounded-lg px-3 py-2 flex-wrap';
    row.dataset.giftProductId = giftProductId || '';
    row.dataset.giftProductName = (giftProduct && giftProduct.name) ? giftProduct.name : '';

    const chipHtml = giftProductId && giftProduct
        ? `<span class="inline-flex items-center gap-1 rounded-full bg-blue-50 border border-blue-200 px-2 py-0.5 text-xs text-blue-700">${escapeHtml(giftProduct.name || String(giftProductId))}<button type="button" class="tier-gift-clear text-blue-400 hover:text-red-600 ml-1">×</button></span>`
        : `<button type="button" class="tier-gift-pick inline-flex items-center gap-1 rounded border border-dashed border-slate-300 text-slate-500 px-2 py-0.5 text-xs hover:border-blue-400 hover:text-blue-600">同款 ▾</button>`;

    row.innerHTML = `
        <span class="text-xs text-slate-500">买</span>
        <input type="number" min="1" class="tier-buy-qty w-20 rounded border-slate-200 text-sm py-1 px-2" value="${triggerQty}">
        <span class="text-xs text-slate-500">件，送</span>
        <input type="number" min="1" class="tier-gift-qty w-20 rounded border-slate-200 text-sm py-1 px-2" value="${giftQty}">
        <span class="text-xs text-slate-500">件</span>
        <span class="tier-gift-chip flex items-center">${chipHtml}</span>
        <input type="text" class="tier-custom-label rounded border-slate-200 text-xs py-1 px-2" style="width:130px" placeholder="自定义标签 (可选)" value="${escapeHtml(customLabel)}">
        <button type="button" class="ml-auto text-slate-400 hover:text-red-600 p-1 tier-row-delete" title="删除">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6M1 7h22M9 7V4a1 1 0 011-1h4a1 1 0 011 1v3"></path></svg>
        </button>
    `;
```

- [ ] **Step 2: Update the save handler to include `custom_label`**

At line 690–694, update the buy_gift tiers map:

```javascript
                const tiers = Array.from(document.querySelectorAll('#giftTierList > div')).map(r => ({
                    trigger_qty: parseInt(r.querySelector('.tier-buy-qty').value, 10),
                    gift_qty: parseInt(r.querySelector('.tier-gift-qty').value, 10),
                    gift_product_id: r.dataset.giftProductId ? parseInt(r.dataset.giftProductId) : null,
                    custom_label: r.querySelector('.tier-custom-label').value.trim() || null
                })).filter(t => t.trigger_qty > 0 && t.gift_qty > 0);
```

- [ ] **Step 3: Update `prefillFromServer` to pass `custom_label` to `addGiftTierRow`**

At line 740–744, update the call inside the `buy_gift` branch:

```javascript
                    (p.tiers || []).forEach(t => addGiftTierRow(
                        t.trigger_qty, t.gift_qty,
                        t.gift_product_id || null,
                        t.gift_product || null,
                        t.custom_label || ''
                    ));
```

- [ ] **Step 4: Commit**

```bash
git add templates/package.html
git commit -m "feat: per-tier custom label input in buy_gift admin modal"
```

```json:metadata
{"files": ["templates/package.html"], "verifyCommand": "manual: open /package.html, create buy_gift promo with custom label, save, reopen, verify field is populated", "acceptanceCriteria": ["tier row shows custom label text input", "saving includes custom_label in payload", "editing restores saved custom_label", "empty field sends null"]}
```

---

### Task 3: Customer Product Page — custom badge labels + clickable detail modal

**Goal:** Customer product catalog badges use `custom_label` per tier (falling back to auto-generated text), and clicking a badge opens a promotion detail modal with tier breakdown and gift product info.

**Files:**
- Modify: `templates/customer/product.html` (promo fetch block ~line 1008, badge builder ~line 1042, add `escapeHtml`, `promoMap`, `openPromoModal`, `closePromoModal`, `_initPromoDetailModal`)

**Acceptance Criteria:**
- [ ] A tier with `custom_label = "买2送好礼"` shows `"买2送好礼"` on the badge instead of `"买2送1"`
- [ ] A tier with `custom_label = null` shows the auto-generated text unchanged
- [ ] Clicking any badge opens a modal showing the promotion name, type chip, and tier list
- [ ] Each tier in the modal shows its label, and for buy_gift shows gift product image + name (or "同款商品" when no gift product)
- [ ] `mix_match = true` promotions show "支持混搭" note in the modal
- [ ] Clicking the × button or the overlay closes the modal

**Verify:** Customer product page — product has a buy_gift promo with one tier that has a custom label and one without. Custom-label tier shows custom text on badge; other tier shows auto text. Click the badge → modal opens with both tiers listed correctly. Click ×  → modal closes.

**Steps:**

- [ ] **Step 1: Add `escapeHtml` helper function**

Near the top of the `<script>` block in `product.html` (before the first function that uses it), add:

```javascript
function escapeHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, ch =>
        ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}
```

- [ ] **Step 2: Declare `promoMap` and populate it during the promotions fetch**

At line 1008, change `let promoByProductId = {};` to also declare `promoMap`, and populate it inside the forEach:

```javascript
    let promoByProductId = {};
    let promoMap = {};
    try {
      const promoRes = await fetch('/api/promotions?status=active');
      if (promoRes.ok) {
        const promos = await promoRes.json();
        promos.forEach(promo => {
          if (!promo.is_expired) {
            promoMap[promo.id] = promo;
            (promo.products || []).map(p => p.id).forEach(pid => {
              if (!promoByProductId[pid]) promoByProductId[pid] = [];
              promoByProductId[pid].push(promo);
            });
          }
        });
      }
    } catch(e) { /* promos are optional UI — never break product load */ }
```

- [ ] **Step 3: Update badge text to use `custom_label` with fallback, and add `onclick`**

At line 1042–1050, replace the `promoBadgesHtml` map:

```javascript
      const promoBadgesHtml = productPromos.map(pr => {
        const tiers = pr.tiers || [];
        const tierText = pr.type === 'tiered_price'
          ? tiers.map(t => t.custom_label || `买${t.trigger_qty}件=RM${Number(t.bundle_price).toFixed(2)}`).join(' / ')
          : tiers.map(t => t.custom_label || `买${t.trigger_qty}送${t.gift_qty}`).join(' / ');
        const color = pr.type === 'tiered_price' ? '#2563eb' : '#16a34a';
        const bg = pr.type === 'tiered_price' ? '#eff6ff' : '#f0fdf4';
        return `<span onclick="openPromoModal(${pr.id})" style="cursor:pointer;display:inline-block;background:${bg};border:1px solid ${color}40;color:${color};border-radius:4px;padding:1px 6px;font-size:11px;font-weight:600;margin-top:4px;margin-right:3px;">${tierText}</span>`;
      }).join('');
```

- [ ] **Step 4: Add modal creation and open/close functions**

After the `escapeHtml` function added in Step 1, add these three functions:

```javascript
function _initPromoDetailModal() {
    if (document.getElementById('promoDetailModal')) return;
    const el = document.createElement('div');
    el.id = 'promoDetailModal';
    el.style.display = 'none';
    el.innerHTML = `
        <div id="promoDetailOverlay" onclick="closePromoModal()" style="position:fixed;inset:0;background:rgba(0,0,0,0.4);z-index:9000;display:flex;align-items:center;justify-content:center;">
            <div onclick="event.stopPropagation()" style="background:#fff;border-radius:12px;padding:24px;max-width:420px;width:90%;max-height:80vh;overflow-y:auto;box-shadow:0 8px 32px rgba(0,0,0,0.18);position:relative;">
                <button onclick="closePromoModal()" style="position:absolute;top:12px;right:12px;background:none;border:none;font-size:22px;cursor:pointer;color:#94a3b8;line-height:1;">×</button>
                <div id="promoDetailContent"></div>
            </div>
        </div>`;
    document.body.appendChild(el);
}

function openPromoModal(promoId) {
    const promo = promoMap[promoId];
    if (!promo) return;
    _initPromoDetailModal();
    const typeLabel = promo.type === 'tiered_price' ? '组合价' : '买赠';
    const typeColor = promo.type === 'tiered_price' ? '#2563eb' : '#16a34a';
    const typeBg   = promo.type === 'tiered_price' ? '#eff6ff' : '#f0fdf4';
    const tiersHtml = (promo.tiers || [])
        .slice().sort((a, b) => (a.trigger_qty || 0) - (b.trigger_qty || 0))
        .map(t => {
            const label = t.custom_label || (promo.type === 'tiered_price'
                ? `买${t.trigger_qty}件=RM${Number(t.bundle_price).toFixed(2)}`
                : `买${t.trigger_qty}送${t.gift_qty}`);
            let giftHtml = '';
            if (promo.type === 'buy_gift') {
                if (t.gift_product) {
                    const imgTag = t.gift_product.image_url
                        ? `<img src="${t.gift_product.image_url}" style="width:24px;height:24px;object-fit:cover;border-radius:4px;margin-right:6px;flex-shrink:0;">`
                        : '';
                    giftHtml = `<div style="display:flex;align-items:center;font-size:12px;color:#475569;margin-top:4px;">${imgTag}${escapeHtml(t.gift_product.name)} × ${t.gift_qty}</div>`;
                } else {
                    giftHtml = `<div style="font-size:12px;color:#475569;margin-top:4px;">同款商品 × ${t.gift_qty}</div>`;
                }
            }
            return `<div style="padding:10px 0;border-bottom:1px solid #f1f5f9;">
                <div style="font-weight:600;font-size:13px;color:#1e293b;">${escapeHtml(label)}</div>
                ${giftHtml}
            </div>`;
        }).join('');
    const mixNote = promo.mix_match
        ? `<div style="margin-top:10px;font-size:12px;color:#64748b;">✓ 支持混搭</div>` : '';
    document.getElementById('promoDetailContent').innerHTML = `
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:16px;padding-right:24px;flex-wrap:wrap;">
            <div style="font-size:16px;font-weight:700;color:#1e293b;flex:1;">${escapeHtml(promo.name)}</div>
            <span style="background:${typeBg};color:${typeColor};border-radius:4px;padding:2px 8px;font-size:11px;font-weight:600;white-space:nowrap;">${typeLabel}</span>
        </div>
        ${tiersHtml}
        ${mixNote}`;
    document.getElementById('promoDetailModal').style.display = 'block';
}

function closePromoModal() {
    const m = document.getElementById('promoDetailModal');
    if (m) m.style.display = 'none';
}
```

- [ ] **Step 5: Commit**

```bash
git add templates/customer/product.html
git commit -m "feat: custom badge labels and clickable promo detail modal on customer product page"
```

```json:metadata
{"files": ["templates/customer/product.html"], "verifyCommand": "manual: customer product page — verify custom_label tier shows custom text on badge, click badge opens modal with correct tier list, click X closes", "acceptanceCriteria": ["custom_label tier renders custom text on badge", "null custom_label tier renders auto-generated text", "clicking badge opens modal", "modal shows promotion name, type chip, tier labels, gift product images", "mix_match note shown when applicable", "clicking overlay or X closes modal"]}
```

---

### Task 4: Checkout — Gift Row Consolidation by `product_id`

**Goal:** Same-product gift rows in the checkout preview are merged into one row with combined quantity, so the customer sees one "赠品" line per gift product instead of one per qualifying tier.

**Files:**
- Modify: `templates/customer/checkout.html` (`addGift` ~line 543, `renderCartItems` ~line 707)

**Acceptance Criteria:**
- [ ] Two tiers both giving product B (e.g., 1×B from T3 and 1×B from T6) appear as a single "赠品" row showing qty 2
- [ ] "Same product as purchased" gifts (`gift_product_id` is null) are never consolidated with other rows
- [ ] Non-gift rows are unaffected
- [ ] Gift row order in the display is preserved: consolidated row appears at the position of the first occurrence

**Verify:** Set up a buy_gift promo with T3→ProductB (1 unit) and T6→ProductB (1 unit). Add 9 units of the qualifying product to cart. Checkout preview should show one "赠品" row for ProductB with qty 2 (not two separate rows each with qty 1).

**Steps:**

- [ ] **Step 1: Tag gift rows with their `gift_product_id` in `addGift()`**

At line 543, change `product_id: null` to use the tier's product id when set:

```javascript
        display.push({ sku: '-', name: giftName, img: giftImg, price: 0, displayPrice: 0, qty: giftQty, isGift: true, promoLabel: '赠品', promoDetail: null, product_id: (tier && tier.gift_product_id) ? tier.gift_product_id : null });
```

- [ ] **Step 2: Add consolidation pass in `renderCartItems()` between `_buildPromoDisplayItems` call and the render loop**

At line 707, replace:

```javascript
  const displayItems = _buildPromoDisplayItems(data);
```

with:

```javascript
  const rawDisplay = _buildPromoDisplayItems(data);
  // Consolidate gift rows with same non-null product_id into one row
  const _giftTotals = new Map();
  const displayItems = [];
  for (const row of rawDisplay) {
    if (row.isGift && row.product_id !== null) {
      if (_giftTotals.has(row.product_id)) {
        _giftTotals.get(row.product_id).qty += row.qty;
      } else {
        _giftTotals.set(row.product_id, row);
        displayItems.push(row);
      }
    } else {
      displayItems.push(row);
    }
  }
```

- [ ] **Step 3: Commit**

```bash
git add templates/customer/checkout.html
git commit -m "feat: consolidate same-product gift rows in checkout preview"
```

```json:metadata
{"files": ["templates/customer/checkout.html"], "verifyCommand": "manual: buy_gift promo with two tiers both giving same gift product, add 9 qualifying units to cart, checkout preview shows one gift row with combined qty", "acceptanceCriteria": ["two tiers giving same gift product_id → one merged row", "null product_id gifts not consolidated", "non-gift rows unaffected", "consolidated row at position of first occurrence"]}
```
