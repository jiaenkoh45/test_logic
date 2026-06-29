# Marketing / Promotions — Merge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a Marketing Center page at `/package.html` with CRUD for promotion campaigns (`tiered_price` and `buy_gift` types), backed by 6 new API routes and a single new `promotions` table in `B2B.db`.

**Architecture:** Single new section in `app.py` (no Blueprint, no new helpers). Single new HTML page that reuses `<b2b-sidebar>` / `<b2b-header>` / `Toast` / `CustomConfirm` from `static/js/components.js` and the existing `/api/products` endpoint for the product picker. Promotions are stored only — no cart-time application in this iteration.

**Tech Stack:** Flask + SQLite (existing `get_db_connection()`), Tailwind CDN, vanilla JS Web Components.

**Project conventions to honour:**
- No automated test suite exists in this project. Verification is manual (`curl` / DevTools Network panel / `sqlite3 B2B.db`).
- The project is NOT a git repository. No commit steps. Replace "commit" with "verify state on disk."
- Every `/api/*` endpoint is open server-side; permission gating is sidebar-only (`project_structure.md:342`).
- Single-file `app.py`; routes live in topical blocks alongside others (no Blueprints).

**Source spec:** [`docs/superpowers/specs/2026-05-25-marketing-promotions-merge-design.md`](../specs/2026-05-25-marketing-promotions-merge-design.md)

---

## File structure

**Modified:**
- `app.py` — (a) Add `CREATE TABLE promotions` + index inside `init_db()` just before the user-seed block at line 899. (b) Add a `# === MARKETING / PROMOTIONS ===` block with 6 routes inserted at line 3556 (after `delete_payment`, before the Customer statement API block).
- `templates/package.html` — Replace the inner `<main>` content. Keep the existing `<head>`, sidebar/header components, and the auth-redirect IIFE at the bottom.

**Not touched:** `static/js/components.js`, the existing `/package.html` route at app.py:951.

**Not added to project:** The provided `marketing.py`, `templates/marketing/console.html`, `templates/marketing/form.html` (reference only — only the relevant logic was ported).

---

## Task 1: Schema migration

**Files:**
- Modify: `app.py:897-899` (add `CREATE TABLE` + index just before the `# Insert or update initial user` block inside `init_db()`)

- [ ] **Step 1: Insert the CREATE TABLE statement**

Open `app.py`. Find this block (around line 897-899):

```python
        WHERE brand_id IS NOT NULL
          AND EXISTS (
              SELECT 1
              FROM brands b
              WHERE b.id = products.brand_id
          )
    ''')
    
    # Insert or update initial user 'xiaofei.office@gmail.com' as default admin
```

Insert the new migration between the `''')` line and the `# Insert or update initial user` comment, so the result reads:

```python
        WHERE brand_id IS NOT NULL
          AND EXISTS (
              SELECT 1
              FROM brands b
              WHERE b.id = products.brand_id
          )
    ''')

    # Promotions table (Marketing Center) — CRUD only, no cart engine
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS promotions (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL,
            type            TEXT NOT NULL,
            product_ids     TEXT NOT NULL,
            config          TEXT NOT NULL,
            gift_product_id INTEGER,
            start_time      TEXT,
            end_time        TEXT,
            is_active       INTEGER NOT NULL DEFAULT 1,
            created_at      TEXT NOT NULL,
            updated_at      TEXT NOT NULL
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_promotions_active ON promotions(is_active)')

    # Insert or update initial user 'xiaofei.office@gmail.com' as default admin
```

- [ ] **Step 2: Run the app once to trigger the migration**

Run in PowerShell:

```powershell
python app.py
```

Wait until you see `Successfully initialized database and set/reset default admin user.`, then press Ctrl-C to stop.

- [ ] **Step 3: Verify the table exists with the right schema**

Run:

```powershell
sqlite3 B2B.db ".schema promotions"
```

Expected output (whitespace may differ):

```
CREATE TABLE promotions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    type            TEXT NOT NULL,
    product_ids     TEXT NOT NULL,
    config          TEXT NOT NULL,
    gift_product_id INTEGER,
    start_time      TEXT,
    end_time        TEXT,
    is_active       INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX idx_promotions_active ON promotions(is_active);
```

If `sqlite3` is not on PATH, instead run:

```powershell
python -c "import sqlite3; c=sqlite3.connect('B2B.db'); print(c.execute(\"SELECT sql FROM sqlite_master WHERE name='promotions'\").fetchone()[0])"
```

---

## Task 2: Backend — list + get endpoints

**Files:**
- Modify: `app.py:3556` (insert the new `# === MARKETING / PROMOTIONS ===` block after `delete_payment`, before the `Customer statement API` block)

- [ ] **Step 1: Insert the section header + list_promotions + get_promotion**

Find this region in `app.py`:

```python
    except Exception as e:
        log_error_message("Delete payment error", e)
        return jsonify({"message": f"删除收款失败: {str(e)}"}), 500


# -----------------------------
# Customer statement API (Task 4)
# -----------------------------
```

Insert the marketing block between the blank line after `delete_payment`'s `return` and the `# -----------------------------` line for `Customer statement API`:

```python
    except Exception as e:
        log_error_message("Delete payment error", e)
        return jsonify({"message": f"删除收款失败: {str(e)}"}), 500


# =====================================================================
# MARKETING / PROMOTIONS — CRUD only (no cart-time application)
# Spec: docs/superpowers/specs/2026-05-25-marketing-promotions-merge-design.md
# =====================================================================

def _serialize_promotion(row, products_by_id=None, gift_product=None):
    """Convert a promotions row + optional embedded product data to JSON dict."""
    now_str = get_malaysia_time()
    end_time = row['end_time']
    is_expired = bool(end_time and end_time < now_str)

    try:
        product_ids = json.loads(row['product_ids']) if row['product_ids'] else []
    except (TypeError, ValueError):
        product_ids = []
    try:
        config = json.loads(row['config']) if row['config'] else {}
    except (TypeError, ValueError):
        config = {}

    out = {
        "id": row['id'],
        "name": row['name'],
        "type": row['type'],
        "product_ids": product_ids,
        "config": config,
        "gift_product_id": row['gift_product_id'],
        "start_time": row['start_time'],
        "end_time": end_time,
        "is_active": bool(row['is_active']),
        "is_expired": is_expired,
        "created_at": row['created_at'],
        "updated_at": row['updated_at'],
    }

    if products_by_id is not None:
        out['products'] = [products_by_id[pid] for pid in product_ids if pid in products_by_id]
    if gift_product is not None:
        out['gift_product'] = gift_product
    return out

@app.route('/api/promotions', methods=['GET'])
def list_promotions():
    try:
        keyword = normalize_text(request.args.get('keyword'))
        type_filter = normalize_text(request.args.get('type'))
        status_filter = normalize_text(request.args.get('status'))  # 'active' | 'inactive' | '' (all)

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

        # Collect every product_id referenced across all promotions for one batched fetch
        all_pids = set()
        for r in rows:
            try:
                ids = json.loads(r['product_ids']) if r['product_ids'] else []
                all_pids.update(int(i) for i in ids)
            except (TypeError, ValueError):
                pass

        products_by_id = {}
        if all_pids:
            placeholders = ','.join(['?'] * len(all_pids))
            prod_rows = conn.execute(
                f'SELECT id, name FROM products WHERE id IN ({placeholders})',
                list(all_pids)
            ).fetchall()
            products_by_id = {p['id']: {"id": p['id'], "name": p['name']} for p in prod_rows}

        conn.close()
        return jsonify([_serialize_promotion(r, products_by_id) for r in rows]), 200
    except Exception as e:
        print(f"List promotions error: {str(e)}")
        return jsonify({"message": f"获取活动列表失败: {str(e)}"}), 500

@app.route('/api/promotions/<int:promo_id>', methods=['GET'])
def get_promotion(promo_id):
    try:
        conn = get_db_connection()
        row = conn.execute('SELECT * FROM promotions WHERE id = ?', (promo_id,)).fetchone()
        if not row:
            conn.close()
            return jsonify({"message": "活动不存在"}), 404

        try:
            ids = json.loads(row['product_ids']) if row['product_ids'] else []
        except (TypeError, ValueError):
            ids = []

        products_by_id = {}
        if ids:
            placeholders = ','.join(['?'] * len(ids))
            prod_rows = conn.execute(
                f'''SELECT p.*, b.name AS brand_name, b.status AS brand_status
                    FROM products p LEFT JOIN brands b ON b.id = p.brand_id
                    WHERE p.id IN ({placeholders})''',
                list(ids)
            ).fetchall()
            products_by_id = {p['id']: serialize_product(p) for p in prod_rows}

        gift_product = None
        if row['gift_product_id']:
            gp = conn.execute(
                '''SELECT p.*, b.name AS brand_name, b.status AS brand_status
                   FROM products p LEFT JOIN brands b ON b.id = p.brand_id
                   WHERE p.id = ?''',
                (row['gift_product_id'],)
            ).fetchone()
            gift_product = serialize_product(gp) if gp else None

        conn.close()
        return jsonify(_serialize_promotion(row, products_by_id, gift_product)), 200
    except Exception as e:
        print(f"Get promotion error: {str(e)}")
        return jsonify({"message": f"获取活动详情失败: {str(e)}"}), 500


# -----------------------------
# Customer statement API (Task 4)
# -----------------------------
```

- [ ] **Step 2: Start the app**

```powershell
python app.py
```

Leave it running in the background for the next steps.

- [ ] **Step 3: Verify list_promotions returns an empty array**

In a second terminal:

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions' -Method Get
```

Expected: empty output (the cmdlet prints nothing for an empty array). Confirm the HTTP call returned 200 with:

```powershell
(Invoke-WebRequest -Uri 'http://127.0.0.1:5000/api/promotions' -Method Get).StatusCode
```

Expected: `200`.

- [ ] **Step 4: Verify get_promotion returns 404 for a non-existent id**

```powershell
try { Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions/999' -Method Get } catch { $_.Exception.Response.StatusCode.value__ }
```

Expected: `404`.

Stop the app (Ctrl-C) before the next task.

---

## Task 3: Backend — create + update endpoints

**Files:**
- Modify: `app.py` (append after `get_promotion`, before the `Customer statement API` block)

- [ ] **Step 1: Insert create_promotion + update_promotion**

Find this region (just inserted in Task 2):

```python
        conn.close()
        return jsonify(_serialize_promotion(row, products_by_id, gift_product)), 200
    except Exception as e:
        print(f"Get promotion error: {str(e)}")
        return jsonify({"message": f"获取活动详情失败: {str(e)}"}), 500


# -----------------------------
# Customer statement API (Task 4)
# -----------------------------
```

Insert between `get_promotion`'s closing `return` block and the `# -----------------------------` line:

```python
        conn.close()
        return jsonify(_serialize_promotion(row, products_by_id, gift_product)), 200
    except Exception as e:
        print(f"Get promotion error: {str(e)}")
        return jsonify({"message": f"获取活动详情失败: {str(e)}"}), 500

def _validate_promotion_payload(data):
    """Returns (error_message, normalized_dict) — error_message is None on success."""
    name = normalize_text(data.get('name'))
    promo_type = normalize_text(data.get('type'))
    product_ids = data.get('product_ids') or []
    config = data.get('config') or {}
    gift_product_id = data.get('gift_product_id')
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
    if not isinstance(config, dict):
        return "活动配置格式错误", None
    tiers = config.get('tiers') or []
    if not isinstance(tiers, list) or not tiers:
        return "请至少添加一条阶梯规则", None
    if promo_type == 'tiered_price':
        for t in tiers:
            if not isinstance(t, dict) or 'qty' not in t or 'price' not in t:
                return "阶梯规则缺少 qty 或 price", None
    else:
        for t in tiers:
            if not isinstance(t, dict) or 'buy_qty' not in t or 'gift_qty' not in t:
                return "阶梯规则缺少 buy_qty 或 gift_qty", None

    if gift_product_id in ('', None):
        gift_product_id = None
    else:
        try:
            gift_product_id = int(gift_product_id)
        except (TypeError, ValueError):
            return "赠品商品 ID 格式错误", None

    # datetime-local from the browser arrives as 'YYYY-MM-DDTHH:MM'; normalize to 'YYYY-MM-DD HH:MM:SS'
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
        "product_ids": product_ids,
        "config": config,
        "gift_product_id": gift_product_id,
        "start_time": normalize_dt(start_time),
        "end_time": normalize_dt(end_time),
    }

@app.route('/api/promotions', methods=['POST'])
def create_promotion():
    try:
        data = request.get_json(silent=True) or {}
        err, payload = _validate_promotion_payload(data)
        if err:
            return jsonify({"message": err}), 400

        now = get_malaysia_time()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO promotions (name, type, product_ids, config, gift_product_id,
                                    start_time, end_time, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
        ''', (
            payload['name'],
            payload['type'],
            json.dumps(payload['product_ids']),
            json.dumps(payload['config']),
            payload['gift_product_id'],
            payload['start_time'],
            payload['end_time'],
            now, now,
        ))
        conn.commit()
        promo_id = cursor.lastrowid
        conn.close()
        return jsonify({"message": "活动创建成功", "id": promo_id}), 201
    except Exception as e:
        print(f"Create promotion error: {str(e)}")
        return jsonify({"message": f"创建活动失败: {str(e)}"}), 500

@app.route('/api/promotions/<int:promo_id>', methods=['PUT'])
def update_promotion(promo_id):
    try:
        data = request.get_json(silent=True) or {}
        err, payload = _validate_promotion_payload(data)
        if err:
            return jsonify({"message": err}), 400

        conn = get_db_connection()
        existing = conn.execute('SELECT id FROM promotions WHERE id = ?', (promo_id,)).fetchone()
        if not existing:
            conn.close()
            return jsonify({"message": "活动不存在"}), 404

        now = get_malaysia_time()
        conn.execute('''
            UPDATE promotions
            SET name=?, type=?, product_ids=?, config=?, gift_product_id=?,
                start_time=?, end_time=?, updated_at=?
            WHERE id=?
        ''', (
            payload['name'],
            payload['type'],
            json.dumps(payload['product_ids']),
            json.dumps(payload['config']),
            payload['gift_product_id'],
            payload['start_time'],
            payload['end_time'],
            now,
            promo_id,
        ))
        conn.commit()
        conn.close()
        return jsonify({"message": "活动更新成功"}), 200
    except Exception as e:
        print(f"Update promotion error: {str(e)}")
        return jsonify({"message": f"更新活动失败: {str(e)}"}), 500


# -----------------------------
# Customer statement API (Task 4)
# -----------------------------
```

- [ ] **Step 2: Start the app**

```powershell
python app.py
```

- [ ] **Step 3: Verify create returns 201 with an id**

```powershell
$body = @{
    name = "测试活动 A"
    type = "tiered_price"
    product_ids = @(1, 2)
    config = @{ tiers = @(@{ qty = 2; price = 50 }, @{ qty = 4; price = 90 }); mix_match = $true }
    start_time = $null
    end_time = $null
} | ConvertTo-Json -Depth 5

Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions' -Method Post -ContentType 'application/json' -Body $body
```

Expected output (with whatever id was assigned):

```
message       id
-------       --
活动创建成功    1
```

- [ ] **Step 4: Verify validation rejects empty product_ids**

```powershell
$bad = @{ name = "x"; type = "tiered_price"; product_ids = @(); config = @{ tiers = @(@{qty=1;price=1}) } } | ConvertTo-Json -Depth 5
try { Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions' -Method Post -ContentType 'application/json' -Body $bad } catch { $_.ErrorDetails.Message }
```

Expected: a JSON message containing `请至少选择一个适用商品`.

- [ ] **Step 5: Verify update advances updated_at**

Read the current `updated_at`, then update, then re-read:

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions/1' -Method Get | Select-Object updated_at
Start-Sleep -Seconds 1
$body = @{ name = "测试活动 A (改)"; type = "tiered_price"; product_ids = @(1); config = @{ tiers = @(@{qty=3;price=70}) } } | ConvertTo-Json -Depth 5
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions/1' -Method Put -ContentType 'application/json' -Body $body
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions/1' -Method Get | Select-Object name, updated_at
```

Expected: the second `updated_at` is later than the first, and `name` reads `测试活动 A (改)`.

Stop the app before the next task.

---

## Task 4: Backend — toggle + delete endpoints

**Files:**
- Modify: `app.py` (append after `update_promotion`, before the `Customer statement API` block)

- [ ] **Step 1: Insert toggle_promotion + delete_promotion**

Find:

```python
        conn.commit()
        conn.close()
        return jsonify({"message": "活动更新成功"}), 200
    except Exception as e:
        print(f"Update promotion error: {str(e)}")
        return jsonify({"message": f"更新活动失败: {str(e)}"}), 500


# -----------------------------
# Customer statement API (Task 4)
# -----------------------------
```

Insert between `update_promotion`'s `except` block and the `# -----------------------------` line:

```python
        conn.commit()
        conn.close()
        return jsonify({"message": "活动更新成功"}), 200
    except Exception as e:
        print(f"Update promotion error: {str(e)}")
        return jsonify({"message": f"更新活动失败: {str(e)}"}), 500

@app.route('/api/promotions/<int:promo_id>/toggle', methods=['POST'])
def toggle_promotion(promo_id):
    try:
        conn = get_db_connection()
        row = conn.execute('SELECT is_active FROM promotions WHERE id = ?', (promo_id,)).fetchone()
        if not row:
            conn.close()
            return jsonify({"message": "活动不存在"}), 404
        new_status = 0 if row['is_active'] else 1
        now = get_malaysia_time()
        conn.execute('UPDATE promotions SET is_active = ?, updated_at = ? WHERE id = ?',
                     (new_status, now, promo_id))
        conn.commit()
        conn.close()
        return jsonify({"message": "状态已更新", "is_active": bool(new_status)}), 200
    except Exception as e:
        print(f"Toggle promotion error: {str(e)}")
        return jsonify({"message": f"切换状态失败: {str(e)}"}), 500

@app.route('/api/promotions/<int:promo_id>', methods=['DELETE'])
def delete_promotion(promo_id):
    try:
        conn = get_db_connection()
        existing = conn.execute('SELECT id FROM promotions WHERE id = ?', (promo_id,)).fetchone()
        if not existing:
            conn.close()
            return jsonify({"message": "活动不存在"}), 404
        conn.execute('DELETE FROM promotions WHERE id = ?', (promo_id,))
        conn.commit()
        conn.close()
        return jsonify({"message": "活动删除成功"}), 200
    except Exception as e:
        print(f"Delete promotion error: {str(e)}")
        return jsonify({"message": f"删除活动失败: {str(e)}"}), 500


# -----------------------------
# Customer statement API (Task 4)
# -----------------------------
```

- [ ] **Step 2: Start the app**

```powershell
python app.py
```

- [ ] **Step 3: Verify toggle flips and re-flips is_active**

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions/1/toggle' -Method Post
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions/1' -Method Get | Select-Object is_active
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions/1/toggle' -Method Post
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions/1' -Method Get | Select-Object is_active
```

Expected: first GET shows `is_active : False`; second GET shows `is_active : True`.

- [ ] **Step 4: Verify delete removes the row**

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions/1' -Method Delete
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions' -Method Get
```

Expected: the delete returns `message : 活动删除成功`; the list GET returns empty (or no row with id=1).

Stop the app before moving on.

---

## Task 5: Frontend — HTML shell (header, list card, modal markup)

**Files:**
- Modify: `templates/package.html` (replace the inner `<main>` content; keep `<head>`, sidebar/header components, and the auth-redirect IIFE)

- [ ] **Step 1: Replace package.html with the full shell**

Open `templates/package.html`. Replace the entire file contents with the following. This task only adds the markup and styling — JS is added in later tasks.

```html
<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>B2B系统 - 营销中心</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
    <script src="https://cdn.tailwindcss.com"></script>
    <script>
        tailwind.config = {
            theme: {
                extend: {
                    fontFamily: { sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'BlinkMacSystemFont', 'Segoe UI', 'Roboto', 'Helvetica Neue', 'Arial', 'sans-serif'] },
                    colors: {
                        primary: '#1a2a6c',
                        slate: { 50:'#f8fafc',100:'#f1f5f9',200:'#e2e8f0',300:'#cbd5e1',400:'#94a3b8',500:'#64748b',600:'#475569',700:'#334155',800:'#1e293b',900:'#0f172a' }
                    }
                }
            }
        }
    </script>
    <script type="module" src="https://cdn.jsdelivr.net/npm/@hotwired/turbo@8.0.4/dist/turbo.es2017-esm.js"></script>
    <script src="/static/js/components.js"></script>
    <style>
        /* Toggle switch (used in the promotion list row) */
        .switch { position: relative; display: inline-block; width: 40px; height: 22px; }
        .switch input { opacity: 0; width: 0; height: 0; }
        .slider-bg { position: absolute; cursor: pointer; inset: 0; background: #cbd5e1; border-radius: 22px; transition: .25s; }
        .slider-bg::before { content: ""; position: absolute; height: 18px; width: 18px; left: 2px; top: 2px; background: #fff; border-radius: 50%; transition: .25s; box-shadow: 0 1px 2px rgba(0,0,0,.15); }
        .switch input:checked + .slider-bg { background: #16a34a; }
        .switch input:checked + .slider-bg::before { transform: translateX(18px); }
    </style>
</head>
<body class="font-sans bg-slate-50 text-slate-800 antialiased h-screen overflow-hidden">

    <div class="flex h-full">
        <b2b-sidebar></b2b-sidebar>

        <div class="flex-1 flex flex-col overflow-hidden">
            <b2b-header title="营销中心"></b2b-header>

            <main class="flex-1 overflow-y-auto p-6 bg-slate-50">
                <div class="max-w-7xl mx-auto">

                    <!-- A. Header bar -->
                    <section class="mb-6 flex flex-col gap-4 xl:flex-row xl:items-center xl:justify-between">
                        <div>
                            <h2 class="text-2xl font-bold text-slate-800">营销中心</h2>
                            <p class="mt-1 text-sm text-slate-500">管理全渠道优惠活动</p>
                        </div>
                        <div class="flex flex-wrap items-center gap-3">
                            <div class="relative">
                                <svg class="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-4.35-4.35M11 18a7 7 0 100-14 7 7 0 000 14z"></path></svg>
                                <input id="promoSearch" type="text" placeholder="搜索活动名称..." class="w-64 rounded-xl border border-slate-200 bg-white py-2.5 pl-9 pr-3 text-sm text-slate-700 shadow-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-100">
                            </div>
                            <select id="promoTypeFilter" class="rounded-xl border border-slate-200 bg-white py-2.5 px-3 text-sm text-slate-700 shadow-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-100">
                                <option value="">全部类型</option>
                                <option value="tiered_price">多件组合价</option>
                                <option value="buy_gift">买赠活动</option>
                            </select>
                            <button id="newPromoBtn" class="inline-flex items-center rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-medium text-white shadow-lg shadow-blue-600/20 transition-all hover:bg-blue-700">
                                <svg class="w-4 h-4 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"></path></svg>
                                新增活动
                            </button>
                        </div>
                    </section>

                    <!-- B. List card -->
                    <section class="rounded-2xl border border-slate-200 bg-white shadow-sm overflow-hidden">
                        <div class="overflow-x-auto">
                            <table class="min-w-full text-sm">
                                <thead class="bg-slate-50 text-slate-500 text-xs uppercase">
                                    <tr>
                                        <th class="px-5 py-3 text-left">活动名称</th>
                                        <th class="px-5 py-3 text-left">类型</th>
                                        <th class="px-5 py-3 text-left">适用商品</th>
                                        <th class="px-5 py-3 text-left">规则摘要</th>
                                        <th class="px-5 py-3 text-left">有效时间</th>
                                        <th class="px-5 py-3 text-center">状态</th>
                                        <th class="px-5 py-3 text-right">操作</th>
                                    </tr>
                                </thead>
                                <tbody id="promoTableBody" class="divide-y divide-slate-100"></tbody>
                            </table>
                        </div>
                        <!-- Pagination + count footer -->
                        <div id="promoPagination" class="hidden flex flex-col sm:flex-row items-center justify-between gap-3 border-t border-slate-100 px-5 py-3 bg-slate-50">
                            <div class="text-xs text-slate-500">
                                第 <span id="promoPageCurrent" class="font-semibold text-slate-700">1</span> / <span id="promoPageTotal">1</span> 页 (共 <span id="promoTotalItems">0</span> 个活动)
                            </div>
                            <div class="flex gap-2">
                                <button id="promoPrevBtn" class="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed">上一页</button>
                                <button id="promoNextBtn" class="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed">下一页</button>
                            </div>
                        </div>
                    </section>
                </div>
            </main>
        </div>
    </div>

    <!-- C. Promotion create/edit modal -->
    <div id="promoModal" class="fixed inset-0 z-40 hidden items-center justify-center bg-slate-900/50 backdrop-blur-sm p-4">
        <div class="bg-white w-full max-w-5xl max-h-[90vh] rounded-2xl shadow-2xl flex flex-col">
            <div class="flex items-center justify-between px-6 py-4 border-b border-slate-200">
                <h3 id="promoModalTitle" class="text-lg font-semibold text-slate-800">新建优惠活动</h3>
                <button id="promoModalClose" class="text-slate-400 hover:text-slate-700 transition-colors"><svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path></svg></button>
            </div>

            <div class="flex-1 overflow-y-auto px-6 py-5 space-y-6">
                <!-- Basic info -->
                <div class="grid grid-cols-1 lg:grid-cols-2 gap-5">
                    <div>
                        <label class="flex items-center justify-between text-sm font-medium text-slate-700 mb-1.5">
                            <span>活动名称</span>
                            <button id="autoGenNameBtn" type="button" class="text-xs text-blue-600 hover:underline">✨ 自动生成</button>
                        </label>
                        <input id="promoName" type="text" placeholder="例如:啤酒中大保" class="w-full rounded-xl border border-slate-200 bg-white py-2.5 px-3 text-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-100">
                    </div>
                    <div>
                        <label class="block text-sm font-medium text-slate-700 mb-1.5">生效时间 <span class="text-xs text-slate-400 font-normal">(空 = 永久有效)</span></label>
                        <div class="flex items-center gap-2">
                            <input id="promoStart" type="datetime-local" class="flex-1 rounded-xl border border-slate-200 bg-white py-2.5 px-3 text-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-100">
                            <span class="text-slate-400">至</span>
                            <input id="promoEnd" type="datetime-local" class="flex-1 rounded-xl border border-slate-200 bg-white py-2.5 px-3 text-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-100">
                        </div>
                    </div>
                </div>

                <!-- Two-column: rules + products -->
                <div class="grid grid-cols-1 lg:grid-cols-2 gap-5">
                    <!-- Promotion rules -->
                    <div class="rounded-xl border border-slate-200 bg-slate-50/50 p-5">
                        <h4 class="text-sm font-semibold text-slate-700 mb-3">优惠规则</h4>
                        <div class="grid grid-cols-2 gap-3 mb-4">
                            <label class="cursor-pointer rounded-xl border-2 border-slate-200 bg-white p-3 hover:border-blue-300 has-[input:checked]:border-blue-500 has-[input:checked]:bg-blue-50">
                                <input type="radio" name="promoType" value="tiered_price" class="sr-only" checked>
                                <div class="text-sm font-semibold text-slate-800">多件组合价</div>
                                <div class="text-xs text-slate-500 mt-0.5">买 X 件 = RM Y</div>
                            </label>
                            <label class="cursor-pointer rounded-xl border-2 border-slate-200 bg-white p-3 hover:border-blue-300 has-[input:checked]:border-blue-500 has-[input:checked]:bg-blue-50">
                                <input type="radio" name="promoType" value="buy_gift" class="sr-only">
                                <div class="text-sm font-semibold text-slate-800">买赠活动</div>
                                <div class="text-xs text-slate-500 mt-0.5">买 X 件送 Y 件</div>
                            </label>
                        </div>

                        <!-- Tiered-price config -->
                        <div id="tieredConfig">
                            <div class="text-xs font-medium text-slate-500 mb-2">阶梯规则</div>
                            <div id="tieredTierList" class="space-y-2"></div>
                            <button type="button" id="addTieredTierBtn" class="mt-3 w-full rounded-xl border border-dashed border-slate-300 text-slate-500 py-2 text-sm hover:border-blue-400 hover:text-blue-600">+ 添加阶梯</button>
                            <label class="mt-4 flex items-start gap-2 cursor-pointer">
                                <input id="tieredMixMatch" type="checkbox" class="mt-0.5 rounded text-blue-600 focus:ring-blue-500">
                                <span class="text-sm text-slate-700">允许跨商品凑单 <span class="text-xs text-slate-500 block">勾选后,任意商品组合达到总数即可享受组合价</span></span>
                            </label>
                        </div>

                        <!-- Buy-gift config -->
                        <div id="giftConfig" class="hidden">
                            <div class="text-xs font-medium text-slate-500 mb-2">阶梯规则</div>
                            <div id="giftTierList" class="space-y-2"></div>
                            <button type="button" id="addGiftTierBtn" class="mt-3 w-full rounded-xl border border-dashed border-slate-300 text-slate-500 py-2 text-sm hover:border-blue-400 hover:text-blue-600">+ 添加阶梯</button>
                            <label class="mt-4 flex items-start gap-2 cursor-pointer">
                                <input id="giftMixMatch" type="checkbox" class="mt-0.5 rounded text-blue-600 focus:ring-blue-500">
                                <span class="text-sm text-slate-700">允许跨商品凑单 <span class="text-xs text-slate-500 block">勾选后,任意商品组合达到总数即可享受买赠</span></span>
                            </label>
                            <div class="mt-4 pt-4 border-t border-slate-200">
                                <div class="text-xs font-medium text-slate-500 mb-2">赠品设置</div>
                                <div class="flex gap-4 mb-3">
                                    <label class="flex items-center gap-1.5 text-sm cursor-pointer"><input type="radio" name="giftType" value="same" class="text-blue-600" checked> 同款商品</label>
                                    <label class="flex items-center gap-1.5 text-sm cursor-pointer"><input type="radio" name="giftType" value="specific" class="text-blue-600"> 指定商品</label>
                                </div>
                                <div id="giftProductWrap" class="hidden">
                                    <button type="button" id="pickGiftBtn" class="w-full rounded-xl border border-dashed border-slate-300 text-slate-500 py-2 text-sm hover:border-blue-400 hover:text-blue-600">+ 选择指定赠品</button>
                                    <div id="giftProductChip" class="mt-2"></div>
                                </div>
                            </div>
                        </div>
                    </div>

                    <!-- Applicable products -->
                    <div class="rounded-xl border border-slate-200 bg-slate-50/50 p-5 flex flex-col">
                        <h4 class="text-sm font-semibold text-slate-700 mb-3">适用商品</h4>
                        <button type="button" id="pickProductsBtn" class="w-full rounded-xl border border-dashed border-slate-300 text-slate-500 py-3 text-sm hover:border-blue-400 hover:text-blue-600">+ 选择商品 (支持多选)</button>
                        <div id="selectedProductsChips" class="mt-3 flex-1 max-h-96 overflow-y-auto flex flex-wrap gap-2 content-start"></div>
                    </div>
                </div>
            </div>

            <div class="flex items-center justify-end gap-3 px-6 py-4 border-t border-slate-200 bg-slate-50/50">
                <button id="promoCancelBtn" class="rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100">取消</button>
                <button id="promoSaveBtn" class="rounded-xl bg-blue-600 px-5 py-2 text-sm font-medium text-white hover:bg-blue-700 shadow-sm">保存活动</button>
            </div>
        </div>
    </div>

    <!-- D. Product picker modal (modal-over-modal) -->
    <div id="pickerModal" class="fixed inset-0 z-50 hidden items-center justify-center bg-slate-900/60 backdrop-blur-sm p-4">
        <div class="bg-white w-full max-w-3xl max-h-[85vh] rounded-2xl shadow-2xl flex flex-col">
            <div class="flex items-center justify-between px-6 py-4 border-b border-slate-200">
                <h3 id="pickerTitle" class="text-base font-semibold text-slate-800">选择商品</h3>
                <button id="pickerCloseBtn" class="text-slate-400 hover:text-slate-700"><svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path></svg></button>
            </div>
            <div class="px-6 py-4 border-b border-slate-100">
                <input id="pickerSearch" type="text" placeholder="搜索商品名称 / SKU / 条码..." class="w-full rounded-xl border border-slate-200 bg-white py-2.5 px-3 text-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-100">
            </div>
            <div class="flex-1 overflow-y-auto">
                <table class="min-w-full text-sm">
                    <thead class="bg-slate-50 text-slate-500 text-xs uppercase">
                        <tr>
                            <th class="px-4 py-2 w-10"><input id="pickerSelectAll" type="checkbox" class="rounded text-blue-600"></th>
                            <th class="px-4 py-2 text-left">商品</th>
                            <th class="px-4 py-2 text-left">SKU</th>
                            <th class="px-4 py-2 text-right">价格</th>
                        </tr>
                    </thead>
                    <tbody id="pickerTableBody" class="divide-y divide-slate-100"></tbody>
                </table>
            </div>
            <div class="flex items-center justify-between gap-3 px-6 py-3 border-t border-slate-200 bg-slate-50/50 text-xs text-slate-500">
                <div>
                    第 <span id="pickerPageCur">1</span>/<span id="pickerPageTotal">1</span> 页 · 已选 <span id="pickerSelectedCount" class="font-semibold text-blue-600">0</span>
                </div>
                <div class="flex gap-2">
                    <button id="pickerPrevBtn" class="rounded-lg border border-slate-200 bg-white px-3 py-1.5 hover:bg-slate-100 disabled:opacity-40">上一页</button>
                    <button id="pickerNextBtn" class="rounded-lg border border-slate-200 bg-white px-3 py-1.5 hover:bg-slate-100 disabled:opacity-40">下一页</button>
                    <button id="pickerConfirmBtn" class="rounded-lg bg-blue-600 px-4 py-1.5 text-white hover:bg-blue-700">确认选择</button>
                </div>
            </div>
        </div>
    </div>

    <script>
        // === Task 5: shell only — JS added in later tasks. ===
        (() => {
            if (!(localStorage.getItem('admin_isLoggedIn') || sessionStorage.getItem('admin_isLoggedIn'))) {
                window.location.href = '/login.html';
            }
        })();
    </script>
</body>
</html>
```

- [ ] **Step 2: Start the app and load the page**

```powershell
python app.py
```

In a browser, navigate to `http://127.0.0.1:5000/package.html`. (Log in first at `http://127.0.0.1:5000/login.html` with `xiaofei` / `123456` if you have not.)

- [ ] **Step 3: Visual verification**

Confirm visually:
- The sidebar shows `营销中心` highlighted.
- The header reads `营销中心` and `管理全渠道优惠活动`.
- A search box, a type dropdown, and a blue `新增活动` button appear in the header row.
- A white card with a table header (`活动名称 / 类型 / 适用商品 / 规则摘要 / 有效时间 / 状态 / 操作`) appears below.
- The table body is empty.
- The pagination footer is hidden.
- The modal and picker do **not** appear (they are `hidden`).
- DevTools Console: **no JS errors**.

Stop the app before moving on.

---

## Task 6: Frontend — list rendering + client pagination

**Files:**
- Modify: `templates/package.html` (replace the trailing `<script>` block with the rendering logic)

- [ ] **Step 1: Replace the placeholder `<script>` block**

Find the existing block at the bottom of `templates/package.html`:

```html
    <script>
        // === Task 5: shell only — JS added in later tasks. ===
        (() => {
            if (!(localStorage.getItem('admin_isLoggedIn') || sessionStorage.getItem('admin_isLoggedIn'))) {
                window.location.href = '/login.html';
            }
        })();
    </script>
```

Replace it with:

```html
    <script>
        (() => {
            if (!(localStorage.getItem('admin_isLoggedIn') || sessionStorage.getItem('admin_isLoggedIn'))) {
                window.location.href = '/login.html';
            }
        })();

        // ============================
        // State
        // ============================
        const state = {
            promos: [],       // full list from server
            page: 1,
            perPage: 10,
            searchTerm: '',
            typeFilter: ''
        };

        // ============================
        // Rendering
        // ============================
        function escapeHtml(s) {
            return String(s == null ? '' : s).replace(/[&<>"']/g, ch => (
                { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
            ));
        }

        function fmtTiers(p) {
            const tiers = (p.config && p.config.tiers) || [];
            const parts = tiers.map(t => p.type === 'tiered_price'
                ? `买 <strong>${t.qty}</strong> = RM <strong>${t.price}</strong>`
                : `买 <strong>${t.buy_qty}</strong> 送 <strong>${t.gift_qty}</strong>`);
            let html = parts.join('<br>') || '-';
            if (p.config && p.config.mix_match) {
                html += '<div class="mt-1"><span class="inline-flex items-center rounded-full bg-purple-50 text-purple-700 px-2 py-0.5 text-xs">Mix &amp; Match</span></div>';
            }
            return html;
        }

        function fmtProducts(p) {
            const list = p.products || [];
            if (list.length === 0) return '<span class="text-slate-400 italic">未指定</span>';
            const visible = list.slice(0, 2).map(x => `<div class="truncate">${escapeHtml(x.name)}</div>`).join('');
            const overflow = list.length > 2 ? `<div class="text-xs text-slate-500">+${list.length - 2} 更多</div>` : '';
            return visible + overflow;
        }

        function fmtTime(p) {
            if (!p.start_time && !p.end_time) {
                return '<span class="inline-flex items-center rounded-full bg-slate-100 text-slate-600 px-2 py-0.5 text-xs">永久有效</span>';
            }
            const start = p.start_time ? p.start_time.slice(0, 16) : '立即开始';
            const end = p.end_time ? p.end_time.slice(0, 16) : '永久';
            return `<div class="text-xs text-slate-600"><div>起 ${escapeHtml(start)}</div><div>止 ${escapeHtml(end)}</div></div>`;
        }

        function fmtStatus(p) {
            if (p.is_expired) {
                return '<span class="inline-flex items-center rounded-full bg-red-50 text-red-700 px-2 py-0.5 text-xs">已过期</span>';
            }
            const checked = p.is_active ? 'checked' : '';
            return `<label class="switch" title="点击切换状态"><input type="checkbox" data-toggle="${p.id}" ${checked}><span class="slider-bg"></span></label>`;
        }

        function fmtType(p) {
            return p.type === 'tiered_price'
                ? '<span class="inline-flex items-center rounded-full bg-blue-50 text-blue-700 px-2 py-0.5 text-xs">多件组合价</span>'
                : '<span class="inline-flex items-center rounded-full bg-emerald-50 text-emerald-700 px-2 py-0.5 text-xs">买赠</span>';
        }

        function fmtActions(p) {
            return `
                <div class="flex justify-end gap-1.5">
                    <button data-edit="${p.id}" title="编辑" class="text-slate-500 hover:text-blue-600 p-1.5 rounded hover:bg-slate-100">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z"></path></svg>
                    </button>
                    <button data-delete="${p.id}" title="删除" class="text-slate-500 hover:text-red-600 p-1.5 rounded hover:bg-slate-100">
                        <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6M1 7h22M9 7V4a1 1 0 011-1h4a1 1 0 011 1v3"></path></svg>
                    </button>
                </div>`;
        }

        function getFilteredPromos() {
            return state.promos.filter(p => {
                if (state.typeFilter && p.type !== state.typeFilter) return false;
                if (state.searchTerm) {
                    const q = state.searchTerm.toLowerCase();
                    if (!p.name.toLowerCase().includes(q)) return false;
                }
                return true;
            });
        }

        function renderTable() {
            const filtered = getFilteredPromos();
            const total = filtered.length;
            const totalPages = Math.max(1, Math.ceil(total / state.perPage));
            if (state.page > totalPages) state.page = totalPages;
            const start = (state.page - 1) * state.perPage;
            const slice = filtered.slice(start, start + state.perPage);

            const tbody = document.getElementById('promoTableBody');
            if (slice.length === 0) {
                tbody.innerHTML = `<tr><td colspan="7" class="px-5 py-12 text-center text-slate-400 text-sm">暂无活动</td></tr>`;
            } else {
                tbody.innerHTML = slice.map(p => `
                    <tr class="hover:bg-slate-50">
                        <td class="px-5 py-3"><div class="font-medium text-slate-800">${escapeHtml(p.name)}</div><div class="text-xs text-slate-400">创建于 ${escapeHtml(p.created_at || '-')}</div></td>
                        <td class="px-5 py-3">${fmtType(p)}</td>
                        <td class="px-5 py-3 max-w-xs">${fmtProducts(p)}</td>
                        <td class="px-5 py-3">${fmtTiers(p)}</td>
                        <td class="px-5 py-3">${fmtTime(p)}</td>
                        <td class="px-5 py-3 text-center">${fmtStatus(p)}</td>
                        <td class="px-5 py-3">${fmtActions(p)}</td>
                    </tr>
                `).join('');
            }

            // Pagination footer
            const pag = document.getElementById('promoPagination');
            if (total === 0) {
                pag.classList.add('hidden'); pag.classList.remove('flex');
            } else {
                pag.classList.remove('hidden'); pag.classList.add('flex');
                document.getElementById('promoPageCurrent').textContent = state.page;
                document.getElementById('promoPageTotal').textContent = totalPages;
                document.getElementById('promoTotalItems').textContent = total;
                document.getElementById('promoPrevBtn').disabled = state.page <= 1;
                document.getElementById('promoNextBtn').disabled = state.page >= totalPages;
            }
        }

        // ============================
        // Loading
        // ============================
        async function loadPromos() {
            try {
                const res = await fetch('/api/promotions');
                if (!res.ok) throw new Error('HTTP ' + res.status);
                state.promos = await res.json();
                renderTable();
            } catch (e) {
                console.error('Load promotions failed', e);
                if (window.Toast) Toast.error('加载活动列表失败');
            }
        }

        // ============================
        // Wire up controls
        // ============================
        document.getElementById('promoPrevBtn').addEventListener('click', () => { state.page--; renderTable(); });
        document.getElementById('promoNextBtn').addEventListener('click', () => { state.page++; renderTable(); });

        document.addEventListener('DOMContentLoaded', loadPromos);
    </script>
```

- [ ] **Step 2: Seed two promotion rows for visual testing**

Start the app, then in another shell:

```powershell
python app.py  # leave running
```

In another PowerShell window:

```powershell
$a = @{ name="夏季啤酒套餐"; type="tiered_price"; product_ids=@(1,2); config=@{tiers=@(@{qty=2;price=50},@{qty=4;price=90}); mix_match=$true} } | ConvertTo-Json -Depth 5
$b = @{ name="买三送一红酒"; type="buy_gift"; product_ids=@(1); config=@{tiers=@(@{buy_qty=3;gift_qty=1}); mix_match=$false} } | ConvertTo-Json -Depth 5
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions' -Method Post -ContentType 'application/json' -Body $a
Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/promotions' -Method Post -ContentType 'application/json' -Body $b
```

Reload `http://127.0.0.1:5000/package.html` in the browser.

- [ ] **Step 3: Visual verification**

Confirm:
- Two rows appear in the table, newest-first (`买三送一红酒` should be above `夏季啤酒套餐`).
- The type badges show `多件组合价` (blue) and `买赠` (green) correctly.
- Rule summaries render as `买 2 = RM 50` / `买 4 = RM 90` (with `Mix & Match` chip), and `买 3 送 1`.
- The product column shows product names (whatever names exist for IDs 1 and 2 in your DB).
- "有效时间" shows the `永久有效` gray chip for both.
- Toggle switch in the 状态 column appears in green/on state.
- Pagination footer reads `第 1 / 1 页 (共 2 个活动)`, both buttons disabled.
- Console has no errors.

Stop the app before moving on.

---

## Task 7: Frontend — search, type filter, toggle, delete

**Files:**
- Modify: `templates/package.html` (append handlers at the end of the `<script>` block, just before `</script>`)

- [ ] **Step 1: Append controls + row-action handlers**

Open `templates/package.html`. Find the closing line of the script block (the last `document.addEventListener('DOMContentLoaded', loadPromos);` line). Insert these handlers just before it:

```javascript
        // ============================
        // Search + filter
        // ============================
        let searchDebounceTimer = null;
        document.getElementById('promoSearch').addEventListener('input', (e) => {
            clearTimeout(searchDebounceTimer);
            const v = e.target.value;
            searchDebounceTimer = setTimeout(() => {
                state.searchTerm = v.trim();
                state.page = 1;
                renderTable();
            }, 300);
        });
        document.getElementById('promoTypeFilter').addEventListener('change', (e) => {
            state.typeFilter = e.target.value;
            state.page = 1;
            renderTable();
        });

        // ============================
        // Toggle + delete (event delegation on tbody)
        // ============================
        document.getElementById('promoTableBody').addEventListener('click', async (e) => {
            const editBtn = e.target.closest('[data-edit]');
            const delBtn = e.target.closest('[data-delete]');
            if (editBtn) {
                const id = Number(editBtn.dataset.edit);
                if (typeof openPromoModal === 'function') openPromoModal(id);
                else console.log('Edit modal not yet implemented; promo id=', id);
                return;
            }
            if (delBtn) {
                const id = Number(delBtn.dataset.delete);
                const confirmed = await window.CustomConfirm.show('删除活动', '确认要删除此活动吗?此操作无法撤销。', '确认删除', 'danger');
                if (!confirmed) return;
                try {
                    const res = await fetch(`/api/promotions/${id}`, { method: 'DELETE' });
                    if (!res.ok) throw new Error('HTTP ' + res.status);
                    Toast.success('活动已删除');
                    await loadPromos();
                } catch (err) {
                    console.error(err);
                    Toast.error('删除失败');
                }
            }
        });

        document.getElementById('promoTableBody').addEventListener('change', async (e) => {
            const tgl = e.target.closest('[data-toggle]');
            if (!tgl) return;
            const id = Number(tgl.dataset.toggle);
            const wantOn = tgl.checked;
            try {
                const res = await fetch(`/api/promotions/${id}/toggle`, { method: 'POST' });
                if (!res.ok) throw new Error('HTTP ' + res.status);
                Toast.success(wantOn ? '已上架' : '已下架');
                await loadPromos();
            } catch (err) {
                console.error(err);
                Toast.error('操作失败');
                tgl.checked = !wantOn;
            }
        });
```

- [ ] **Step 2: Start the app and reload the page**

```powershell
python app.py
```

Reload `http://127.0.0.1:5000/package.html`.

- [ ] **Step 3: Verify search**

Type `啤酒` into the search box. Expected: only the `夏季啤酒套餐` row remains, after the 300ms debounce. Clear the search; both rows reappear.

- [ ] **Step 4: Verify type filter**

Pick `买赠活动` from the dropdown. Expected: only the `买三送一红酒` row shows. Switch back to `全部类型`; both reappear.

- [ ] **Step 5: Verify toggle**

Click a toggle switch. Expected: a green Toast `已下架` flashes; reloading the page shows the toggle stayed off. Click again — Toast reads `已上架` and the row's status persists.

- [ ] **Step 6: Verify delete with CustomConfirm**

Click the trash icon on one row. A confirmation modal appears with the title `删除活动` and a red `确认删除` button. Click cancel → row stays. Click delete again, then `确认删除` → row disappears, Toast `活动已删除`.

Stop the app. (You should have one promotion left from the seed.)

---

## Task 8: Frontend — promotion modal (create flow)

**Files:**
- Modify: `templates/package.html` (append modal logic at the end of the `<script>` block)

- [ ] **Step 1: Append modal open/close + tier rows + type-radio + gift-type-radio + save**

Open `templates/package.html`. Append these functions to the script block, just before `</script>`:

```javascript
        // ============================
        // Promotion modal — state
        // ============================
        const modalState = {
            mode: 'create',           // 'create' | 'edit'
            editingId: null,
            selectedProducts: [],     // [{id, name, image_url, ...}]
            selectedGiftProduct: null
        };

        function openPromoModal(id = null) {
            modalState.mode = id ? 'edit' : 'create';
            modalState.editingId = id;
            document.getElementById('promoModalTitle').textContent = id ? '编辑优惠活动' : '新建优惠活动';

            // Reset form
            document.getElementById('promoName').value = '';
            document.getElementById('promoStart').value = '';
            document.getElementById('promoEnd').value = '';
            document.querySelector('input[name="promoType"][value="tiered_price"]').checked = true;
            document.getElementById('tieredMixMatch').checked = false;
            document.getElementById('giftMixMatch').checked = false;
            document.querySelector('input[name="giftType"][value="same"]').checked = true;
            document.getElementById('tieredTierList').innerHTML = '';
            document.getElementById('giftTierList').innerHTML = '';
            modalState.selectedProducts = [];
            modalState.selectedGiftProduct = null;
            renderSelectedProductsChips();
            renderGiftProductChip();
            toggleConfigSections();
            toggleGiftProductWrap();

            // Seed one tier so the form is usable immediately
            addTieredTierRow();
            addGiftTierRow();

            const modal = document.getElementById('promoModal');
            modal.classList.remove('hidden');
            modal.classList.add('flex');

            if (id) prefillFromServer(id);   // implemented in Task 9
        }

        function closePromoModal() {
            const modal = document.getElementById('promoModal');
            modal.classList.add('hidden');
            modal.classList.remove('flex');
        }

        document.getElementById('newPromoBtn').addEventListener('click', () => openPromoModal());
        document.getElementById('promoModalClose').addEventListener('click', closePromoModal);
        document.getElementById('promoCancelBtn').addEventListener('click', closePromoModal);

        // ============================
        // Type-radio shows/hides tiered vs gift config
        // ============================
        document.querySelectorAll('input[name="promoType"]').forEach(r => r.addEventListener('change', toggleConfigSections));
        function toggleConfigSections() {
            const t = document.querySelector('input[name="promoType"]:checked').value;
            document.getElementById('tieredConfig').classList.toggle('hidden', t !== 'tiered_price');
            document.getElementById('giftConfig').classList.toggle('hidden', t !== 'buy_gift');
        }

        // ============================
        // Gift-type radio shows/hides specific picker
        // ============================
        document.querySelectorAll('input[name="giftType"]').forEach(r => r.addEventListener('change', toggleGiftProductWrap));
        function toggleGiftProductWrap() {
            const t = document.querySelector('input[name="giftType"]:checked').value;
            document.getElementById('giftProductWrap').classList.toggle('hidden', t !== 'specific');
            if (t !== 'specific') {
                modalState.selectedGiftProduct = null;
                renderGiftProductChip();
            }
        }

        // ============================
        // Tier rows (tiered_price)
        // ============================
        function addTieredTierRow(qty = '', price = '') {
            const row = document.createElement('div');
            row.className = 'flex items-center gap-2 bg-white border border-slate-200 rounded-lg px-3 py-2';
            row.innerHTML = `
                <span class="text-xs text-slate-500">买</span>
                <input type="number" min="1" class="tier-qty w-20 rounded border-slate-200 text-sm py-1 px-2" value="${qty}">
                <span class="text-xs text-slate-500">件,总价 RM</span>
                <input type="number" min="0" step="0.01" class="tier-price w-24 rounded border-slate-200 text-sm py-1 px-2" value="${price}">
                <button type="button" class="ml-auto text-slate-400 hover:text-red-600 p-1" title="删除">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6M1 7h22M9 7V4a1 1 0 011-1h4a1 1 0 011 1v3"></path></svg>
                </button>
            `;
            row.querySelector('button').addEventListener('click', () => row.remove());
            document.getElementById('tieredTierList').appendChild(row);
        }
        document.getElementById('addTieredTierBtn').addEventListener('click', () => addTieredTierRow());

        // ============================
        // Tier rows (buy_gift)
        // ============================
        function addGiftTierRow(buyQty = '', giftQty = '') {
            const row = document.createElement('div');
            row.className = 'flex items-center gap-2 bg-white border border-slate-200 rounded-lg px-3 py-2';
            row.innerHTML = `
                <span class="text-xs text-slate-500">买</span>
                <input type="number" min="1" class="tier-buy-qty w-20 rounded border-slate-200 text-sm py-1 px-2" value="${buyQty}">
                <span class="text-xs text-slate-500">件,送</span>
                <input type="number" min="1" class="tier-gift-qty w-20 rounded border-slate-200 text-sm py-1 px-2" value="${giftQty}">
                <span class="text-xs text-slate-500">件</span>
                <button type="button" class="ml-auto text-slate-400 hover:text-red-600 p-1" title="删除">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6M1 7h22M9 7V4a1 1 0 011-1h4a1 1 0 011 1v3"></path></svg>
                </button>
            `;
            row.querySelector('button').addEventListener('click', () => row.remove());
            document.getElementById('giftTierList').appendChild(row);
        }
        document.getElementById('addGiftTierBtn').addEventListener('click', () => addGiftTierRow());

        // ============================
        // Selected products chips
        // ============================
        function renderSelectedProductsChips() {
            const wrap = document.getElementById('selectedProductsChips');
            if (modalState.selectedProducts.length === 0) {
                wrap.innerHTML = '<div class="text-xs text-slate-400 italic">尚未选择商品</div>';
                return;
            }
            wrap.innerHTML = modalState.selectedProducts.map(p => `
                <span class="inline-flex items-center gap-1.5 rounded-full bg-white border border-slate-200 px-3 py-1 text-xs text-slate-700">
                    ${escapeHtml(p.name)} <span class="text-slate-400">#${p.id}</span>
                    <button type="button" data-remove-product="${p.id}" class="text-slate-400 hover:text-red-600">×</button>
                </span>
            `).join('');
        }
        document.getElementById('selectedProductsChips').addEventListener('click', (e) => {
            const btn = e.target.closest('[data-remove-product]');
            if (!btn) return;
            const id = Number(btn.dataset.removeProduct);
            modalState.selectedProducts = modalState.selectedProducts.filter(p => p.id !== id);
            renderSelectedProductsChips();
        });

        // ============================
        // Gift product chip
        // ============================
        function renderGiftProductChip() {
            const wrap = document.getElementById('giftProductChip');
            if (!modalState.selectedGiftProduct) { wrap.innerHTML = ''; return; }
            const p = modalState.selectedGiftProduct;
            wrap.innerHTML = `
                <span class="inline-flex items-center gap-1.5 rounded-full bg-blue-50 border border-blue-200 px-3 py-1 text-xs text-blue-700">
                    🎁 ${escapeHtml(p.name)} <span class="text-blue-400">#${p.id}</span>
                    <button type="button" id="removeGiftBtn" class="text-blue-400 hover:text-red-600">×</button>
                </span>
            `;
            document.getElementById('removeGiftBtn').addEventListener('click', () => {
                modalState.selectedGiftProduct = null;
                renderGiftProductChip();
            });
        }

        // ============================
        // Save
        // ============================
        document.getElementById('promoSaveBtn').addEventListener('click', async () => {
            const name = document.getElementById('promoName').value.trim();
            const type = document.querySelector('input[name="promoType"]:checked').value;
            const startVal = document.getElementById('promoStart').value || null;
            const endVal = document.getElementById('promoEnd').value || null;

            if (!name) return Toast.error('请填写活动名称');
            if (modalState.selectedProducts.length === 0) return Toast.error('请至少选择一个适用商品');

            let config = {};
            let giftProductId = null;
            if (type === 'tiered_price') {
                const tiers = Array.from(document.querySelectorAll('#tieredTierList > div')).map(r => ({
                    qty: parseInt(r.querySelector('.tier-qty').value, 10),
                    price: parseFloat(r.querySelector('.tier-price').value)
                })).filter(t => t.qty > 0 && !isNaN(t.price));
                if (tiers.length === 0) return Toast.error('请至少添加一条阶梯规则');
                config = { tiers, mix_match: document.getElementById('tieredMixMatch').checked };
            } else {
                const tiers = Array.from(document.querySelectorAll('#giftTierList > div')).map(r => ({
                    buy_qty: parseInt(r.querySelector('.tier-buy-qty').value, 10),
                    gift_qty: parseInt(r.querySelector('.tier-gift-qty').value, 10)
                })).filter(t => t.buy_qty > 0 && t.gift_qty > 0);
                if (tiers.length === 0) return Toast.error('请至少添加一条阶梯规则');
                config = { tiers, mix_match: document.getElementById('giftMixMatch').checked };
                const giftMode = document.querySelector('input[name="giftType"]:checked').value;
                if (giftMode === 'specific') {
                    if (!modalState.selectedGiftProduct) return Toast.error('请选择指定赠品');
                    giftProductId = modalState.selectedGiftProduct.id;
                }
            }

            const payload = {
                name,
                type,
                product_ids: modalState.selectedProducts.map(p => p.id),
                config,
                gift_product_id: giftProductId,
                start_time: startVal,
                end_time: endVal
            };

            const url = modalState.editingId ? `/api/promotions/${modalState.editingId}` : '/api/promotions';
            const method = modalState.editingId ? 'PUT' : 'POST';

            const btn = document.getElementById('promoSaveBtn');
            btn.disabled = true;
            try {
                const res = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
                const data = await res.json();
                if (!res.ok) { Toast.error(data.message || '保存失败'); return; }
                Toast.success(modalState.editingId ? '活动更新成功' : '活动创建成功');
                closePromoModal();
                loadPromos();
            } catch (err) {
                console.error(err);
                Toast.error('网络错误');
            } finally {
                btn.disabled = false;
            }
        });

        // Stub for Task 9 (edit prefill) and Task 10 (picker) so create flow can be tested first.
        async function prefillFromServer(id) {
            console.warn('prefillFromServer not yet implemented (Task 9). id=', id);
        }
        document.getElementById('pickProductsBtn').addEventListener('click', () => {
            // Temporary stub — Task 10 replaces this with the real picker.
            const fake = prompt('临时:请输入商品 ID(逗号分隔)以模拟选择(Task 10 实现真实选择器)');
            if (!fake) return;
            const ids = fake.split(',').map(s => parseInt(s.trim(), 10)).filter(n => n > 0);
            modalState.selectedProducts = ids.map(id => ({ id, name: `商品 ${id}` }));
            renderSelectedProductsChips();
        });
        document.getElementById('pickGiftBtn').addEventListener('click', () => {
            const fake = prompt('临时:请输入赠品商品 ID(Task 10 实现真实选择器)');
            if (!fake) return;
            const id = parseInt(fake.trim(), 10);
            if (!id) return;
            modalState.selectedGiftProduct = { id, name: `商品 ${id}` };
            renderGiftProductChip();
        });
```

- [ ] **Step 2: Start the app and reload**

```powershell
python app.py
```

Reload `http://127.0.0.1:5000/package.html`.

- [ ] **Step 3: Verify create flow — tiered_price**

Click `新增活动`. Modal opens with the title `新建优惠活动`, one empty tier row visible. Enter:
- 活动名称: `测试组合价`
- 阶梯规则: `买 [3] 件, 总价 RM [80]`
- Click `+ 添加阶梯`, second row appears.
- ☐ 允许跨商品凑单: check it.
- Applicable products: click `+ 选择商品`, enter `1,2` in the prompt.
- Click `保存活动`.

Expected: Toast `活动创建成功`, modal closes, the list shows the new row with rule summary `买 3 = RM 80` and the `Mix & Match` chip.

- [ ] **Step 4: Verify create flow — buy_gift + specific gift**

Click `新增活动` again. In the modal:
- 活动名称: `买 5 送 1 试饮`
- Click the `买赠活动` radio card → tiered config hides, gift config shows.
- 阶梯规则: `买 [5] 件, 送 [1] 件`
- 赠品设置: click `指定商品` radio → picker button appears.
- Click `+ 选择指定赠品`, enter `3` in the prompt.
- Applicable products: click `+ 选择商品`, enter `1`.
- Click `保存活动`.

Expected: Toast success, new row appears with green `买赠` badge and rule `买 5 送 1`.

- [ ] **Step 5: Verify validation rejects empty tiers**

Click `新增活动`. Type a name, click `+ 添加阶梯` then immediately remove the row using the trash icon (so the list is empty). Click `保存活动`.

Expected: Toast `请至少添加一条阶梯规则`. Modal stays open.

Stop the app.

---

## Task 9: Frontend — promotion modal (edit prefill)

**Files:**
- Modify: `templates/package.html` (replace the `prefillFromServer` stub at the end of the `<script>` block)

- [ ] **Step 1: Replace the stub with the real prefill function**

Find this block at the bottom of the script:

```javascript
        // Stub for Task 9 (edit prefill) and Task 10 (picker) so create flow can be tested first.
        async function prefillFromServer(id) {
            console.warn('prefillFromServer not yet implemented (Task 9). id=', id);
        }
```

Replace with:

```javascript
        async function prefillFromServer(id) {
            try {
                const res = await fetch(`/api/promotions/${id}`);
                if (!res.ok) throw new Error('HTTP ' + res.status);
                const p = await res.json();

                document.getElementById('promoName').value = p.name || '';
                document.getElementById('promoStart').value = p.start_time ? p.start_time.replace(' ', 'T').slice(0, 16) : '';
                document.getElementById('promoEnd').value = p.end_time ? p.end_time.replace(' ', 'T').slice(0, 16) : '';

                document.querySelector(`input[name="promoType"][value="${p.type}"]`).checked = true;
                toggleConfigSections();

                if (p.type === 'tiered_price') {
                    document.getElementById('tieredTierList').innerHTML = '';
                    (p.config.tiers || []).forEach(t => addTieredTierRow(t.qty, t.price));
                    document.getElementById('tieredMixMatch').checked = !!p.config.mix_match;
                } else {
                    document.getElementById('giftTierList').innerHTML = '';
                    (p.config.tiers || []).forEach(t => addGiftTierRow(t.buy_qty, t.gift_qty));
                    document.getElementById('giftMixMatch').checked = !!p.config.mix_match;
                    if (p.gift_product_id) {
                        document.querySelector('input[name="giftType"][value="specific"]').checked = true;
                        modalState.selectedGiftProduct = p.gift_product || { id: p.gift_product_id, name: `商品 ${p.gift_product_id}` };
                    } else {
                        document.querySelector('input[name="giftType"][value="same"]').checked = true;
                        modalState.selectedGiftProduct = null;
                    }
                    toggleGiftProductWrap();
                    renderGiftProductChip();
                }

                modalState.selectedProducts = (p.products || []).map(x => ({ id: x.id, name: x.name }));
                renderSelectedProductsChips();
            } catch (e) {
                console.error('Prefill failed', e);
                Toast.error('加载活动失败');
                closePromoModal();
            }
        }
```

- [ ] **Step 2: Start the app and reload**

```powershell
python app.py
```

Reload `http://127.0.0.1:5000/package.html`.

- [ ] **Step 3: Verify edit prefill — tiered_price**

Click the pencil icon on a `多件组合价` row (e.g. `测试组合价` from Task 8).

Expected:
- Modal opens with title `编辑优惠活动`.
- 活动名称 input is populated.
- Promotion type radio is set to `多件组合价`.
- Tier rows show the existing tiers with qty/price filled in.
- `允许跨商品凑单` checkbox state matches the saved value.
- Chips for previously-selected products appear in the Applicable Products section.

- [ ] **Step 4: Verify edit save**

Change the name (append ` (改)`) and click `保存活动`.

Expected: Toast `活动更新成功`, modal closes, the list shows the new name on that row.

- [ ] **Step 5: Verify edit prefill — buy_gift + specific**

Click the pencil icon on the `买 5 送 1 试饮` row.

Expected: type radio shows `买赠活动`; gift-type radio shows `指定商品`; the gift product chip shows `🎁 商品 3 #3`. Cancel without saving.

Stop the app.

---

## Task 10: Frontend — product picker modal

**Files:**
- Modify: `templates/package.html` (replace the two `prompt()`-based stubs with the real picker logic)

- [ ] **Step 1: Replace the stubs with the picker implementation**

Find this block near the end of the script:

```javascript
        document.getElementById('pickProductsBtn').addEventListener('click', () => {
            // Temporary stub — Task 10 replaces this with the real picker.
            const fake = prompt('临时:请输入商品 ID(逗号分隔)以模拟选择(Task 10 实现真实选择器)');
            if (!fake) return;
            const ids = fake.split(',').map(s => parseInt(s.trim(), 10)).filter(n => n > 0);
            modalState.selectedProducts = ids.map(id => ({ id, name: `商品 ${id}` }));
            renderSelectedProductsChips();
        });
        document.getElementById('pickGiftBtn').addEventListener('click', () => {
            const fake = prompt('临时:请输入赠品商品 ID(Task 10 实现真实选择器)');
            if (!fake) return;
            const id = parseInt(fake.trim(), 10);
            if (!id) return;
            modalState.selectedGiftProduct = { id, name: `商品 ${id}` };
            renderGiftProductChip();
        });
```

Replace it with:

```javascript
        // ============================
        // Product picker modal
        // ============================
        const pickerState = {
            mode: 'main',           // 'main' (multi) | 'gift' (single)
            page: 1,
            totalPages: 1,
            keyword: '',
            rows: [],               // current page's products from server
            selectedIds: new Set(), // ids selected across pages
            byId: new Map()         // id -> product object (for confirm)
        };

        function openPicker(mode) {
            pickerState.mode = mode;
            pickerState.page = 1;
            pickerState.keyword = '';
            pickerState.selectedIds = new Set();
            pickerState.byId = new Map();
            document.getElementById('pickerSearch').value = '';
            document.getElementById('pickerTitle').textContent = mode === 'gift' ? '选择指定赠品 (单选)' : '选择适用商品 (支持多选)';
            document.getElementById('pickerSelectAll').disabled = (mode === 'gift');

            // Pre-populate with current selection so checkboxes appear ticked when matched
            if (mode === 'main') {
                modalState.selectedProducts.forEach(p => {
                    pickerState.selectedIds.add(p.id);
                    pickerState.byId.set(p.id, p);
                });
            } else if (modalState.selectedGiftProduct) {
                pickerState.selectedIds.add(modalState.selectedGiftProduct.id);
                pickerState.byId.set(modalState.selectedGiftProduct.id, modalState.selectedGiftProduct);
            }

            const m = document.getElementById('pickerModal');
            m.classList.remove('hidden');
            m.classList.add('flex');
            loadPickerPage(1);
        }

        function closePicker() {
            const m = document.getElementById('pickerModal');
            m.classList.add('hidden');
            m.classList.remove('flex');
        }

        async function loadPickerPage(page) {
            try {
                const url = `/api/products?status=active&exclude_inactive_brands=true&page=${page}&limit=10&keyword=${encodeURIComponent(pickerState.keyword)}`;
                const res = await fetch(url);
                if (!res.ok) throw new Error('HTTP ' + res.status);
                const data = await res.json();
                // /api/products paginated response shape (verified in app.py:1875-1884):
                //   { data: [...products], pagination: { total, page, limit, total_pages }, brand_counts: [...] }
                pickerState.rows = data.data || [];
                pickerState.totalPages = (data.pagination && data.pagination.total_pages) || 1;
                pickerState.page = (data.pagination && data.pagination.page) || page;
                renderPickerTable();
            } catch (e) {
                console.error('Picker load failed', e);
                Toast.error('加载商品失败');
            }
        }

        function renderPickerTable() {
            const tbody = document.getElementById('pickerTableBody');
            if (pickerState.rows.length === 0) {
                tbody.innerHTML = `<tr><td colspan="4" class="px-4 py-8 text-center text-slate-400 text-sm">没有匹配的商品</td></tr>`;
            } else {
                tbody.innerHTML = pickerState.rows.map(p => {
                    const checked = pickerState.selectedIds.has(p.id) ? 'checked' : '';
                    const inputType = pickerState.mode === 'gift' ? 'radio' : 'checkbox';
                    const inputName = pickerState.mode === 'gift' ? 'name="pickerRadio"' : '';
                    return `
                        <tr class="hover:bg-slate-50">
                            <td class="px-4 py-2"><input type="${inputType}" ${inputName} class="rounded text-blue-600" data-pid="${p.id}" ${checked}></td>
                            <td class="px-4 py-2">${escapeHtml(p.name)}</td>
                            <td class="px-4 py-2 text-slate-500">${escapeHtml(p.sku || '-')}</td>
                            <td class="px-4 py-2 text-right">RM ${Number(p.price).toFixed(2)}</td>
                        </tr>
                    `;
                }).join('');
            }

            document.getElementById('pickerPageCur').textContent = pickerState.page;
            document.getElementById('pickerPageTotal').textContent = pickerState.totalPages;
            document.getElementById('pickerSelectedCount').textContent = pickerState.selectedIds.size;
            document.getElementById('pickerPrevBtn').disabled = pickerState.page <= 1;
            document.getElementById('pickerNextBtn').disabled = pickerState.page >= pickerState.totalPages;

            // Update "select all" tri-state for main mode
            if (pickerState.mode === 'main') {
                const allChecked = pickerState.rows.length > 0 && pickerState.rows.every(p => pickerState.selectedIds.has(p.id));
                document.getElementById('pickerSelectAll').checked = allChecked;
            } else {
                document.getElementById('pickerSelectAll').checked = false;
            }
        }

        // Wire picker controls
        document.getElementById('pickerCloseBtn').addEventListener('click', closePicker);
        document.getElementById('pickerPrevBtn').addEventListener('click', () => loadPickerPage(pickerState.page - 1));
        document.getElementById('pickerNextBtn').addEventListener('click', () => loadPickerPage(pickerState.page + 1));

        let pickerSearchTimer = null;
        document.getElementById('pickerSearch').addEventListener('input', (e) => {
            clearTimeout(pickerSearchTimer);
            const v = e.target.value;
            pickerSearchTimer = setTimeout(() => {
                pickerState.keyword = v.trim();
                loadPickerPage(1);
            }, 300);
        });

        document.getElementById('pickerTableBody').addEventListener('change', (e) => {
            const input = e.target.closest('[data-pid]');
            if (!input) return;
            const pid = Number(input.dataset.pid);
            const p = pickerState.rows.find(x => x.id === pid);
            if (!p) return;
            if (pickerState.mode === 'gift') {
                pickerState.selectedIds.clear();
                pickerState.byId.clear();
                if (input.checked) { pickerState.selectedIds.add(pid); pickerState.byId.set(pid, p); }
            } else {
                if (input.checked) { pickerState.selectedIds.add(pid); pickerState.byId.set(pid, p); }
                else pickerState.selectedIds.delete(pid);
            }
            document.getElementById('pickerSelectedCount').textContent = pickerState.selectedIds.size;
        });

        document.getElementById('pickerSelectAll').addEventListener('change', (e) => {
            if (pickerState.mode === 'gift') return;
            if (e.target.checked) {
                pickerState.rows.forEach(p => { pickerState.selectedIds.add(p.id); pickerState.byId.set(p.id, p); });
            } else {
                pickerState.rows.forEach(p => pickerState.selectedIds.delete(p.id));
            }
            renderPickerTable();
        });

        document.getElementById('pickerConfirmBtn').addEventListener('click', () => {
            if (pickerState.mode === 'gift') {
                const id = pickerState.selectedIds.values().next().value;
                modalState.selectedGiftProduct = id ? pickerState.byId.get(id) : null;
                renderGiftProductChip();
            } else {
                modalState.selectedProducts = Array.from(pickerState.selectedIds).map(id => pickerState.byId.get(id)).filter(Boolean);
                renderSelectedProductsChips();
            }
            closePicker();
        });

        document.getElementById('pickProductsBtn').addEventListener('click', () => openPicker('main'));
        document.getElementById('pickGiftBtn').addEventListener('click', () => openPicker('gift'));
```

- [ ] **Step 2: Start the app and reload**

```powershell
python app.py
```

Reload `http://127.0.0.1:5000/package.html`. Click `新增活动`.

- [ ] **Step 3: Verify multi-select picker for main products**

Click `+ 选择商品 (支持多选)`. The picker modal opens over the promo modal with the title `选择适用商品 (支持多选)`. Real products from your DB list with checkboxes.

- Search a known product name; results filter after 300ms debounce.
- Tick three products. The bottom counter shows `已选 3`.
- Click `下一页` / `上一页` if your DB has more than 10 products; previously-ticked rows on page 1 stay ticked when you return.
- Click `确认选择`. Picker closes; the promo modal now shows 3 product chips with real names.

- [ ] **Step 4: Verify single-select picker for specific gift**

Switch the promo type radio to `买赠活动`. Pick the `指定商品` gift mode. Click `+ 选择指定赠品`. The picker reopens with title `选择指定赠品 (单选)`.

- Each row shows a **radio button** (not checkbox); the table-header "select all" checkbox is disabled.
- Tick one product; tick a different one — only one stays selected.
- Click `确认选择`. The 🎁 chip in the promo modal updates.

- [ ] **Step 5: Verify chip removal still works**

Back in the promo modal, click the `×` on one of the product chips. Expected: that chip disappears and `selectedProducts` no longer contains that id (re-open picker to confirm the checkbox is no longer ticked).

Stop the app.

---

## Task 11: Frontend — auto-generate name button

**Files:**
- Modify: `templates/package.html` (append the handler at the end of the `<script>` block)

- [ ] **Step 1: Append the autoGenerateName handler**

Append just before `</script>` at the bottom of the script block:

```javascript
        // ============================
        // Auto-generate promotion name
        // ============================
        document.getElementById('autoGenNameBtn').addEventListener('click', () => {
            // Build a product-prefix from selected products (SKU preferred, fallback to short name)
            const products = modalState.selectedProducts;
            let prefix = '';
            if (products.length === 1) {
                prefix = (products[0].sku || products[0].name.slice(0, 10)) + ' ';
            } else if (products.length === 2) {
                const a = products[0].sku || products[0].name.slice(0, 6);
                const b = products[1].sku || products[1].name.slice(0, 6);
                prefix = `${a}+${b} `;
            } else if (products.length > 2) {
                const a = products[0].sku || products[0].name.slice(0, 6);
                prefix = `${a}等 `;
            }

            const type = document.querySelector('input[name="promoType"]:checked').value;
            let rulePart = '';
            if (type === 'tiered_price') {
                const tiers = Array.from(document.querySelectorAll('#tieredTierList > div')).map(r => {
                    const q = r.querySelector('.tier-qty').value;
                    const p = r.querySelector('.tier-price').value;
                    return (q && p) ? `买 ${q} = RM ${p}` : null;
                }).filter(Boolean);
                const mix = document.getElementById('tieredMixMatch').checked ? '任选' : '';
                rulePart = mix + (tiers.length ? tiers.join(' / ') : '多件组合价');
            } else {
                const tiers = Array.from(document.querySelectorAll('#giftTierList > div')).map(r => {
                    const b = r.querySelector('.tier-buy-qty').value;
                    const g = r.querySelector('.tier-gift-qty').value;
                    return (b && g) ? `买 ${b} 送 ${g}` : null;
                }).filter(Boolean);
                const mix = document.getElementById('giftMixMatch').checked ? '任选' : '';
                rulePart = mix + (tiers.length ? tiers.join(' / ') : '买赠活动');
            }

            document.getElementById('promoName').value = `${prefix}${rulePart}`.trim();
            Toast.success('活动名称已自动生成');
        });
```

- [ ] **Step 2: Start the app and reload**

```powershell
python app.py
```

Reload `http://127.0.0.1:5000/package.html`. Click `新增活动`.

- [ ] **Step 3: Verify the generator**

- Pick 2 products via the picker.
- Add two tiered rules: `买 2 = RM 50`, `买 4 = RM 90`.
- Tick `允许跨商品凑单`.
- Click `✨ 自动生成`.

Expected: The 活动名称 field auto-fills with something like `<SKU-A>+<SKU-B> 任选买 2 = RM 50 / 买 4 = RM 90`. A green Toast `活动名称已自动生成` flashes.

- [ ] **Step 4: Verify with no products selected**

Clear product chips. Click `✨ 自动生成` again.

Expected: name fills with just the rule part, no prefix (e.g. `任选买 2 = RM 50 / 买 4 = RM 90`). No JS error.

Stop the app. **Implementation complete.**

---

## Post-implementation cleanup

- [ ] **Step 1: Delete the reference files (if present in workspace)**

The provided `marketing.py`, `templates/marketing/console.html`, `templates/marketing/form.html` are reference-only and not part of the running project. If any of them ended up in the workspace, remove them now:

```powershell
if (Test-Path "marketing.py") { Remove-Item "marketing.py" }
if (Test-Path "templates\marketing") { Remove-Item -Recurse -Force "templates\marketing" }
```

If those paths don't exist, this is a no-op. (Per environment metadata, the project is not a git repo; no commit needed.)

- [ ] **Step 2: Final smoke test**

Start the app, navigate to `/package.html`, and exercise: create one tiered_price + one buy_gift, edit one, toggle one, delete one. Confirm the table reflects each action and no console errors appear.

```powershell
python app.py
```

---

## Spec coverage check

| Spec section | Covered by |
|---|---|
| §4.1 Schema | Task 1 |
| §4.2 Config JSON shape | Task 3 (validation + write paths) |
| §4.3 list_promotions / get_promotion | Task 2 |
| §4.3 create_promotion / update_promotion | Task 3 |
| §4.3 toggle_promotion / delete_promotion | Task 4 |
| §4.3 Reused helpers (`get_db_connection`, `get_malaysia_time`, `serialize_product`, `normalize_text`) | Used directly across Tasks 2–4 |
| §4.4 Region A — header bar | Task 5 (markup), Task 7 (search/filter wiring) |
| §4.4 Region B — list table + pagination | Task 5 (markup), Task 6 (rendering + pagination) |
| §4.4 Region C — promotion modal | Task 5 (markup), Task 8 (create wiring), Task 9 (edit prefill), Task 11 (auto-gen name) |
| §4.4 Region D — product picker | Task 5 (markup), Task 10 (wiring) |
| §4.4 Reused `Toast`, `CustomConfirm`, sidebar/header | Tasks 6, 7, 8 |
| §4.5 Permission model (sidebar only, no server gate) | No code change needed (component already gates `package`) |
| §5 Files touched | This plan only modifies `app.py` and `templates/package.html` |
| §6 Files discarded | Post-implementation Step 1 |
