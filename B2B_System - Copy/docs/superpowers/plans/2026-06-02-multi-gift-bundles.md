# Multi-Gift Bundles Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers-extended-cc:subagent-driven-development (recommended) or superpowers-extended-cc:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allow admins to attach multiple gift items to a single buy_gift promotion tier (e.g., buy 4 → get 1 item A AND 1 mini pack B).

**Architecture:** New `promotion_tier_gifts` table (FK → `promotion_tiers.id` with CASCADE delete) is the authoritative gift list per tier. Existing `gift_qty`/`gift_product_id` columns on `promotion_tiers` are kept as legacy columns (never written again after this change), back-filled into the new table on startup. Four layers change: DB + backend API (Tasks 1–2), admin UI (Task 3), customer product badges/modal (Task 4), checkout gift calculation (Task 5).

**Tech Stack:** Flask + SQLite (`app.py`), Vanilla JS + Tailwind CDN (`templates/package.html`, `templates/customer/product.html`, `templates/customer/checkout.html`).

---

### Task 1: DB — `promotion_tier_gifts` table + auto-migrate existing data

**Goal:** Create the `promotion_tier_gifts` table and back-fill all existing buy_gift tier rows into it on startup.

**Files:**
- Modify: `app.py` (`init_db` ~line 988–1000)

**Acceptance Criteria:**
- [ ] `promotion_tier_gifts` table is created with columns `id, tier_id, gift_qty, gift_product_id` and `ON DELETE CASCADE` from `promotion_tiers`
- [ ] On startup, every existing `promotion_tiers` row with `gift_qty IS NOT NULL` that has no `promotion_tier_gifts` row yet gets one inserted
- [ ] Restarting the app a second time does not duplicate gift rows

**Verify:** Start Flask, check `SELECT * FROM promotion_tier_gifts;` — existing buy_gift tiers have a corresponding row. Restart Flask, query again — row count is unchanged.

**Steps:**

- [ ] **Step 1: Add table creation after the `promotion_tiers` CREATE block (~line 1000)**

In `app.py`, after the line:
```python
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_promo_tiers_promotion ON promotion_tiers(promotion_id)')
```

Add:
```python
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS promotion_tier_gifts (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            tier_id         INTEGER NOT NULL REFERENCES promotion_tiers(id) ON DELETE CASCADE,
            gift_qty        INTEGER NOT NULL,
            gift_product_id INTEGER REFERENCES products(id)
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_ptg_tier ON promotion_tier_gifts(tier_id)')
```

- [ ] **Step 2: Add idempotent back-fill migration after the existing data migration block**

After the existing JSON-to-relational migration block (around line 1060), add:

```python
    # ── Migration: back-fill promotion_tier_gifts from legacy gift_qty / gift_product_id columns ──
    # Idempotent: skips tiers that already have rows in promotion_tier_gifts
    legacy_tiers = cursor.execute(
        '''SELECT id FROM promotion_tiers
           WHERE gift_qty IS NOT NULL
             AND id NOT IN (SELECT DISTINCT tier_id FROM promotion_tier_gifts)'''
    ).fetchall()
    for lt in legacy_tiers:
        row = cursor.execute(
            'SELECT gift_qty, gift_product_id FROM promotion_tiers WHERE id = ?', (lt['id'],)
        ).fetchone()
        cursor.execute(
            'INSERT INTO promotion_tier_gifts (tier_id, gift_qty, gift_product_id) VALUES (?, ?, ?)',
            (lt['id'], row['gift_qty'], row['gift_product_id'])
        )
```

- [ ] **Step 3: Commit**

```bash
git add app.py
git commit -m "feat: add promotion_tier_gifts table with back-fill migration"
```

```json:metadata
{"files": ["app.py"], "verifyCommand": "manual: start Flask, query promotion_tier_gifts, restart, verify count unchanged", "acceptanceCriteria": ["promotion_tier_gifts table created with CASCADE FK", "existing buy_gift tiers back-filled", "second restart does not duplicate rows"]}
```

---

### Task 2: Backend API — read from + write to `promotion_tier_gifts`

**Goal:** All promotion API endpoints expose a `gifts` array per buy_gift tier, and create/update write to `promotion_tier_gifts` instead of the legacy flat columns.

**Files:**
- Modify: `app.py` (`list_promotions` ~line 3973, `get_promotion` ~line 4035, `_validate_promotion_payload` ~line 4135, `_validate_product_ids_exist` ~line 4181, `create_promotion` ~line 4226, `update_promotion` ~line 4278)

**Acceptance Criteria:**
- [ ] `GET /api/promotions` — each buy_gift tier object includes `gifts: [{gift_qty, gift_product_id, gift_product}]`; legacy `gift_qty`/`gift_product_id` fields on the tier are `null`
- [ ] `GET /api/promotions/<id>` — same `gifts` array on each tier
- [ ] `POST /api/promotions` with `tiers[].gifts` array persists all gift rows; re-fetching returns them
- [ ] `PUT /api/promotions/<id>` replaces gift rows correctly (old rows deleted via CASCADE, new ones inserted)
- [ ] Sending `gift_qty`/`gift_product_id` flat on a tier (old format) is rejected with a clear error

**Verify:** Create a buy_gift promo via `POST /api/promotions` with one tier containing `gifts: [{gift_qty: 1, gift_product_id: null}, {gift_qty: 1, gift_product_id: 5}]`. `GET /api/promotions` returns that tier with `gifts` array of length 2.

**Steps:**

- [ ] **Step 1: Update `list_promotions` to batch-fetch gifts from `promotion_tier_gifts`**

The current batch-fetch block around line 3973 fetches tiers and builds `tiers_by_promo`. After that block, add a gifts fetch:

Replace the current tier-fetch block (lines 3972–4000) with:
```python
        # Batch-fetch tiers (no gift columns — gifts come from promotion_tier_gifts)
        tier_rows = conn.execute(
            f'SELECT id, sort_order, trigger_qty, bundle_price, custom_label, promotion_id'
            f' FROM promotion_tiers WHERE promotion_id IN ({placeholders}) ORDER BY sort_order',
            promo_ids
        ).fetchall()
        tiers_by_promo = {}
        tier_id_map = {}  # tier_id → tier dict
        for t in tier_rows:
            td = {
                'sort_order': t['sort_order'],
                'trigger_qty': t['trigger_qty'],
                'bundle_price': t['bundle_price'],
                'gift_qty': None,
                'gift_product_id': None,
                'custom_label': t['custom_label'],
                'gifts': [],
                '_tier_id': t['id'],
            }
            tiers_by_promo.setdefault(t['promotion_id'], []).append(td)
            tier_id_map[t['id']] = td

        # Batch-fetch gifts
        all_tier_ids = list(tier_id_map.keys())
        gift_pids = set()
        if all_tier_ids:
            tg_ph = ','.join(['?'] * len(all_tier_ids))
            gift_rows = conn.execute(
                f'SELECT tier_id, gift_qty, gift_product_id FROM promotion_tier_gifts WHERE tier_id IN ({tg_ph})',
                all_tier_ids
            ).fetchall()
            for g in gift_rows:
                if g['gift_product_id']:
                    gift_pids.add(g['gift_product_id'])
                if g['tier_id'] in tier_id_map:
                    tier_id_map[g['tier_id']]['gifts'].append({
                        'gift_qty': g['gift_qty'],
                        'gift_product_id': g['gift_product_id'],
                        'gift_product': None,  # resolved below
                    })

        # Batch-fetch gift product names for chips
        gift_products_by_id = {}
        if gift_pids:
            gp_ph = ','.join(['?'] * len(gift_pids))
            for gp in conn.execute(
                f'SELECT id, name, image_url FROM products WHERE id IN ({gp_ph})',
                list(gift_pids)
            ).fetchall():
                gift_products_by_id[gp['id']] = {'id': gp['id'], 'name': gp['name'], 'image_url': gp['image_url']}

        # Resolve gift product references and drop internal _tier_id key
        for pid_list in tiers_by_promo.values():
            for t in pid_list:
                for g in t['gifts']:
                    gid = g['gift_product_id']
                    g['gift_product'] = gift_products_by_id.get(gid) if gid else None
                t.pop('_tier_id', None)
```

- [ ] **Step 2: Update `get_promotion` to fetch gifts per tier from `promotion_tier_gifts`**

Replace the tier-fetch block (lines 4035–4061) with:
```python
        tier_rows = conn.execute(
            'SELECT id, sort_order, trigger_qty, bundle_price, custom_label'
            ' FROM promotion_tiers WHERE promotion_id = ? ORDER BY sort_order',
            (promo_id,)
        ).fetchall()
        tiers = []
        tier_id_map = {}
        for t in tier_rows:
            td = {
                'sort_order': t['sort_order'],
                'trigger_qty': t['trigger_qty'],
                'bundle_price': t['bundle_price'],
                'gift_qty': None,
                'gift_product_id': None,
                'custom_label': t['custom_label'],
                'gifts': [],
            }
            tiers.append(td)
            tier_id_map[t['id']] = td

        # Fetch gifts for each tier
        gift_pids = set()
        if tier_id_map:
            tg_ph = ','.join(['?'] * len(tier_id_map))
            gift_rows = conn.execute(
                f'SELECT tier_id, gift_qty, gift_product_id FROM promotion_tier_gifts WHERE tier_id IN ({tg_ph})',
                list(tier_id_map.keys())
            ).fetchall()
            for g in gift_rows:
                if g['gift_product_id']:
                    gift_pids.add(g['gift_product_id'])
                if g['tier_id'] in tier_id_map:
                    tier_id_map[g['tier_id']]['gifts'].append({
                        'gift_qty': g['gift_qty'],
                        'gift_product_id': g['gift_product_id'],
                        'gift_product': None,
                    })

        # Fetch full product detail for each gift product
        gift_products_by_id = {}
        if gift_pids:
            gp_ph = ','.join(['?'] * len(gift_pids))
            for gp in conn.execute(
                f'''SELECT p.*, b.name AS brand_name, b.status AS brand_status
                    FROM products p LEFT JOIN brands b ON b.id = p.brand_id
                    WHERE p.id IN ({gp_ph})''',
                list(gift_pids)
            ).fetchall():
                gift_products_by_id[gp['id']] = serialize_product(gp)
        for t in tiers:
            for g in t['gifts']:
                gid = g['gift_product_id']
                g['gift_product'] = gift_products_by_id.get(gid) if gid else None
```

- [ ] **Step 3: Update `_validate_promotion_payload` — buy_gift tiers accept `gifts` array**

Replace the `else: # buy_gift` branch (lines 4135–4156) with:
```python
        else:  # buy_gift
            raw_gifts = t.get('gifts')
            if not isinstance(raw_gifts, list) or not raw_gifts:
                return "每个 buy_gift 阶梯必须包含至少一个赠品 (gifts 数组)", None
            normalized_gifts = []
            for g in raw_gifts:
                if not isinstance(g, dict):
                    return "赠品格式错误", None
                try:
                    g_qty = int(g.get('gift_qty', 0))
                except (TypeError, ValueError):
                    return "赠品 gift_qty 格式错误", None
                if g_qty <= 0:
                    return "赠品 gift_qty 必须大于 0", None
                gid = g.get('gift_product_id')
                if gid in ('', None):
                    gid = None
                else:
                    try:
                        gid = int(gid)
                    except (TypeError, ValueError):
                        return "赠品商品 ID 格式错误", None
                normalized_gifts.append({'gift_qty': g_qty, 'gift_product_id': gid})
            normalized_tiers.append({
                'trigger_qty': trigger_qty,
                'bundle_price': None,
                'gift_qty': None,
                'gift_product_id': None,
                'custom_label': normalize_text(t.get('custom_label')) or None,
                'gifts': normalized_gifts,
            })
```

- [ ] **Step 4: Update `_validate_product_ids_exist` call sites to pass gift IDs from new `gifts` arrays**

In `create_promotion` (~line 4205), replace:
```python
            gift_ids = [t['gift_product_id'] for t in payload['tiers']]
```
with:
```python
            gift_ids = [g['gift_product_id'] for t in payload['tiers'] for g in t.get('gifts', [])]
```

In `update_promotion` (~line 4256), replace:
```python
            gift_ids = [t['gift_product_id'] for t in payload['tiers']]
```
with:
```python
            gift_ids = [g['gift_product_id'] for t in payload['tiers'] for g in t.get('gifts', [])]
```

- [ ] **Step 5: Update `create_promotion` to insert into `promotion_tier_gifts`**

Replace the tier INSERT loop (~line 4226) with:
```python
            for sort_order, t in enumerate(payload['tiers']):
                cursor.execute('''
                    INSERT INTO promotion_tiers
                        (promotion_id, sort_order, trigger_qty, bundle_price, gift_qty, gift_product_id, custom_label)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                ''', (promo_id, sort_order,
                      t['trigger_qty'], t['bundle_price'],
                      None, None, t['custom_label']))
                tier_id = cursor.lastrowid
                for g in t.get('gifts', []):
                    cursor.execute(
                        'INSERT INTO promotion_tier_gifts (tier_id, gift_qty, gift_product_id) VALUES (?, ?, ?)',
                        (tier_id, g['gift_qty'], g['gift_product_id'])
                    )
```

- [ ] **Step 6: Update `update_promotion` to insert into `promotion_tier_gifts`**

Replace the tier DELETE+INSERT block (~line 4278) with:
```python
            conn.execute('DELETE FROM promotion_tiers WHERE promotion_id = ?', (promo_id,))
            # CASCADE deletes promotion_tier_gifts rows automatically
            for sort_order, t in enumerate(payload['tiers']):
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO promotion_tiers
                        (promotion_id, sort_order, trigger_qty, bundle_price, gift_qty, gift_product_id, custom_label)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                ''', (promo_id, sort_order,
                      t['trigger_qty'], t['bundle_price'],
                      None, None, t['custom_label']))
                tier_id = cursor.lastrowid
                for g in t.get('gifts', []):
                    cursor.execute(
                        'INSERT INTO promotion_tier_gifts (tier_id, gift_qty, gift_product_id) VALUES (?, ?, ?)',
                        (tier_id, g['gift_qty'], g['gift_product_id'])
                    )
```

- [ ] **Step 7: Commit**

```bash
git add app.py
git commit -m "feat: multi-gift bundles — API reads/writes promotion_tier_gifts"
```

```json:metadata
{"files": ["app.py"], "verifyCommand": "manual: POST /api/promotions with tiers[].gifts array, GET /api/promotions confirm gifts array returned per tier", "acceptanceCriteria": ["GET /api/promotions includes gifts array per tier", "GET /api/promotions/<id> includes gifts array per tier", "POST with gifts array persists all gift rows", "PUT replaces gift rows correctly"]}
```

---

### Task 3: Admin UI — multi-gift sub-rows per tier (`package.html`)

**Goal:** Each buy_gift tier row in the admin modal has a sub-list of gift items (qty + product picker + delete), with an "添加赠品" button to add more. Save and prefill handle the `gifts` array.

**Files:**
- Modify: `templates/package.html` (`addGiftTierRow` ~line 572, save handler ~line 691, `prefillFromServer` ~line 741, preview builder ~line 978)

**Acceptance Criteria:**
- [ ] Each buy_gift tier row shows a "赠品：" sub-section with gift item rows, each having a qty input + product picker chip + delete button
- [ ] "添加赠品" button inside each tier adds a new blank gift row
- [ ] Saving sends `tiers[].gifts: [{gift_qty, gift_product_id}]` — no flat `gift_qty`/`gift_product_id` on the tier
- [ ] Reopening an existing promotion restores all gift rows per tier from the API's `gifts` array
- [ ] A tier with no gift rows is excluded from the save payload (existing filter `t.trigger_qty > 0` still applies, extended to require at least one valid gift)

**Verify:** Open `/package.html` → create a buy_gift promo → add tier "买4件" → add two gifts: "1件 (同款)" and "1件 产品B" → save → reopen → both gift rows appear correctly.

**Steps:**

- [ ] **Step 1: Replace `addGiftTierRow` function (~line 572)**

Replace the entire `addGiftTierRow` function (from `function addGiftTierRow` to the closing `}` before the `addGiftTierBtn` listener) with:

```javascript
function _makeGiftItemRow(giftQty = '', giftProductId = null, giftProduct = null) {
    const row = document.createElement('div');
    row.className = 'gift-item-row flex items-center gap-2 mt-1';
    row.dataset.giftProductId = giftProductId || '';
    row.dataset.giftProductName = (giftProduct && giftProduct.name) ? giftProduct.name : '';

    const chipHtml = giftProductId && giftProduct
        ? `<span class="inline-flex items-center gap-1 rounded-full bg-blue-50 border border-blue-200 px-2 py-0.5 text-xs text-blue-700">${escapeHtml(giftProduct.name || String(giftProductId))}<button type="button" class="tier-gift-clear text-blue-400 hover:text-red-600 ml-1">×</button></span>`
        : `<button type="button" class="tier-gift-pick inline-flex items-center gap-1 rounded border border-dashed border-slate-300 text-slate-500 px-2 py-0.5 text-xs hover:border-blue-400 hover:text-blue-600">同款 ▾</button>`;

    row.innerHTML = `
        <input type="number" min="1" class="gift-item-qty w-16 rounded border-slate-200 text-sm py-1 px-2" value="${giftQty}" placeholder="数量">
        <span class="text-xs text-slate-500">件</span>
        <span class="tier-gift-chip flex items-center">${chipHtml}</span>
        <button type="button" class="text-slate-300 hover:text-red-500 text-xs gift-item-delete" title="删除赠品">✕</button>
    `;

    row.querySelector('.gift-item-delete').addEventListener('click', () => row.remove());

    const clearBtn = row.querySelector('.tier-gift-clear');
    if (clearBtn) {
        clearBtn.addEventListener('click', () => {
            row.dataset.giftProductId = '';
            row.dataset.giftProductName = '';
            const chip = row.querySelector('.tier-gift-chip');
            chip.innerHTML = `<button type="button" class="tier-gift-pick inline-flex items-center gap-1 rounded border border-dashed border-slate-300 text-slate-500 px-2 py-0.5 text-xs hover:border-blue-400 hover:text-blue-600">同款 ▾</button>`;
            chip.querySelector('.tier-gift-pick').addEventListener('click', () => openGiftPickerForRow(row));
        });
    }

    const pickBtn = row.querySelector('.tier-gift-pick');
    if (pickBtn) {
        pickBtn.addEventListener('click', () => openGiftPickerForRow(row));
    }

    return row;
}

function openGiftPickerForRow(giftItemRow) {
    // Reuse existing gift product picker modal, but wire result back to this specific row
    modalState._pendingGiftRow = giftItemRow;
    document.getElementById('giftProductModal').classList.remove('hidden');
}

function addGiftTierRow(triggerQty = '', gifts = [], customLabel = '') {
    const row = document.createElement('div');
    row.className = 'flex flex-col gap-1 bg-white border border-slate-200 rounded-lg px-3 py-2';

    row.innerHTML = `
        <div class="flex items-center gap-2 flex-wrap">
            <span class="text-xs text-slate-500">买</span>
            <input type="number" min="1" class="tier-buy-qty w-20 rounded border-slate-200 text-sm py-1 px-2" value="${triggerQty}">
            <span class="text-xs text-slate-500">件</span>
            <input type="text" class="tier-custom-label rounded border-slate-200 text-xs py-1 px-2" style="width:130px" placeholder="自定义标签 (可选)" value="${escapeHtml(customLabel)}">
            <button type="button" class="ml-auto text-slate-400 hover:text-red-600 p-1 tier-row-delete" title="删除阶梯">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6M1 7h22M9 7V4a1 1 0 011-1h4a1 1 0 011 1v3"></path></svg>
            </button>
        </div>
        <div class="text-xs text-slate-400 mt-1">赠品：</div>
        <div class="gift-items-list flex flex-col gap-1"></div>
        <button type="button" class="add-gift-item-btn mt-1 text-xs text-blue-500 hover:text-blue-700 self-start">+ 添加赠品</button>
    `;

    row.querySelector('.tier-row-delete').addEventListener('click', () => row.remove());
    row.querySelector('.add-gift-item-btn').addEventListener('click', () => {
        row.querySelector('.gift-items-list').appendChild(_makeGiftItemRow());
    });

    const list = row.querySelector('.gift-items-list');
    if (gifts && gifts.length > 0) {
        gifts.forEach(g => list.appendChild(_makeGiftItemRow(g.gift_qty, g.gift_product_id || null, g.gift_product || null)));
    } else {
        list.appendChild(_makeGiftItemRow());
    }

    document.getElementById('giftTierList').appendChild(row);
}
```

- [ ] **Step 2: Update the gift product picker to write back to the pending gift item row**

Find the section where the gift product picker modal confirms a selection (look for where `modalState.selectedGiftProduct` or `row.dataset.giftProductId` is set from the picker). Update it to check `modalState._pendingGiftRow`:

Find the existing picker confirm handler. It will look like:
```javascript
// sets modalState.selectedGiftProduct and updates chip on the tier row
```

Change it so that when `modalState._pendingGiftRow` is set, it writes to that specific gift item row instead of the tier row directly:

```javascript
// Inside the gift product picker confirm / select handler:
const picked = /* however the current code gets the picked product */;
if (modalState._pendingGiftRow) {
    const giftRow = modalState._pendingGiftRow;
    giftRow.dataset.giftProductId = picked.id;
    giftRow.dataset.giftProductName = picked.name;
    const chip = giftRow.querySelector('.tier-gift-chip');
    chip.innerHTML = `<span class="inline-flex items-center gap-1 rounded-full bg-blue-50 border border-blue-200 px-2 py-0.5 text-xs text-blue-700">${escapeHtml(picked.name)}<button type="button" class="tier-gift-clear text-blue-400 hover:text-red-600 ml-1">×</button></span>`;
    chip.querySelector('.tier-gift-clear').addEventListener('click', () => {
        giftRow.dataset.giftProductId = '';
        giftRow.dataset.giftProductName = '';
        chip.innerHTML = `<button type="button" class="tier-gift-pick inline-flex items-center gap-1 rounded border border-dashed border-slate-300 text-slate-500 px-2 py-0.5 text-xs hover:border-blue-400 hover:text-blue-600">同款 ▾</button>`;
        chip.querySelector('.tier-gift-pick').addEventListener('click', () => openGiftPickerForRow(giftRow));
    });
    modalState._pendingGiftRow = null;
    document.getElementById('giftProductModal').classList.add('hidden');
}
```

To find the picker confirm handler, search for `giftProductModal` confirm/select logic in `package.html` and locate where a picked product is applied to the UI.

- [ ] **Step 3: Update the save handler (~line 691) to collect `gifts` arrays**

Replace the buy_gift tiers map:
```javascript
                const tiers = Array.from(document.querySelectorAll('#giftTierList > div')).map(r => {
                    const giftItems = Array.from(r.querySelectorAll('.gift-item-row')).map(g => ({
                        gift_qty: parseInt(g.querySelector('.gift-item-qty').value, 10) || 0,
                        gift_product_id: g.dataset.giftProductId ? parseInt(g.dataset.giftProductId) : null,
                    })).filter(g => g.gift_qty > 0);
                    return {
                        trigger_qty: parseInt(r.querySelector('.tier-buy-qty').value, 10),
                        gifts: giftItems,
                        custom_label: r.querySelector('.tier-custom-label').value.trim() || null
                    };
                }).filter(t => t.trigger_qty > 0 && t.gifts.length > 0);
```

- [ ] **Step 4: Update `prefillFromServer` (~line 741) to restore gifts per tier**

Replace the buy_gift prefill call:
```javascript
                    document.getElementById('giftTierList').innerHTML = '';
                    (p.tiers || []).forEach(t => addGiftTierRow(
                        t.trigger_qty,
                        t.gifts || [],
                        t.custom_label || ''
                    ));
```

- [ ] **Step 5: Update the preview builder (~line 978) to reflect multi-gift**

Find the preview section for buy_gift tiers (around line 978). Update it to read from the new DOM structure:
```javascript
                const tiers = Array.from(document.querySelectorAll('#giftTierList > div')).map(r => {
                    const b = r.querySelector('.tier-buy-qty').value;
                    const giftItems = Array.from(r.querySelectorAll('.gift-item-row'));
                    const gStr = giftItems.map(g => {
                        const qty = g.querySelector('.gift-item-qty').value;
                        const name = g.dataset.giftProductName || '同款';
                        return qty ? `${qty}件${name}` : '';
                    }).filter(Boolean).join('+');
                    return b && gStr ? `买${b}送${gStr}` : null;
                }).filter(Boolean);
```

- [ ] **Step 6: Commit**

```bash
git add templates/package.html
git commit -m "feat: multi-gift sub-rows per tier in buy_gift admin modal"
```

```json:metadata
{"files": ["templates/package.html"], "verifyCommand": "manual: open /package.html, create buy_gift promo with two gift items on one tier, save, reopen, verify both gifts appear", "acceptanceCriteria": ["tier row shows gift sub-list", "add-gift button adds new gift row", "save sends gifts array per tier", "prefill restores gifts from API"]}
```

---

### Task 4: Customer product page — multi-gift badges + modal (`product.html`)

**Goal:** Product page badges show all gifts for each tier (e.g., "买4送1件A+1件迷你装"), and the promo detail modal lists all gifts per tier with images.

**Files:**
- Modify: `templates/customer/product.html` (badge builder ~line 1042 area, `openPromoModal` gift rendering)

**Acceptance Criteria:**
- [ ] A tier with `gifts: [{gift_qty:1, ...product A}, {gift_qty:1, ...product B}]` shows `买4送1件A+1件B` on the badge
- [ ] A tier with a `custom_label` still shows the custom label (unchanged behavior)
- [ ] The promo detail modal lists all gift items per tier with image + name × qty
- [ ] A tier gift with `gift_product_id: null` shows "同款商品" (unchanged)

**Verify:** Customer product page — product has a buy_gift promo with one tier having two gifts. Badge shows both gifts. Click badge → modal shows both gifts with images.

**Steps:**

- [ ] **Step 1: Update badge text generation to join all gifts**

Find the `promoBadgesHtml` map (the line with `t.custom_label || \`买${t.trigger_qty}送${t.gift_qty}\``). Replace the `buy_gift` fallback text:

```javascript
      const promoBadgesHtml = productPromos.map(pr => {
        const tiers = pr.tiers || [];
        const tierText = pr.type === 'tiered_price'
          ? tiers.map(t => t.custom_label || `买${t.trigger_qty}件=RM${Number(t.bundle_price).toFixed(2)}`).join(' / ')
          : tiers.map(t => {
              if (t.custom_label) return t.custom_label;
              const gifts = t.gifts || [];
              if (!gifts.length) return `买${t.trigger_qty}送?`;
              const giftStr = gifts.map(g =>
                g.gift_product ? `${g.gift_qty}件${g.gift_product.name}` : `${g.gift_qty}件同款`
              ).join('+');
              return `买${t.trigger_qty}送${giftStr}`;
            }).join(' / ');
        const color = pr.type === 'tiered_price' ? '#2563eb' : '#16a34a';
        const bg = pr.type === 'tiered_price' ? '#eff6ff' : '#f0fdf4';
        return `<span onclick="openPromoModal(${pr.id})" style="cursor:pointer;display:inline-block;background:${bg};border:1px solid ${color}40;color:${color};border-radius:4px;padding:1px 6px;font-size:11px;font-weight:600;margin-top:4px;margin-right:3px;">${tierText}</span>`;
      }).join('');
```

- [ ] **Step 2: Update the modal gift rendering in `openPromoModal` to iterate `t.gifts`**

Find the `giftHtml` generation inside `openPromoModal`. Replace it:

```javascript
            let giftHtml = '';
            if (promo.type === 'buy_gift') {
                const gifts = t.gifts || [];
                giftHtml = gifts.map(g => {
                    if (g.gift_product) {
                        const imgTag = g.gift_product.image_url
                            ? `<img src="${g.gift_product.image_url}" style="width:24px;height:24px;object-fit:cover;border-radius:4px;margin-right:6px;flex-shrink:0;">`
                            : '';
                        return `<div style="display:flex;align-items:center;font-size:12px;color:#475569;margin-top:4px;">${imgTag}${escapeHtml(g.gift_product.name)} × ${g.gift_qty}</div>`;
                    } else {
                        return `<div style="font-size:12px;color:#475569;margin-top:4px;">同款商品 × ${g.gift_qty}</div>`;
                    }
                }).join('');
            }
```

- [ ] **Step 3: Commit**

```bash
git add templates/customer/product.html
git commit -m "feat: multi-gift badge text and modal on customer product page"
```

```json:metadata
{"files": ["templates/customer/product.html"], "verifyCommand": "manual: customer product page with multi-gift tier promo, badge shows all gifts, modal lists all gifts with images", "acceptanceCriteria": ["badge shows all gifts per tier", "custom_label tier unaffected", "modal lists all gifts with image+name", "null gift_product shows 同款商品"]}
```

---

### Task 5: Checkout — loop over `tier.gifts` for gift row generation (`checkout.html`)

**Goal:** The `applyGifts` function in checkout iterates `tier.gifts` array instead of the legacy flat `tier.gift_qty`/`tier.gift_product_id`, so all gifts for each qualifying tier are added to the cart display.

**Files:**
- Modify: `templates/customer/checkout.html` (`addGift` ~line 529, `applyGifts` ~line 545)

**Acceptance Criteria:**
- [ ] A tier with `gifts: [{gift_qty:1, product A}, {gift_qty:1, product B}]` at 4× trigger adds both A and B to the display
- [ ] `lower_tier_stacking` still works correctly (lower tiers also emit all their gifts)
- [ ] Same-product gift consolidation (Task 4 of the previous plan) still works — both gifts from different tiers with the same `gift_product_id` are merged into one row
- [ ] Tiers with no `gifts` array (legacy / unexpected) fall back gracefully (no crash)

**Verify:** Buy_gift promo with tier: buy 4 → gifts: [1× product A, 1× mini pack B]. Add 4 qualifying items to cart. Checkout preview shows two gift rows: one for A (qty 1) and one for mini pack B (qty 1).

**Steps:**

- [ ] **Step 1: Update `applyGifts` to loop over `tier.gifts`**

Find the `applyGifts` function (~line 545). Currently it calls `addGift(n * tier.gift_qty, srcIdx, tier)`. Replace the whole `applyGifts` function body to loop over gifts:

```javascript
      const applyGifts = (qty, srcIdx) => {
        let remaining = qty;
        for (let idx = 0; idx < sortedDesc.length; idx++) {
          const tier = sortedDesc[idx];
          const tQty = tier.trigger_qty || 1;
          const n = Math.floor(remaining / tQty);
          if (n === 0) continue;
          const tierGifts = (tier.gifts && tier.gifts.length > 0) ? tier.gifts : [];
          tierGifts.forEach(g => addGift(n * g.gift_qty, srcIdx, tier, g));
          for (let j = idx + 1; j < sortedDesc.length; j++) {
            const lower = sortedDesc[j];
            const mult = stackingMode === 'proportional'
              ? Math.floor(tQty / (lower.trigger_qty || 1))
              : 1;
            const lowerGifts = (lower.gifts && lower.gifts.length > 0) ? lower.gifts : [];
            lowerGifts.forEach(g => addGift(n * mult * g.gift_qty, srcIdx, lower, g));
          }
          remaining -= n * tQty;
        }
      };
```

- [ ] **Step 2: Update `addGift` to accept a `giftDef` parameter for the specific gift item**

Currently `addGift(giftQty, srcIdx, tier)` uses `tier.gift_product_id` / `tier.gift_product`. Add a fourth `giftDef` param that, when provided, takes precedence:

```javascript
      const addGift = (giftQty, srcIdx, tier, giftDef) => {
        if (giftQty <= 0) return;
        const g = giftDef || {};
        const giftProductId = g.gift_product_id != null ? g.gift_product_id : (tier ? tier.gift_product_id : null);
        const giftProductObj = g.gift_product != null ? g.gift_product : (tier ? tier.gift_product : null);
        let giftName, giftImg;
        if (giftProductId && giftProductObj) {
          giftName = giftProductObj.name;
          giftImg = giftProductObj.image_url || '';
        } else if (giftProductId) {
          giftName = `商品 #${giftProductId}`;
          giftImg = '';
        } else {
          const src = display[srcIdx[0]];
          giftName = src.name;
          giftImg = src.img || '';
        }
        display.push({ sku: '-', name: giftName, img: giftImg, price: 0, displayPrice: 0, qty: giftQty, isGift: true, promoLabel: '赠品', promoDetail: null, product_id: giftProductId || null });
      };
```

- [ ] **Step 3: Commit**

```bash
git add templates/customer/checkout.html
git commit -m "feat: checkout gift calculation loops over tier.gifts for multi-gift support"
```

```json:metadata
{"files": ["templates/customer/checkout.html"], "verifyCommand": "manual: buy_gift promo with 2 gifts on one tier, add qualifying qty to cart, checkout preview shows both gift rows", "acceptanceCriteria": ["all gifts per tier appear in checkout preview", "lower_tier_stacking still works", "same-product consolidation still merges rows", "no crash when gifts array absent"]}
```
