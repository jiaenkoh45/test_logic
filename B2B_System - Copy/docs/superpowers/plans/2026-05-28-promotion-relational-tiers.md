# Promotion Relational Tiers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers-extended-cc:subagent-driven-development (recommended) or superpowers-extended-cc:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace JSON blobs in the `promotions` table with two relational tables (`promotion_products`, `promotion_tiers`), enable per-tier gift products for `buy_gift` promotions, and change the buy_gift engine from "best tier wins" to cumulative milestone-style firing.

**Architecture:** New tables are created idempotently in `init_db()` alongside an in-place data migration from the legacy JSON columns. All backend promotion CRUD and the order engine are then updated to read/write the new tables. The frontend modal gains a per-tier gift product picker for `buy_gift` tiers, and the save/load payload contract changes to a flat `tiers` array at the top level (no more `config` wrapper).

**Tech Stack:** Python/Flask, SQLite (via `sqlite3`), plain HTML + vanilla JS + Tailwind CDN.

**Spec:** `docs/superpowers/specs/2026-05-28-promotion-relational-tiers-design.md`

---

## File Map

| File | What changes |
|---|---|
| `app.py` | `init_db()` — new tables + migration; `get_db_connection()` — enable FK enforcement; `_serialize_promotion` — read from relational tables; `list_promotions`, `get_promotion` — join new tables; `_validate_promotion_payload` — new flat payload shape; `create_promotion`, `update_promotion` — write relational tables; `_apply_promotions_to_order` — cumulative buy_gift engine; `_calc_tiered_bundle_total` — field name update |
| `templates/package.html` | `addGiftTierRow` — per-tier gift picker; save payload — flat tiers array; `prefillFromServer` — use `p.tiers`/`p.mix_match`; `fmtTiers` — new field names |

---

## Task 1: DB Schema + Data Migration

**Goal:** Create `promotion_products` and `promotion_tiers` tables, add `promotions.mix_match` column, enable FK enforcement per-connection, and migrate all existing JSON promotion data into the new tables — all inside `init_db()`.

**Files:**
- Modify: `app.py:347-350` (`get_db_connection`)
- Modify: `app.py:899-915` (promotions table creation in `init_db`)

**Acceptance Criteria:**
- [ ] `promotion_products` and `promotion_tiers` tables exist after app start
- [ ] `promotions.mix_match` column exists (idempotent ALTER)
- [ ] Every existing promotion has matching rows in both new tables
- [ ] Re-running `init_db()` a second time does not duplicate rows or error
- [ ] `PRAGMA foreign_keys = ON` runs on every new connection

**Verify:** Start the Flask app (`python app.py`) → `sqlite3 B2B.db ".tables"` shows `promotion_products` and `promotion_tiers` → `SELECT * FROM promotion_tiers;` shows migrated tier rows

**Steps:**

- [ ] **Step 1: Enable FK enforcement in `get_db_connection`**

In `app.py` at line 347, replace:
```python
def get_db_connection():
    conn = sqlite3.connect(app.config['DATABASE_PATH'])
    conn.row_factory = sqlite3.Row
    return conn
```
With:
```python
def get_db_connection():
    conn = sqlite3.connect(app.config['DATABASE_PATH'])
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn
```

- [ ] **Step 2: Add new tables and `mix_match` column after the existing promotions CREATE TABLE block**

In `app.py` at line 915, after `cursor.execute('CREATE INDEX IF NOT EXISTS idx_promotions_active ON promotions(is_active)')`, add:

```python
    # Idempotent: add mix_match column to promotions if not already present
    try:
        cursor.execute('ALTER TABLE promotions ADD COLUMN mix_match INTEGER NOT NULL DEFAULT 0')
    except Exception:
        pass  # column already exists

    # Relational replacement for product_ids JSON
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS promotion_products (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            promotion_id  INTEGER NOT NULL REFERENCES promotions(id) ON DELETE CASCADE,
            product_id    INTEGER NOT NULL REFERENCES products(id)   ON DELETE CASCADE,
            UNIQUE (promotion_id, product_id)
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_promo_products_promotion ON promotion_products(promotion_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_promo_products_product ON promotion_products(product_id)')

    # Relational replacement for config.tiers JSON and gift_product_id
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS promotion_tiers (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            promotion_id    INTEGER NOT NULL REFERENCES promotions(id) ON DELETE CASCADE,
            sort_order      INTEGER NOT NULL DEFAULT 0,
            trigger_qty     INTEGER NOT NULL,
            bundle_price    REAL,
            gift_qty        INTEGER,
            gift_product_id INTEGER REFERENCES products(id)
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_promo_tiers_promotion ON promotion_tiers(promotion_id)')
```

- [ ] **Step 3: Add the data migration block immediately after the index creation (still inside `init_db`, before the `conn.commit()` + user seed block)**

```python
    # ── Data migration: JSON columns → relational tables ──────────────────────
    # Idempotent: only migrates promotions that have no rows yet in the new tables
    existing_promos = cursor.execute('SELECT * FROM promotions').fetchall()
    for promo in existing_promos:
        promo_id = promo['id']

        # Migrate promotion_products (skip if already done)
        has_products = cursor.execute(
            'SELECT 1 FROM promotion_products WHERE promotion_id = ? LIMIT 1', (promo_id,)
        ).fetchone()
        if not has_products:
            try:
                pids = json.loads(promo['product_ids']) if promo['product_ids'] else []
                for pid in pids:
                    try:
                        cursor.execute(
                            'INSERT OR IGNORE INTO promotion_products (promotion_id, product_id) VALUES (?, ?)',
                            (promo_id, int(pid))
                        )
                    except Exception:
                        pass
            except (TypeError, ValueError):
                pass

        # Migrate promotion_tiers (skip if already done)
        has_tiers = cursor.execute(
            'SELECT 1 FROM promotion_tiers WHERE promotion_id = ? LIMIT 1', (promo_id,)
        ).fetchone()
        if not has_tiers:
            try:
                config = json.loads(promo['config']) if promo['config'] else {}
                tiers = config.get('tiers') or []
                mix_match = 1 if config.get('mix_match') else 0
                # Write mix_match to the new column
                cursor.execute(
                    'UPDATE promotions SET mix_match = ? WHERE id = ?',
                    (mix_match, promo_id)
                )
                for sort_order, t in enumerate(tiers):
                    if promo['type'] == 'tiered_price':
                        cursor.execute(
                            '''INSERT INTO promotion_tiers
                               (promotion_id, sort_order, trigger_qty, bundle_price)
                               VALUES (?, ?, ?, ?)''',
                            (promo_id, sort_order,
                             int(t.get('qty', 0)),
                             float(t.get('price', 0)))
                        )
                    else:  # buy_gift
                        cursor.execute(
                            '''INSERT INTO promotion_tiers
                               (promotion_id, sort_order, trigger_qty, gift_qty, gift_product_id)
                               VALUES (?, ?, ?, ?, ?)''',
                            (promo_id, sort_order,
                             int(t.get('buy_qty', 0)),
                             int(t.get('gift_qty', 0)),
                             promo['gift_product_id'])
                        )
            except (TypeError, ValueError, KeyError):
                pass
    # ── End migration ──────────────────────────────────────────────────────────
```

- [ ] **Step 4: Commit**

```bash
git add app.py
git commit -m "feat: add promotion_products and promotion_tiers tables, migrate JSON data"
```

---

## Task 2: Update Serializer and Read Routes

**Goal:** Rewrite `_serialize_promotion` to read tiers and products from the new relational tables, and update `list_promotions` + `get_promotion` to batch-fetch from those tables instead of parsing JSON columns.

**Files:**
- Modify: `app.py:3732-3835` (`_serialize_promotion`, `list_promotions`, `get_promotion`)

**Acceptance Criteria:**
- [ ] `GET /api/promotions` returns each promotion with `tiers` array and `products` array (no `config` key)
- [ ] `GET /api/promotions/<id>` returns the same shape including full product detail per tier's `gift_product_id`
- [ ] `mix_match` is a top-level boolean field (not inside a `config` object)
- [ ] Promotions with no tiers in the new table return `tiers: []`

**Verify:** `curl http://localhost:5000/api/promotions` → JSON array where each item has `"tiers": [...]`, `"products": [...]`, `"mix_match": false/true`, no `"config"` key

**Steps:**

- [ ] **Step 1: Rewrite `_serialize_promotion` (app.py:3732-3766)**

Replace the entire function body:
```python
def _serialize_promotion(row, tiers=None, products=None):
    """Convert a promotions row + pre-fetched tiers/products to a JSON dict."""
    now_str = get_malaysia_time()
    end_time = row['end_time']
    is_expired = bool(end_time and end_time < now_str)
    return {
        "id":         row['id'],
        "name":       row['name'],
        "type":       row['type'],
        "mix_match":  bool(row['mix_match']),
        "tiers":      tiers or [],
        "products":   products or [],
        "start_time": row['start_time'],
        "end_time":   end_time,
        "is_active":  bool(row['is_active']),
        "is_expired": is_expired,
        "created_at": row['created_at'],
        "updated_at": row['updated_at'],
    }
```

- [ ] **Step 2: Rewrite `list_promotions` (app.py:3768-3835)**

Replace the entire function:
```python
@app.route('/api/promotions', methods=['GET'])
def list_promotions():
    try:
        keyword = normalize_text(request.args.get('keyword'))
        type_filter = normalize_text(request.args.get('type'))
        status_filter = normalize_text(request.args.get('status'))

        conn = get_db_connection()
        query = 'SELECT * FROM promotions WHERE 1=1'
        params = []
        if keyword:
            query += ' AND name LIKE ?'
            params.append(f'%{keyword}%')
        if type_filter in ('tiered_price', 'buy_gift'):
            query += ' AND type = ?'
            params.append(type_filter)
        if status_filter == 'active':
            query += ' AND is_active = 1'
        elif status_filter == 'inactive':
            query += ' AND is_active = 0'
        query += ' ORDER BY id DESC'

        rows = conn.execute(query, params).fetchall()
        if not rows:
            conn.close()
            return jsonify([]), 200

        promo_ids = [r['id'] for r in rows]
        placeholders = ','.join(['?'] * len(promo_ids))

        # Batch-fetch tiers
        tier_rows = conn.execute(
            f'SELECT * FROM promotion_tiers WHERE promotion_id IN ({placeholders}) ORDER BY sort_order',
            promo_ids
        ).fetchall()
        tiers_by_promo = {}
        gift_pids = set()
        for t in tier_rows:
            tiers_by_promo.setdefault(t['promotion_id'], []).append(dict(t))
            if t['gift_product_id']:
                gift_pids.add(t['gift_product_id'])

        # Batch-fetch gift product names for tier chips
        gift_products_by_id = {}
        if gift_pids:
            gp_ph = ','.join(['?'] * len(gift_pids))
            for gp in conn.execute(
                f'SELECT id, name FROM products WHERE id IN ({gp_ph})',
                list(gift_pids)
            ).fetchall():
                gift_products_by_id[gp['id']] = {'id': gp['id'], 'name': gp['name']}

        # Annotate each tier with gift product name
        for pid_list in tiers_by_promo.values():
            for t in pid_list:
                gid = t.get('gift_product_id')
                t['gift_product'] = gift_products_by_id.get(gid) if gid else None

        # Batch-fetch applicable products
        prod_rows = conn.execute(
            f'''SELECT pp.promotion_id, p.id, p.name
                FROM promotion_products pp JOIN products p ON p.id = pp.product_id
                WHERE pp.promotion_id IN ({placeholders})''',
            promo_ids
        ).fetchall()
        products_by_promo = {}
        for p in prod_rows:
            products_by_promo.setdefault(p['promotion_id'], []).append(
                {'id': p['id'], 'name': p['name']}
            )

        conn.close()
        return jsonify([
            _serialize_promotion(r,
                tiers=tiers_by_promo.get(r['id'], []),
                products=products_by_promo.get(r['id'], []))
            for r in rows
        ]), 200
    except Exception as e:
        print(f"List promotions error: {str(e)}")
        return jsonify({"message": f"获取活动列表失败: {str(e)}"}), 500
```

- [ ] **Step 3: Rewrite `get_promotion` (app.py:3837-3876)**

Replace the entire function:
```python
@app.route('/api/promotions/<int:promo_id>', methods=['GET'])
def get_promotion(promo_id):
    try:
        conn = get_db_connection()
        row = conn.execute('SELECT * FROM promotions WHERE id = ?', (promo_id,)).fetchone()
        if not row:
            conn.close()
            return jsonify({"message": "活动不存在"}), 404

        tier_rows = conn.execute(
            'SELECT * FROM promotion_tiers WHERE promotion_id = ? ORDER BY sort_order',
            (promo_id,)
        ).fetchall()
        tiers = []
        gift_pids = set()
        for t in tier_rows:
            td = dict(t)
            tiers.append(td)
            if td.get('gift_product_id'):
                gift_pids.add(td['gift_product_id'])

        # Fetch full product detail for each tier's gift product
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
            gid = t.get('gift_product_id')
            t['gift_product'] = gift_products_by_id.get(gid) if gid else None

        # Fetch applicable products (full detail for the edit modal)
        prod_rows = conn.execute(
            '''SELECT p.*, b.name AS brand_name, b.status AS brand_status
               FROM promotion_products pp
               JOIN products p ON p.id = pp.product_id
               LEFT JOIN brands b ON b.id = p.brand_id
               WHERE pp.promotion_id = ?''',
            (promo_id,)
        ).fetchall()
        products = [serialize_product(p) for p in prod_rows]

        conn.close()
        return jsonify(_serialize_promotion(row, tiers=tiers, products=products)), 200
    except Exception as e:
        print(f"Get promotion error: {str(e)}")
        return jsonify({"message": f"获取活动详情失败: {str(e)}"}), 500
```

- [ ] **Step 4: Commit**

```bash
git add app.py
git commit -m "feat: read promotions from relational tables (promotion_tiers, promotion_products)"
```

---

## Task 3: Update Validation and Write Routes

**Goal:** Update `_validate_promotion_payload` to accept the new flat payload shape (`tiers` at top level, `mix_match` at top level, no `config` wrapper), and update `create_promotion` + `update_promotion` to write to the new relational tables instead of JSON columns.

**Files:**
- Modify: `app.py:3878-4008` (`_validate_promotion_payload`, `create_promotion`, `update_promotion`)

**Acceptance Criteria:**
- [ ] `POST /api/promotions` with valid payload creates rows in `promotions`, `promotion_products`, and `promotion_tiers`
- [ ] `POST /api/promotions` with a `gift_product_id` pointing to a non-existent product returns 400
- [ ] `PUT /api/promotions/<id>` replaces all tier and product rows (delete + re-insert)
- [ ] Neither `create_promotion` nor `update_promotion` writes to `config`, `product_ids`, or `gift_product_id` columns on `promotions`
- [ ] A tiered_price tier missing `bundle_price` returns 400; a buy_gift tier missing `gift_qty` returns 400

**Verify:** `curl -X POST http://localhost:5000/api/promotions -H "Content-Type: application/json" -d '{"name":"Test","type":"buy_gift","mix_match":false,"product_ids":[1],"tiers":[{"trigger_qty":2,"gift_qty":1,"gift_product_id":null}]}'` → 201; `sqlite3 B2B.db "SELECT * FROM promotion_tiers;"` shows the tier row

**Steps:**

- [ ] **Step 1: Replace `_validate_promotion_payload` (app.py:3878-3937)**

```python
def _validate_promotion_payload(data):
    """Returns (error_message, normalized_dict) — error_message is None on success."""
    name = normalize_text(data.get('name'))
    promo_type = normalize_text(data.get('type'))
    product_ids = data.get('product_ids') or []
    tiers = data.get('tiers') or []
    mix_match = bool(data.get('mix_match', False))
    start_time = normalize_text(data.get('start_time')) or None
    end_time = normalize_text(data.get('end_time')) or None

    if not name:
        return "活动名称不能为空", None
    if promo_type not in ('tiered_price', 'buy_gift'):
        return "活动类型无效", None
    if not isinstance(product_ids, list) or not product_ids:
        return "请至少选择一个适用商品", None
    try:
        product_ids = [int(p) for p in product_ids]
    except (TypeError, ValueError):
        return "商品 ID 格式错误", None
    if not isinstance(tiers, list) or not tiers:
        return "请至少添加一条阶梯规则", None

    normalized_tiers = []
    for t in tiers:
        if not isinstance(t, dict):
            return "阶梯规则格式错误", None
        try:
            trigger_qty = int(t.get('trigger_qty', 0))
        except (TypeError, ValueError):
            return "阶梯 trigger_qty 格式错误", None
        if trigger_qty <= 0:
            return "阶梯 trigger_qty 必须大于 0", None

        if promo_type == 'tiered_price':
            try:
                bundle_price = float(t.get('bundle_price', -1))
            except (TypeError, ValueError):
                return "阶梯 bundle_price 格式错误", None
            if bundle_price < 0:
                return "阶梯 bundle_price 不能为负数", None
            normalized_tiers.append({
                'trigger_qty': trigger_qty,
                'bundle_price': bundle_price,
                'gift_qty': None,
                'gift_product_id': None,
            })
        else:  # buy_gift
            try:
                gift_qty = int(t.get('gift_qty', 0))
            except (TypeError, ValueError):
                return "阶梯 gift_qty 格式错误", None
            if gift_qty <= 0:
                return "阶梯 gift_qty 必须大于 0", None
            gid = t.get('gift_product_id')
            if gid in ('', None):
                gid = None
            else:
                try:
                    gid = int(gid)
                except (TypeError, ValueError):
                    return "赠品商品 ID 格式错误", None
            normalized_tiers.append({
                'trigger_qty': trigger_qty,
                'bundle_price': None,
                'gift_qty': gift_qty,
                'gift_product_id': gid,
            })

    def normalize_dt(s):
        if not s:
            return None
        s = s.replace('T', ' ')
        if len(s) == 16:
            s += ':00'
        return s

    return None, {
        "name": name,
        "type": promo_type,
        "mix_match": 1 if mix_match else 0,
        "product_ids": product_ids,
        "tiers": normalized_tiers,
        "start_time": normalize_dt(start_time),
        "end_time": normalize_dt(end_time),
    }
```

- [ ] **Step 2: Add a helper to validate product IDs exist in the DB**

Add this function immediately after `_validate_promotion_payload`:
```python
def _validate_product_ids_exist(conn, product_ids, tier_gift_ids):
    """Returns error string or None. Checks all product IDs actually exist."""
    all_ids = list(set(product_ids) | set(i for i in tier_gift_ids if i))
    if not all_ids:
        return None
    placeholders = ','.join(['?'] * len(all_ids))
    found = {r['id'] for r in conn.execute(
        f'SELECT id FROM products WHERE id IN ({placeholders})', all_ids
    ).fetchall()}
    missing = set(all_ids) - found
    if missing:
        return f"商品 ID 不存在: {sorted(missing)}"
    return None
```

- [ ] **Step 3: Replace `create_promotion` (app.py:3939-3970)**

```python
@app.route('/api/promotions', methods=['POST'])
def create_promotion():
    try:
        data = request.get_json(silent=True) or {}
        err, payload = _validate_promotion_payload(data)
        if err:
            return jsonify({"message": err}), 400

        conn = get_db_connection()
        gift_ids = [t['gift_product_id'] for t in payload['tiers']]
        db_err = _validate_product_ids_exist(conn, payload['product_ids'], gift_ids)
        if db_err:
            conn.close()
            return jsonify({"message": db_err}), 400

        now = get_malaysia_time()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO promotions (name, type, mix_match, start_time, end_time,
                                    is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)
        ''', (payload['name'], payload['type'], payload['mix_match'],
              payload['start_time'], payload['end_time'], now, now))
        promo_id = cursor.lastrowid

        for pid in payload['product_ids']:
            cursor.execute(
                'INSERT OR IGNORE INTO promotion_products (promotion_id, product_id) VALUES (?, ?)',
                (promo_id, pid)
            )
        for sort_order, t in enumerate(payload['tiers']):
            cursor.execute('''
                INSERT INTO promotion_tiers
                    (promotion_id, sort_order, trigger_qty, bundle_price, gift_qty, gift_product_id)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (promo_id, sort_order,
                  t['trigger_qty'], t['bundle_price'],
                  t['gift_qty'], t['gift_product_id']))

        conn.commit()
        conn.close()
        return jsonify({"message": "活动创建成功", "id": promo_id}), 201
    except Exception as e:
        print(f"Create promotion error: {str(e)}")
        return jsonify({"message": f"创建活动失败: {str(e)}"}), 500
```

- [ ] **Step 4: Replace `update_promotion` (app.py:3972-4008)**

```python
@app.route('/api/promotions/<int:promo_id>', methods=['PUT'])
def update_promotion(promo_id):
    try:
        data = request.get_json(silent=True) or {}
        err, payload = _validate_promotion_payload(data)
        if err:
            return jsonify({"message": err}), 400

        conn = get_db_connection()
        if not conn.execute('SELECT id FROM promotions WHERE id = ?', (promo_id,)).fetchone():
            conn.close()
            return jsonify({"message": "活动不存在"}), 404

        gift_ids = [t['gift_product_id'] for t in payload['tiers']]
        db_err = _validate_product_ids_exist(conn, payload['product_ids'], gift_ids)
        if db_err:
            conn.close()
            return jsonify({"message": db_err}), 400

        now = get_malaysia_time()
        conn.execute('''
            UPDATE promotions
            SET name=?, type=?, mix_match=?, start_time=?, end_time=?, updated_at=?
            WHERE id=?
        ''', (payload['name'], payload['type'], payload['mix_match'],
              payload['start_time'], payload['end_time'], now, promo_id))

        conn.execute('DELETE FROM promotion_products WHERE promotion_id = ?', (promo_id,))
        for pid in payload['product_ids']:
            conn.execute(
                'INSERT OR IGNORE INTO promotion_products (promotion_id, product_id) VALUES (?, ?)',
                (promo_id, pid)
            )

        conn.execute('DELETE FROM promotion_tiers WHERE promotion_id = ?', (promo_id,))
        for sort_order, t in enumerate(payload['tiers']):
            conn.execute('''
                INSERT INTO promotion_tiers
                    (promotion_id, sort_order, trigger_qty, bundle_price, gift_qty, gift_product_id)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (promo_id, sort_order,
                  t['trigger_qty'], t['bundle_price'],
                  t['gift_qty'], t['gift_product_id']))

        conn.commit()
        conn.close()
        return jsonify({"message": "活动更新成功"}), 200
    except Exception as e:
        print(f"Update promotion error: {str(e)}")
        return jsonify({"message": f"更新活动失败: {str(e)}"}), 500
```

- [ ] **Step 5: Commit**

```bash
git add app.py
git commit -m "feat: write promotions to relational tables, update validation for flat tiers payload"
```

---

## Task 4: Order Engine — Cumulative buy_gift

**Goal:** Update `_apply_promotions_to_order` to read products and tiers from the new relational tables (no JSON parsing), and change the `buy_gift` branch from "best tier wins" to milestone-style cumulative firing — all qualifying tiers fire once each. Update `_calc_tiered_bundle_total` to use the new DB field names.

**Files:**
- Modify: `app.py:2850-2946` (`_calc_tiered_bundle_total`, `_apply_promotions_to_order`)

**Acceptance Criteria:**
- [ ] An order with 4 qualifying items (tiers at 2 and 4) injects two separate gift line-items — one for tier 1 and one for tier 2
- [ ] An order with 1 qualifying item (tiers at 2 and 4) injects no gift line-items
- [ ] An order with 3 qualifying items (tiers at 2 and 4) injects only the tier-1 gift
- [ ] `tiered_price` stacking behaviour is unchanged
- [ ] If reading promotions from DB fails, order creation continues unaffected (fail-safe)

**Verify:** Create an order in the admin UI for a customer who has a `buy_gift` promotion active with two tiers (buy 2 → gift A, buy 4 → gift B); buying 4 units shows two gift lines on the order detail page

**Steps:**

- [ ] **Step 1: Update `_calc_tiered_bundle_total` to use `trigger_qty` and `bundle_price` field names (app.py:2850-2868)**

Replace:
```python
def _calc_tiered_bundle_total(qty, sorted_tiers_desc, regular_unit_price):
    """
    Greedy bundle stacking: greedily applies the largest qualifying tiers first.
    e.g. 9 units with tiers [{qty:6,price:35},{qty:3,price:20}]
         → 1×35 + 1×20 + 0 leftover = RM 55
    Leftover units below the smallest tier are charged at regular_unit_price.
    """
    remaining = qty
    total = 0.0
    for tier in sorted_tiers_desc:
        tier_qty = tier.get('qty', 0)
        if tier_qty <= 0:
            continue
        n = remaining // tier_qty
        if n > 0:
            total += n * tier['price']
            remaining -= n * tier_qty
    total += remaining * regular_unit_price
    return total
```
With:
```python
def _calc_tiered_bundle_total(qty, sorted_tiers_desc, regular_unit_price):
    """
    Greedy bundle stacking: greedily applies the largest qualifying tiers first.
    e.g. 9 units with tiers [{trigger_qty:6,bundle_price:35},{trigger_qty:3,bundle_price:20}]
         → 1×35 + 1×20 + 0 leftover = RM 55
    Leftover units below the smallest tier are charged at regular_unit_price.
    """
    remaining = qty
    total = 0.0
    for tier in sorted_tiers_desc:
        tier_qty = tier.get('trigger_qty', 0)
        if tier_qty <= 0:
            continue
        n = remaining // tier_qty
        if n > 0:
            total += n * tier['bundle_price']
            remaining -= n * tier_qty
    total += remaining * regular_unit_price
    return total
```

- [ ] **Step 2: Replace `_apply_promotions_to_order` (app.py:2871-2946)**

```python
def _apply_promotions_to_order(conn, resolved_items):
    """
    Evaluate active promotions against resolved cart items.
    - tiered_price: stacks bundles greedily (largest tier first) and sets an
      effective unit_price = bundle_total / qty so the order total is correct.
    - buy_gift: milestone-style — all tiers whose trigger_qty <= item qty fire once.
    Returns a (possibly extended) list of item dicts.
    """
    now_str = get_malaysia_time()
    try:
        promo_rows = conn.execute(
            '''SELECT * FROM promotions WHERE is_active = 1
               AND (start_time IS NULL OR start_time <= ?)
               AND (end_time IS NULL OR end_time >= ?)''',
            (now_str, now_str)
        ).fetchall()
    except Exception:
        return resolved_items

    if not promo_rows:
        return resolved_items

    promo_ids = [p['id'] for p in promo_rows]
    placeholders = ','.join(['?'] * len(promo_ids))

    try:
        # Batch-fetch applicable product IDs
        pp_rows = conn.execute(
            f'SELECT promotion_id, product_id FROM promotion_products WHERE promotion_id IN ({placeholders})',
            promo_ids
        ).fetchall()
        pids_by_promo = {}
        for pp in pp_rows:
            pids_by_promo.setdefault(pp['promotion_id'], set()).add(pp['product_id'])

        # Batch-fetch tiers
        tier_rows = conn.execute(
            f'SELECT * FROM promotion_tiers WHERE promotion_id IN ({placeholders}) ORDER BY sort_order',
            promo_ids
        ).fetchall()
        tiers_by_promo = {}
        for t in tier_rows:
            tiers_by_promo.setdefault(t['promotion_id'], []).append(dict(t))
    except Exception:
        return resolved_items

    items = [dict(r) for r in resolved_items]

    for promo in promo_rows:
        promo_id = promo['id']
        promo_pids = pids_by_promo.get(promo_id, set())
        tiers = tiers_by_promo.get(promo_id, [])
        if not tiers or not promo_pids:
            continue
        mix_match = bool(promo['mix_match'])

        matching = [i for i, it in enumerate(items)
                    if it.get('product_id') in promo_pids and not it.get('is_gift')]
        if not matching:
            continue

        if promo['type'] == 'tiered_price':
            sorted_tiers = sorted(tiers, key=lambda t: t.get('trigger_qty', 0), reverse=True)
            if mix_match:
                total_qty = sum(items[i]['qty'] for i in matching)
                if total_qty > 0:
                    avg_regular = sum(
                        items[i]['qty'] * items[i]['unit_price'] for i in matching
                    ) / total_qty
                    bundle_total = _calc_tiered_bundle_total(total_qty, sorted_tiers, avg_regular)
                    eff_unit = bundle_total / total_qty
                    for i in matching:
                        items[i]['unit_price'] = eff_unit
            else:
                for i in matching:
                    qty = items[i]['qty']
                    if qty > 0:
                        bundle_total = _calc_tiered_bundle_total(
                            qty, sorted_tiers, items[i]['unit_price']
                        )
                        items[i]['unit_price'] = bundle_total / qty

        elif promo['type'] == 'buy_gift':
            # Milestone-style: all tiers whose trigger_qty is met fire once each
            sorted_tiers = sorted(tiers, key=lambda t: t.get('trigger_qty', 0))
            if mix_match:
                total_qty = sum(items[i]['qty'] for i in matching)
                for tier in sorted_tiers:
                    if total_qty >= tier['trigger_qty']:
                        _inject_gift(conn, tier['gift_product_id'],
                                     tier['gift_qty'], items, matching)
            else:
                for i in matching:
                    qty = items[i]['qty']
                    for tier in sorted_tiers:
                        if qty >= tier['trigger_qty']:
                            _inject_gift(conn, tier['gift_product_id'],
                                         tier['gift_qty'], items, [i])

    return items
```

- [ ] **Step 3: Commit**

```bash
git add app.py
git commit -m "feat: cumulative buy_gift engine, order engine reads from relational tables"
```

---

## Task 5: Frontend — Per-Tier Gift Picker and New Payload Shape

**Goal:** Update `templates/package.html` so that (a) each `buy_gift` tier row has an inline gift product selector (either "同款" or a specific product via the existing picker modal), (b) the save payload uses the flat `tiers` array with `trigger_qty` field names, (c) `prefillFromServer` populates the new tier rows from `p.tiers`/`p.mix_match`, and (d) `fmtTiers` renders using the new field names.

**Files:**
- Modify: `templates/package.html` (the entire `<script>` block)

**Acceptance Criteria:**
- [ ] Each `buy_gift` tier row shows "同款" button (default) that turns into a product chip when a product is selected
- [ ] Clicking the button opens the existing single-select product picker; confirming writes the product to that tier row
- [ ] Saving a promotion with two `buy_gift` tiers — one with `gift_product_id: null` and one with a specific ID — sends the correct JSON to the API
- [ ] Editing an existing promotion with per-tier gift products pre-populates the chips correctly
- [ ] `fmtTiers` in the list table shows per-tier gift product names (or "同款" when null)
- [ ] `tiered_price` save/load continues to work with `trigger_qty` / `bundle_price` field names

**Verify:** Open `/package.html`, create a `buy_gift` promotion with two tiers: tier 1 = buy 2, gift 1, 同款; tier 2 = buy 4, gift 1, pick a specific product. Save → edit the same promotion → both tiers prefill correctly with their respective gift settings.

**Steps:**

- [ ] **Step 1: Track which tier row is requesting a gift product**

Inside the `pickerState` object (around line 723), add one field:
```javascript
const pickerState = {
    mode: 'main',
    page: 1,
    totalPages: 1,
    keyword: '',
    rows: [],
    selectedIds: new Set(),
    byId: new Map(),
    targetTierRow: null,   // <-- add this: the DOM row that opened the picker in 'tier-gift' mode
};
```

- [ ] **Step 2: Add a new picker mode `'tier-gift'` to `openPicker`**

Add a branch at the start of `openPicker` (after `pickerState.mode = mode;`):
```javascript
function openPicker(mode, targetTierRow = null) {
    pickerState.mode = mode;
    pickerState.targetTierRow = targetTierRow || null;
    pickerState.page = 1;
    pickerState.keyword = '';
    pickerState.selectedIds = new Set();
    pickerState.byId = new Map();
    document.getElementById('pickerSearch').value = '';

    if (mode === 'tier-gift') {
        document.getElementById('pickerTitle').textContent = '选择赠品 (单选)';
        document.getElementById('pickerSelectAll').disabled = true;
        // Pre-tick the currently selected gift product for this row, if any
        const existingId = targetTierRow ? parseInt(targetTierRow.dataset.giftProductId || '0') : 0;
        if (existingId) {
            pickerState.selectedIds.add(existingId);
        }
    } else if (mode === 'gift') {
        document.getElementById('pickerTitle').textContent = '选择指定赠品 (单选)';
        document.getElementById('pickerSelectAll').disabled = true;
        if (modalState.selectedGiftProduct) {
            pickerState.selectedIds.add(modalState.selectedGiftProduct.id);
            pickerState.byId.set(modalState.selectedGiftProduct.id, modalState.selectedGiftProduct);
        }
    } else {
        document.getElementById('pickerTitle').textContent = '选择适用商品 (支持多选)';
        document.getElementById('pickerSelectAll').disabled = false;
        modalState.selectedProducts.forEach(p => {
            pickerState.selectedIds.add(p.id);
            pickerState.byId.set(p.id, p);
        });
    }

    const m = document.getElementById('pickerModal');
    m.classList.remove('hidden');
    m.classList.add('flex');
    loadPickerPage(1);
}
```

- [ ] **Step 3: Update `renderPickerTable` to treat `tier-gift` same as `gift` (single-select radio)**

In `renderPickerTable`, change the inputType line to:
```javascript
const inputType = (pickerState.mode === 'gift' || pickerState.mode === 'tier-gift') ? 'radio' : 'checkbox';
const inputName = (pickerState.mode === 'gift' || pickerState.mode === 'tier-gift') ? 'name="pickerRadio"' : '';
```

Also update the `pickerSelectAll` change handler to skip `tier-gift`:
```javascript
document.getElementById('pickerSelectAll').addEventListener('change', (e) => {
    if (pickerState.mode === 'gift' || pickerState.mode === 'tier-gift') return;
    if (e.target.checked) {
        pickerState.rows.forEach(p => { pickerState.selectedIds.add(p.id); pickerState.byId.set(p.id, p); });
    } else {
        pickerState.rows.forEach(p => pickerState.selectedIds.delete(p.id));
    }
    renderPickerTable();
});
```

And in the tbody `change` handler, add `tier-gift` to the single-select branch:
```javascript
document.getElementById('pickerTableBody').addEventListener('change', (e) => {
    const input = e.target.closest('[data-pid]');
    if (!input) return;
    const pid = Number(input.dataset.pid);
    const p = pickerState.rows.find(x => x.id === pid);
    if (!p) return;
    if (pickerState.mode === 'gift' || pickerState.mode === 'tier-gift') {
        pickerState.selectedIds.clear();
        pickerState.byId.clear();
        if (input.checked) { pickerState.selectedIds.add(pid); pickerState.byId.set(pid, p); }
    } else {
        if (input.checked) { pickerState.selectedIds.add(pid); pickerState.byId.set(pid, p); }
        else pickerState.selectedIds.delete(pid);
    }
    document.getElementById('pickerSelectedCount').textContent = pickerState.selectedIds.size;
});
```

- [ ] **Step 4: Update `pickerConfirmBtn` handler to write back to the tier row**

Replace the confirm handler:
```javascript
document.getElementById('pickerConfirmBtn').addEventListener('click', () => {
    const id = pickerState.selectedIds.values().next().value;
    if (pickerState.mode === 'tier-gift') {
        const row = pickerState.targetTierRow;
        if (row) {
            if (id) {
                const prod = pickerState.byId.get(id);
                row.dataset.giftProductId = id;
                // Update the chip inside the tier row
                const chip = row.querySelector('.tier-gift-chip');
                chip.innerHTML = `<span class="inline-flex items-center gap-1 rounded-full bg-blue-50 border border-blue-200 px-2 py-0.5 text-xs text-blue-700">
                    ${escapeHtml(prod.name)}
                    <button type="button" class="tier-gift-clear text-blue-400 hover:text-red-600">×</button>
                </span>`;
            }
        }
    } else if (pickerState.mode === 'gift') {
        modalState.selectedGiftProduct = id ? pickerState.byId.get(id) : null;
        renderGiftProductChip();
    } else {
        modalState.selectedProducts = Array.from(pickerState.selectedIds)
            .map(id => pickerState.byId.get(id)).filter(Boolean);
        renderSelectedProductsChips();
    }
    closePicker();
});
```

- [ ] **Step 5: Rewrite `addGiftTierRow` with inline gift selector**

Replace the existing `addGiftTierRow` function:
```javascript
function addGiftTierRow(triggerQty = '', giftQty = '', giftProductId = null, giftProduct = null) {
    const row = document.createElement('div');
    row.className = 'flex items-center gap-2 bg-white border border-slate-200 rounded-lg px-3 py-2 flex-wrap';
    row.dataset.giftProductId = giftProductId || '';

    const chipHtml = giftProductId && giftProduct
        ? `<span class="inline-flex items-center gap-1 rounded-full bg-blue-50 border border-blue-200 px-2 py-0.5 text-xs text-blue-700">
               ${escapeHtml(giftProduct.name || `商品 #${giftProductId}`)}
               <button type="button" class="tier-gift-clear text-blue-400 hover:text-red-600">×</button>
           </span>`
        : `<button type="button" class="tier-gift-pick inline-flex items-center gap-1 rounded border border-dashed border-slate-300 text-slate-500 px-2 py-0.5 text-xs hover:border-blue-400 hover:text-blue-600">同款 ▾</button>`;

    row.innerHTML = `
        <span class="text-xs text-slate-500">买</span>
        <input type="number" min="1" class="tier-buy-qty w-20 rounded border-slate-200 text-sm py-1 px-2" value="${triggerQty}">
        <span class="text-xs text-slate-500">件，送</span>
        <input type="number" min="1" class="tier-gift-qty w-20 rounded border-slate-200 text-sm py-1 px-2" value="${giftQty}">
        <span class="text-xs text-slate-500">件</span>
        <span class="tier-gift-chip flex items-center">${chipHtml}</span>
        <button type="button" class="ml-auto text-slate-400 hover:text-red-600 p-1 tier-row-delete" title="删除">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6M1 7h22M9 7V4a1 1 0 011-1h4a1 1 0 011 1v3"></path></svg>
        </button>
    `;
    row.querySelector('.tier-row-delete').addEventListener('click', () => row.remove());

    // "同款 ▾" button opens picker targeting this row
    const pickBtn = row.querySelector('.tier-gift-pick');
    if (pickBtn) {
        pickBtn.addEventListener('click', () => openPicker('tier-gift', row));
    }

    // Chip clear button resets to "同款"
    const chip = row.querySelector('.tier-gift-chip');
    chip.addEventListener('click', (e) => {
        if (e.target.closest('.tier-gift-clear')) {
            row.dataset.giftProductId = '';
            chip.innerHTML = `<button type="button" class="tier-gift-pick inline-flex items-center gap-1 rounded border border-dashed border-slate-300 text-slate-500 px-2 py-0.5 text-xs hover:border-blue-400 hover:text-blue-600">同款 ▾</button>`;
            chip.querySelector('.tier-gift-pick').addEventListener('click', () => openPicker('tier-gift', row));
        }
    });

    // After picker confirms and replaces chip HTML, re-wire the clear button via event delegation above
    document.getElementById('giftTierList').appendChild(row);
}
```

Also wire the existing `addGiftTierBtn`:
```javascript
document.getElementById('addGiftTierBtn').addEventListener('click', () => addGiftTierRow());
```
(This line already exists — no change needed, just verify it still calls the updated function.)

- [ ] **Step 6: Update the save handler — flatten tiers, rename fields**

In the `promoSaveBtn` click handler, replace the payload-building block for both types:

For `tiered_price` (replace the existing `config = { tiers, mix_match: ... }` block):
```javascript
if (type === 'tiered_price') {
    const tiers = Array.from(document.querySelectorAll('#tieredTierList > div')).map(r => ({
        trigger_qty: parseInt(r.querySelector('.tier-qty').value, 10),
        bundle_price: parseFloat(r.querySelector('.tier-price').value)
    })).filter(t => t.trigger_qty > 0 && !isNaN(t.bundle_price));
    if (tiers.length === 0) return Toast.error('请至少添加一条阶梯规则');
    Object.assign(payload, {
        tiers,
        mix_match: document.getElementById('tieredMixMatch').checked
    });
}
```

For `buy_gift`:
```javascript
} else {
    const tiers = Array.from(document.querySelectorAll('#giftTierList > div')).map(r => ({
        trigger_qty: parseInt(r.querySelector('.tier-buy-qty').value, 10),
        gift_qty: parseInt(r.querySelector('.tier-gift-qty').value, 10),
        gift_product_id: r.dataset.giftProductId ? parseInt(r.dataset.giftProductId) : null
    })).filter(t => t.trigger_qty > 0 && t.gift_qty > 0);
    if (tiers.length === 0) return Toast.error('请至少添加一条阶梯规则');
    Object.assign(payload, {
        tiers,
        mix_match: document.getElementById('giftMixMatch').checked
    });
}
```

The full `payload` object (replace the existing `const payload = { ... }` block):
```javascript
const payload = {
    name,
    type,
    product_ids: modalState.selectedProducts.map(p => p.id),
    start_time: startVal,
    end_time: endVal
};
// tiers and mix_match are added above per type
```

- [ ] **Step 7: Update `prefillFromServer` to use `p.tiers` and `p.mix_match`**

Replace the type-specific prefill block inside `prefillFromServer`:
```javascript
if (p.type === 'tiered_price') {
    document.getElementById('tieredTierList').innerHTML = '';
    (p.tiers || []).forEach(t => addTieredTierRow(t.trigger_qty, t.bundle_price));
    document.getElementById('tieredMixMatch').checked = !!p.mix_match;
} else {
    document.getElementById('giftTierList').innerHTML = '';
    (p.tiers || []).forEach(t => addGiftTierRow(
        t.trigger_qty, t.gift_qty,
        t.gift_product_id || null,
        t.gift_product || null
    ));
    document.getElementById('giftMixMatch').checked = !!p.mix_match;
    // Remove the old gift-product chip handling — it's now per-tier
    document.querySelector('input[name="giftType"][value="same"]').checked = true;
    modalState.selectedGiftProduct = null;
    toggleGiftProductWrap();
    renderGiftProductChip();
}
modalState.selectedProducts = (p.products || []).map(x => ({ id: x.id, name: x.name }));
renderSelectedProductsChips();
```

- [ ] **Step 8: Update `fmtTiers` to use new field names**

Replace the existing `fmtTiers` function:
```javascript
function fmtTiers(p) {
    const tiers = p.tiers || [];
    const parts = tiers.map(t => {
        if (p.type === 'tiered_price') {
            return `买 <strong>${t.trigger_qty}</strong> = RM <strong>${Number(t.bundle_price).toFixed(2)}</strong>`;
        }
        const giftLabel = t.gift_product
            ? escapeHtml(t.gift_product.name)
            : '同款';
        return `买 <strong>${t.trigger_qty}</strong> 送 <strong>${t.gift_qty}</strong> (${giftLabel})`;
    });
    let html = parts.join('<br>') || '-';
    if (p.mix_match) {
        html += '<div class="mt-1"><span class="inline-flex items-center rounded-full bg-purple-50 text-purple-700 px-2 py-0.5 text-xs">Mix &amp; Match</span></div>';
    }
    return html;
}
```

- [ ] **Step 9: Update `autoGenNameBtn` handler to use new field names**

In the auto-gen name handler, replace the tiered_price tiers mapping:
```javascript
// tiered_price section
const tiers = Array.from(document.querySelectorAll('#tieredTierList > div')).map(r => {
    const q = r.querySelector('.tier-qty').value;
    const p = r.querySelector('.tier-price').value;
    return (q && p) ? `买 ${q} = RM ${p}` : null;
}).filter(Boolean);
```
(No field name change here since these read DOM inputs, not payload keys — already correct.)

- [ ] **Step 10: Commit**

```bash
git add templates/package.html
git commit -m "feat: per-tier gift picker for buy_gift, flat tiers payload shape"
```
