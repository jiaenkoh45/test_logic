# Marketing / Promotions — Merge into B2B System

**Date:** 2026-05-25
**Status:** Design approved, pending implementation

## 1. Background

A third-party `marketing.py` Flask blueprint, plus `templates/marketing/console.html` and `templates/marketing/form.html`, were dropped into the project as the basis for a "Marketing Center" feature. They were originally written for a **live-streaming sales platform** and reference subsystems that do not exist in this B2B system:

- A separate `live_db` SQLite attachment with `promotions`, `live_sessions`, `live_orders` tables.
- A `live.py` module exposing `recalculate_order_promotions()`.
- A `b2b_client_api` integration for cart-time discount application.
- A `db_utils` module with `get_db('live')` and per-action `has_user_permission(user_id, module, action)`.

The current B2B system has none of those. It is a single Flask app (`app.py`, ~4753 lines), one `B2B.db`, and comma-separated `permissions` strings on `users`. Admin pages share `<b2b-sidebar>` / `<b2b-header>` Web Components from `static/js/components.js` and use Tailwind CDN. A `/package.html` route and an empty `templates/package.html` shell with the title `营销中心` already exist (route at `app.py:951`, sidebar entry id `'package'` at `static/js/components.js:90`).

The task: port the **CRUD subset** of `marketing.py` into `app.py`, and merge the two templates into the existing `package.html`, in the style of the rest of the admin back-office.

## 2. Goals

- A `营销中心` (Marketing Center) admin page where staff with the `'package'` permission can create, edit, toggle, and delete promotion campaigns.
- Two promotion types — `tiered_price` ("buy X for RM Y", optionally tiered) and `buy_gift` ("buy X, get Y free", optionally with a *different* product as the gift).
- Both types support a `mix_match` flag so the qty threshold can be met across multiple eligible products.
- Validity window (`start_time`, `end_time`, both optional → "permanent").
- Promotions are stored. They are **not** applied to customer carts or orders in this iteration.

## 3. Non-Goals (explicit)

- No customer-facing "Sale" badges on `/customer/product.html`.
- No cart-time discount application (no port of `apply_cart_promotions`).
- No live-streaming `session_id` filtering — promotions are global.
- No row-per-product schema or UUID `group_id` (was needed only by the cart engine).
- No order-recalculation triggers (no `live_orders` table exists).
- No background job to auto-expire promotions (`is_expired` is computed on read).
- No audit log of who created / edited.
- No automated tests (project has none; verification is manual).

## 4. Architecture

### 4.1 Database schema

Added to `init_db()` in `app.py` as an idempotent migration:

```sql
CREATE TABLE IF NOT EXISTS promotions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    type            TEXT NOT NULL,              -- 'tiered_price' | 'buy_gift'
    product_ids     TEXT NOT NULL,              -- JSON array, e.g. '[1,2,3]'
    config          TEXT NOT NULL,              -- JSON, see §4.2
    gift_product_id INTEGER,                    -- nullable; only for type='buy_gift' + specific gift mode
    start_time      TEXT,                       -- nullable; 'YYYY-MM-DD HH:MM:SS' (Malaysia time)
    end_time        TEXT,                       -- nullable
    is_active       INTEGER NOT NULL DEFAULT 1, -- 1=on, 0=off
    created_at      TEXT NOT NULL,              -- get_malaysia_time()
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_promotions_active ON promotions(is_active);
```

### 4.2 `config` JSON shape

For `type='tiered_price'`:

```json
{
  "tiers": [
    {"qty": 2, "price": 50.00},
    {"qty": 4, "price": 90.00}
  ],
  "mix_match": true
}
```

For `type='buy_gift'`:

```json
{
  "tiers": [
    {"buy_qty": 3, "gift_qty": 1},
    {"buy_qty": 5, "gift_qty": 3}
  ],
  "mix_match": false
}
```

`gift_product_id` for `buy_gift` lives in its own column (not in `config`), so it stays JOIN-friendly if a later iteration adds the cart engine.

### 4.3 Backend (`app.py`) routes

A new `# === MARKETING / PROMOTIONS ===` block, placed alongside the existing route groups. Six endpoints. **Per project convention** (`project_structure.md:342` — "every `/api/*` endpoint is open to anyone who can reach it"), no server-side permission gate is added; sidebar visibility (§4.5) is the only access control, consistent with every other admin module in this project.

| Method & path | Function | Notes |
|---|---|---|
| `GET /api/promotions?keyword=&type=&status=` | `list_promotions()` | Returns all rows newest-first. One follow-up `SELECT id, name FROM products WHERE id IN (...)` per call to embed product names. Adds derived `is_expired` from `end_time` vs `get_malaysia_now()`. |
| `POST /api/promotions` | `create_promotion()` | Validates `name`, `type ∈ {tiered_price, buy_gift}`, `product_ids` non-empty, `config.tiers` non-empty. Writes `created_at` and `updated_at`. |
| `GET /api/promotions/<id>` | `get_promotion()` | Returns row + embedded `products` (full `serialize_product()` for chip rendering) + embedded `gift_product` when set. |
| `PUT /api/promotions/<id>` | `update_promotion()` | Same validation as create. Bumps `updated_at`. |
| `POST /api/promotions/<id>/toggle` | `toggle_promotion()` | Flips `is_active`. Returns the new integer value. |
| `DELETE /api/promotions/<id>` | `delete_promotion()` | Hard delete (matches project pattern). |

**Reused, not rewritten:**

- `get_db_connection()` (app.py:347).
- `get_malaysia_time()` / `get_malaysia_now()` (app.py:21–28).
- `serialize_product()` (app.py:401) — for the `products` payload embedded in `GET /api/promotions/<id>`.
- `/api/products?keyword=&status=active&page=&limit=` — front-end product-picker hits this directly; no new search endpoint.
- `Toast` and `CustomConfirm` from `static/js/components.js`.

### 4.4 Frontend (`templates/package.html`)

Single page, modal-driven. Existing shell (header, sidebar, body classes) is kept; only the inner `<main>` body is rewritten.

**Region A — header bar:**
- Title `营销中心` + subtitle `管理全渠道优惠活动`.
- Search input (`debounce 300 ms` → `GET /api/promotions?keyword=`).
- Type `<select>`: `全部 / 多件组合价 / 买赠`.
- `+ 新增活动` button (blue, opens promotion modal in create mode).

**Region B — list table** (Tailwind, matches `products.html` table styling):

| Column | Source |
|---|---|
| 活动名称 + 创建时间 | `name`, `created_at` |
| 类型 | badge: blue `多件组合价` / green `买赠` |
| 适用商品 | first 2 product names + `+N 更多` overflow |
| 规则摘要 | rendered from `config.tiers` (`买 2 = RM 50 / 买 4 = RM 90`) + `Mix & Match` chip if `config.mix_match` |
| 有效时间 | `start_time → end_time`, or `永久有效` badge if both null |
| 状态 | toggle switch if `!is_expired`; red `已过期` badge if `end_time < now` |
| 操作 | edit (pencil) + delete (trash) icons |

Pagination: client-side, 10 per page (mirrors original). Empty-state row when no rows match.

**Region C — promotion modal** (full-screen overlay, sized like `accounts.html`'s custom-pricing modal):

Two-column body on `lg+`, stacked on small screens.

Left column — *Basic info*:
- Activity name input + `✨ 自动生成` button (simplified — uses product code/name + tier summary; no channel reference).
- Validity window: two `datetime-local` inputs with `至` separator. Hint: `(空 = 永久有效)`.

Right top — *Promotion rules*:
- Two radio cards: `多件组合价 (Bundle Price)` and `买赠活动 (Buy Gift)`.
- For `tiered_price`: dynamic tier rows `买 [qty] 件, 总价 RM [price]` + `+ 添加阶梯` button.
- For `buy_gift`: dynamic tier rows `买 [buy_qty] 件, 送 [gift_qty] 件` + `+ 添加阶梯` button.
- `☐ 允许跨商品凑单 (Mix & Match)` checkbox.
- For `buy_gift` only: 赠品 radio `( ) 同款 ( ) 指定商品`; the specific-gift picker appears only when `指定` is selected.

Right bottom — *Applicable products*:
- `+ 选择商品 (支持多选)` button → opens product picker.
- Selected products render as chips with `×` removers.

**Region D — product picker modal** (modal-over-modal):
- Reuses `/api/products?keyword=&status=active&page=1&limit=10`.
- Search box (debounced) + 10-per-page table.
- Multi-select when opened from "applicable products"; single-select when opened from "specific gift".
- ESC closes only the topmost modal (global handler in `components.js`).

**JS:** ~400 lines vanilla JS in one `<script>` at end of `<body>`. Top-level functions: `loadPromotions()`, `renderTable()`, `openPromoModal(id?)`, `fillForm(p)`, `savePromotion()`, `togglePromo(id)`, `deletePromo(id)`, `openProductPicker(mode)`, `confirmPicker()`, `addTierRow(type, prefill?)`, `autoGenerateName()`. No new files under `static/`.

**Styling:** Tailwind only. Color palette matches existing admin pages: `bg-slate-50` body, `text-slate-800`, `bg-blue-600` primary, `border-slate-200` borders, `rounded-xl` / `rounded-2xl` cards. The toggle-switch animation is the one small block that may need ~15 lines of inline `<style>` (the original used `.switch` / `.slider` CSS; the rest of the admin uses plain checkboxes and doesn't have this pattern).

### 4.5 Permission model

The sidebar in `static/js/components.js:90` already declares `{ id: 'package', href: '/package.html', label: '营销中心' }`. Components.js shows the menu item when `permissionList.includes('package')` or the user is the seeded super-admin (`xiaofei` / `xiaofei.office@gmail.com`).

The new API routes will accept the request from any caller (consistent with the rest of `/api/*` in this project — the project explicitly notes "client-side only" permissions in `project_structure.md:342`). No new server-side gate is added.

To grant access: edit a user in `/users.html` and tick the `package` checkbox (which adds `package` to their comma-separated `permissions` column). The seeded super-admin always has access.

## 5. Files touched

| File | Change |
|---|---|
| `app.py` | (a) Add `CREATE TABLE promotions` + index inside `init_db()` (after the last existing `CREATE TABLE`, before the `init_db()` function returns). (b) Add a `# === MARKETING / PROMOTIONS ===` block with the 6 routes from §4.3. |
| `templates/package.html` | Replace the empty inner `<main>` content with header bar + list card + promotion modal + product-picker modal + `<script>`. Keep the existing `<head>`, sidebar/header components, and the auth-redirect IIFE at the bottom. |

No changes to `static/js/components.js`, no new files under `static/`, no Blueprint registration.

## 6. Files discarded

The provided `marketing.py`, `templates/marketing/console.html`, and `templates/marketing/form.html` are **not** added to the project. They were authored against a different system; only the relevant CRUD logic is ported, in the project's idiom.

## 7. Implementation order

Each step verifiable independently. The writing-plans skill will turn each into a task with explicit verification commands.

1. **Schema migration** — add `CREATE TABLE` and index inside `init_db()`. Verify: boot the app once; in `sqlite3 B2B.db`, run `.schema promotions` and confirm the columns/index exist.
2. **Backend CRUD** — implement the 6 routes from §4.3. Verify each with `curl` or DevTools Network: POST a record, GET list, GET single, PUT update, POST toggle, DELETE.
3. **Frontend list view** — header bar, table, search, type filter, client pagination, toggle, delete (with `CustomConfirm`), `Toast` feedback. Verify: load `/package.html`, seed 2–3 rows via POST, confirm each list action visually + via Network panel.
4. **Frontend create modal** — open modal, tier add/remove, mix-match toggle, gift-type radio (toggling shows/hides specific-gift picker), save. Verify: create one of each type from scratch; confirm rows appear in the list.
5. **Frontend edit modal** — reuse modal; on open, hit `GET /api/promotions/<id>` and prefill all fields including selected-product chips. Verify: click "edit" on an existing row, confirm prefill matches DB; save and confirm `updated_at` advances.
6. **Product picker modal** — reuses `/api/products`, multi-select for main, single-select for specific gift. Verify: open from each context, search, paginate, confirm selections survive picker close-and-reopen.
7. **Auto-generate name button** — generate label from selected products + rule summary. Verify: select 2 products, configure tier, click `✨ 自动生成`, confirm name field populates.

## 8. Verification

There is no automated test suite in this project. After each implementation step, manual verification consists of: boot `python app.py`, open `/package.html`, exercise the affected flow, watch the browser Network panel for the expected API calls and 200 responses, and confirm DB state with `sqlite3 B2B.db`.

## 9. Future work (out of scope, documented for context)

- Apply active promotions to customer carts and orders (port a simplified `apply_cart_promotions`).
- Surface a "Sale" badge + tier summary on `/customer/product.html`.
- Add an "expired" auto-cleanup background job.
- Add an audit log (`promotion_id`, `actor_user_id`, `action`, `timestamp`).
- Per-customer promotion eligibility (interaction with `customers.allowed_brands` / `customers.allowed_products`).
