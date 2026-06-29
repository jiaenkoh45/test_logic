import io
import os
import uuid
import csv
import json
import openpyxl
import datetime
import pytz
import mimetypes
from urllib.parse import quote
from flask import Flask, request, jsonify, send_from_directory, session, send_file, redirect, Response, abort
from PIL import Image, ImageOps, UnidentifiedImageError
import sqlite3
from werkzeug.utils import secure_filename, safe_join
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__, static_folder='.', static_url_path='')

ORDER_DEDUP_WINDOW_SECONDS = 10

def get_malaysia_now():
    tz = pytz.timezone('Asia/Kuala_Lumpur')
    return datetime.datetime.now(tz)

def get_malaysia_time():
    """获取马来西亚时间字符串 (YYYY-MM-DD HH:MM:SS)"""
    return get_malaysia_now().strftime('%Y-%m-%d %H:%M:%S')
app.secret_key = os.environ.get('SECRET_KEY', 'default_dev_secret_key')
app.config['DATABASE_PATH'] = os.path.join(app.root_path, 'B2B.db')
app.config['PRODUCT_UPLOAD_FOLDER'] = os.path.join(app.root_path, 'static', 'uploads', 'products')
app.config['PDF_UPLOAD_FOLDER'] = os.path.join(app.root_path, 'static', 'uploads', 'pdfs')
app.config['RECEIPT_UPLOAD_FOLDER'] = os.path.join(app.root_path, 'static', 'uploads', 'receipts')
app.config['AWB_UPLOAD_FOLDER'] = os.path.join(app.root_path, 'static', 'uploads', 'awb')
app.config['MAX_CONTENT_LENGTH'] = 60 * 1024 * 1024

# 公司抬头信息（用于 Invoice / Statement 等打印单据）
# 如需修改为你公司真实信息，优先改这里（比从 HTML 模板解析更稳定）。
app.config['COMPANY_PROFILE'] = {
    "name": "DOODOO LIVE SDN BHD",
    "reg_no": "",
    "address_lines": [
        "SHOP UNIT NO. 6, JALAN IAN 1,",
        "TAMAN INDUSTRI ANGKASA NURI,",
        "76100 DURIAN TUNGGAL MELAKA MALAYSIA",
    ],
    "email": "",
    "tel": "011 2576 6760",
}

ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
IMAGE_COMPRESSION_MIN_BYTES = 300 * 1024
IMAGE_COMPRESSION_MAX_DIMENSION = 1600
IMAGE_SMALL_MAX_DIMENSION = 1280
IMAGE_COMPRESSION_KEEP_RATIO = 0.95
IMAGE_JPEG_QUALITY = 85
IMAGE_WEBP_QUALITY = 85
IMAGE_RESAMPLING_LANCZOS = getattr(getattr(Image, 'Resampling', Image), 'LANCZOS')

def ensure_product_upload_folder():
    os.makedirs(app.config['PRODUCT_UPLOAD_FOLDER'], exist_ok=True)

def ensure_pdf_upload_folder():
    os.makedirs(app.config['PDF_UPLOAD_FOLDER'], exist_ok=True)

def ensure_receipt_upload_folder():
    os.makedirs(app.config['RECEIPT_UPLOAD_FOLDER'], exist_ok=True)

def ensure_awb_upload_folder():
    os.makedirs(app.config['AWB_UPLOAD_FOLDER'], exist_ok=True)

def is_allowed_image(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_IMAGE_EXTENSIONS

def is_allowed_pdf(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ['pdf', 'zip', 'rar', '7z', 'zil']

def product_image_url(filename):
    return f"/static/uploads/products/{filename}"

def product_pdf_url(filename):
    return f"/static/uploads/pdfs/{filename}"

def receipt_file_url(filename):
    return f"/static/uploads/receipts/{filename}"

def awb_file_url(filename):
    return f"/static/uploads/awb/{filename}"

def get_product_upload_file_path(image_url):
    if not image_url or not image_url.startswith('/static/uploads/products/'):
        return None
    filename = os.path.basename(image_url)
    if not filename:
        return None
    return os.path.join(app.config['PRODUCT_UPLOAD_FOLDER'], filename)

def get_product_pdf_file_path(pdf_url):
    if not pdf_url or not pdf_url.startswith('/static/uploads/pdfs/'):
        return None
    filename = os.path.basename(pdf_url)
    if not filename:
        return None
    return os.path.join(app.config['PDF_UPLOAD_FOLDER'], filename)

def get_receipt_upload_file_path(receipt_url):
    if not receipt_url or not receipt_url.startswith('/static/uploads/receipts/'):
        return None
    filename = os.path.basename(receipt_url)
    if not filename:
        return None
    return os.path.join(app.config['RECEIPT_UPLOAD_FOLDER'], filename)

def get_awb_upload_file_path(awb_url):
    if not awb_url or not awb_url.startswith('/static/uploads/awb/'):
        return None
    filename = os.path.basename(awb_url)
    if not filename:
        return None
    return os.path.join(app.config['AWB_UPLOAD_FOLDER'], filename)

def delete_product_image_file(image_url):
    file_path = get_product_upload_file_path(image_url)
    if file_path and os.path.exists(file_path):
        os.remove(file_path)
        return True
    return False

def delete_product_pdf_file(pdf_url):
    file_path = get_product_pdf_file_path(pdf_url)
    if file_path and os.path.exists(file_path):
        os.remove(file_path)
        return True
    return False

def delete_receipt_file(receipt_url):
    if not receipt_url: return False
    file_path = get_receipt_upload_file_path(receipt_url)
    if file_path and os.path.exists(file_path):
        os.remove(file_path)
        return True
    return False

def delete_awb_file(awb_url):
    if not awb_url: return False
    file_path = get_awb_upload_file_path(awb_url)
    if file_path and os.path.exists(file_path):
        os.remove(file_path)
        return True
    return False

def cleanup_uploaded_file(file_path):
    if file_path and os.path.exists(file_path):
        os.remove(file_path)

def log_error_message(prefix, error):
    try:
        print(f"{prefix}: {str(error)}")
    except UnicodeEncodeError:
        print(f"{prefix}: {type(error).__name__}")

def normalize_text(value):
    if value is None:
        return ''
    return str(value).strip()

def parse_order_created_at(value):
    raw_value = normalize_text(value)
    if not raw_value:
        return None

    malaysia_tz = pytz.timezone('Asia/Kuala_Lumpur')
    parsed = None

    try:
        parsed = datetime.datetime.fromisoformat(raw_value.replace('Z', '+00:00'))
    except ValueError:
        try:
            parsed = datetime.datetime.strptime(raw_value, '%Y-%m-%d %H:%M:%S')
        except ValueError:
            return None

    if parsed.tzinfo is None:
        return malaysia_tz.localize(parsed)
    return parsed.astimezone(malaysia_tz)

def build_order_dedup_fingerprint(customer_id, address, shipping, items, is_dropship, dropship_order_id, remarks, receipt_url, total=0, airway_bill_url=''):
    normalized_items = []
    for item in items or []:
        normalized_items.append({
            "sku": normalize_text(item.get("sku")) or "-",
            "name": normalize_text(item.get("name")) or "",
            "qty": int(item.get("qty") or 0),
            "price": round(float(item.get("price") or 0), 2),
        })

    normalized_items.sort(key=lambda x: (x["sku"], x["name"], x["qty"], x["price"]))

    payload = {
        "customer_id": str(customer_id),
        "address": normalize_text(address) or "",
        "shipping": round(float(shipping or 0), 2),
        "total": round(float(total or 0), 2),
        "is_dropship": bool(is_dropship),
        "dropship_order_id": normalize_text(dropship_order_id) or "",
        "airway_bill_url": normalize_text(airway_bill_url) or "",
        "remarks": normalize_text(remarks) or "",
        "receipt_url": normalize_text(receipt_url) or "",
        "items": normalized_items,
    }
    return json.dumps(payload, ensure_ascii=True, sort_keys=True)

def find_recent_duplicate_order(cursor, customer_id, incoming_fingerprint):
    recent_orders = cursor.execute(
        '''
            SELECT id, customer_id, address, shipping, notes, receipt_url, total, is_dropship,
                   dropship_order_id, airway_bill_url, created_at
            FROM orders
            WHERE customer_id = ?
            ORDER BY created_at DESC
            LIMIT 10
        ''',
        (customer_id,)
    ).fetchall()

    now = get_malaysia_now()
    for order in recent_orders:
        created_at = parse_order_created_at(order['created_at'])
        if created_at is None:
            continue

        if (now - created_at).total_seconds() > ORDER_DEDUP_WINDOW_SECONDS:
            continue

        order_items = cursor.execute(
            '''
                SELECT sku, name, qty, price
                FROM order_items
                WHERE order_id = ?
                ORDER BY id ASC
            ''',
            (order['id'],)
        ).fetchall()

        existing_fingerprint = build_order_dedup_fingerprint(
            order['customer_id'],
            order['address'],
            order['shipping'],
            [dict(item) for item in order_items],
            order['is_dropship'],
            order['dropship_order_id'],
            order['notes'],
            order['receipt_url'],
            order['total'],
            order['airway_bill_url']
        )
        if existing_fingerprint == incoming_fingerprint:
            return order['id']

    return None

def parse_int_value(value, field_name):
    if value in (None, ''):
        return None
    try:
        parsed_value = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field_name}格式无效") from error
    if parsed_value <= 0:
        raise ValueError(f"{field_name}必须大于 0")
    return parsed_value

def build_uploaded_image_bytes(image_file, extension):
    original_bytes = image_file.read()
    image_file.stream.seek(0)

    if not original_bytes:
        raise ValueError("图片文件内容为空")

    try:
        with Image.open(io.BytesIO(original_bytes)) as opened_image:
            processed_image = ImageOps.exif_transpose(opened_image)
            width, height = processed_image.size
            max_dimension = max(width, height)
            is_small_image = (
                len(original_bytes) <= IMAGE_COMPRESSION_MIN_BYTES and
                max_dimension <= IMAGE_SMALL_MAX_DIMENSION
            )
            should_resize = max_dimension > IMAGE_COMPRESSION_MAX_DIMENSION

            if is_small_image and not should_resize:
                return original_bytes, False

            output_image = processed_image.copy()
            if should_resize:
                output_image.thumbnail(
                    (IMAGE_COMPRESSION_MAX_DIMENSION, IMAGE_COMPRESSION_MAX_DIMENSION),
                    IMAGE_RESAMPLING_LANCZOS
                )

            output_buffer = io.BytesIO()

            if extension in {'jpg', 'jpeg'}:
                output_image = output_image.convert('RGB')
                output_image.save(
                    output_buffer,
                    format='JPEG',
                    quality=IMAGE_JPEG_QUALITY,
                    optimize=True,
                    progressive=True
                )
            elif extension == 'png':
                output_image.save(
                    output_buffer,
                    format='PNG',
                    optimize=True,
                    compress_level=9
                )
            elif extension == 'webp':
                if output_image.mode not in {'RGB', 'RGBA'}:
                    output_image = output_image.convert('RGBA' if 'A' in output_image.getbands() else 'RGB')
                output_image.save(
                    output_buffer,
                    format='WEBP',
                    quality=IMAGE_WEBP_QUALITY,
                    method=6
                )
            elif extension == 'gif':
                output_image.save(
                    output_buffer,
                    format='GIF',
                    optimize=True
                )
            else:
                return original_bytes, False

            optimized_bytes = output_buffer.getvalue()
            if not optimized_bytes:
                raise ValueError("图片压缩结果为空")

            if not should_resize and len(optimized_bytes) >= len(original_bytes) * IMAGE_COMPRESSION_KEEP_RATIO:
                return original_bytes, False

            return optimized_bytes, True
    except (UnidentifiedImageError, OSError) as error:
        raise ValueError("无法识别的图片文件") from error

def get_db_connection():
    conn = sqlite3.connect(app.config['DATABASE_PATH'])
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn

def find_brand_by_id(conn, brand_id):
    return conn.execute('''
        SELECT id, name, status, description, created_at, updated_at
        FROM brands
        WHERE id = ?
    ''', (brand_id,)).fetchone()

def find_brand_by_name(conn, name):
    return conn.execute('''
        SELECT id, name, status, description, created_at, updated_at
        FROM brands
        WHERE name = ? COLLATE NOCASE
    ''', (name,)).fetchone()

def serialize_brand(brand):
    if not brand:
        return None
    keys = set(brand.keys())
    return {
        "id": brand['id'],
        "name": brand['name'],
        "status": brand['status'],
        "description": brand['description'],
        "created_at": brand['created_at'],
        "updated_at": brand['updated_at'],
        "product_count": brand['product_count'] if 'product_count' in keys else None
    }

def serialize_customer(customer):
    if not customer:
        return None
    keys = customer.keys() if hasattr(customer, 'keys') else []
    return {
        "id": customer['id'],
        "company_name": customer['company_name'],
        "contact_name": customer['contact_name'],
        "username": customer['username'],
        "phone": customer['phone'],
        "status": customer['status'],
        "shop_url": customer['shop_url'] if 'shop_url' in keys else None,
        "password_plain": customer['password_plain'] if 'password_plain' in keys else None,
        "visibility_restricted": customer['visibility_restricted'] if 'visibility_restricted' in keys else 0,
        "allowed_brands": customer['allowed_brands'] if 'allowed_brands' in keys else '',
        "allowed_products": customer['allowed_products'] if 'allowed_products' in keys else '',
        "price_view_type": customer['price_view_type'] if 'price_view_type' in keys and customer['price_view_type'] in {'live', 'agent', 'singapore'} else 'live',
        "created_at": customer['created_at'],
        "updated_at": customer['updated_at']
    }

def serialize_product(product):
    brand_name = product['brand_name'] if product['brand_name'] else normalize_text(product['brand'])
    return {
        "id": product['id'],
        "name": product['name'],
        "price": product['price'],
        "cost": product['cost'] if 'cost' in product.keys() else None,
        "live_cost": product['live_cost'] if 'live_cost' in product.keys() else (product['cost'] if 'cost' in product.keys() else None),
        "agent_cost": product['agent_cost'] if 'agent_cost' in product.keys() else None,
        "singapore_cost": product['singapore_cost'] if 'singapore_cost' in product.keys() else None,
        "stock": product['stock'],
        "status": product['status'],
        "description": product['description'],
        "sku": product['sku'],
        "brand_id": product['brand_id'],
        "brand": brand_name,
        "brand_name": brand_name,
        "brand_detail": {
            "id": product['brand_id'],
            "name": product['brand_name'],
            "status": product['brand_status']
        } if product['brand_id'] else None,
        "barcode": product['barcode'],
        "expiry_date": product['expiry_date'],
        "image_url": product['image_url'],
        "pdf_url": product['pdf_url'] if 'pdf_url' in product.keys() else None,
        "pdf_name": product['pdf_name'] if 'pdf_name' in product.keys() else None
    }

def get_product_with_brand(conn, product_id):
    return conn.execute('''
        SELECT p.id, p.name, p.price, p.cost, p.live_cost, p.agent_cost, p.singapore_cost, p.stock, p.status, p.description, p.sku,
               p.brand_id, p.brand, COALESCE(b.name, p.brand) AS brand_name,
               b.status AS brand_status, p.barcode, p.expiry_date, p.image_url, p.pdf_url, p.pdf_name
        FROM products p
        LEFT JOIN brands b ON b.id = p.brand_id
        WHERE p.id = ?
    ''', (product_id,)).fetchone()

def normalize_price_view_type(value):
    normalized = normalize_text(value).lower()
    return normalized if normalized in {'live', 'agent', 'singapore'} else 'live'

def get_price_view_label(price_view_type):
    return {
        'live': '直播成本',
        'agent': '代理成本',
        'singapore': '新加坡成本'
    }.get(price_view_type, '直播成本')

def get_product_row_value(product_row, key, default=None):
    if isinstance(product_row, dict):
        return product_row.get(key, default)
    if hasattr(product_row, 'keys') and key in product_row.keys():
        return product_row[key]
    return default

def resolve_base_product_cost(product_row, price_view_type):
    if price_view_type == 'agent':
        return get_product_row_value(product_row, 'agent_cost')
    if price_view_type == 'singapore':
        return get_product_row_value(product_row, 'singapore_cost')
    live_cost = get_product_row_value(product_row, 'live_cost')
    return live_cost if live_cost is not None else get_product_row_value(product_row, 'cost')

def resolve_customer_product_price(conn, product_row, customer_id=None):
    price_view_type = 'live'
    if customer_id:
        customer = conn.execute(
            'SELECT price_view_type FROM customers WHERE id = ?',
            (customer_id,)
        ).fetchone()
        if customer:
            price_view_type = normalize_price_view_type(customer['price_view_type'])

    base_cost = resolve_base_product_cost(product_row, price_view_type)
    missing_required_price = price_view_type in {'agent', 'singapore'} and base_cost is None
    final_cost = base_cost

    product_id = get_product_row_value(product_row, 'id')
    if customer_id and product_id is not None:
        now_str = get_malaysia_time()
        pricing = conn.execute(
            '''
                SELECT custom_price, start_time, end_time
                FROM customer_product_pricing
                WHERE customer_id = ? AND product_id = ? AND status = 'active'
                ORDER BY id DESC LIMIT 1
            ''',
            (customer_id, product_id)
        ).fetchone()
        if pricing:
            start_time = pricing['start_time']
            end_time = pricing['end_time']
            if (start_time is None or start_time <= now_str) and (end_time is None or end_time >= now_str):
                final_cost = pricing['custom_price']
                missing_required_price = False

    return final_cost, price_view_type, missing_required_price

def resolve_product_brand(conn, data):
    brand_name = normalize_text(data.get('brand'))
    brand_id = parse_int_value(data.get('brand_id'), '品牌 ID')

    if brand_id:
        brand = find_brand_by_id(conn, brand_id)
        if not brand:
            raise ValueError("所选品牌不存在")
        return brand['id'], brand['name']

    if brand_name:
        brand = find_brand_by_name(conn, brand_name)
        if brand:
            return brand['id'], brand['name']
        raise ValueError("请选择已存在的品牌，无法直接填写新的品牌文本")

    return None, brand_name

def init_db():
    ensure_product_upload_folder()
    ensure_pdf_upload_folder()
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Create users table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            permissions TEXT
        )
    ''')

    # Check for permissions column
    cursor.execute("PRAGMA table_info(users)")
    user_columns = [info['name'] for info in cursor.fetchall()]
    if 'permissions' not in user_columns:
        cursor.execute("ALTER TABLE users ADD COLUMN permissions TEXT")

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS brands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            description TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    cursor.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_brands_name_unique ON brands(name COLLATE NOCASE)')
    
    # Create products table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            price REAL NOT NULL,
            cost REAL,
            stock INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            description TEXT,
            sku TEXT,
            brand_id INTEGER,
            brand TEXT,
            barcode TEXT,
            expiry_date TEXT,
            image_url TEXT,
            pdf_url TEXT,
            pdf_name TEXT
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT NOT NULL,
            contact_name TEXT NOT NULL,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            phone TEXT,
            account_no TEXT,
            terms_days INTEGER DEFAULT 0,
            opening_balance REAL DEFAULT 0,
            sales_exec TEXT,
            currency TEXT DEFAULT 'RM',
            status TEXT NOT NULL DEFAULT 'active',
            shop_url TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS customer_product_pricing (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            custom_price REAL NOT NULL,
            start_time TEXT,
            end_time TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (customer_id) REFERENCES customers(id),
            FOREIGN KEY (product_id) REFERENCES products(id)
        )
    ''')

    cursor.execute("PRAGMA table_info(customer_product_pricing)")
    cpp_columns = [info['name'] for info in cursor.fetchall()]
    if 'start_time' not in cpp_columns:
        cursor.execute("ALTER TABLE customer_product_pricing ADD COLUMN start_time TEXT")
    if 'end_time' not in cpp_columns:
        cursor.execute("ALTER TABLE customer_product_pricing ADD COLUMN end_time TEXT")
    
    # Migrate table if status column is missing
    if 'status' not in cpp_columns:
        # Create new table without UNIQUE constraint and with status column
        cursor.execute('''
            CREATE TABLE customer_product_pricing_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                custom_price REAL NOT NULL,
                start_time TEXT,
                end_time TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (customer_id) REFERENCES customers(id),
                FOREIGN KEY (product_id) REFERENCES products(id)
            )
        ''')
        # Copy data
        cursor.execute('''
            INSERT INTO customer_product_pricing_new 
            (id, customer_id, product_id, custom_price, start_time, end_time, created_at, updated_at)
            SELECT id, customer_id, product_id, custom_price, start_time, end_time, created_at, updated_at
            FROM customer_product_pricing
        ''')
        # Drop old table
        cursor.execute('DROP TABLE customer_product_pricing')
        # Rename new table
        cursor.execute('ALTER TABLE customer_product_pricing_new RENAME TO customer_product_pricing')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            customer_id INTEGER,
            customer_name TEXT,
            customer_phone TEXT,
            address TEXT,
            shipping REAL,
            markup_percent REAL DEFAULT 0,
            notes TEXT,
            total REAL NOT NULL,
            status TEXT DEFAULT 'Pending',
            ref TEXT,
            date TEXT,
            courier TEXT,
            tracking_number TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (customer_id) REFERENCES customers(id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS customer_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            payment_date TEXT NOT NULL,
            amount REAL NOT NULL,
            ref TEXT,
            description TEXT,
            receipt_url TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (customer_id) REFERENCES customers(id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS payment_allocations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            payment_id INTEGER NOT NULL,
            order_id TEXT NOT NULL,
            amount REAL NOT NULL,
            FOREIGN KEY (payment_id) REFERENCES customer_payments(id),
            FOREIGN KEY (order_id) REFERENCES orders(id)
        )
    ''')

    cursor.execute('CREATE INDEX IF NOT EXISTS idx_customer_payments_customer_date ON customer_payments(customer_id, payment_date)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_payment_allocations_payment_id ON payment_allocations(payment_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_payment_allocations_order_id ON payment_allocations(order_id)')

    # Add updated_at column to orders table if it doesn't exist (for backwards compatibility)
    try:
        cursor.execute("ALTER TABLE orders ADD COLUMN updated_at TEXT")
    except sqlite3.OperationalError as e:
        # Ignore error if column already exists
        if "duplicate column name" not in str(e).lower():
            print(f"Error altering orders table: {e}")

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id TEXT NOT NULL,
            sku TEXT,
            name TEXT,
            price REAL NOT NULL,
            qty INTEGER NOT NULL,
            img TEXT,
            FOREIGN KEY (order_id) REFERENCES orders(id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS wishlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            sku TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (customer_id) REFERENCES customers(id),
            UNIQUE(customer_id, sku)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS customer_addresses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            address TEXT NOT NULL,
            city TEXT,
            postcode TEXT,
            region TEXT,
            is_default INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (customer_id) REFERENCES customers(id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS cart_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (customer_id) REFERENCES customers(id),
            UNIQUE(customer_id, sku)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS order_trackings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id TEXT NOT NULL,
            courier TEXT,
            tracking_number TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (order_id) REFERENCES orders(id)
        )
    ''')

    cursor.execute("PRAGMA table_info(orders)")
    order_columns = [info['name'] for info in cursor.fetchall()]
    if 'date' not in order_columns:
        cursor.execute("ALTER TABLE orders ADD COLUMN date TEXT")
    if 'courier' not in order_columns:
        cursor.execute("ALTER TABLE orders ADD COLUMN courier TEXT")
    if 'tracking_number' not in order_columns:
        cursor.execute("ALTER TABLE orders ADD COLUMN tracking_number TEXT")
    if 'receipt_url' not in order_columns:
        cursor.execute("ALTER TABLE orders ADD COLUMN receipt_url TEXT")
    if 'is_dropship' not in order_columns:
        cursor.execute("ALTER TABLE orders ADD COLUMN is_dropship INTEGER DEFAULT 0")
    if 'dropship_order_id' not in order_columns:
        cursor.execute("ALTER TABLE orders ADD COLUMN dropship_order_id TEXT")
    if 'airway_bill_url' not in order_columns:
        cursor.execute("ALTER TABLE orders ADD COLUMN airway_bill_url TEXT")
    if 'delivery_method' not in order_columns:
        cursor.execute("ALTER TABLE orders ADD COLUMN delivery_method TEXT NOT NULL DEFAULT 'shipping'")
    if 'markup_percent' not in order_columns:
        cursor.execute("ALTER TABLE orders ADD COLUMN markup_percent REAL DEFAULT 0")

    cursor.execute("PRAGMA table_info(customers)")
    customer_columns = [info['name'] for info in cursor.fetchall()]
    # --- customers: statement / terms / opening balance ---
    if 'account_no' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN account_no TEXT")
    if 'terms_days' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN terms_days INTEGER DEFAULT 0")
    if 'opening_balance' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN opening_balance REAL DEFAULT 0")
    if 'sales_exec' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN sales_exec TEXT")
    if 'currency' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN currency TEXT DEFAULT 'RM'")

    if 'password_plain' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN password_plain TEXT")
        # Task 4: 数据迁移 (将现有测试数据的密码重置为明文 123456)
        default_pwd = '123456'
        default_hash = generate_password_hash(default_pwd)
        cursor.execute("UPDATE customers SET password_plain = ?, password_hash = ? WHERE password_plain IS NULL", (default_pwd, default_hash))
    if 'shop_url' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN shop_url TEXT")
    if 'visibility_restricted' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN visibility_restricted INTEGER DEFAULT 0")
    if 'allowed_brands' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN allowed_brands TEXT")
    if 'allowed_products' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN allowed_products TEXT")
    if 'price_view_type' not in customer_columns:
        cursor.execute("ALTER TABLE customers ADD COLUMN price_view_type TEXT DEFAULT 'live'")
    cursor.execute("UPDATE customers SET price_view_type = 'live' WHERE COALESCE(price_view_type, '') = ''")

    cursor.execute("PRAGMA table_info(brands)")
    brand_columns = [info['name'] for info in cursor.fetchall()]

    if 'status' not in brand_columns:
        cursor.execute("ALTER TABLE brands ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
    if 'description' not in brand_columns:
        cursor.execute("ALTER TABLE brands ADD COLUMN description TEXT NOT NULL DEFAULT ''")
    if 'created_at' not in brand_columns:
        cursor.execute("ALTER TABLE brands ADD COLUMN created_at TEXT")
        cursor.execute("UPDATE brands SET created_at = CURRENT_TIMESTAMP WHERE COALESCE(created_at, '') = ''")
    if 'updated_at' not in brand_columns:
        cursor.execute("ALTER TABLE brands ADD COLUMN updated_at TEXT")
        cursor.execute("UPDATE brands SET updated_at = CURRENT_TIMESTAMP WHERE COALESCE(updated_at, '') = ''")

    cursor.execute("PRAGMA table_info(products)")
    columns = [info['name'] for info in cursor.fetchall()]

    if 'sku' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN sku TEXT")
    if 'brand_id' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN brand_id INTEGER")
    if 'brand' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN brand TEXT")
    if 'barcode' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN barcode TEXT")
    if 'expiry_date' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN expiry_date TEXT")
    if 'image_url' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN image_url TEXT")
    if 'pdf_url' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN pdf_url TEXT")
    if 'pdf_name' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN pdf_name TEXT")
    if 'cost' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN cost REAL")
    if 'live_cost' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN live_cost REAL")
    if 'agent_cost' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN agent_cost REAL")
    if 'singapore_cost' not in columns:
        cursor.execute("ALTER TABLE products ADD COLUMN singapore_cost REAL")
    cursor.execute("UPDATE products SET live_cost = cost WHERE live_cost IS NULL AND cost IS NOT NULL")
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_products_brand_id ON products(brand_id)')

    cursor.execute('''
        INSERT OR IGNORE INTO brands (name)
        SELECT DISTINCT TRIM(brand)
        FROM products
        WHERE TRIM(COALESCE(brand, '')) != ''
    ''')
    cursor.execute('''
        UPDATE products
        SET brand_id = (
            SELECT b.id
            FROM brands b
            WHERE b.name = TRIM(products.brand) COLLATE NOCASE
            LIMIT 1
        )
        WHERE TRIM(COALESCE(brand, '')) != ''
          AND brand_id IS NULL
    ''')
    cursor.execute('''
        UPDATE products
        SET brand = (
            SELECT b.name
            FROM brands b
            WHERE b.id = products.brand_id
            LIMIT 1
        )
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

    # Idempotent: add mix_match column to promotions if not already present
    try:
        cursor.execute('ALTER TABLE promotions ADD COLUMN mix_match INTEGER NOT NULL DEFAULT 0')
    except Exception:
        pass  # column already exists
    try:
        cursor.execute("ALTER TABLE promotions ADD COLUMN lower_tier_stacking TEXT NOT NULL DEFAULT 'once_per_set'")
    except Exception:
        pass  # column already exists
    try:
        cursor.execute('ALTER TABLE promotion_tiers ADD COLUMN custom_label TEXT')
    except Exception:
        pass  # column already exists

    # Idempotent: relax NOT NULL on legacy columns (product_ids, config) so new inserts
    # can omit them.  SQLite cannot ALTER COLUMN, so we do a table-rebuild if needed.
    cursor.execute("PRAGMA table_info(promotions)")
    _promo_col_info = {r['name']: dict(r) for r in cursor.fetchall()}
    _product_ids_notnull = _promo_col_info.get('product_ids', {}).get('notnull', 0)
    _config_notnull = _promo_col_info.get('config', {}).get('notnull', 0)
    if _product_ids_notnull or _config_notnull:
        cursor.execute('SAVEPOINT rebuild_promotions')
        try:
            cursor.execute('DROP TABLE IF EXISTS promotions_new')
            cursor.execute('''
                CREATE TABLE promotions_new (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    name            TEXT NOT NULL,
                    type            TEXT NOT NULL,
                    mix_match       INTEGER NOT NULL DEFAULT 0,
                    product_ids     TEXT,
                    config          TEXT,
                    gift_product_id INTEGER,
                    start_time      TEXT,
                    end_time        TEXT,
                    is_active       INTEGER NOT NULL DEFAULT 1,
                    created_at      TEXT NOT NULL,
                    updated_at      TEXT NOT NULL
                )
            ''')
            cursor.execute('''
                INSERT INTO promotions_new
                    (id, name, type, mix_match, product_ids, config, gift_product_id,
                     start_time, end_time, is_active, created_at, updated_at)
                SELECT id, name, type,
                       COALESCE(mix_match, 0),
                       product_ids, config, gift_product_id,
                       start_time, end_time, is_active, created_at, updated_at
                FROM promotions
            ''')
            cursor.execute('DROP TABLE promotions')
            cursor.execute('ALTER TABLE promotions_new RENAME TO promotions')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_promotions_active ON promotions(is_active)')
            cursor.execute('RELEASE SAVEPOINT rebuild_promotions')
        except Exception as e:
            cursor.execute('ROLLBACK TO SAVEPOINT rebuild_promotions')
            print(f"Migration warning: promotions table rebuild failed: {e}")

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

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS promotion_tier_gifts (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            tier_id         INTEGER NOT NULL REFERENCES promotion_tiers(id) ON DELETE CASCADE,
            gift_qty        INTEGER NOT NULL,
            gift_product_id INTEGER REFERENCES products(id)
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_ptg_tier ON promotion_tier_gifts(tier_id)')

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
                    except Exception as e:
                        print(f"Migration warning: promo {promo_id} product {pid} skipped: {e}")
            except (TypeError, ValueError) as e:
                print(f"Migration warning: promo {promo_id} product_ids skipped: {e}")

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
            except (TypeError, ValueError, KeyError) as e:
                print(f"Migration warning: promo {promo_id} tiers skipped: {e}")
    # ── End migration ──────────────────────────────────────────────────────────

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

    # Insert or update initial user 'xiaofei.office@gmail.com' as default admin
    try:
        # 使用 INSERT OR REPLACE 确保该账号始终存在且 ID 为 1
        cursor.execute("INSERT OR REPLACE INTO users (id, username, password) VALUES (1, ?, ?)", ('xiaofei.office@gmail.com', '123456'))
        # 同时添加一个简单的用户名方便登录
        cursor.execute("INSERT OR IGNORE INTO users (username, password) VALUES (?, ?)", ('xiaofei', '123456'))
        conn.commit()
        print("Successfully initialized database and set/reset default admin user.")
    except sqlite3.Error as e:
        print(f"Database error: {e}")
    
    conn.close()

# Initialize the database unconditionally when the app is loaded by WSGI (e.g., PythonAnywhere)
init_db()

@app.route('/')
def index():
    return redirect('/customer/login.html')

@app.route('/admin')
def admin_index():
    return redirect('/admin/login')

@app.route('/admin/login')
def admin_login_page():
    return send_from_directory('templates', 'login.html')

@app.route('/dashboard.html')
def dashboard():
    return send_from_directory('templates', 'dashboard.html')

@app.route('/login.html')
def login_page():
    return send_from_directory('templates', 'login.html')

@app.route('/sidebar_top.html')
def sidebar_top():
    return send_from_directory('templates', 'sidebar_top.html')

@app.route('/users.html')
def users_page():
    return send_from_directory('templates', 'users.html')

@app.route('/settings.html')
def settings_page():
    return send_from_directory('templates', 'settings.html')

@app.route('/products.html')
def products_page():
    return send_from_directory('templates', 'products.html')

@app.route('/package.html')
def package_page():
    return send_from_directory('templates', 'package.html')

@app.route('/customers.html')
def customers_page():
    return send_from_directory('templates', 'customers.html')

@app.route('/payments.html')
def payments_page():
    return send_from_directory('templates', 'payments.html')

@app.route('/customer_detail.html')
def customer_detail_page():
    return send_from_directory('templates', 'customer_detail.html')

@app.route('/customer_statement.html')
def customer_statement_page():
    return send_from_directory('templates', 'customer_statement.html')

@app.route('/brands.html')
def brands_page():
    return send_from_directory('templates', 'brands.html')

@app.route('/product-form.html')
def product_form_page():
    return send_from_directory('templates', 'product-form.html')

@app.route('/order.html')
def order_page():
    return send_from_directory('templates', 'order.html')

@app.route('/order_detail.html')
def order_detail_page():
    return send_from_directory('templates', 'order_detail.html')

@app.route('/customer/accounts.html')
def accounts_page():
    return send_from_directory('templates/customer', 'accounts.html')

@app.route('/customer/login.html')
def customer_login_page():
    return send_from_directory('templates/customer', 'login.html')

@app.route('/customer/product.html')
def customer_product_page():
    return send_from_directory('templates/customer', 'product.html')

@app.route('/customer/order.html')
def customer_order_page():
    return send_from_directory('templates/customer', 'order.html')

@app.route('/customer/checkout.html')
def customer_checkout_page():
    return send_from_directory('templates/customer', 'checkout.html')

@app.route('/customer/invoice.html')
def customer_invoice_page():
    return send_from_directory('templates/customer', 'invoice.html')

@app.route('/customer/profile.html')
def customer_settings_page():
    return send_from_directory('templates/customer', 'profile.html')

@app.route('/customer/layout.html')
def customer_layout_page():
    return send_from_directory('templates/customer', 'layout.html')

@app.route('/customer/i18n.js')
def customer_i18n_js():
    return send_from_directory('templates/customer', 'i18n.js')

@app.route('/<path:path>')
def serve_static(path):
    return send_from_directory(app.root_path, path)

@app.route('/api/login', methods=['POST'])
def login():
    try:
        data = request.json
        if not data:
            return jsonify({"message": "Invalid request format"}), 400
            
        username = data.get('username')
        password = data.get('password')
        print(f"Login attempt: username='{username}', password='{password}'")
        
        if not username or not password:
            return jsonify({"message": "账号和密码不能为空"}), 400
        
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ? AND password = ?', 
                             (username, password)).fetchone()
        conn.close()
        
        if user:
            # 对于 ID 为 1 的主管理员，始终返回全权限
            permissions = user['permissions']
            if user['id'] == 1:
                permissions = "dashboard,products,brands,accounts,orders,customers,payments,settings"
            
            return jsonify({
                "message": "登录成功", 
                "user": {
                    "id": user['id'], 
                    "username": user['username'],
                    "permissions": permissions
                }
            }), 200
        else:
            return jsonify({"message": "账号或密码错误"}), 401
    except Exception as e:
        print(f"Login error: {str(e)}")
        return jsonify({"message": f"服务器内部错误: {str(e)}"}), 500

@app.route('/api/customer/login', methods=['POST'])
def customer_login():
    try:
        data = request.json
        if not data:
            return jsonify({"message": "Invalid request format"}), 400
            
        username = data.get('username')
        password = data.get('password')
        
        if not username or not password:
            return jsonify({"message": "账号和密码不能为空"}), 400
        
        conn = get_db_connection()
        customer = conn.execute('SELECT * FROM customers WHERE username = ?', (username,)).fetchone()
        conn.close()
        
        if customer and check_password_hash(customer['password_hash'], password):
            if customer['status'] != 'active':
                return jsonify({"message": "该账号已被禁用"}), 403
                
            session['customer_id'] = customer['id']
            session['customer_username'] = customer['username']
            
            return jsonify({
                "message": "登录成功", 
                "customer": serialize_customer(customer)
            }), 200
        else:
            return jsonify({"message": "账号或密码错误"}), 401
    except Exception as e:
        print(f"Customer login error: {str(e)}")
        return jsonify({"message": f"服务器内部错误: {str(e)}"}), 500

@app.route('/api/users', methods=['GET'])
def get_users():
    try:
        conn = get_db_connection()
        users = conn.execute('SELECT id, username, permissions FROM users').fetchall()
        conn.close()
        
        user_list = []
        for user in users:
            permissions = user['permissions']
            if user['id'] == 1:
                permissions = "dashboard,products,brands,accounts,orders,customers,payments,settings"
            user_list.append({
                "id": user['id'], 
                "username": user['username'],
                "permissions": permissions
            })
        return jsonify(user_list), 200
    except Exception as e:
        print(f"Get users error: {str(e)}")
        return jsonify({"message": f"获取用户列表失败: {str(e)}"}), 500

@app.route('/api/users', methods=['POST'])
def create_user():
    try:
        data = request.json
        if not data:
            return jsonify({"message": "Invalid request format"}), 400
            
        username = data.get('username')
        password = data.get('password')
        permissions = data.get('permissions', '') # 默认为空权限
        
        if not username or not password:
            return jsonify({"message": "账号和密码不能为空"}), 400
            
        # 简单的密码校验：长度至少6位
        if len(password) < 6:
            return jsonify({"message": "密码长度至少为6位"}), 400
            
        conn = get_db_connection()
        # 检查用户名是否已存在
        existing_user = conn.execute('SELECT id FROM users WHERE username = ?', (username,)).fetchone()
        if existing_user:
            conn.close()
            return jsonify({"message": "用户名已存在"}), 409
            
        cursor = conn.cursor()
        cursor.execute('INSERT INTO users (username, password, permissions) VALUES (?, ?, ?)', (username, password, permissions))
        conn.commit()
        new_id = cursor.lastrowid
        conn.close()
        
        return jsonify({
            "message": "用户创建成功",
            "user": {"id": new_id, "username": username, "permissions": permissions}
        }), 201
    except Exception as e:
        print(f"Create user error: {str(e)}")
        return jsonify({"message": f"创建用户失败: {str(e)}"}), 500

@app.route('/api/users/<int:user_id>', methods=['PUT'])
def update_user(user_id):
    try:
        data = request.json
        if not data:
            return jsonify({"message": "Invalid request format"}), 400
            
        username = data.get('username')
        password = data.get('password')
        permissions = data.get('permissions')
        
        if not username:
            return jsonify({"message": "用户名不能为空"}), 400
            
        # 保护主管理员权限不被修改
        if user_id == 1 and permissions is not None:
            permissions = "dashboard,products,brands,accounts,orders,customers,payments,settings"

        conn = get_db_connection()
        # 检查用户名是否已存在（排除当前用户）
        existing_user = conn.execute('SELECT id FROM users WHERE username = ? AND id != ?', (username, user_id)).fetchone()
        if existing_user:
            conn.close()
            return jsonify({"message": "用户名已存在"}), 409
            
        if password:
            if len(password) < 6:
                conn.close()
                return jsonify({"message": "密码长度至少为6位"}), 400
            if permissions is not None:
                conn.execute('UPDATE users SET username = ?, password = ?, permissions = ? WHERE id = ?', (username, password, permissions, user_id))
            else:
                conn.execute('UPDATE users SET username = ?, password = ? WHERE id = ?', (username, password, user_id))
        else:
            if permissions is not None:
                conn.execute('UPDATE users SET username = ?, permissions = ? WHERE id = ?', (username, permissions, user_id))
            else:
                conn.execute('UPDATE users SET username = ? WHERE id = ?', (username, user_id))
            
        conn.commit()
        conn.close()
        
        return jsonify({"message": "用户信息更新成功"}), 200
    except Exception as e:
        print(f"Update user error: {str(e)}")
        return jsonify({"message": f"更新用户失败: {str(e)}"}), 500

@app.route('/api/users/<int:user_id>', methods=['DELETE'])
def delete_user(user_id):
    try:
        # 保护主管理员账号 (ID: 1) 不被删除
        if user_id == 1:
            return jsonify({"message": "禁止删除主管理员账号"}), 403
            
        conn = get_db_connection()
        conn.execute('DELETE FROM users WHERE id = ?', (user_id,))
        conn.commit()
        conn.close()
        
        return jsonify({"message": "用户已成功删除"}), 200
    except Exception as e:
        print(f"Delete user error: {str(e)}")
        return jsonify({"message": f"删除用户失败: {str(e)}"}), 500

@app.route('/api/user/permissions', methods=['GET'])
def get_user_permissions():
    try:
        username = request.args.get('username')
        if not username:
            return jsonify({"message": "用户名不能为空"}), 400
            
        conn = get_db_connection()
        user = conn.execute('SELECT id, permissions FROM users WHERE username = ?', (username,)).fetchone()
        conn.close()
        
        if user:
            permissions = user['permissions']
            if user['id'] == 1:
                permissions = "dashboard,products,brands,accounts,orders,customers,payments,settings"
            return jsonify({"permissions": permissions}), 200
        else:
            return jsonify({"message": "用户不存在"}), 404
    except Exception as e:
        print(f"Get permissions error: {str(e)}")
        return jsonify({"message": f"同步权限失败: {str(e)}"}), 500

@app.route('/api/customers', methods=['GET'])
def get_customers():
    try:
        keyword = normalize_text(request.args.get('keyword'))
        status = normalize_text(request.args.get('status'))
        conditions = []
        params = []

        if keyword:
            conditions.append('(company_name LIKE ? OR contact_name LIKE ? OR username LIKE ?)')
            params.extend([f'%{keyword}%', f'%{keyword}%', f'%{keyword}%'])
        if status:
            conditions.append('status = ?')
            params.append(status)

        query = 'SELECT * FROM customers'
        if conditions:
            query += ' WHERE ' + ' AND '.join(conditions)
        query += ' ORDER BY id DESC'

        conn = get_db_connection()
        customers = conn.execute(query, params).fetchall()
        conn.close()

        return jsonify([serialize_customer(c) for c in customers]), 200
    except Exception as e:
        print(f"Get customers error: {str(e)}")
        return jsonify({"message": f"获取账户列表失败: {str(e)}"}), 500

@app.route('/api/customers', methods=['POST'])
def create_customer():
    try:
        data = request.get_json(silent=True) or {}
        company_name = normalize_text(data.get('company_name'))
        contact_name = normalize_text(data.get('contact_name'))
        username = normalize_text(data.get('username'))
        password = data.get('password')
        phone = normalize_text(data.get('phone'))
        status = normalize_text(data.get('status')) or 'active'
        shop_url = normalize_text(data.get('shop_url'))
        price_view_type = normalize_price_view_type(data.get('price_view_type'))

        if not company_name or not contact_name or not username or not password:
            return jsonify({"message": "公司名、联系人、账号和密码不能为空"}), 400

        if status not in {'active', 'inactive'}:
            return jsonify({"message": "状态无效"}), 400

        password_hash = generate_password_hash(password)

        conn = get_db_connection()
        existing_user = conn.execute('SELECT id FROM customers WHERE username = ?', (username,)).fetchone()
        if existing_user:
            conn.close()
            return jsonify({"message": "账号已存在"}), 409

        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO customers (company_name, contact_name, username, password_hash, password_plain, phone, status, shop_url, price_view_type)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (company_name, contact_name, username, password_hash, password, phone, status, shop_url, price_view_type))
        conn.commit()
        customer_id = cursor.lastrowid
        customer = conn.execute('SELECT * FROM customers WHERE id = ?', (customer_id,)).fetchone()
        conn.close()

        return jsonify({
            "message": "账户创建成功",
            "customer": serialize_customer(customer)
        }), 201
    except Exception as e:
        print(f"Create customer error: {str(e)}")
        return jsonify({"message": f"创建账户失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>', methods=['GET'])
def get_customer(customer_id):
    try:
        conn = get_db_connection()
        customer = conn.execute('SELECT * FROM customers WHERE id = ?', (customer_id,)).fetchone()
        conn.close()

        if not customer:
            return jsonify({"message": "账户不存在"}), 404

        return jsonify({
            "message": "获取成功",
            "customer": serialize_customer(customer)
        }), 200
    except Exception as e:
        print(f"Get customer error: {str(e)}")
        return jsonify({"message": f"获取账户信息失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>', methods=['PUT'])
def update_customer(customer_id):
    try:
        data = request.get_json(silent=True) or {}
        conn = get_db_connection()
        current_customer = conn.execute('SELECT * FROM customers WHERE id = ?', (customer_id,)).fetchone()
        if not current_customer:
            conn.close()
            return jsonify({"message": "账户不存在"}), 404

        company_name = normalize_text(data.get('company_name')) or current_customer['company_name']
        contact_name = normalize_text(data.get('contact_name')) or current_customer['contact_name']
        username = normalize_text(data.get('username')) or current_customer['username']
        phone = normalize_text(data.get('phone')) if 'phone' in data else current_customer['phone']
        status = normalize_text(data.get('status')) or current_customer['status']
        shop_url = normalize_text(data.get('shop_url')) if 'shop_url' in data else current_customer['shop_url']
        price_view_type = normalize_price_view_type(data.get('price_view_type') if 'price_view_type' in data else current_customer['price_view_type'])
        password = data.get('password')

        if not company_name or not contact_name or not username:
            conn.close()
            return jsonify({"message": "公司名、联系人和账号不能为空"}), 400

        if status not in {'active', 'inactive'}:
            conn.close()
            return jsonify({"message": "状态无效"}), 400

        duplicated_user = conn.execute('''
            SELECT id FROM customers WHERE username = ? AND id != ?
        ''', (username, customer_id)).fetchone()
        if duplicated_user:
            conn.close()
            return jsonify({"message": "账号已存在"}), 409

        if password:
            password_hash = generate_password_hash(password)
            conn.execute('''
                UPDATE customers
                SET company_name = ?, contact_name = ?, username = ?, password_hash = ?, password_plain = ?, phone = ?, status = ?, shop_url = ?, price_view_type = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (company_name, contact_name, username, password_hash, password, phone, status, shop_url, price_view_type, customer_id))
        else:
            conn.execute('''
                UPDATE customers
                SET company_name = ?, contact_name = ?, username = ?, phone = ?, status = ?, shop_url = ?, price_view_type = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (company_name, contact_name, username, phone, status, shop_url, price_view_type, customer_id))
            
        conn.commit()
        updated_customer = conn.execute('SELECT * FROM customers WHERE id = ?', (customer_id,)).fetchone()
        conn.close()

        return jsonify({
            "message": "账户信息更新成功",
            "customer": serialize_customer(updated_customer)
        }), 200
    except Exception as e:
        print(f"Update customer error: {str(e)}")
        return jsonify({"message": f"更新账户信息失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>/visibility', methods=['PUT'])
def update_customer_visibility(customer_id):
    try:
        data = request.get_json(silent=True) or {}
        visibility_restricted = int(data.get('visibility_restricted', 0))
        allowed_brands = normalize_text(data.get('allowed_brands'))
        allowed_products = normalize_text(data.get('allowed_products'))

        conn = get_db_connection()
        customer = conn.execute('SELECT id FROM customers WHERE id = ?', (customer_id,)).fetchone()
        if not customer:
            conn.close()
            return jsonify({"message": "账户不存在"}), 404

        conn.execute('''
            UPDATE customers 
            SET visibility_restricted = ?, allowed_brands = ?, allowed_products = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (visibility_restricted, allowed_brands, allowed_products, customer_id))
        
        conn.commit()
        updated_customer = conn.execute('SELECT * FROM customers WHERE id = ?', (customer_id,)).fetchone()
        conn.close()

        return jsonify({
            "message": "可见权限更新成功",
            "customer": serialize_customer(updated_customer)
        }), 200
    except Exception as e:
        print(f"Update customer visibility error: {str(e)}")
        return jsonify({"message": f"更新可见权限失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>', methods=['DELETE'])
def delete_customer(customer_id):
    try:
        conn = get_db_connection()
        customer = conn.execute('SELECT id FROM customers WHERE id = ?', (customer_id,)).fetchone()
        if not customer:
            conn.close()
            return jsonify({"message": "账户不存在"}), 404

        conn.execute('DELETE FROM customers WHERE id = ?', (customer_id,))
        conn.commit()
        conn.close()

        return jsonify({"message": "账户删除成功"}), 200
    except Exception as e:
        print(f"Delete customer error: {str(e)}")
        return jsonify({"message": f"删除账户失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>/pricing', methods=['GET'])
def get_customer_pricing(customer_id):
    try:
        conn = get_db_connection()
        pricing = conn.execute('''
            SELECT product_id, custom_price, end_time
            FROM customer_product_pricing
            WHERE customer_id = ? AND status = 'active'
        ''', (customer_id,)).fetchall()
        conn.close()
        
        now_str = get_malaysia_time()
        result = {}
        for row in pricing:
            if row['end_time'] and row['end_time'] < now_str:
                continue
            result[str(row['product_id'])] = row['custom_price']
            
        return jsonify(result), 200
    except Exception as e:
        print(f"Get customer pricing error: {str(e)}")
        return jsonify({"message": f"获取客户定价失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>/custom_prices_list', methods=['GET'])
def get_customer_custom_prices_list(customer_id):
    try:
        conn = get_db_connection()
        products = conn.execute('''
            SELECT p.id, p.name, p.sku, p.image_url, COALESCE(p.live_cost, p.cost) as original_cost,
                   cpp.custom_price, cpp.start_time, cpp.end_time, cpp.status as cpp_status, cpp.created_at
            FROM customer_product_pricing cpp
            JOIN products p ON cpp.product_id = p.id
            WHERE cpp.customer_id = ?
            ORDER BY cpp.updated_at DESC
        ''', (customer_id,)).fetchall()
        conn.close()
        
        now_str = get_malaysia_time()
        result = []
        for row in products:
            item = dict(row)
            if item['cpp_status'] == 'cancelled':
                item['status'] = 'expired'
                item['display_status'] = '已取消'
            elif item['cpp_status'] == 'replaced':
                item['status'] = 'expired'
                item['display_status'] = '已覆盖'
            elif item['end_time'] and item['end_time'] < now_str:
                item['status'] = 'expired'
                item['display_status'] = '已结束'
            else:
                item['status'] = 'active'
                item['display_status'] = '生效中'
            result.append(item)
            
        return jsonify(result), 200
    except Exception as e:
        print(f"Get customer custom prices list error: {str(e)}")
        return jsonify({"message": f"获取客户指定定价列表失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>/pricing', methods=['POST'])
def update_customer_pricing(customer_id):
    try:
        data = request.get_json(silent=True) or {}
        product_id = data.get('product_id')
        custom_price = data.get('custom_price')
        start_time = data.get('start_time')
        end_time = data.get('end_time')
        
        if start_time:
            start_time = start_time.replace('T', ' ')
        if end_time:
            end_time = end_time.replace('T', ' ')
        
        if product_id is None or custom_price is None:
            return jsonify({"message": "商品ID和成本不能为空"}), 400
            
        conn = get_db_connection()
        now_str = get_malaysia_time()
        conn.execute('''
            UPDATE customer_product_pricing 
            SET status = 'replaced', updated_at = ? 
            WHERE customer_id = ? AND product_id = ? AND status = 'active'
        ''', (now_str, customer_id, product_id))
        
        conn.execute('''
            INSERT INTO customer_product_pricing 
            (customer_id, product_id, custom_price, start_time, end_time, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'active', ?, ?)
        ''', (customer_id, product_id, custom_price, start_time, end_time, now_str, now_str))
        conn.commit()
        conn.close()
        
        return jsonify({"message": "成本更新成功"}), 200
    except Exception as e:
        print(f"Update customer pricing error: {str(e)}")
        return jsonify({"message": f"更新客户定价失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>/pricing/<int:product_id>', methods=['DELETE'])
def delete_customer_pricing(customer_id, product_id):
    try:
        conn = get_db_connection()
        now_str = get_malaysia_time()
        conn.execute('''
            UPDATE customer_product_pricing
            SET status = 'cancelled', updated_at = ?
            WHERE customer_id = ? AND product_id = ? AND status = 'active'
        ''', (now_str, customer_id, product_id))
        conn.commit()
        conn.close()
        
        return jsonify({"message": "自定义成本已移除"}), 200
    except Exception as e:
        print(f"Delete customer pricing error: {str(e)}")
        return jsonify({"message": f"移除客户定价失败: {str(e)}"}), 500

@app.route('/api/brands', methods=['GET'])
def get_brands():
    try:
        keyword = normalize_text(request.args.get('keyword'))
        status = normalize_text(request.args.get('status'))
        conditions = []
        params = []

        if keyword:
            conditions.append('b.name LIKE ?')
            params.append(f'%{keyword}%')
        if status:
            conditions.append('b.status = ?')
            params.append(status)

        query = '''
            SELECT b.id, b.name, b.status, b.description, b.created_at, b.updated_at,
                   COUNT(p.id) AS product_count
            FROM brands b
            LEFT JOIN products p ON p.brand_id = b.id
        '''
        if conditions:
            query += ' WHERE ' + ' AND '.join(conditions)
        query += '''
            GROUP BY b.id, b.name, b.status, b.description, b.created_at, b.updated_at
            ORDER BY b.name COLLATE NOCASE ASC, b.id ASC
        '''

        conn = get_db_connection()
        brands = conn.execute(query, params).fetchall()
        conn.close()

        return jsonify([serialize_brand(brand) for brand in brands]), 200
    except Exception as e:
        print(f"Get brands error: {str(e)}")
        return jsonify({"message": f"获取品牌列表失败: {str(e)}"}), 500

@app.route('/api/brands', methods=['POST'])
def create_brand():
    try:
        data = request.get_json(silent=True) or {}
        name = normalize_text(data.get('name'))
        status = normalize_text(data.get('status')) or 'active'
        description = normalize_text(data.get('description'))

        if not name:
            return jsonify({"message": "品牌名称不能为空"}), 400
        if status not in {'active', 'inactive'}:
            return jsonify({"message": "品牌状态无效"}), 400

        conn = get_db_connection()
        existing_brand = find_brand_by_name(conn, name)
        if existing_brand:
            conn.close()
            return jsonify({"message": "品牌名称已存在"}), 409

        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO brands (name, status, description)
            VALUES (?, ?, ?)
        ''', (name, status, description))
        conn.commit()
        brand_id = cursor.lastrowid
        brand = conn.execute('''
            SELECT id, name, status, description, created_at, updated_at, 0 AS product_count
            FROM brands
            WHERE id = ?
        ''', (brand_id,)).fetchone()
        conn.close()

        return jsonify({
            "message": "品牌创建成功",
            "brand": serialize_brand(brand)
        }), 201
    except Exception as e:
        print(f"Create brand error: {str(e)}")
        return jsonify({"message": f"创建品牌失败: {str(e)}"}), 500

@app.route('/api/brands/<int:brand_id>', methods=['GET'])
def get_brand(brand_id):
    try:
        conn = get_db_connection()
        brand = conn.execute('''
            SELECT b.id, b.name, b.status, b.description, b.created_at, b.updated_at,
                   COUNT(p.id) AS product_count
            FROM brands b
            LEFT JOIN products p ON p.brand_id = b.id
            WHERE b.id = ?
            GROUP BY b.id, b.name, b.status, b.description, b.created_at, b.updated_at
        ''', (brand_id,)).fetchone()
        conn.close()

        if not brand:
            return jsonify({"message": "品牌不存在"}), 404

        return jsonify(serialize_brand(brand)), 200
    except Exception as e:
        print(f"Get brand error: {str(e)}")
        return jsonify({"message": f"获取品牌失败: {str(e)}"}), 500

@app.route('/api/brands/<int:brand_id>', methods=['PUT'])
def update_brand(brand_id):
    try:
        data = request.get_json(silent=True) or {}
        conn = get_db_connection()
        current_brand = find_brand_by_id(conn, brand_id)
        if not current_brand:
            conn.close()
            return jsonify({"message": "品牌不存在"}), 404

        name = normalize_text(data.get('name')) or current_brand['name']
        status = normalize_text(data.get('status')) or current_brand['status']
        description = normalize_text(data.get('description')) if 'description' in data else current_brand['description']

        if not name:
            conn.close()
            return jsonify({"message": "品牌名称不能为空"}), 400
        if status not in {'active', 'inactive'}:
            conn.close()
            return jsonify({"message": "品牌状态无效"}), 400

        duplicated_brand = conn.execute('''
            SELECT id
            FROM brands
            WHERE name = ? COLLATE NOCASE
              AND id != ?
        ''', (name, brand_id)).fetchone()
        if duplicated_brand:
            conn.close()
            return jsonify({"message": "品牌名称已存在"}), 409

        conn.execute('''
            UPDATE brands
            SET name = ?, status = ?, description = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (name, status, description, brand_id))
        conn.execute('UPDATE products SET brand = ? WHERE brand_id = ?', (name, brand_id))
        conn.commit()

        brand = conn.execute('''
            SELECT b.id, b.name, b.status, b.description, b.created_at, b.updated_at,
                   COUNT(p.id) AS product_count
            FROM brands b
            LEFT JOIN products p ON p.brand_id = b.id
            WHERE b.id = ?
            GROUP BY b.id, b.name, b.status, b.description, b.created_at, b.updated_at
        ''', (brand_id,)).fetchone()
        conn.close()

        return jsonify({
            "message": "品牌更新成功",
            "brand": serialize_brand(brand)
        }), 200
    except Exception as e:
        print(f"Update brand error: {str(e)}")
        return jsonify({"message": f"更新品牌失败: {str(e)}"}), 500

@app.route('/api/brands/<int:brand_id>', methods=['DELETE'])
def delete_brand(brand_id):
    try:
        conn = get_db_connection()
        brand = find_brand_by_id(conn, brand_id)
        if not brand:
            conn.close()
            return jsonify({"message": "品牌不存在"}), 404

        in_use = conn.execute('SELECT COUNT(1) AS total FROM products WHERE brand_id = ?', (brand_id,)).fetchone()
        if in_use['total'] > 0:
            conn.close()
            return jsonify({"message": f"该品牌下仍有关联商品 {in_use['total']} 个，无法删除"}), 409

        conn.execute('DELETE FROM brands WHERE id = ?', (brand_id,))
        conn.commit()
        conn.close()

        return jsonify({"message": "品牌删除成功"}), 200
    except Exception as e:
        print(f"Delete brand error: {str(e)}")
        return jsonify({"message": f"删除品牌失败: {str(e)}"}), 500

@app.route('/api/products', methods=['GET'])
def get_products():
    try:
        page = request.args.get('page', type=int)
        limit = request.args.get('limit', type=int)
        keyword = request.args.get('keyword', default='')
        status = request.args.get('status', default='all')
        brand = request.args.get('brand', default='all')
        customer_id = request.args.get('customer_id', type=int)
        exclude_inactive_brands = request.args.get('exclude_inactive_brands', 'false').lower() == 'true'
        ids_str = request.args.get('ids', type=str)

        conn = get_db_connection()
        
        base_query = ' FROM products p LEFT JOIN brands b ON b.id = p.brand_id '
        params = []
        if customer_id:
            customer_info = conn.execute(
                'SELECT visibility_restricted, allowed_brands, allowed_products, price_view_type FROM customers WHERE id = ?',
                (customer_id,)
            ).fetchone()
            
        base_query += ' WHERE 1=1 '
        
        if exclude_inactive_brands:
            base_query += " AND (b.status = 'active' OR b.id IS NULL) "
        
        if customer_id and customer_info and customer_info['visibility_restricted']:
            allowed_brands_str = customer_info['allowed_brands'] or ''
            allowed_products_str = customer_info['allowed_products'] or ''
            
            brand_ids = [bid.strip() for bid in allowed_brands_str.split(',') if bid.strip()]
            product_ids = [pid.strip() for pid in allowed_products_str.split(',') if pid.strip()]
            
            if brand_ids or product_ids:
                visibility_conditions = []
                if brand_ids:
                    placeholders = ','.join(['?'] * len(brand_ids))
                    visibility_conditions.append(f'p.brand_id IN ({placeholders})')
                    params.extend(brand_ids)
                if product_ids:
                    placeholders = ','.join(['?'] * len(product_ids))
                    visibility_conditions.append(f'p.id IN ({placeholders})')
                    params.extend(product_ids)
                
                base_query += f" AND ({' OR '.join(visibility_conditions)}) "
            else:
                base_query += " AND 1=0 "
        
        if keyword:
            base_query += ' AND (p.name LIKE ? OR p.sku LIKE ? OR p.barcode LIKE ?)'
            params.extend([f'%{keyword}%', f'%{keyword}%', f'%{keyword}%'])
            
        if ids_str:
            ids_list = [i.strip() for i in ids_str.split(',') if i.strip().isdigit()]
            if ids_list:
                placeholders = ','.join(['?'] * len(ids_list))
                base_query += f' AND p.id IN ({placeholders})'
                params.extend(ids_list)
            else:
                base_query += ' AND 1=0'
            
        if status != 'all':
            base_query += ' AND p.status = ?'
            params.append(status)
            
        if brand != 'all':
            if brand == 'unassigned':
                base_query += ' AND (p.brand_id IS NULL AND (p.brand IS NULL OR p.brand = ""))'
            else:
                base_query += ' AND p.brand_id = ?'
                params.append(brand)

        if page is not None and limit is not None:
            count_query = 'SELECT COUNT(p.id) ' + base_query
            total = conn.execute(count_query, params).fetchone()[0]
            
            # Get brand counts based on keyword and status (ignoring brand filter)
            brand_count_query = '''
                SELECT p.brand_id, p.brand, COUNT(p.id) as count
                FROM products p
                LEFT JOIN brands b ON b.id = p.brand_id
                WHERE 1=1
            '''
            brand_params = []
            if keyword:
                brand_count_query += ' AND (p.name LIKE ? OR p.sku LIKE ? OR p.barcode LIKE ?)'
                brand_params.extend([f'%{keyword}%', f'%{keyword}%', f'%{keyword}%'])
            if status != 'all':
                brand_count_query += ' AND p.status = ?'
                brand_params.append(status)
            brand_count_query += ' GROUP BY p.brand_id, p.brand'
            
            brand_counts_rows = conn.execute(brand_count_query, brand_params).fetchall()
            brand_counts = {}
            unassigned_count = 0
            for row in brand_counts_rows:
                if row['brand_id']:
                    brand_counts[str(row['brand_id'])] = row['count']
                elif not row['brand']:
                    unassigned_count += row['count']
            if unassigned_count > 0:
                brand_counts['unassigned'] = unassigned_count
            
            data_query = f'''
                SELECT p.id, p.name, p.price, p.cost, p.live_cost, p.agent_cost, p.singapore_cost, p.stock, p.status, p.description, p.sku,
                       p.brand_id, p.brand, COALESCE(b.name, p.brand) AS brand_name,
                       b.status AS brand_status, p.barcode, p.expiry_date, p.image_url, p.pdf_url, p.pdf_name
            ''' + base_query + ' ORDER BY p.id DESC LIMIT ? OFFSET ?'
            
            data_params = list(params)
            data_params.extend([limit, (page - 1) * limit])
            products = conn.execute(data_query, data_params).fetchall()

            product_list = []
            for product in products:
                item = serialize_product(product)
                if customer_id:
                    final_cost, price_view_type, missing_required_price = resolve_customer_product_price(conn, product, customer_id)
                    item['cost'] = final_cost
                    item['price_view_type'] = price_view_type
                    item['missing_required_price'] = missing_required_price
                else:
                    item['cost'] = item['live_cost']
                    item['price_view_type'] = 'live'
                    item['missing_required_price'] = False
                product_list.append(item)
            conn.close()
            total_pages = (total + limit - 1) // limit if limit > 0 else 1
            
            return jsonify({
                "data": product_list,
                "pagination": {
                    "total": total,
                    "page": page,
                    "limit": limit,
                    "total_pages": total_pages
                },
                "brand_counts": brand_counts
            }), 200
        else:
            # Fallback for when pagination is not requested
            data_query = f'''
                SELECT p.id, p.name, p.price, p.cost, p.live_cost, p.agent_cost, p.singapore_cost, p.stock, p.status, p.description, p.sku,
                       p.brand_id, p.brand, COALESCE(b.name, p.brand) AS brand_name,
                       b.status AS brand_status, p.barcode, p.expiry_date, p.image_url, p.pdf_url, p.pdf_name
            ''' + base_query + ' ORDER BY p.id DESC'
            data_params = list(params)
            products = conn.execute(data_query, data_params).fetchall()

            product_list = []
            for product in products:
                item = serialize_product(product)
                if customer_id:
                    final_cost, price_view_type, missing_required_price = resolve_customer_product_price(conn, product, customer_id)
                    item['cost'] = final_cost
                    item['price_view_type'] = price_view_type
                    item['missing_required_price'] = missing_required_price
                else:
                    item['cost'] = item['live_cost']
                    item['price_view_type'] = 'live'
                    item['missing_required_price'] = False
                product_list.append(item)
            conn.close()
            return jsonify({
                "data": product_list,
                "pagination": {
                    "total": len(product_list),
                    "page": 1,
                    "limit": len(product_list),
                    "total_pages": 1
                }
            }), 200
            
    except Exception as e:
        print(f"Get products error: {str(e)}")
        return jsonify({"message": f"获取商品列表失败: {str(e)}"}), 500

@app.route('/api/products', methods=['POST'])
def create_product():
    conn = None
    try:
        data = request.get_json(silent=True) or {}
        if not data:
            return jsonify({"message": "请求数据不能为空"}), 400
        name = data.get('name')
        price = data.get('price')
        live_cost = data.get('live_cost')
        agent_cost = data.get('agent_cost')
        singapore_cost = data.get('singapore_cost')
        stock = data.get('stock', 0)
        status = data.get('status', 'active')
        description = data.get('description', '')
        sku = data.get('sku', '')
        barcode = data.get('barcode', '')
        expiry_date = data.get('expiry_date', '')
        image_url = data.get('image_url', '')
        pdf_url = data.get('pdf_url', '')
        pdf_name = data.get('pdf_name', '')
        
        if not name or price is None or live_cost is None:
            return jsonify({"message": "商品名称、建议售价和直播成本不能为空"}), 400

        conn = get_db_connection()
        brand_id, brand_name = resolve_product_brand(conn, data)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO products (name, price, cost, live_cost, agent_cost, singapore_cost, stock, status, description, sku, brand_id, brand, barcode, expiry_date, image_url, pdf_url, pdf_name)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (name, price, live_cost, live_cost, agent_cost, singapore_cost, stock, status, description, sku, brand_id, brand_name, barcode, expiry_date, image_url, pdf_url, pdf_name))
        conn.commit()
        new_id = cursor.lastrowid
        conn.close()
        conn = None
        return jsonify({"message": "商品创建成功", "id": new_id}), 201
    except ValueError as e:
        if conn:
            conn.close()
        return jsonify({"message": str(e)}), 400
    except Exception as e:
        if conn:
            conn.close()
        print(f"Create product error: {str(e)}")
        return jsonify({"message": f"创建商品失败: {str(e)}"}), 500

@app.route('/api/products/<int:product_id>', methods=['GET'])
def get_product(product_id):
    try:
        customer_id = request.args.get('customer_id', type=int)
        conn = get_db_connection()
        product = get_product_with_brand(conn, product_id)
        
        if not product:
            conn.close()
            return jsonify({"message": "商品不存在"}), 404
            
        result = serialize_product(product)
        result['cost'] = result['live_cost']
        result['original_cost'] = result['live_cost']
        result['price_view_type'] = 'live'
        result['missing_required_price'] = False
        
        if customer_id:
            final_cost, price_view_type, missing_required_price = resolve_customer_product_price(conn, product, customer_id)
            result['cost'] = final_cost
            result['price_view_type'] = price_view_type
            result['missing_required_price'] = missing_required_price
            pricing = conn.execute('''
                SELECT custom_price, start_time, end_time
                FROM customer_product_pricing
                WHERE customer_id = ? AND product_id = ? AND status = 'active'
                ORDER BY id DESC LIMIT 1
            ''', (customer_id, product_id)).fetchone()
            if pricing:
                result['custom_price'] = pricing['custom_price']
                result['start_time'] = pricing['start_time']
                result['end_time'] = pricing['end_time']
                now_str = get_malaysia_time()
                is_valid = True
                if pricing['start_time'] and pricing['start_time'] > now_str:
                    is_valid = False
                if pricing['end_time'] and pricing['end_time'] < now_str:
                    is_valid = False
                if not is_valid and pricing['end_time'] and pricing['end_time'] < now_str:
                    result['custom_price'] = None
                    result['start_time'] = None
                    result['end_time'] = None
            else:
                result['custom_price'] = None
                result['start_time'] = None
                result['end_time'] = None
                
        conn.close()
        return jsonify(result), 200
    except Exception as e:
        print(f"Get product error: {str(e)}")
        return jsonify({"message": f"获取商品信息失败: {str(e)}"}), 500

@app.route('/api/products/<int:product_id>/status', methods=['PUT'])
def update_product_status(product_id):
    try:
        data = request.get_json(silent=True) or {}
        status = normalize_text(data.get('status'))

        if status not in {'active', 'inactive'}:
            return jsonify({"message": "商品状态无效"}), 400

        conn = get_db_connection()
        product = get_product_with_brand(conn, product_id)
        if not product:
            conn.close()
            return jsonify({"message": "商品不存在"}), 404

        conn.execute('UPDATE products SET status = ? WHERE id = ?', (status, product_id))
        conn.commit()
        updated_product = get_product_with_brand(conn, product_id)
        conn.close()

        action_text = '上架' if status == 'active' else '下架'
        return jsonify({
            "message": f"商品已{action_text}",
            "product": serialize_product(updated_product)
        }), 200
    except Exception as e:
        print(f"Update product status error: {str(e)}")
        return jsonify({"message": f"更新商品状态失败: {str(e)}"}), 500

@app.route('/api/products/<int:product_id>', methods=['PUT'])
def update_product(product_id):
    conn = None
    try:
        data = request.get_json(silent=True) or {}
        if not data:
            return jsonify({"message": "请求数据不能为空"}), 400
        name = data.get('name')
        price = data.get('price')
        live_cost = data.get('live_cost')
        agent_cost = data.get('agent_cost')
        singapore_cost = data.get('singapore_cost')
        stock = data.get('stock', 0)
        status = data.get('status', 'active')
        description = data.get('description', '')
        sku = data.get('sku', '')
        barcode = data.get('barcode', '')
        expiry_date = data.get('expiry_date', '')
        image_url = data.get('image_url', '')
        pdf_url = data.get('pdf_url', '')
        pdf_name = data.get('pdf_name', '')

        if not name or price is None or live_cost is None:
            return jsonify({"message": "商品名称、建议售价和直播成本不能为空"}), 400

        conn = get_db_connection()
        current_product = conn.execute('SELECT image_url, pdf_url FROM products WHERE id = ?', (product_id,)).fetchone()
        if not current_product:
            conn.close()
            return jsonify({"message": "商品不存在"}), 404

        old_image_url = current_product['image_url'] or ''
        old_pdf_url = current_product['pdf_url'] or ''
        brand_id, brand_name = resolve_product_brand(conn, data)
        conn.execute('''
            UPDATE products 
            SET name = ?, price = ?, cost = ?, live_cost = ?, agent_cost = ?, singapore_cost = ?, stock = ?, status = ?, description = ?, sku = ?, brand_id = ?, brand = ?, barcode = ?, expiry_date = ?, image_url = ?, pdf_url = ?, pdf_name = ?
            WHERE id = ?
        ''', (name, price, live_cost, live_cost, agent_cost, singapore_cost, stock, status, description, sku, brand_id, brand_name, barcode, expiry_date, image_url, pdf_url, pdf_name, product_id))
        conn.commit()
        conn.close()
        conn = None

        if old_image_url and old_image_url != image_url:
            delete_product_image_file(old_image_url)

        if old_pdf_url and old_pdf_url != pdf_url:
            delete_product_pdf_file(old_pdf_url)

        return jsonify({"message": "商品更新成功"}), 200
    except ValueError as e:
        if conn:
            conn.close()
        return jsonify({"message": str(e)}), 400
    except Exception as e:
        if conn:
            conn.close()
        print(f"Update product error: {str(e)}")
        return jsonify({"message": f"更新商品失败: {str(e)}"}), 500

@app.route('/api/products/<int:product_id>', methods=['DELETE'])
def delete_product(product_id):
    try:
        conn = get_db_connection()
        product = conn.execute('SELECT image_url, pdf_url FROM products WHERE id = ?', (product_id,)).fetchone()
        if not product:
            conn.close()
            return jsonify({"message": "商品不存在"}), 404

        conn.execute('DELETE FROM products WHERE id = ?', (product_id,))
        conn.commit()
        conn.close()

        delete_product_image_file(product['image_url'])
        delete_product_pdf_file(product['pdf_url'])

        return jsonify({"message": "商品已成功删除"}), 200
    except Exception as e:
        print(f"Delete product error: {str(e)}")
        return jsonify({"message": f"删除商品失败: {str(e)}"}), 500

@app.route('/api/products/export', methods=['POST'])
def export_products():
    try:
        data = request.get_json(silent=True) or {}
        ids = data.get('ids', [])
        keyword = normalize_text(data.get('keyword', ''))
        status = normalize_text(data.get('status', 'all'))
        brand = normalize_text(data.get('brand', 'all'))
        conn = get_db_connection()
        params = []
        base_query = ' FROM products p LEFT JOIN brands b ON b.id = p.brand_id '
        base_query += ' WHERE 1=1 '
        
        if ids:
            placeholders = ', '.join(['?'] * len(ids))
            base_query += f' AND p.id IN ({placeholders}) '
            params.extend(ids)
        else:
            if keyword:
                base_query += ' AND (p.name LIKE ? OR p.sku LIKE ? OR p.barcode LIKE ?)'
                params.extend([f'%{keyword}%', f'%{keyword}%', f'%{keyword}%'])
                
            if status != 'all':
                base_query += ' AND p.status = ?'
                params.append(status)
                
            if brand != 'all':
                if brand == 'unassigned':
                    base_query += ' AND (p.brand_id IS NULL AND (p.brand IS NULL OR p.brand = ""))'
                else:
                    base_query += ' AND p.brand_id = ?'
                    params.append(brand)
                    
        data_query = f'''
            SELECT p.id, p.name, p.price, p.live_cost, p.agent_cost, p.singapore_cost, p.stock, p.status, p.description, p.sku,
                   COALESCE(b.name, p.brand) AS brand_name, p.barcode, p.expiry_date
        ''' + base_query + ' ORDER BY p.id DESC'
        
        products = conn.execute(data_query, params).fetchall()
        conn.close()
        
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
        
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "商品列表"
        
        # 导出表结构与批量导入模板保持一致，方便直接修改后再导入
        headers = ['SKU', '条码', '品牌名称', '商品名称(必填)', '建议售价(必填)', '直播成本(必填)', '代理成本(可空)', '新加坡成本(可空)', '库存', '有效期', '状态(active/inactive)', '描述']
        ws.append(headers)
        
        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="1A2A6C", end_color="1A2A6C", fill_type="solid")
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
        
        for p in products:
            status_text = p['status'] if p['status'] in ('active', 'inactive') else 'active'
            price = float(p['price']) if p['price'] is not None else None
            live_cost = float(p['live_cost']) if p['live_cost'] is not None else None
            agent_cost = float(p['agent_cost']) if p['agent_cost'] is not None else None
            singapore_cost = float(p['singapore_cost']) if p['singapore_cost'] is not None else None
            
            row = [
                p['sku'] or '',
                str(p['barcode'] or ''),  # 强制转为字符串，防止 Excel 科学计数法
                p['brand_name'] or '',
                p['name'],
                price,
                live_cost,
                agent_cost,
                singapore_cost,
                p['stock'],
                p['expiry_date'] or '',
                status_text,
                p['description'] or ''
            ]
            ws.append(row)
            
        # 设置列宽以便于阅读
        column_widths = {
            'A': 15, 'B': 20, 'C': 20, 'D': 45,
            'E': 14, 'F': 14, 'G': 14, 'H': 16, 'I': 10, 'J': 15, 'K': 20, 'L': 40
        }
        for col, width in column_widths.items():
            ws.column_dimensions[col].width = width
            
        mem = io.BytesIO()
        wb.save(mem)
        mem.seek(0)
        
        from flask import send_file
        return send_file(
            mem,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name='products_export.xlsx'
        )
        
    except Exception as e:
        print(f"Export products error: {str(e)}")
        return jsonify({"message": f"导出商品失败: {str(e)}"}), 500

@app.route('/api/products/bulk-delete', methods=['POST'])
def bulk_delete_products():
    try:
        data = request.json
        ids = data.get('ids', [])
        if not ids:
            return jsonify({"message": "没有选中的商品"}), 400
            
        conn = get_db_connection()
        product_rows = conn.execute(
            f"SELECT image_url, pdf_url FROM products WHERE id IN ({', '.join(['?'] * len(ids))})",
            ids
        ).fetchall()
        # Using placeholder to prevent SQL injection
        placeholders = ', '.join(['?'] * len(ids))
        query = f'DELETE FROM products WHERE id IN ({placeholders})'
        conn.execute(query, ids)
        conn.commit()
        conn.close()

        for product in product_rows:
            delete_product_image_file(product['image_url'])
            delete_product_pdf_file(product['pdf_url'])
        
        return jsonify({"message": f"成功删除 {len(ids)} 个商品"}), 200
    except Exception as e:
        print(f"Bulk delete products error: {str(e)}")
        return jsonify({"message": f"批量删除失败: {str(e)}"}), 500

@app.route('/api/products/import-template', methods=['GET'])
def get_import_template():
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment, PatternFill
        
        wb = Workbook()
        ws = wb.active
        ws.title = "商品导入模板"
        
        headers = ["SKU", "条码", "品牌名称", "商品名称(必填)", "建议售价(必填)", "直播成本(必填)", "代理成本(可空)", "新加坡成本(可空)", "库存", "有效期", "状态(active/inactive)", "描述"]
        ws.append(headers)
        
        # 样式设置
        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="1A2A6C", end_color="1A2A6C", fill_type="solid")
        for col, _ in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
            ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = 20
            
        # 示例数据
        ws.append(["SKU001", "123456789", "现有品牌A", "示例商品A", 100.0, 50.0, "", 100, "2025-12-31", "active", "这是一个示例商品"])
        
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        return send_file(
            output,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name='products_import_template.xlsx'
        )
    except Exception as e:
        print(f"Generate import template error: {str(e)}")
        return jsonify({"message": f"生成模板失败: {str(e)}"}), 500

@app.route('/api/products/bulk-import', methods=['POST'])
def bulk_import_products():
    try:
        if 'file' not in request.files:
            return jsonify({"message": "未上传文件"}), 400
            
        file = request.files['file']
        if file.filename == '':
            return jsonify({"message": "未选择文件"}), 400
            
        if not file.filename.endswith('.xlsx'):
            return jsonify({"message": "只支持上传 .xlsx 格式的 Excel 文件"}), 400
            
        from openpyxl import load_workbook
        wb = load_workbook(file)
        ws = wb.active
        
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) <= 1:
            return jsonify({"message": "上传的文件没有数据行"}), 400
            
        headers = [str(h).strip() if h else '' for h in rows[0]]
        
        # 字段映射
        col_map = {
            "name": next((i for i, h in enumerate(headers) if "商品名称" in h), -1),
            "price": next((i for i, h in enumerate(headers) if "售价" in h), -1),
            "live_cost": next((i for i, h in enumerate(headers) if "直播成本" in h), -1),
            "agent_cost": next((i for i, h in enumerate(headers) if "代理成本" in h), -1),
            "singapore_cost": next((i for i, h in enumerate(headers) if "新加坡成本" in h), -1),
            "brand": next((i for i, h in enumerate(headers) if "品牌" in h), -1),
            "stock": next((i for i, h in enumerate(headers) if "库存" in h), -1),
            "sku": next((i for i, h in enumerate(headers) if "SKU" in h or "sku" in h.lower()), -1),
            "barcode": next((i for i, h in enumerate(headers) if "条码" in h), -1),
            "expiry_date": next((i for i, h in enumerate(headers) if "有效期" in h), -1),
            "status": next((i for i, h in enumerate(headers) if "状态" in h), -1),
            "description": next((i for i, h in enumerate(headers) if "描述" in h), -1),
        }
        
        if col_map["name"] == -1 or col_map["price"] == -1 or col_map["live_cost"] == -1:
            return jsonify({"message": "缺少必填列：商品名称、建议售价或直播成本"}), 400
            
        conn = get_db_connection()
        
        # 获取系统现有品牌用于精确匹配
        brands = conn.execute('SELECT id, name FROM brands').fetchall()
        brand_dict = {b['name'].strip(): b['id'] for b in brands if b['name']}
        
        # 获取系统现有的 SKU 用于去重验证
        existing_skus_records = conn.execute('SELECT sku FROM products WHERE sku IS NOT NULL AND sku != ""').fetchall()
        existing_skus = {record['sku'].strip() for record in existing_skus_records if record['sku']}
        
        products_to_insert = []
        products_to_update = []
        errors = []
        upload_skus = set()
        
        for idx, row in enumerate(rows[1:], start=2):
            # 跳过空行
            if not any(row):
                continue
                
            name = str(row[col_map["name"]]).strip() if col_map["name"] != -1 and row[col_map["name"]] is not None else ''
            
            # 如果名称为空，但其他有值，可能是格式问题，跳过或报错
            if not name:
                continue
                
            try:
                price = float(row[col_map["price"]]) if col_map["price"] != -1 and row[col_map["price"]] is not None else None
                live_cost = float(row[col_map["live_cost"]]) if col_map["live_cost"] != -1 and row[col_map["live_cost"]] is not None else None
                agent_cost = float(row[col_map["agent_cost"]]) if col_map["agent_cost"] != -1 and row[col_map["agent_cost"]] is not None and str(row[col_map["agent_cost"]]).strip() != '' else None
                singapore_cost = float(row[col_map["singapore_cost"]]) if col_map["singapore_cost"] != -1 and row[col_map["singapore_cost"]] is not None and str(row[col_map["singapore_cost"]]).strip() != '' else None
            except (ValueError, TypeError):
                errors.append(f"第 {idx} 行：建议售价、直播成本、代理成本或新加坡成本格式不正确")
                continue
                
            if price is None or live_cost is None:
                errors.append(f"第 {idx} 行：缺少建议售价或直播成本")
                continue
                
            sku = str(row[col_map["sku"]]).strip() if col_map["sku"] != -1 and row[col_map["sku"]] is not None else ''
            is_update = False
            if sku:
                if sku in upload_skus:
                    errors.append(f"第 {idx} 行：SKU '{sku}' 在上传的文件中重复")
                    continue
                upload_skus.add(sku)
                if sku in existing_skus:
                    is_update = True
                
            brand_name = str(row[col_map["brand"]]).strip() if col_map["brand"] != -1 and row[col_map["brand"]] is not None else ''
            brand_id = None
            if brand_name:
                if brand_name in brand_dict:
                    brand_id = brand_dict[brand_name]
                else:
                    errors.append(f"第 {idx} 行：品牌 '{brand_name}' 不存在，名字必须与系统内的品牌完全一致")
                    continue
                    
            stock = 0
            if col_map["stock"] != -1 and row[col_map["stock"]] is not None:
                try:
                    stock = int(row[col_map["stock"]])
                except (ValueError, TypeError):
                    stock = 0
                    
            barcode = str(row[col_map["barcode"]]).strip() if col_map["barcode"] != -1 and row[col_map["barcode"]] is not None else ''
            
            expiry_date = ''
            if col_map["expiry_date"] != -1 and row[col_map["expiry_date"]] is not None:
                val = row[col_map["expiry_date"]]
                if isinstance(val, datetime.datetime):
                    expiry_date = val.strftime('%Y-%m-%d')
                else:
                    expiry_date = str(val).strip()
                    
            status = str(row[col_map["status"]]).strip().lower() if col_map["status"] != -1 and row[col_map["status"]] is not None else 'active'
            if status not in ['active', 'inactive']:
                status = 'active'
                
            description = str(row[col_map["description"]]).strip() if col_map["description"] != -1 and row[col_map["description"]] is not None else ''
            
            if is_update:
                products_to_update.append((
                    name, price, live_cost, live_cost, agent_cost, singapore_cost, stock, status, description, brand_id, brand_name, barcode, expiry_date, sku
                ))
            else:
                products_to_insert.append((
                    name, price, live_cost, live_cost, agent_cost, singapore_cost, stock, status, description, sku, brand_id, brand_name, barcode, expiry_date, '', '', ''
                ))
            
        if errors:
            conn.close()
            return jsonify({"message": "验证失败", "errors": errors}), 400
            
        if not products_to_insert and not products_to_update:
            conn.close()
            return jsonify({"message": "没有有效的商品数据可导入"}), 400
            
        cursor = conn.cursor()
        
        if products_to_insert:
            cursor.executemany('''
                INSERT INTO products (name, price, cost, live_cost, agent_cost, singapore_cost, stock, status, description, sku, brand_id, brand, barcode, expiry_date, image_url, pdf_url, pdf_name)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', products_to_insert)
            
        if products_to_update:
            for product in products_to_update:
                cursor.execute('''
                    UPDATE products 
                    SET name = ?, price = ?, cost = ?, live_cost = ?, agent_cost = ?, singapore_cost = ?, stock = ?, status = ?, description = ?, brand_id = ?, brand = ?, barcode = ?, expiry_date = ?
                    WHERE sku = ?
                ''', product)
                
        conn.commit()
        conn.close()
        
        message = []
        if products_to_insert:
            message.append(f"成功新增 {len(products_to_insert)} 个商品")
        if products_to_update:
            message.append(f"成功更新 {len(products_to_update)} 个商品")
            
        return jsonify({"message": "，".join(message)}), 200
        
    except Exception as e:
        print(f"Bulk import products error: {str(e)}")
        return jsonify({"message": f"批量导入失败: {str(e)}"}), 500

@app.route('/api/products/upload-image', methods=['POST'])
def upload_product_image():
    file_path = None
    temp_file_path = None
    try:
        ensure_product_upload_folder()
        image = request.files.get('image')

        if not image or not image.filename:
            return jsonify({"message": "请选择图片文件"}), 400

        if not is_allowed_image(image.filename):
            return jsonify({"message": "仅支持 PNG、JPG、JPEG、GIF、WEBP 图片"}), 400

        original_name = secure_filename(image.filename)
        extension = original_name.rsplit('.', 1)[1].lower()
        filename = f"{uuid.uuid4().hex}.{extension}"
        file_path = os.path.join(app.config['PRODUCT_UPLOAD_FOLDER'], filename)
        temp_file_path = f"{file_path}.tmp"
        image_bytes, compressed = build_uploaded_image_bytes(image, extension)

        with open(temp_file_path, 'wb') as temp_file:
            temp_file.write(image_bytes)

        os.replace(temp_file_path, file_path)

        return jsonify({
            "message": "图片已压缩上传" if compressed else "图片上传成功",
            "image_url": product_image_url(filename),
            "compressed": compressed
        }), 200
    except ValueError as e:
        cleanup_uploaded_file(temp_file_path)
        cleanup_uploaded_file(file_path)
        log_error_message("Upload product image error", e)
        return jsonify({"message": f"图片上传失败: {str(e)}"}), 400
    except Exception as e:
        cleanup_uploaded_file(temp_file_path)
        cleanup_uploaded_file(file_path)
        log_error_message("Upload product image error", e)
        return jsonify({"message": f"图片上传失败: {str(e)}"}), 500

@app.route('/api/products/image', methods=['DELETE'])
def remove_product_image():
    try:
        data = request.get_json(silent=True) or {}
        product_id = data.get('product_id')
        image_url = data.get('image_url', '')
        image_urls_to_delete = set()

        if product_id:
            conn = get_db_connection()
            product = conn.execute('SELECT image_url FROM products WHERE id = ?', (product_id,)).fetchone()
            if not product:
                conn.close()
                return jsonify({"message": "商品不存在"}), 404

            if product['image_url']:
                image_urls_to_delete.add(product['image_url'])

            conn.execute('UPDATE products SET image_url = ? WHERE id = ?', ('', product_id))
            conn.commit()
            conn.close()

        if image_url:
            image_urls_to_delete.add(image_url)

        if not image_urls_to_delete:
            return jsonify({"message": "没有可移除的图片"}), 400

        for current_image_url in image_urls_to_delete:
            delete_product_image_file(current_image_url)

        return jsonify({"message": "图片已移除"}), 200
    except Exception as e:
        print(f"Remove product image error: {str(e)}")
        return jsonify({"message": f"移除图片失败: {str(e)}"}), 500

import re

def secure_filename_compat(filename):
    """
    兼容中文的 secure_filename
    保留字母、数字、中文、空格、点、下划线、短横线
    """
    filename = filename.replace('/', '_').replace('\\', '_')
    # 移除非法字符，保留基本符号和中文字符
    filename = re.sub(r'[^\w\s.\u4e00-\u9fa5-]', '_', filename).strip()
    return filename if filename else 'document.pdf'


def _parse_range_header(range_header, file_size):
    """
    解析 HTTP Range header，支持：
    - bytes=start-end
    - bytes=start-
    - bytes=-suffixLength
    返回 (start, end)（均为包含端点的字节索引）。
    若不合法则返回 None。
    """
    if not range_header:
        return None

    m = re.match(r'^\s*bytes=(\d*)-(\d*)\s*$', str(range_header))
    if not m:
        return None

    start_str, end_str = m.group(1), m.group(2)

    try:
        if start_str == '' and end_str == '':
            return None

        # suffix range: bytes=-500  (最后 500 bytes)
        if start_str == '' and end_str != '':
            suffix_len = int(end_str)
            if suffix_len <= 0:
                return None
            if suffix_len > file_size:
                suffix_len = file_size
            start = file_size - suffix_len
            end = file_size - 1
            return start, end

        start = int(start_str) if start_str != '' else 0
        end = int(end_str) if end_str != '' else (file_size - 1)

        if start < 0 or end < 0:
            return None
        if start > end:
            return None

        # clamp end
        if end >= file_size:
            end = file_size - 1

        return start, end
    except Exception:
        return None


@app.route('/api/download/pdfs/<path:filename>', methods=['GET'])
def download_product_pdf(filename):
    """
    支持 Range 的附件下载接口（用于前端暂停/继续断点续传）。
    """
    # 防止目录穿越：只取 basename，再 safe_join
    safe_name = os.path.basename(filename)
    file_path = safe_join(app.config['PDF_UPLOAD_FOLDER'], safe_name)
    if not file_path or not os.path.isfile(file_path):
        abort(404)

    file_size = os.path.getsize(file_path)
    content_type = mimetypes.guess_type(safe_name)[0] or 'application/pdf'

    range_header = request.headers.get('Range')
    parsed = _parse_range_header(range_header, file_size)

    # 处理不合法 Range
    if range_header and parsed is None:
        res = Response(status=416)
        res.headers['Accept-Ranges'] = 'bytes'
        res.headers['Content-Range'] = f'bytes */{file_size}'
        return res

    # 处理 start 超过文件大小
    if parsed is not None:
        start, end = parsed
        if start >= file_size:
            res = Response(status=416)
            res.headers['Accept-Ranges'] = 'bytes'
            res.headers['Content-Range'] = f'bytes */{file_size}'
            return res
    else:
        start, end = 0, file_size - 1

    length = end - start + 1

    def generate():
        with open(file_path, 'rb') as f:
            f.seek(start)
            remaining = length
            chunk_size = 8192
            while remaining > 0:
                data = f.read(min(chunk_size, remaining))
                if not data:
                    break
                remaining -= len(data)
                yield data

    status = 206 if parsed is not None else 200
    res = Response(generate(), status=status, mimetype=content_type, direct_passthrough=True)
    res.headers['Accept-Ranges'] = 'bytes'
    res.headers['Content-Length'] = str(length)
    # 下载文件名（兼容中文）
    res.headers['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(safe_name)}"

    if status == 206:
        res.headers['Content-Range'] = f'bytes {start}-{end}/{file_size}'

    return res

@app.route('/api/products/upload-pdf', methods=['POST'])
def upload_product_pdf():
    file_path = None
    try:
        ensure_pdf_upload_folder()
        pdf_file = request.files.get('pdf')

        if not pdf_file or not pdf_file.filename:
            return jsonify({"message": "请选择要上传的文件"}), 400

        if not is_allowed_pdf(pdf_file.filename):
            return jsonify({"message": "仅支持 PDF/ZIP 等文档格式的文件"}), 400

        original_name = pdf_file.filename
        safe_original_name = secure_filename_compat(original_name)
        # 生成带短 UUID 前缀的文件名，防止冲突
        short_uuid = uuid.uuid4().hex[:8]
        filename = f"{short_uuid}_{safe_original_name}"
        
        file_path = os.path.join(app.config['PDF_UPLOAD_FOLDER'], filename)
        
        pdf_file.save(file_path)

        return jsonify({
            "message": "附件上传成功",
            "pdf_url": product_pdf_url(filename),
            "original_name": original_name
        }), 200
    except Exception as e:
        cleanup_uploaded_file(file_path)
        log_error_message("Upload product PDF error", e)
        return jsonify({"message": f"附件上传失败: {str(e)}"}), 500

@app.route('/api/products/pdf', methods=['DELETE'])
def remove_product_pdf():
    try:
        data = request.get_json(silent=True) or {}
        product_id = data.get('product_id')
        pdf_url = data.get('pdf_url', '')
        pdf_urls_to_delete = set()

        if product_id:
            conn = get_db_connection()
            product = conn.execute('SELECT pdf_url FROM products WHERE id = ?', (product_id,)).fetchone()
            if not product:
                conn.close()
                return jsonify({"message": "商品不存在"}), 404

            if product['pdf_url']:
                pdf_urls_to_delete.add(product['pdf_url'])

            conn.execute('UPDATE products SET pdf_url = ? WHERE id = ?', ('', product_id))
            conn.commit()
            conn.close()

        if pdf_url:
            pdf_urls_to_delete.add(pdf_url)

        if not pdf_urls_to_delete:
            return jsonify({"message": "没有可移除的附件"}), 400

        for current_pdf_url in pdf_urls_to_delete:
            delete_product_pdf_file(current_pdf_url)

        return jsonify({"message": "附件已移除"}), 200
    except Exception as e:
        print(f"Remove product PDF error: {str(e)}")
        return jsonify({"message": f"移除附件失败: {str(e)}"}), 500

@app.route('/api/cart', methods=['GET'])
def get_cart():
    try:
        customer_id = request.args.get('customer_id', type=int)
        if not customer_id:
            return jsonify({"message": "客户ID不能为空"}), 400
            
        conn = get_db_connection()
        items = conn.execute('''
            SELECT sku, qty FROM cart_items WHERE customer_id = ?
        ''', (customer_id,)).fetchall()
        conn.close()
        
        cart_data = {row['sku']: row['qty'] for row in items}
        return jsonify(cart_data), 200
    except Exception as e:
        print(f"Get cart error: {str(e)}")
        return jsonify({"message": f"获取草稿失败: {str(e)}"}), 500

@app.route('/api/cart', methods=['PUT'])
def update_cart():
    try:
        data = request.get_json(silent=True) or {}
        customer_id = data.get('customer_id')
        items = data.get('items', {})
        
        if not customer_id:
            return jsonify({"message": "客户ID不能为空"}), 400
            
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM cart_items WHERE customer_id = ?', (customer_id,))
        
        for sku, qty in items.items():
            if int(qty) > 0:
                cursor.execute('''
                    INSERT INTO cart_items (customer_id, sku, qty, updated_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ''', (customer_id, sku, int(qty)))
                
        conn.commit()
        conn.close()
        
        return jsonify({"message": "草稿已保存"}), 200
    except Exception as e:
        print(f"Update cart error: {str(e)}")
        return jsonify({"message": f"保存草稿失败: {str(e)}"}), 500

def _inject_gift(conn, gift_product_id, gift_qty, items, source_indices):
    """Append a zero-price gift line-item to items."""
    if gift_qty <= 0:
        return
    if gift_product_id:
        gp = conn.execute(
            'SELECT id, sku, name, image_url FROM products WHERE id = ?',
            (gift_product_id,)
        ).fetchone()
        if not gp:
            return
        items.append({
            'product_id': gp['id'],
            'sku': gp['sku'] or '-',
            'qty': gift_qty,
            'unit_price': 0.0,
            'name': f"(赠品) {gp['name']}",
            'img': gp['image_url'],
            'is_gift': True,
        })
    elif source_indices:
        src = items[source_indices[0]]
        items.append({
            'product_id': src.get('product_id'),
            'sku': src['sku'],
            'qty': gift_qty,
            'unit_price': 0.0,
            'name': f"(赠品) {src['name']}",
            'img': src.get('img'),
            'is_gift': True,
        })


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
    except Exception as e:
        print(f"Promo engine: failed to fetch promotions: {e}")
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
            f'''SELECT id, promotion_id, sort_order, trigger_qty, bundle_price
                FROM promotion_tiers WHERE promotion_id IN ({placeholders})
                ORDER BY trigger_qty ASC''',
            promo_ids
        ).fetchall()
        tiers_by_promo = {}
        tier_id_map = {}
        for t in tier_rows:
            td = dict(t)
            td['gifts'] = []
            tiers_by_promo.setdefault(t['promotion_id'], []).append(td)
            tier_id_map[t['id']] = td

        # Batch-fetch gifts from promotion_tier_gifts
        if tier_id_map:
            tg_ph = ','.join(['?'] * len(tier_id_map))
            for g in conn.execute(
                f'SELECT tier_id, gift_qty, gift_product_id FROM promotion_tier_gifts WHERE tier_id IN ({tg_ph})',
                list(tier_id_map.keys())
            ).fetchall():
                if g['tier_id'] in tier_id_map:
                    tier_id_map[g['tier_id']]['gifts'].append({
                        'gift_qty': g['gift_qty'],
                        'gift_product_id': g['gift_product_id'],
                    })
    except Exception as e:
        print(f"Promo engine: failed to fetch tiers/products: {e}")
        return resolved_items

    items = [dict(r) for r in resolved_items]

    for promo in promo_rows:
        try:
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
                        for g in tier.get('gifts', []):
                            _inject_gift(conn, g['gift_product_id'],
                                         n * g['gift_qty'], items, src)
                        for lower in sorted_tiers[idx + 1:]:
                            mult = (tier['trigger_qty'] // lower['trigger_qty']
                                    if stacking_mode == 'proportional' else 1)
                            for lg in lower.get('gifts', []):
                                _inject_gift(conn, lg['gift_product_id'],
                                             n * mult * lg['gift_qty'], items, src)
                        remaining -= n * tier['trigger_qty']

                if mix_match:
                    total_qty = sum(items[i]['qty'] for i in matching)
                    _apply_buy_gift(total_qty, matching)
                else:
                    for i in matching:
                        _apply_buy_gift(items[i]['qty'], [i])
        except Exception as e:
            print(f"Promo engine warning: promo {promo['id']} skipped: {e}")
            continue

    return items


@app.route('/api/orders', methods=['POST'])
def create_order():
    try:
        data = request.get_json()
        if not data:
            return jsonify({"message": "Invalid data"}), 400
        
        customer_id = data.get('customer_id')
        customer_name = data.get('customer', {}).get('name')
        customer_phone = data.get('customer', {}).get('phone')
        address = data.get('address')
        shipping = data.get('shipping', 0.0)
        markup_percent = data.get('markup_percent', 0.0)
        notes = data.get('notes', '')
        total = data.get('total', 0.0)
        status = data.get('status', 'Pending')
        ref = data.get('ref', '-')
        date_str = data.get('date', '')
        courier = data.get('courier', '')
        tracking_number = data.get('tracking_number', '')
        receipt_url = data.get('receipt_url', '')
        is_dropship = 1 if data.get('is_dropship') else 0
        dropship_order_id = data.get('dropship_order_id', '')
        airway_bill_url = data.get('airway_bill_url', '')
        created_at = data.get('createdAt')
        items = data.get('items', [])
        
        # 顾客前台下单必须带 customer_id（否则会导致“前台/后台都看不到订单”的问题）
        if not customer_id:
            return jsonify({"message": "请先登录后再下单（缺少客户ID）"}), 400
        if not isinstance(items, list) or not items:
            return jsonify({"message": "订单商品不能为空"}), 400

        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Validate customer exists
        cust_exists = cursor.execute("SELECT 1 FROM customers WHERE id = ? LIMIT 1", (customer_id,)).fetchone()
        if not cust_exists:
            conn.close()
            return jsonify({"message": "客户不存在，请重新登录"}), 400
        
        # 如果是 Dropship 订单，前端可能传了 "-" 作为名字和电话
        # 我们需要从数据库中查出该顾客的真实公司名字和电话补上去
        if customer_id and (not customer_name or customer_name == '-'):
            cust_record = cursor.execute("SELECT company_name, contact_name, phone FROM customers WHERE id = ?", (customer_id,)).fetchone()
            if cust_record:
                customer_name = cust_record['company_name'] or cust_record['contact_name'] or 'Unknown Customer'
                if not customer_phone or customer_phone == '-':
                    customer_phone = cust_record['phone'] or '-'

        incoming_fingerprint = build_order_dedup_fingerprint(
            customer_id,
            address,
            shipping,
            items,
            is_dropship,
            dropship_order_id,
            notes,
            receipt_url,
            total,
            airway_bill_url
        )
        duplicate_order_id = find_recent_duplicate_order(cursor, customer_id, incoming_fingerprint)
        if duplicate_order_id:
            conn.close()
            return jsonify({
                "message": "订单已提交，请勿重复点击",
                "id": duplicate_order_id,
                "deduplicated": True
            }), 200

        # 自动生成 INV-YYYYMMDD-XXXXXX 格式订单号
        # 订单流水号（XXXXXX）是全局递增的，从 379 开始，不随日期重置
        today_str = datetime.datetime.now(pytz.timezone('Asia/Kuala_Lumpur')).strftime('%Y%m%d')
        
        # 查找系统中最新的一笔包含 '-' 的订单，提取它的流水号
        cursor.execute("SELECT id FROM orders WHERE id LIKE 'INV-%-%' ORDER BY id DESC LIMIT 1")
        last_order = cursor.fetchone()
        
        if last_order:
            try:
                # 提取最后的流水号数字并 +1 (例如从 'INV-20260412-000379' 提取 '000379')
                last_num = int(last_order[0].split('-')[-1])
                order_id = f"INV-{today_str}-{last_num + 1:06d}"
            except ValueError:
                # 如果解析失败，则作为初始订单处理
                order_id = f"INV-{today_str}-000379"
        else:
            # 如果系统里还没有订单，则从 379 开始
            order_id = f"INV-{today_str}-000379"
        
        if created_at:
            cursor.execute('''
                INSERT INTO orders (id, customer_id, customer_name, customer_phone, address, shipping, markup_percent, notes, total, status, ref, date, courier, tracking_number, receipt_url, is_dropship, dropship_order_id, airway_bill_url, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (order_id, customer_id, customer_name, customer_phone, address, shipping, markup_percent, notes, total, status, ref, date_str, courier, tracking_number, receipt_url, is_dropship, dropship_order_id, airway_bill_url, created_at, created_at))
        else:
            now = get_malaysia_time()
            cursor.execute('''
                INSERT INTO orders (id, customer_id, customer_name, customer_phone, address, shipping, markup_percent, notes, total, status, ref, date, courier, tracking_number, receipt_url, is_dropship, dropship_order_id, airway_bill_url, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (order_id, customer_id, customer_name, customer_phone, address, shipping, markup_percent, notes, total, status, ref, date_str, courier, tracking_number, receipt_url, is_dropship, dropship_order_id, airway_bill_url, now, now))
        
        # === Pass 1: Validate and resolve all items (no DB writes yet) ===
        resolved = []
        for item in items:
            sku = item.get('sku', '-')
            qty = int(item.get('qty', 0))
            if qty <= 0:
                conn.rollback()
                conn.close()
                return jsonify({"message": "订单商品数量无效"}), 400

            if sku and sku != '-':
                product = cursor.execute(
                    'SELECT id, sku, name, cost, live_cost, agent_cost, singapore_cost, stock, image_url FROM products WHERE sku = ?',
                    (sku,)
                ).fetchone()
                if not product:
                    conn.rollback()
                    conn.close()
                    return jsonify({"message": f"商品 SKU {sku} 不存在，无法下单"}), 400

                unit_price, price_view_type, missing_required_price = resolve_customer_product_price(conn, product, customer_id)
                if missing_required_price or unit_price is None:
                    conn.rollback()
                    conn.close()
                    missing_label = get_price_view_label(price_view_type)
                    return jsonify({"message": f"商品 {product['name']} 暂未设置{missing_label}，无法下单"}), 400

                resolved.append({
                    'product_id': product['id'],
                    'sku': sku,
                    'qty': qty,
                    'unit_price': float(unit_price),
                    'name': product['name'],
                    'img': product['image_url'] or item.get('img'),
                })
            else:
                resolved.append({
                    'product_id': None,
                    'sku': sku,
                    'qty': qty,
                    'unit_price': float(item.get('price') or 0),
                    'name': item.get('name'),
                    'img': item.get('img'),
                })

        # === Apply active promotions (adjusts prices, injects gift items) ===
        resolved = _apply_promotions_to_order(conn, resolved)

        # === Pass 2: Deduct stock and insert order items ===
        recalculated_total = float(shipping or 0)
        for item in resolved:
            sku = item['sku']
            qty = item['qty']
            unit_price = item['unit_price']

            if sku and sku != '-' and item.get('product_id'):
                cursor.execute(
                    'UPDATE products SET stock = stock - ? WHERE sku = ? AND stock >= ?',
                    (qty, sku, qty)
                )
                if cursor.rowcount == 0:
                    if item.get('is_gift'):
                        # Gift stock exhausted — still record the gift item, skip stock deduction
                        pass
                    else:
                        conn.rollback()
                        conn.close()
                        return jsonify({"message": f"商品 {item['name']} 库存不足，无法下单"}), 400

            cursor.execute(
                'INSERT INTO order_items (order_id, sku, name, price, qty, img) VALUES (?, ?, ?, ?, ?, ?)',
                (order_id, sku, item['name'], unit_price, qty, item['img'])
            )
            recalculated_total += unit_price * qty

        cursor.execute(
            'UPDATE orders SET total = ?, updated_at = ? WHERE id = ?',
            (recalculated_total, get_malaysia_time(), order_id)
        )
            
        # 订单生成后清空该用户的草稿
        if customer_id:
            cursor.execute('DELETE FROM cart_items WHERE customer_id = ?', (customer_id,))
            
        conn.commit()
        conn.close()
        
        return jsonify({"message": "Order created successfully", "id": order_id}), 201
    except Exception as e:
        print(f"Create order error: {str(e)}")
        return jsonify({"message": f"创建订单失败: {str(e)}"}), 500

@app.route('/api/orders/upload-receipt', methods=['POST'])
def upload_order_receipt():
    file_path = None
    try:
        ensure_receipt_upload_folder()
        receipt_file = request.files.get('receipt')

        if not receipt_file or not receipt_file.filename:
            return jsonify({"message": "请选择单据文件"}), 400

        if not (is_allowed_image(receipt_file.filename) or is_allowed_pdf(receipt_file.filename)):
            return jsonify({"message": "仅支持图片(PNG/JPG/GIF/WEBP)或 PDF 格式的文件"}), 400

        original_name = receipt_file.filename
        safe_original_name = secure_filename_compat(original_name)
        short_uuid = uuid.uuid4().hex[:8]
        filename = f"receipt_{short_uuid}_{safe_original_name}"
        
        file_path = os.path.join(app.config['RECEIPT_UPLOAD_FOLDER'], filename)
        
        receipt_file.save(file_path)

        return jsonify({
            "message": "单据上传成功",
            "receipt_url": receipt_file_url(filename),
            "original_name": original_name
        }), 200
    except Exception as e:
        cleanup_uploaded_file(file_path)
        log_error_message("Upload receipt error", e)
        return jsonify({"message": f"单据上传失败: {str(e)}"}), 500

@app.route('/api/payments/upload-receipt', methods=['POST'])
def upload_payment_receipt():
    """
    收款凭证上传（复用 receipts 上传逻辑）
    支持图片/PDF，返回 receipt_url/original_name
    """
    file_path = None
    try:
        ensure_receipt_upload_folder()
        receipt_file = request.files.get('receipt')

        if not receipt_file or not receipt_file.filename:
            return jsonify({"message": "请选择收款凭证文件"}), 400

        if not (is_allowed_image(receipt_file.filename) or is_allowed_pdf(receipt_file.filename)):
            return jsonify({"message": "仅支持图片(PNG/JPG/GIF/WEBP)或 PDF 格式的文件"}), 400

        original_name = receipt_file.filename
        safe_original_name = secure_filename_compat(original_name)
        short_uuid = uuid.uuid4().hex[:8]
        filename = f"payment_receipt_{short_uuid}_{safe_original_name}"

        file_path = os.path.join(app.config['RECEIPT_UPLOAD_FOLDER'], filename)
        receipt_file.save(file_path)

        return jsonify({
            "message": "收款凭证上传成功",
            "receipt_url": receipt_file_url(filename),
            "original_name": original_name
        }), 200
    except Exception as e:
        cleanup_uploaded_file(file_path)
        log_error_message("Upload payment receipt error", e)
        return jsonify({"message": f"收款凭证上传失败: {str(e)}"}), 500


# -----------------------------
# Payments helpers & APIs (Task 3)
# -----------------------------

def get_order_date(order_row):
    """
    返回订单日期字符串（YYYY-MM-DD）。
    优先使用 orders.date；否则回退 created_at。
    """
    if not order_row:
        return None
    try:
        if 'date' in order_row.keys() and order_row['date']:
            return str(order_row['date'])[:10]
        if 'created_at' in order_row.keys() and order_row['created_at']:
            return str(order_row['created_at'])[:10]
    except Exception:
        # order_row 也可能是普通 dict
        if order_row.get('date'):
            return str(order_row.get('date'))[:10]
        if order_row.get('created_at'):
            return str(order_row.get('created_at'))[:10]
    return None


def parse_date(date_str):
    """解析 YYYY-MM-DD / YYYY-MM-DD HH:MM:SS -> datetime.date"""
    if not date_str:
        return None
    s = str(date_str).strip()
    if not s:
        return None
    try:
        return datetime.datetime.strptime(s[:10], '%Y-%m-%d').date()
    except Exception:
        return None


def calc_order_due_date(order_row, terms_days):
    order_date = parse_date(get_order_date(order_row))
    if not order_date:
        return None
    try:
        td = int(terms_days or 0)
    except Exception:
        td = 0
    return order_date + datetime.timedelta(days=td)


def get_order_outstanding(conn, order_id):
    """
    订单未结清金额 = orders.total - SUM(payment_allocations.amount WHERE order_id=...)
    """
    order = conn.execute('SELECT id, total FROM orders WHERE id = ?', (order_id,)).fetchone()
    if not order:
        return 0.0
    total = float(order['total'] or 0)
    allocated = conn.execute(
        'SELECT COALESCE(SUM(amount), 0) FROM payment_allocations WHERE order_id = ?',
        (order_id,),
    ).fetchone()[0]
    allocated = float(allocated or 0)
    return max(total - allocated, 0.0)


def auto_allocate_payment(conn, customer_id, payment_id, amount, terms_days, as_of=None):
    """
    自动按到期日 FIFO 分配收款：
    - 过滤 outstanding > 0 的订单
    - 排序：due_date ASC，然后 order_date ASC
    - 逐笔 INSERT payment_allocations
    """
    remaining = float(amount or 0)
    allocations = []

    as_of_date = parse_date(as_of) if as_of else None
    orders = conn.execute(
        'SELECT id, customer_id, total, date, created_at FROM orders WHERE customer_id = ?',
        (customer_id,),
    ).fetchall()

    candidates = []
    for o in orders:
        order_date_str = get_order_date(o)
        order_date = parse_date(order_date_str)
        if as_of_date and order_date and order_date > as_of_date:
            continue
        outstanding = get_order_outstanding(conn, o['id'])
        if outstanding > 0.000001:
            due_date = calc_order_due_date(o, terms_days)
            candidates.append((due_date, order_date, o['id']))

    # None 排到最后
    candidates.sort(key=lambda x: (x[0] is None, x[0], x[1] is None, x[1], x[2]))

    for _, __, order_id in candidates:
        if remaining <= 0.000001:
            break
        outstanding = get_order_outstanding(conn, order_id)
        if outstanding <= 0.000001:
            continue
        alloc_amt = min(remaining, outstanding)
        alloc_amt = float(round(alloc_amt, 2))
        if alloc_amt <= 0:
            continue
        conn.execute(
            'INSERT INTO payment_allocations (payment_id, order_id, amount) VALUES (?, ?, ?)',
            (payment_id, order_id, alloc_amt),
        )
        allocations.append({"order_id": order_id, "amount": alloc_amt})
        remaining -= alloc_amt

    return allocations


def generate_payment_or_ref(conn, date_str_yyyy_mm_dd=None):
    """
    生成收款 Ref：OR-YYYYMMDD-000001（全局递增，不按天重置）
    - date_str_yyyy_mm_dd: 可传入 'YYYY-MM-DD'；为空则取马来西亚当天日期
    """
    if not date_str_yyyy_mm_dd:
        date_str_yyyy_mm_dd = datetime.datetime.now(pytz.timezone('Asia/Kuala_Lumpur')).strftime('%Y-%m-%d')
    yyyymmdd = str(date_str_yyyy_mm_dd).strip()[:10].replace('-', '')
    if len(yyyymmdd) != 8 or not yyyymmdd.isdigit():
        yyyymmdd = datetime.datetime.now(pytz.timezone('Asia/Kuala_Lumpur')).strftime('%Y%m%d')

    # 只匹配 OR-YYYYMMDD-000001 这种格式，取最后 6 位数字最大值（全局递增）
    row = conn.execute(
        """
        SELECT MAX(CAST(SUBSTR(ref, -6) AS INTEGER)) AS max_seq
        FROM customer_payments
        WHERE ref GLOB 'OR-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]'
        """
    ).fetchone()
    max_seq = 0
    try:
        max_seq = int(row[0] or 0)
    except Exception:
        max_seq = 0

    next_seq = max_seq + 1
    return f"OR-{yyyymmdd}-{next_seq:06d}"


@app.route('/api/payments/next-ref', methods=['GET'])
def get_next_payment_ref():
    """
    预览下一笔收款 Ref（不落库）
    query:
      - date: YYYY-MM-DD（可选）
    """
    try:
        date_str = normalize_text(request.args.get('date')) or None
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        ref = generate_payment_or_ref(conn, date_str)
        conn.close()
        return jsonify({"ref": ref}), 200
    except Exception as e:
        log_error_message("Get next payment ref error", e)
        return jsonify({"message": f"获取 Ref 失败: {str(e)}"}), 500


@app.route('/api/payments', methods=['POST'])
def create_payment():
    try:
        data = request.get_json(silent=True) or {}
        customer_id = data.get('customer_id')
        payment_date = normalize_text(data.get('payment_date'))
        amount = data.get('amount')
        ref = normalize_text(data.get('ref'))
        description = normalize_text(data.get('description')) or 'Payment For Account'
        receipt_url = normalize_text(data.get('receipt_url'))

        if not customer_id:
            return jsonify({"message": "缺少顾客ID"}), 400
        if not payment_date:
            return jsonify({"message": "缺少收款日期"}), 400
        try:
            amount = float(amount)
        except (TypeError, ValueError):
            return jsonify({"message": "收款金额格式无效"}), 400
        if amount <= 0:
            return jsonify({"message": "收款金额必须大于 0"}), 400
        if not receipt_url:
            return jsonify({"message": "请上传收款凭证"}), 400

        conn = get_db_connection()
        conn.row_factory = sqlite3.Row

        customer = conn.execute(
            'SELECT id, company_name, terms_days FROM customers WHERE id = ?',
            (customer_id,),
        ).fetchone()
        if not customer:
            conn.close()
            return jsonify({"message": "顾客不存在"}), 404

        cur = conn.cursor()
        # Ref 自动生成（Ref 可选：不填则自动生成 OR-YYYYMMDD-000001）
        # 如果前端传了 ref 但发生冲突（并发/重复），则继续生成下一个，确保唯一性。
        if not ref:
            ref = generate_payment_or_ref(conn, payment_date[:10] if payment_date else None)
        else:
            existing = conn.execute('SELECT 1 FROM customer_payments WHERE ref = ? LIMIT 1', (ref,)).fetchone()
            if existing:
                ref = generate_payment_or_ref(conn, payment_date[:10] if payment_date else None)

        cur.execute(
            '''
            INSERT INTO customer_payments (customer_id, payment_date, amount, ref, description, receipt_url, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ''',
            (customer_id, payment_date, amount, ref, description, receipt_url, get_malaysia_time()),
        )
        payment_id = cur.lastrowid

        allocations = auto_allocate_payment(
            conn,
            customer_id,
            payment_id,
            amount,
            int(customer['terms_days'] or 0),
            as_of=payment_date,
        )
        conn.commit()

        payment = conn.execute('SELECT * FROM customer_payments WHERE id = ?', (payment_id,)).fetchone()
        conn.close()

        return jsonify({
            "message": "收款创建成功",
            "payment": dict(payment),
            "allocations": allocations
        }), 201
    except Exception as e:
        log_error_message("Create payment error", e)
        return jsonify({"message": f"创建收款失败: {str(e)}"}), 500


@app.route('/api/payments', methods=['GET'])
def get_payments():
    try:
        customer_id = request.args.get('customer_id')
        keyword = normalize_text(request.args.get('keyword'))
        page = request.args.get('page', default=1, type=int)
        limit = request.args.get('limit', default=20, type=int)
        if page < 1:
            page = 1
        if limit < 1:
            limit = 20
        limit = min(limit, 100)
        offset = (page - 1) * limit

        conn = get_db_connection()
        conn.row_factory = sqlite3.Row

        where = []
        params = []
        if customer_id:
            where.append('p.customer_id = ?')
            params.append(customer_id)
        if keyword:
            where.append('(p.ref LIKE ? OR p.description LIKE ? OR c.company_name LIKE ?)')
            kw = f"%{keyword}%"
            params.extend([kw, kw, kw])
        where_sql = ('WHERE ' + ' AND '.join(where)) if where else ''

        total = conn.execute(
            f'''
            SELECT COUNT(1)
            FROM customer_payments p
            JOIN customers c ON c.id = p.customer_id
            {where_sql}
            ''',
            tuple(params),
        ).fetchone()[0]

        rows = conn.execute(
            f'''
            SELECT
                p.*,
                c.company_name AS customer_name,
                COALESCE(a.allocated_amount, 0) AS allocated_amount
            FROM customer_payments p
            JOIN customers c ON c.id = p.customer_id
            LEFT JOIN (
                SELECT payment_id, SUM(amount) AS allocated_amount
                FROM payment_allocations
                GROUP BY payment_id
            ) a ON a.payment_id = p.id
            {where_sql}
            ORDER BY p.payment_date DESC, p.id DESC
            LIMIT ? OFFSET ?
            ''',
            tuple(params + [limit, offset]),
        ).fetchall()
        conn.close()

        data = []
        for r in rows:
            d = dict(r)
            allocated_amount = float(d.get('allocated_amount') or 0)
            amount_val = float(d.get('amount') or 0)
            d['allocated_amount'] = allocated_amount
            d['unallocated_amount'] = float(round(amount_val - allocated_amount, 2))
            data.append(d)

        total_pages = (total + limit - 1) // limit if total else 0
        return jsonify({
            "data": data,
            "pagination": {
                "page": page,
                "limit": limit,
                "total": total,
                "total_pages": total_pages
            }
        }), 200
    except Exception as e:
        log_error_message("Get payments error", e)
        return jsonify({"message": f"获取收款列表失败: {str(e)}"}), 500


@app.route('/api/payments/<int:payment_id>/allocations', methods=['GET'])
def get_payment_allocations(payment_id):
    try:
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        payment = conn.execute('SELECT * FROM customer_payments WHERE id = ?', (payment_id,)).fetchone()
        if not payment:
            conn.close()
            return jsonify({"message": "收款不存在"}), 404

        allocs = conn.execute(
            'SELECT id, payment_id, order_id, amount FROM payment_allocations WHERE payment_id = ? ORDER BY id ASC',
            (payment_id,),
        ).fetchall()
        conn.close()
        return jsonify({
            "payment_id": payment_id,
            "allocations": [dict(a) for a in allocs]
        }), 200
    except Exception as e:
        log_error_message("Get payment allocations error", e)
        return jsonify({"message": f"获取分配失败: {str(e)}"}), 500


@app.route('/api/payments/<int:payment_id>/allocations', methods=['PUT'])
def update_payment_allocations(payment_id):
    conn = None
    try:
        data = request.get_json(silent=True) or {}
        allocations = data.get('allocations') or []
        if not isinstance(allocations, list):
            return jsonify({"message": "allocations 格式无效"}), 400

        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        payment = conn.execute('SELECT * FROM customer_payments WHERE id = ?', (payment_id,)).fetchone()
        if not payment:
            conn.close()
            return jsonify({"message": "收款不存在"}), 404

        payment_amount = float(payment['amount'] or 0)

        # clear first (but keep transaction - rollback will restore)
        conn.execute('DELETE FROM payment_allocations WHERE payment_id = ?', (payment_id,))

        parsed = []
        total_sum = 0.0
        # aggregate per order to validate against outstanding
        per_order_sum = {}
        for item in allocations:
            if not isinstance(item, dict):
                return jsonify({"message": "allocations 条目格式无效"}), 400
            order_id = normalize_text(item.get('order_id'))
            if not order_id:
                return jsonify({"message": "allocations 缺少 order_id"}), 400
            try:
                amt = float(item.get('amount'))
            except (TypeError, ValueError):
                return jsonify({"message": f"订单 {order_id} 分配金额格式无效"}), 400
            if amt < 0:
                return jsonify({"message": f"订单 {order_id} 分配金额不能小于 0"}), 400

            amt = float(round(amt, 2))
            parsed.append((order_id, amt))
            total_sum += amt
            per_order_sum[order_id] = per_order_sum.get(order_id, 0.0) + amt

        if abs(total_sum - payment_amount) >= 0.01:
            conn.rollback()
            conn.close()
            return jsonify({"message": "分配合计必须等于收款金额"}), 400

        # validate order belongs to customer & outstanding (after deleting this payment's allocations)
        for order_id, amt_sum in per_order_sum.items():
            order = conn.execute(
                'SELECT id, customer_id, total FROM orders WHERE id = ?',
                (order_id,),
            ).fetchone()
            if not order:
                conn.rollback()
                conn.close()
                return jsonify({"message": f"订单不存在: {order_id}"}), 400
            if int(order['customer_id'] or 0) != int(payment['customer_id'] or 0):
                conn.rollback()
                conn.close()
                return jsonify({"message": f"订单不属于该客户: {order_id}"}), 400

            outstanding = get_order_outstanding(conn, order_id)
            if amt_sum - outstanding > 0.01:
                conn.rollback()
                conn.close()
                return jsonify({"message": f"订单 {order_id} 分配金额超出未结清"}), 400

        # insert
        for order_id, amt in parsed:
            if amt <= 0:
                continue
            conn.execute(
                'INSERT INTO payment_allocations (payment_id, order_id, amount) VALUES (?, ?, ?)',
                (payment_id, order_id, amt),
            )

        conn.commit()
        allocs = conn.execute(
            'SELECT id, payment_id, order_id, amount FROM payment_allocations WHERE payment_id = ? ORDER BY id ASC',
            (payment_id,),
        ).fetchall()
        conn.close()
        return jsonify({
            "message": "分配更新成功",
            "allocations": [dict(a) for a in allocs]
        }), 200
    except Exception as e:
        if conn:
            try:
                conn.rollback()
                conn.close()
            except Exception:
                pass
        log_error_message("Update payment allocations error", e)
        return jsonify({"message": f"更新分配失败: {str(e)}"}), 500


@app.route('/api/payments/<int:payment_id>', methods=['PUT'])
def update_payment(payment_id):
    try:
        data = request.get_json(silent=True) or {}
        payment_date = normalize_text(data.get('payment_date'))
        ref = normalize_text(data.get('ref'))
        description = normalize_text(data.get('description'))
        receipt_url = normalize_text(data.get('receipt_url'))

        fields = []
        params = []
        if payment_date:
            fields.append('payment_date = ?')
            params.append(payment_date)
        if ref:
            fields.append('ref = ?')
            params.append(ref)
        if description:
            fields.append('description = ?')
            params.append(description)
        if receipt_url:
            fields.append('receipt_url = ?')
            params.append(receipt_url)

        if not fields:
            return jsonify({"message": "没有可更新的字段"}), 400

        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        payment = conn.execute('SELECT * FROM customer_payments WHERE id = ?', (payment_id,)).fetchone()
        if not payment:
            conn.close()
            return jsonify({"message": "收款不存在"}), 404

        conn.execute(
            f'UPDATE customer_payments SET {", ".join(fields)} WHERE id = ?',
            tuple(params + [payment_id]),
        )
        conn.commit()
        updated = conn.execute('SELECT * FROM customer_payments WHERE id = ?', (payment_id,)).fetchone()
        conn.close()
        return jsonify({"message": "收款更新成功", "payment": dict(updated)}), 200
    except Exception as e:
        log_error_message("Update payment error", e)
        return jsonify({"message": f"更新收款失败: {str(e)}"}), 500


@app.route('/api/payments/<int:payment_id>', methods=['DELETE'])
def delete_payment(payment_id):
    try:
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        payment = conn.execute('SELECT * FROM customer_payments WHERE id = ?', (payment_id,)).fetchone()
        if not payment:
            conn.close()
            return jsonify({"message": "收款不存在"}), 404

        conn.execute('DELETE FROM payment_allocations WHERE payment_id = ?', (payment_id,))
        conn.execute('DELETE FROM customer_payments WHERE id = ?', (payment_id,))
        conn.commit()
        conn.close()
        return jsonify({"message": "收款删除成功"}), 200
    except Exception as e:
        log_error_message("Delete payment error", e)
        return jsonify({"message": f"删除收款失败: {str(e)}"}), 500


# =====================================================================
# MARKETING / PROMOTIONS — CRUD only (no cart-time application)
# Spec: docs/superpowers/specs/2026-05-25-marketing-promotions-merge-design.md
# =====================================================================

def _serialize_promotion(row, tiers=None, products=None):
    """Convert a promotions row + pre-fetched tiers/products to a JSON dict."""
    now_str = get_malaysia_time()
    end_time = row['end_time']
    is_expired = bool(end_time and end_time < now_str)
    return {
        "id":         row['id'],
        "name":       row['name'],
        "type":       row['type'],
        "mix_match":           bool(row['mix_match']),
        "lower_tier_stacking": row['lower_tier_stacking'] or 'once_per_set',
        "tiers":               tiers or [],
        "products":   products or [],
        "start_time": row['start_time'],
        "end_time":   end_time,
        "is_active":  bool(row['is_active']),
        "is_expired": is_expired,
        "created_at": row['created_at'],
        "updated_at": row['updated_at'],
    }

@app.route('/api/promotions', methods=['GET'])
def list_promotions():
    conn = get_db_connection()
    try:
        keyword = normalize_text(request.args.get('keyword'))
        type_filter = normalize_text(request.args.get('type'))
        status_filter = normalize_text(request.args.get('status'))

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
            return jsonify([]), 200

        promo_ids = [r['id'] for r in rows]
        placeholders = ','.join(['?'] * len(promo_ids))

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

        return jsonify([
            _serialize_promotion(r,
                tiers=tiers_by_promo.get(r['id'], []),
                products=products_by_promo.get(r['id'], []))
            for r in rows
        ]), 200
    except Exception as e:
        print(f"List promotions error: {str(e)}")
        return jsonify({"message": f"获取活动列表失败: {str(e)}"}), 500
    finally:
        conn.close()

@app.route('/api/promotions/<int:promo_id>', methods=['GET'])
def get_promotion(promo_id):
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT * FROM promotions WHERE id = ?', (promo_id,)).fetchone()
        if not row:
            return jsonify({"message": "活动不存在"}), 404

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

        return jsonify(_serialize_promotion(row, tiers=tiers, products=products)), 200
    except Exception as e:
        print(f"Get promotion error: {str(e)}")
        return jsonify({"message": f"获取活动详情失败: {str(e)}"}), 500
    finally:
        conn.close()

def _validate_promotion_payload(data):
    """Returns (error_message, normalized_dict) — error_message is None on success."""
    name = normalize_text(data.get('name'))
    promo_type = normalize_text(data.get('type'))
    product_ids = data.get('product_ids') or []
    tiers = data.get('tiers') or []
    mix_match = bool(data.get('mix_match', False))
    lower_tier_stacking = data.get('lower_tier_stacking', 'once_per_set')
    if lower_tier_stacking not in ('once_per_set', 'proportional'):
        lower_tier_stacking = 'once_per_set'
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
            raw_price = t.get('bundle_price')
            if raw_price is None:
                return "阶梯 bundle_price 不能为空", None
            try:
                bundle_price = float(raw_price)
            except (TypeError, ValueError):
                return "阶梯 bundle_price 格式错误", None
            if bundle_price < 0:
                return "阶梯 bundle_price 不能为负数", None
            normalized_tiers.append({
                'trigger_qty': trigger_qty,
                'bundle_price': bundle_price,
                'gift_qty': None,
                'gift_product_id': None,
                'custom_label': normalize_text(t.get('custom_label')) or None,
            })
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

    qtys = [t['trigger_qty'] for t in normalized_tiers]
    if len(qtys) != len(set(qtys)):
        return "阶梯 trigger_qty 不能重复", None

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
        "lower_tier_stacking": lower_tier_stacking,
        "product_ids": product_ids,
        "tiers": normalized_tiers,
        "start_time": normalize_dt(start_time),
        "end_time": normalize_dt(end_time),
    }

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
        return f"商品 ID 不存在: {', '.join(str(i) for i in sorted(missing))}"
    return None

@app.route('/api/promotions', methods=['POST'])
def create_promotion():
    try:
        data = request.get_json(silent=True) or {}
        err, payload = _validate_promotion_payload(data)
        if err:
            return jsonify({"message": err}), 400

        conn = get_db_connection()
        try:
            gift_ids = [g['gift_product_id'] for t in payload['tiers'] for g in t.get('gifts', [])]
            db_err = _validate_product_ids_exist(conn, payload['product_ids'], gift_ids)
            if db_err:
                return jsonify({"message": db_err}), 400

            now = get_malaysia_time()
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO promotions (name, type, mix_match, lower_tier_stacking,
                                        start_time, end_time, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            ''', (payload['name'], payload['type'], payload['mix_match'],
                  payload['lower_tier_stacking'],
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

            conn.commit()
            return jsonify({"message": "活动创建成功", "id": promo_id}), 201
        finally:
            conn.close()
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
        try:
            if not conn.execute('SELECT id FROM promotions WHERE id = ?', (promo_id,)).fetchone():
                return jsonify({"message": "活动不存在"}), 404

            gift_ids = [g['gift_product_id'] for t in payload['tiers'] for g in t.get('gifts', [])]
            db_err = _validate_product_ids_exist(conn, payload['product_ids'], gift_ids)
            if db_err:
                return jsonify({"message": db_err}), 400

            now = get_malaysia_time()
            conn.execute('''
                UPDATE promotions
                SET name=?, type=?, mix_match=?, lower_tier_stacking=?,
                    start_time=?, end_time=?, updated_at=?
                WHERE id=?
            ''', (payload['name'], payload['type'], payload['mix_match'],
                  payload['lower_tier_stacking'],
                  payload['start_time'], payload['end_time'], now, promo_id))

            conn.execute('DELETE FROM promotion_products WHERE promotion_id = ?', (promo_id,))
            for pid in payload['product_ids']:
                conn.execute(
                    'INSERT OR IGNORE INTO promotion_products (promotion_id, product_id) VALUES (?, ?)',
                    (promo_id, pid)
                )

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

            conn.commit()
            return jsonify({"message": "活动更新成功"}), 200
        finally:
            conn.close()
    except Exception as e:
        print(f"Update promotion error: {str(e)}")
        return jsonify({"message": f"更新活动失败: {str(e)}"}), 500

@app.route('/api/promotions/<int:promo_id>/toggle', methods=['POST'])
def toggle_promotion(promo_id):
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT is_active FROM promotions WHERE id = ?', (promo_id,)).fetchone()
        if not row:
            return jsonify({"message": "活动不存在"}), 404
        new_status = 0 if row['is_active'] else 1
        now = get_malaysia_time()
        conn.execute('UPDATE promotions SET is_active = ?, updated_at = ? WHERE id = ?',
                     (new_status, now, promo_id))
        conn.commit()
        return jsonify({"message": "状态已更新", "is_active": bool(new_status)}), 200
    except Exception as e:
        print(f"Toggle promotion error: {str(e)}")
        return jsonify({"message": f"切换状态失败: {str(e)}"}), 500
    finally:
        conn.close()

@app.route('/api/promotions/<int:promo_id>', methods=['DELETE'])
def delete_promotion(promo_id):
    conn = get_db_connection()
    try:
        existing = conn.execute('SELECT id FROM promotions WHERE id = ?', (promo_id,)).fetchone()
        if not existing:
            return jsonify({"message": "活动不存在"}), 404
        conn.execute('DELETE FROM promotions WHERE id = ?', (promo_id,))
        conn.commit()
        return jsonify({"message": "活动删除成功"}), 200
    except Exception as e:
        print(f"Delete promotion error: {str(e)}")
        return jsonify({"message": f"删除活动失败: {str(e)}"}), 500
    finally:
        conn.close()


# -----------------------------
# Customer statement API (Task 4)
# -----------------------------

@app.route('/api/customers/<int:customer_id>/statement', methods=['GET'])
def get_customer_statement(customer_id):
    """
    对账单（Statement of Account）
    Query:
      - from: YYYY-MM-DD（可选）
      - to: YYYY-MM-DD（可选）
      - as_of: YYYY-MM-DD（可选，默认 to 或今天）

    Returns:
      company/customer/statement/totals/rows/ageing
    """
    try:
        from_str = normalize_text(request.args.get('from'))
        to_str = normalize_text(request.args.get('to'))
        as_of_str = normalize_text(request.args.get('as_of'))

        from_date = parse_date(from_str) if from_str else None
        to_date = parse_date(to_str) if to_str else None
        if from_str and not from_date:
            return jsonify({"message": "from 日期格式无效，需为 YYYY-MM-DD"}), 400
        if to_str and not to_date:
            return jsonify({"message": "to 日期格式无效，需为 YYYY-MM-DD"}), 400

        if not as_of_str:
            if to_str:
                as_of_str = to_str
            else:
                as_of_str = datetime.datetime.now(pytz.timezone('Asia/Kuala_Lumpur')).strftime('%Y-%m-%d')
        as_of_date = parse_date(as_of_str)
        if not as_of_date:
            return jsonify({"message": "as_of 日期格式无效，需为 YYYY-MM-DD"}), 400

        conn = get_db_connection()
        conn.row_factory = sqlite3.Row

        customer = conn.execute('SELECT * FROM customers WHERE id = ?', (customer_id,)).fetchone()
        if not customer:
            conn.close()
            return jsonify({"message": "顾客不存在"}), 404
        customer_dict = dict(customer)

        try:
            terms_days = int(customer_dict.get('terms_days') or 0)
        except Exception:
            terms_days = 0

        # opening balance at from date: opening_balance + (sales_before - payments_before)
        opening = float(customer_dict.get('opening_balance') or 0)
        if from_str:
            debit_before = conn.execute(
                """
                SELECT COALESCE(SUM(total), 0)
                FROM orders
                WHERE customer_id = ?
                  AND COALESCE(NULLIF(date, ''), substr(created_at, 1, 10)) < ?
                """,
                (customer_id, from_str[:10]),
            ).fetchone()[0]
            credit_before = conn.execute(
                """
                SELECT COALESCE(SUM(amount), 0)
                FROM customer_payments
                WHERE customer_id = ?
                  AND substr(payment_date, 1, 10) < ?
                """,
                (customer_id, from_str[:10]),
            ).fetchone()[0]
            opening = opening + float(debit_before or 0) - float(credit_before or 0)

        def in_range(date_yyyy_mm_dd: str) -> bool:
            if not date_yyyy_mm_dd:
                return False
            d = date_yyyy_mm_dd[:10]
            if from_str and d < from_str[:10]:
                return False
            if to_str and d > to_str[:10]:
                return False
            return True

        # period transactions
        orders = conn.execute(
            'SELECT id, customer_id, total, date, created_at FROM orders WHERE customer_id = ?',
            (customer_id,),
        ).fetchall()
        payments = conn.execute(
            'SELECT id, customer_id, amount, payment_date, ref, description FROM customer_payments WHERE customer_id = ?',
            (customer_id,),
        ).fetchall()

        rows = [{
            "date": (from_str[:10] if from_str else ""),
            "ref": "",
            "description": "Balance b/f",
            "debit": 0.0,
            "credit": 0.0,
            "balance": round(float(opening), 2),
            "type": "balance_bf",
            "source_id": None
        }]

        txns = []
        for o in orders:
            d = get_order_date(o)
            if d and in_range(d):
                txns.append({
                    "date": d[:10],
                    "ref": o["id"],
                    "description": "Sales",
                    "debit": float(o["total"] or 0),
                    "credit": 0.0,
                    "type": "order",
                    "source_id": o["id"]
                })

        for p in payments:
            d = (p["payment_date"] or "")[:10]
            if d and in_range(d):
                txns.append({
                    "date": d,
                    "ref": (p["ref"] or f"PAY-{p['id']}"),
                    "description": (p["description"] or "Payment For Account"),
                    "debit": 0.0,
                    "credit": float(p["amount"] or 0),
                    "type": "payment",
                    "source_id": p["id"]
                })

        # order before payment for the same day
        txns.sort(key=lambda x: (x["date"], 0 if x["type"] == "order" else 1, x["ref"]))

        balance = float(opening)
        total_debit = 0.0
        total_credit = 0.0
        debit_count = 0
        credit_count = 0
        for t in txns:
            total_debit += float(t["debit"] or 0)
            total_credit += float(t["credit"] or 0)
            if float(t["debit"] or 0) > 0:
                debit_count += 1
            if float(t["credit"] or 0) > 0:
                credit_count += 1
            balance = balance + float(t["debit"] or 0) - float(t["credit"] or 0)
            rows.append({**t, "balance": round(balance, 2)})

        totals = {
            "opening_balance": round(float(opening), 2),
            "total_debit": round(total_debit, 2),
            "total_credit": round(total_credit, 2),
            "closing_balance": round(balance, 2),
            "debit_count": int(debit_count),
            "credit_count": int(credit_count),
        }

        # ageing: orders.total - allocations, bucket by due_date (order_date + terms_days) at as_of
        ageing = {"current": 0.0, "m1": 0.0, "m2": 0.0, "m3": 0.0, "m4": 0.0, "m5_plus": 0.0}

        alloc_sums = {
            r["order_id"]: float(r["amt"] or 0)
            for r in conn.execute(
                "SELECT order_id, SUM(amount) AS amt FROM payment_allocations GROUP BY order_id"
            ).fetchall()
        }

        for o in orders:
            od = parse_date(get_order_date(o))
            if not od:
                continue
            if od > as_of_date:
                continue

            due = od + datetime.timedelta(days=terms_days)
            outstanding = float(o["total"] or 0) - float(alloc_sums.get(o["id"], 0))
            if outstanding <= 0.00001:
                continue

            days_overdue = (as_of_date - due).days
            if days_overdue <= 0:
                ageing["current"] += outstanding
            elif days_overdue <= 30:
                ageing["m1"] += outstanding
            elif days_overdue <= 60:
                ageing["m2"] += outstanding
            elif days_overdue <= 90:
                ageing["m3"] += outstanding
            elif days_overdue <= 120:
                ageing["m4"] += outstanding
            else:
                ageing["m5_plus"] += outstanding

        for k in ageing:
            ageing[k] = round(float(ageing[k] or 0), 2)

        company = app.config.get('COMPANY_PROFILE') or {}
        # 容错补全字段，避免前端渲染缺 key
        company = {
            "name": company.get("name", ""),
            "reg_no": company.get("reg_no", ""),
            "address_lines": company.get("address_lines", []) or [],
            "email": company.get("email", ""),
            "tel": company.get("tel", ""),
        }

        payload = {
            "company": company,
            "customer": {
                "id": customer_dict.get("id"),
                "company_name": customer_dict.get("company_name"),
                "account_no": customer_dict.get("account_no") or "",
                "terms_days": terms_days,
                "currency": customer_dict.get("currency") or "RM",
                "phone": customer_dict.get("phone") or "",
                "address_lines": [],
            },
            "statement": {
                "as_of": as_of_str[:10],
                "period_from": from_str[:10] if from_str else "",
                "period_to": to_str[:10] if to_str else "",
                "page_no": "1 of 1"
            },
            "totals": totals,
            "rows": rows,
            "ageing": ageing
        }

        # Prefer default shipping address as statement customer address
        try:
            addr_row = conn.execute(
                "SELECT address, city, postcode, region FROM customer_addresses WHERE customer_id=? AND is_default=1 ORDER BY id DESC LIMIT 1",
                (customer_id,),
            ).fetchone()
            if addr_row:
                parts = [
                    (addr_row["address"] or "").strip(),
                    (addr_row["city"] or "").strip(),
                    (addr_row["postcode"] or "").strip(),
                    (addr_row["region"] or "").strip(),
                ]
                payload["customer"]["address_lines"] = [p for p in parts if p]
        except Exception:
            # address is optional; ignore failures
            payload["customer"]["address_lines"] = payload["customer"].get("address_lines") or []

        conn.close()
        return jsonify(payload), 200
    except Exception as e:
        log_error_message("Get customer statement error", e)
        return jsonify({"message": f"获取对账单失败: {str(e)}"}), 500

@app.route('/api/orders/upload-awb', methods=['POST'])
def upload_order_awb():
    file_path = None
    try:
        ensure_awb_upload_folder()
        awb_file = request.files.get('awb')

        if not awb_file or not awb_file.filename:
            return jsonify({"message": "请选择面单文件"}), 400

        if not (is_allowed_image(awb_file.filename) or is_allowed_pdf(awb_file.filename)):
            return jsonify({"message": "仅支持图片(PNG/JPG/GIF/WEBP)或 PDF 格式的文件"}), 400

        original_name = awb_file.filename
        safe_original_name = secure_filename_compat(original_name)
        short_uuid = uuid.uuid4().hex[:8]
        filename = f"awb_{short_uuid}_{safe_original_name}"
        
        file_path = os.path.join(app.config['AWB_UPLOAD_FOLDER'], filename)
        
        awb_file.save(file_path)

        return jsonify({
            "message": "面单上传成功",
            "awb_url": awb_file_url(filename),
            "original_name": original_name
        }), 200
    except Exception as e:
        cleanup_uploaded_file(file_path)
        log_error_message("Upload AWB error", e)
        return jsonify({"message": f"面单上传失败: {str(e)}"}), 500

@app.route('/api/orders', methods=['GET'])
def get_orders():
    try:
        customer_id = request.args.get('customer_id')
        keyword = normalize_text(request.args.get('keyword'))
        date_filter = normalize_text(request.args.get('date'))
        page = request.args.get('page', type=int)
        limit = request.args.get('limit', type=int)
        paginate = page is not None and limit is not None and page >= 1 and limit >= 1
        if paginate:
            # Basic safety guard to avoid returning too many records at once
            limit = min(limit, 100)
        
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        
        total = None
        total_pages = None
        total_spent = None

        where = []
        params = []
        if customer_id:
            where.append('customer_id = ?')
            params.append(customer_id)
        if keyword:
            where.append('id LIKE ?')
            params.append(f"%{keyword}%")
        if date_filter:
            # orders.date 可能为 'YYYY-MM-DD' 或带时间；做前缀匹配
            prefix = f"{date_filter}%"
            where.append('(date LIKE ? OR created_at LIKE ?)')
            params.extend([prefix, prefix])
        where_sql = ('WHERE ' + ' AND '.join(where)) if where else ''

        if paginate:
            # Total count + summary (for all matching orders)
            total = conn.execute(
                f'SELECT COUNT(1) FROM orders {where_sql}',
                tuple(params),
            ).fetchone()[0]
            total_spent = conn.execute(
                f'SELECT COALESCE(SUM(total), 0) FROM orders {where_sql}',
                tuple(params),
            ).fetchone()[0]

            total_pages = (total + limit - 1) // limit if total is not None else 0
            offset = (page - 1) * limit

            orders = conn.execute(
                f'SELECT * FROM orders {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?',
                tuple(params + [limit, offset]),
            ).fetchall()
        else:
            # Backward compatible behavior: return all orders (no pagination wrapper)
            orders = conn.execute(
                f'SELECT * FROM orders {where_sql} ORDER BY created_at DESC',
                tuple(params),
            ).fetchall()
            
        orders_list = []
        for order in orders:
            order_dict = dict(order)
            
            if order_dict.get('is_dropship') and (not order_dict.get('address') or order_dict['address'].startswith('-')):
                addr_record = conn.execute('SELECT address, city, postcode, region FROM customer_addresses WHERE customer_id = ? AND is_default = 1', (order_dict['customer_id'],)).fetchone()
                if addr_record:
                    parts = [addr_record['address'], addr_record['city'], addr_record['postcode'], addr_record['region']]
                    order_dict['address'] = ', '.join([p for p in parts if p])
            
            items = conn.execute('SELECT * FROM order_items WHERE order_id = ?', (order['id'],)).fetchall()
            order_dict['items'] = [dict(item) for item in items]
            
            # Map back structure for frontend compatibility
            order_dict['customer'] = {
                'name': order_dict.get('customer_name'),
                'phone': order_dict.get('customer_phone')
            }
            order_dict['createdAt'] = order_dict.get('created_at')
            order_dict['updatedAt'] = order_dict.get('updated_at')
            order_dict['receipt_url'] = order_dict.get('receipt_url')
            
            orders_list.append(order_dict)
            
        conn.close()
        
        if paginate:
            return jsonify({
                "data": orders_list,
                "pagination": {
                    "page": page,
                    "limit": limit,
                    "total": total,
                    "total_pages": total_pages
                },
                "summary": {
                    "total_count": total,
                    "total_spent": float(total_spent or 0)
                }
            }), 200

        return jsonify({"data": orders_list}), 200
    except Exception as e:
        print(f"Get orders error: {str(e)}")
        return jsonify({"message": f"获取订单失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>', methods=['GET'])
def get_order(order_id):
    try:
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        
        order = conn.execute('SELECT * FROM orders WHERE id = ?', (order_id,)).fetchone()
        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404
            
        order_dict = dict(order)
        
        if order_dict.get('is_dropship') and (not order_dict.get('address') or order_dict['address'].startswith('-')):
            addr_record = conn.execute('SELECT address, city, postcode, region FROM customer_addresses WHERE customer_id = ? AND is_default = 1', (order_dict['customer_id'],)).fetchone()
            if addr_record:
                parts = [addr_record['address'], addr_record['city'], addr_record['postcode'], addr_record['region']]
                order_dict['address'] = ', '.join([p for p in parts if p])
        
        items = conn.execute('SELECT * FROM order_items WHERE order_id = ?', (order_id,)).fetchall()
        order_dict['items'] = [dict(item) for item in items]
        
        # Map back structure for frontend compatibility
        order_dict['customer'] = {
            'name': order_dict.get('customer_name'),
            'phone': order_dict.get('customer_phone'),
            'email': order_dict.get('customer_email')
        }
        order_dict['createdAt'] = order_dict.get('created_at')
        order_dict['updatedAt'] = order_dict.get('updated_at')
        order_dict['receipt_url'] = order_dict.get('receipt_url')
        
        conn.close()
        
        return jsonify({"data": order_dict}), 200
    except Exception as e:
        print(f"Get order detail error: {str(e)}")
        return jsonify({"message": f"获取订单详情失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>/details', methods=['PUT'])
def update_order_details(order_id):
    try:
        data = request.get_json()
        if not data:
            return jsonify({"message": "Invalid data"}), 400
            
        shipping = data.get('shipping', 0.0)
        markup_percent = data.get('markup_percent', 0.0)
        total = data.get('total', 0.0)
        items = data.get('items', [])
        removed_item_ids = data.get('removed_item_ids', [])
        added_items = data.get('added_items', [])
        
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Check if order exists
        cursor.execute("SELECT id, status, customer_id FROM orders WHERE id = ?", (order_id,))
        order_row = cursor.fetchone()
        if not order_row:
            conn.close()
            return jsonify({"message": "Order not found"}), 404
        if (order_row['status'] or '').lower() != 'pending':
            conn.close()
            return jsonify({"message": "Only pending orders can be edited"}), 400
        customer_id = order_row['customer_id']
            
        now = get_malaysia_time()
        
        # Update orders table
        cursor.execute('''
            UPDATE orders 
            SET shipping = ?, markup_percent = ?, total = ?, updated_at = ?
            WHERE id = ?
        ''', (shipping, markup_percent, total, now, order_id))

        if isinstance(added_items, list) and added_items:
            for added in added_items:
                try:
                    product_id = int(added.get('product_id'))
                    qty = int(added.get('qty'))
                except (TypeError, ValueError, AttributeError):
                    conn.rollback()
                    conn.close()
                    return jsonify({"message": "Invalid added_items"}), 400

                if qty <= 0:
                    conn.rollback()
                    conn.close()
                    return jsonify({"message": "Invalid qty"}), 400

                cursor.execute(
                    "SELECT id, sku, name, cost, live_cost, agent_cost, singapore_cost, stock, image_url FROM products WHERE id = ?",
                    (product_id,),
                )
                product_row = cursor.fetchone()
                if not product_row:
                    conn.rollback()
                    conn.close()
                    return jsonify({"message": "商品不存在"}), 400

                sku = product_row['sku'] or '-'
                name = product_row['name']
                img = product_row['image_url'] or ''
                unit_price, price_view_type, missing_required_price = resolve_customer_product_price(conn, product_row, customer_id)
                if missing_required_price or unit_price is None:
                    conn.rollback()
                    conn.close()
                    missing_label = get_price_view_label(price_view_type)
                    return jsonify({"message": f"商品 {name} 暂未设置{missing_label}，无法下单"}), 400

                custom_price = added.get('price')
                if custom_price is not None:
                    try:
                        unit_price = float(custom_price)
                    except (TypeError, ValueError):
                        pass

                cursor.execute(
                    "UPDATE products SET stock = stock - ? WHERE id = ? AND stock >= ?",
                    (qty, product_id, qty),
                )
                if cursor.rowcount == 0:
                    conn.rollback()
                    conn.close()
                    return jsonify({"message": "库存不足，无法添加该商品"}), 400

                cursor.execute(
                    '''
                        INSERT INTO order_items (order_id, sku, name, price, qty, img)
                        VALUES (?, ?, ?, ?, ?, ?)
                    ''',
                    (order_id, sku, name, unit_price, qty, img),
                )

        if isinstance(removed_item_ids, list) and removed_item_ids:
            for removed_id in removed_item_ids:
                try:
                    removed_id = int(removed_id)
                except (TypeError, ValueError):
                    continue

                cursor.execute(
                    'SELECT sku, qty FROM order_items WHERE id = ? AND order_id = ?',
                    (removed_id, order_id),
                )
                removed_item = cursor.fetchone()
                if not removed_item:
                    continue

                sku = removed_item[0]
                old_qty = removed_item[1]
                if sku and sku != '-':
                    cursor.execute(
                        '''
                            UPDATE products
                            SET stock = stock + ?
                            WHERE sku = ?
                        ''',
                        (old_qty, sku),
                    )

                cursor.execute(
                    'DELETE FROM order_items WHERE id = ? AND order_id = ?',
                    (removed_id, order_id),
                )
        
        # Update order_items table
        for item in items:
            item_id = item.get('id')
            new_qty = item.get('qty')
            new_price = item.get('price')
            if item_id and new_qty is not None:
                new_qty = int(new_qty)
                if new_price is not None:
                    try:
                        new_price = float(new_price)
                    except (TypeError, ValueError):
                        new_price = None
                # 获取原有的数量和 SKU
                cursor.execute('SELECT qty, sku FROM order_items WHERE id = ? AND order_id = ?', (item_id, order_id))
                old_item = cursor.fetchone()

                if old_item:
                    old_qty = old_item[0]
                    sku = old_item[1]
                    qty_diff = new_qty - old_qty

                    if new_price is not None:
                        cursor.execute('''
                            UPDATE order_items
                            SET qty = ?, price = ?
                            WHERE id = ? AND order_id = ?
                        ''', (new_qty, new_price, item_id, order_id))
                    else:
                        cursor.execute('''
                            UPDATE order_items
                            SET qty = ?
                            WHERE id = ? AND order_id = ?
                        ''', (new_qty, item_id, order_id))

                    # 调整 products 表里的库存
                    if sku and sku != '-' and qty_diff != 0:
                        cursor.execute('''
                            UPDATE products
                            SET stock = stock - ?
                            WHERE sku = ?
                        ''', (qty_diff, sku))
                
        conn.commit()
        conn.close()
        
        return jsonify({"message": "Order details updated successfully"}), 200
    except Exception as e:
        print(f"Update order details error: {str(e)}")
        return jsonify({"message": f"Failed to update order details: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>/tracking', methods=['PUT'])
def update_order_tracking(order_id):
    try:
        data = request.get_json()
        if not data:
            return jsonify({"message": "无效的数据"}), 400
            
        courier = data.get('courier', '')
        tracking_number = data.get('tracking_number', '')
        
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        order = conn.execute('SELECT id, status, delivery_method FROM orders WHERE id = ?', (order_id,)).fetchone()
        
        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404

        if (order['delivery_method'] or 'shipping') == 'pickup':
            conn.close()
            return jsonify({"message": "自取订单不能添加物流信息"}), 400
            
        # Update courier and tracking number, also set status to Shipped if tracking number is provided
        now = get_malaysia_time()
        if tracking_number and tracking_number.strip():
            conn.execute('INSERT INTO order_trackings (order_id, courier, tracking_number, created_at) VALUES (?, ?, ?, ?)', (order_id, courier, tracking_number, now))
            cursor = conn.execute('''
                UPDATE orders 
                SET courier = ?, tracking_number = ?, status = 'shipped', updated_at = ?
                WHERE id = ?
            ''', (courier, tracking_number, now, order_id))
        else:
            cursor = conn.execute('''
                UPDATE orders 
                SET courier = ?, tracking_number = ?, updated_at = ?
                WHERE id = ?
            ''', (courier, tracking_number, now, order_id))
            
        conn.commit()
        conn.close()
        
        return jsonify({"message": "物流信息已更新"}), 200
    except Exception as e:
        print(f"Update order tracking error: {str(e)}")
        return jsonify({"message": f"更新物流信息失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>/trackings', methods=['GET'])
def get_order_trackings(order_id):
    try:
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        order = conn.execute('SELECT id FROM orders WHERE id = ?', (order_id,)).fetchone()
        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404
        rows = conn.execute('SELECT id, order_id, courier, tracking_number, created_at FROM order_trackings WHERE order_id = ? ORDER BY id DESC', (order_id,)).fetchall()
        conn.close()
        return jsonify({"data": [dict(r) for r in rows]}), 200
    except Exception as e:
        print(f"Get order trackings error: {str(e)}")
        return jsonify({"message": f"获取物流记录失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>/trackings', methods=['POST'])
def add_order_tracking(order_id):
    try:
        data = request.get_json()
        if not data:
            return jsonify({"message": "无效的数据"}), 400

        courier = (data.get('courier') or '').strip()
        tracking_number = (data.get('tracking_number') or '').strip()
        if not tracking_number:
            return jsonify({"message": "请填写运单号"}), 400

        now = get_malaysia_time()
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        order = conn.execute('SELECT id, status, delivery_method FROM orders WHERE id = ?', (order_id,)).fetchone()
        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404

        if (order['delivery_method'] or 'shipping') == 'pickup':
            conn.close()
            return jsonify({"message": "自取订单不能添加物流记录"}), 400

        conn.execute('INSERT INTO order_trackings (order_id, courier, tracking_number, created_at) VALUES (?, ?, ?, ?)', (order_id, courier, tracking_number, now))
        conn.execute('UPDATE orders SET courier = ?, tracking_number = ?, status = ?, updated_at = ? WHERE id = ?', (courier, tracking_number, 'shipped', now, order_id))
        conn.commit()
        conn.close()

        return jsonify({"message": "物流记录已添加", "status": "shipped"}), 200
    except Exception as e:
        print(f"Add order tracking error: {str(e)}")
        return jsonify({"message": f"添加物流记录失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>/trackings/<int:tracking_id>', methods=['DELETE'])
def delete_order_tracking(order_id, tracking_id):
    try:
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        order = conn.execute('SELECT id FROM orders WHERE id = ?', (order_id,)).fetchone()
        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404

        row = conn.execute('SELECT id, courier, tracking_number FROM order_trackings WHERE id = ? AND order_id = ?', (tracking_id, order_id)).fetchone()
        if not row:
            conn.close()
            return jsonify({"message": "物流记录不存在"}), 404

        conn.execute('DELETE FROM order_trackings WHERE id = ? AND order_id = ?', (tracking_id, order_id))
        latest = conn.execute('SELECT courier, tracking_number FROM order_trackings WHERE order_id = ? ORDER BY id DESC LIMIT 1', (order_id,)).fetchone()
        now = get_malaysia_time()
        if latest:
            conn.execute('UPDATE orders SET courier = ?, tracking_number = ?, updated_at = ? WHERE id = ?', (latest['courier'], latest['tracking_number'], now, order_id))
        else:
            conn.execute('UPDATE orders SET courier = NULL, tracking_number = NULL, updated_at = ? WHERE id = ?', (now, order_id))

        conn.commit()
        conn.close()
        return jsonify({"message": "物流记录已删除"}), 200
    except Exception as e:
        print(f"Delete order tracking error: {str(e)}")
        return jsonify({"message": f"删除物流记录失败: {str(e)}"}), 500

@app.route('/api/orders/trackings/bulk', methods=['POST'])
def bulk_get_order_trackings():
    try:
        data = request.get_json()
        order_ids = data.get('order_ids', []) if data else []
        if not order_ids or not isinstance(order_ids, list):
            return jsonify({"message": "无效的订单号列表"}), 400

        order_ids = [str(x) for x in order_ids if x]
        if len(order_ids) == 0:
            return jsonify({"data": {}}), 200

        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        placeholders = ', '.join(['?'] * len(order_ids))
        rows = conn.execute(
            f'SELECT id, order_id, courier, tracking_number, created_at FROM order_trackings WHERE order_id IN ({placeholders}) ORDER BY order_id, id DESC',
            order_ids
        ).fetchall()
        conn.close()

        result = {}
        for r in rows:
            oid = r['order_id']
            result.setdefault(oid, []).append({
                "id": r["id"],
                "courier": r["courier"],
                "tracking_number": r["tracking_number"],
                "created_at": r["created_at"]
            })

        return jsonify({"data": result}), 200
    except Exception as e:
        print(f"Bulk get order trackings error: {str(e)}")
        return jsonify({"message": f"获取物流记录失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>/status', methods=['PUT'])
def update_order_status(order_id):
    try:
        data = request.get_json()
        if not data or 'status' not in data:
            return jsonify({"message": "无效的数据，缺少状态字段"}), 400
            
        new_status = data.get('status')
        valid_statuses = ['pending', 'verifying', 'paid', 'processing', 'shipped', 'completed', 'cancelled']
        
        if new_status.lower() not in valid_statuses:
            return jsonify({"message": "无效的状态值"}), 400
            
        conn = get_db_connection()
        order = conn.execute('SELECT id FROM orders WHERE id = ?', (order_id,)).fetchone()
        
        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404
            
        cursor = conn.execute('''
            UPDATE orders 
            SET status = ?, updated_at = ?
            WHERE id = ?
        ''', (new_status.lower(), get_malaysia_time(), order_id))
            
        conn.commit()
        conn.close()
        
        return jsonify({"message": "订单状态已更新", "status": new_status.lower()}), 200
    except Exception as e:
        print(f"Update order status error: {str(e)}")
        return jsonify({"message": f"更新订单状态失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>/delivery-method', methods=['PUT'])
def update_order_delivery_method(order_id):
    try:
        data = request.get_json()
        if not data or 'delivery_method' not in data:
            return jsonify({"message": "无效的数据，缺少 delivery_method 字段"}), 400

        delivery_method = (data.get('delivery_method') or '').lower()
        if delivery_method not in ['shipping', 'pickup']:
            return jsonify({"message": "无效的 delivery_method"}), 400

        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        order = conn.execute('SELECT id FROM orders WHERE id = ?', (order_id,)).fetchone()
        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404

        conn.execute('UPDATE orders SET delivery_method = ?, updated_at = ? WHERE id = ?', (delivery_method, get_malaysia_time(), order_id))
        conn.commit()
        conn.close()

        return jsonify({"message": "配送方式已更新", "delivery_method": delivery_method}), 200
    except Exception as e:
        print(f"Update order delivery method error: {str(e)}")
        return jsonify({"message": f"更新配送方式失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>/receipt', methods=['PUT'])
def update_order_receipt(order_id):
    try:
        data = request.get_json()
        if not data or 'receipt_url' not in data:
            return jsonify({"message": "无效的数据，缺少 receipt_url"}), 400

        receipt_url = data.get('receipt_url')
        if not get_receipt_upload_file_path(receipt_url):
            return jsonify({"message": "无效的单据链接"}), 400

        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        order = conn.execute('SELECT id, status, receipt_url FROM orders WHERE id = ?', (order_id,)).fetchone()

        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404

        old_receipt_url = order['receipt_url']
        current_status = (order['status'] or '').lower()
        if current_status not in ['pending', 'verifying', '']:
            conn.close()
            return jsonify({"message": "当前订单状态不允许上传/更新汇款单据"}), 400
        next_status = 'verifying'

        conn.execute('''
            UPDATE orders
            SET receipt_url = ?, status = ?, updated_at = ?
            WHERE id = ?
        ''', (receipt_url, next_status, get_malaysia_time(), order_id))

        conn.commit()
        conn.close()

        if old_receipt_url and old_receipt_url != receipt_url:
            delete_receipt_file(old_receipt_url)

        return jsonify({"message": "单据已更新", "receipt_url": receipt_url, "status": next_status}), 200
    except Exception as e:
        print(f"Update order receipt error: {str(e)}")
        return jsonify({"message": f"更新单据失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>/receipt', methods=['DELETE'])
def delete_order_receipt(order_id):
    try:
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        order = conn.execute('SELECT id, status, receipt_url FROM orders WHERE id = ?', (order_id,)).fetchone()

        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404

        receipt_url = order['receipt_url']
        if not receipt_url:
            conn.close()
            return jsonify({"message": "该订单没有汇款单据"}), 400

        current_status = (order['status'] or '').lower()
        if current_status not in ['pending', 'verifying', '']:
            conn.close()
            return jsonify({"message": "当前订单状态不允许删除汇款单据"}), 400
        next_status = 'pending'

        conn.execute('''
            UPDATE orders
            SET receipt_url = NULL, status = ?, updated_at = ?
            WHERE id = ?
        ''', (next_status, get_malaysia_time(), order_id))
        conn.commit()
        conn.close()

        delete_receipt_file(receipt_url)

        return jsonify({"message": "汇款单据已删除", "status": next_status}), 200
    except Exception as e:
        print(f"Delete order receipt error: {str(e)}")
        return jsonify({"message": f"删除汇款单据失败: {str(e)}"}), 500

@app.route('/api/orders/<string:order_id>', methods=['DELETE'])
def delete_order(order_id):
    try:
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        # Check if order exists
        order = conn.execute('SELECT id, receipt_url, airway_bill_url FROM orders WHERE id = ?', (order_id,)).fetchone()
        if not order:
            conn.close()
            return jsonify({"message": "订单不存在"}), 404
            
        receipt_url = order['receipt_url']
        awb_url = order['airway_bill_url']
        
        # 恢复商品库存
        items = conn.execute('SELECT sku, qty FROM order_items WHERE order_id = ?', (order_id,)).fetchall()
        for item in items:
            sku = item['sku']
            qty = item['qty']
            if sku and sku != '-':
                conn.execute('''
                    UPDATE products
                    SET stock = stock + ?
                    WHERE sku = ?
                ''', (qty, sku))
        
        # Delete associated order items first
        conn.execute('DELETE FROM order_items WHERE order_id = ?', (order_id,))
        # Delete the order
        conn.execute('DELETE FROM orders WHERE id = ?', (order_id,))
        
        conn.commit()
        conn.close()
        
        if receipt_url:
            delete_receipt_file(receipt_url)
        if awb_url:
            delete_awb_file(awb_url)
        
        return jsonify({"message": "订单已成功删除"}), 200
    except Exception as e:
        print(f"Delete order error: {str(e)}")
        return jsonify({"message": f"删除订单失败: {str(e)}"}), 500

@app.route('/api/orders/bulk-delete', methods=['POST'])
def bulk_delete_orders():
    try:
        data = request.json
        ids = data.get('ids', [])
        if not ids:
            return jsonify({"message": "没有选中的订单"}), 400
            
        conn = get_db_connection()
        conn.row_factory = sqlite3.Row
        placeholders = ', '.join(['?'] * len(ids))
        
        # Get receipt URLs and AWB URLs before deleting
        orders = conn.execute(f'SELECT receipt_url, airway_bill_url FROM orders WHERE id IN ({placeholders})', ids).fetchall()
        receipt_urls = [order['receipt_url'] for order in orders if order['receipt_url']]
        awb_urls = [order['airway_bill_url'] for order in orders if order['airway_bill_url']]

        # 恢复商品库存
        items = conn.execute(f'SELECT sku, qty FROM order_items WHERE order_id IN ({placeholders})', ids).fetchall()
        for item in items:
            sku = item['sku']
            qty = item['qty']
            if sku and sku != '-':
                conn.execute('UPDATE products SET stock = stock + ? WHERE sku = ?', (qty, sku))

        # Delete associated order items first
        conn.execute(f'DELETE FROM order_items WHERE order_id IN ({placeholders})', ids)
        # Delete the orders
        conn.execute(f'DELETE FROM orders WHERE id IN ({placeholders})', ids)
        
        conn.commit()
        conn.close()
        
        for url in receipt_urls:
            delete_receipt_file(url)
        for url in awb_urls:
            delete_awb_file(url)
        
        return jsonify({"message": f"成功删除 {len(ids)} 个订单"}), 200
    except Exception as e:
        print(f"Bulk delete orders error: {str(e)}")
        return jsonify({"message": f"批量删除订单失败: {str(e)}"}), 500

@app.route('/api/orders/bulk-status', methods=['POST'])
def bulk_update_order_status():
    try:
        data = request.json
        ids = data.get('ids', [])
        new_status = data.get('status')
        
        if not ids:
            return jsonify({"message": "没有选中的订单"}), 400
        if not new_status:
            return jsonify({"message": "未提供状态值"}), 400
            
        valid_statuses = ['pending', 'verifying', 'paid', 'processing', 'shipped', 'completed', 'cancelled']
        if new_status.lower() not in valid_statuses:
            return jsonify({"message": "无效的状态值"}), 400
            
        conn = get_db_connection()
        placeholders = ', '.join(['?'] * len(ids))
        
        # Parameters: first the status, then all the IDs
        params = [new_status.lower(), get_malaysia_time()] + ids
        
        conn.execute(f"UPDATE orders SET status = ?, updated_at = ? WHERE id IN ({placeholders})", params)
        
        conn.commit()
        conn.close()
        
        return jsonify({"message": f"成功更新 {len(ids)} 个订单的状态"}), 200
    except Exception as e:
        print(f"Bulk update order status error: {str(e)}")
        return jsonify({"message": f"批量更新订单状态失败: {str(e)}"}), 500

@app.route('/api/wishlists', methods=['GET'])
def get_wishlists():
    try:
        customer_id = request.args.get('customer_id', type=int)
        if not customer_id:
            return jsonify({"message": "客户ID不能为空"}), 400
            
        conn = get_db_connection()
        wishlists = conn.execute('''
            SELECT sku FROM wishlists WHERE customer_id = ?
        ''', (customer_id,)).fetchall()
        conn.close()
        
        sku_list = [row['sku'] for row in wishlists]
        return jsonify(sku_list), 200
    except Exception as e:
        print(f"Get wishlists error: {str(e)}")
        return jsonify({"message": f"获取收藏列表失败: {str(e)}"}), 500

@app.route('/api/wishlists', methods=['POST'])
def add_wishlist():
    try:
        data = request.get_json(silent=True) or {}
        customer_id = data.get('customer_id')
        sku = data.get('sku')
        
        if not customer_id or not sku:
            return jsonify({"message": "客户ID和SKU不能为空"}), 400
            
        conn = get_db_connection()
        conn.execute('''
            INSERT OR IGNORE INTO wishlists (customer_id, sku)
            VALUES (?, ?)
        ''', (customer_id, sku))
        conn.commit()
        conn.close()
        
        return jsonify({"message": "添加收藏成功"}), 201
    except Exception as e:
        print(f"Add wishlist error: {str(e)}")
        return jsonify({"message": f"添加收藏失败: {str(e)}"}), 500

@app.route('/api/wishlists', methods=['DELETE'])
def remove_wishlist():
    try:
        data = request.get_json(silent=True) or {}
        customer_id = data.get('customer_id')
        sku = data.get('sku')
        
        if not customer_id or not sku:
            return jsonify({"message": "客户ID和SKU不能为空"}), 400
            
        conn = get_db_connection()
        conn.execute('''
            DELETE FROM wishlists
            WHERE customer_id = ? AND sku = ?
        ''', (customer_id, sku))
        conn.commit()
        conn.close()
        
        return jsonify({"message": "移除收藏成功"}), 200
    except Exception as e:
        print(f"Remove wishlist error: {str(e)}")
        return jsonify({"message": f"移除收藏失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>/addresses', methods=['GET'])
def get_customer_addresses(customer_id):
    try:
        conn = get_db_connection()
        addresses = conn.execute('''
            SELECT id, customer_id, name, phone, address, city, postcode, region, is_default, created_at 
            FROM customer_addresses 
            WHERE customer_id = ? 
            ORDER BY is_default DESC, created_at DESC
        ''', (customer_id,)).fetchall()
        conn.close()
        
        return jsonify([dict(addr) for addr in addresses]), 200
    except Exception as e:
        print(f"Get customer addresses error: {str(e)}")
        return jsonify({"message": f"获取地址列表失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>/addresses', methods=['POST'])
def create_customer_address(customer_id):
    try:
        data = request.get_json(silent=True) or {}
        name = normalize_text(data.get('name'))
        phone = normalize_text(data.get('phone'))
        address = normalize_text(data.get('address'))
        city = normalize_text(data.get('city'))
        postcode = normalize_text(data.get('postcode'))
        region = normalize_text(data.get('region'))
        is_default = 1 if data.get('is_default') else 0
        
        if not name or not phone or not address:
            return jsonify({"message": "联系人、电话和详细地址不能为空"}), 400
            
        conn = get_db_connection()
        
        # If this is the first address or set as default, update others
        if is_default:
            conn.execute('UPDATE customer_addresses SET is_default = 0 WHERE customer_id = ?', (customer_id,))
        else:
            # Check if there are any addresses
            existing = conn.execute('SELECT COUNT(*) as count FROM customer_addresses WHERE customer_id = ?', (customer_id,)).fetchone()
            if existing['count'] == 0:
                is_default = 1
                
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO customer_addresses (customer_id, name, phone, address, city, postcode, region, is_default)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (customer_id, name, phone, address, city, postcode, region, is_default))
        conn.commit()
        new_id = cursor.lastrowid
        conn.close()
        
        return jsonify({"message": "地址添加成功", "id": new_id}), 201
    except Exception as e:
        print(f"Create customer address error: {str(e)}")
        return jsonify({"message": f"添加地址失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>/addresses/<int:address_id>', methods=['PUT'])
def update_customer_address(customer_id, address_id):
    try:
        data = request.get_json(silent=True) or {}
        name = normalize_text(data.get('name'))
        phone = normalize_text(data.get('phone'))
        address = normalize_text(data.get('address'))
        city = normalize_text(data.get('city'))
        postcode = normalize_text(data.get('postcode'))
        region = normalize_text(data.get('region'))
        is_default = 1 if data.get('is_default') else 0
        
        if not name or not phone or not address:
            return jsonify({"message": "联系人、电话和详细地址不能为空"}), 400
            
        conn = get_db_connection()
        
        # Check if address exists and belongs to customer
        addr = conn.execute('SELECT id FROM customer_addresses WHERE id = ? AND customer_id = ?', (address_id, customer_id)).fetchone()
        if not addr:
            conn.close()
            return jsonify({"message": "地址不存在"}), 404
            
        if is_default:
            conn.execute('UPDATE customer_addresses SET is_default = 0 WHERE customer_id = ?', (customer_id,))
            
        conn.execute('''
            UPDATE customer_addresses 
            SET name = ?, phone = ?, address = ?, city = ?, postcode = ?, region = ?, is_default = ?
            WHERE id = ? AND customer_id = ?
        ''', (name, phone, address, city, postcode, region, is_default, address_id, customer_id))
        conn.commit()
        conn.close()
        
        return jsonify({"message": "地址更新成功"}), 200
    except Exception as e:
        print(f"Update customer address error: {str(e)}")
        return jsonify({"message": f"更新地址失败: {str(e)}"}), 500

@app.route('/api/customers/<int:customer_id>/addresses/<int:address_id>', methods=['DELETE'])
def delete_customer_address(customer_id, address_id):
    try:
        conn = get_db_connection()
        
        # Check if address exists
        addr = conn.execute('SELECT id, is_default FROM customer_addresses WHERE id = ? AND customer_id = ?', (address_id, customer_id)).fetchone()
        if not addr:
            conn.close()
            return jsonify({"message": "地址不存在"}), 404
            
        conn.execute('DELETE FROM customer_addresses WHERE id = ? AND customer_id = ?', (address_id, customer_id))
        
        # If deleted address was default, set another one as default
        if addr['is_default']:
            other_addr = conn.execute('SELECT id FROM customer_addresses WHERE customer_id = ? LIMIT 1', (customer_id,)).fetchone()
            if other_addr:
                conn.execute('UPDATE customer_addresses SET is_default = 1 WHERE id = ?', (other_addr['id'],))
                
        conn.commit()
        conn.close()
        
        return jsonify({"message": "地址删除成功"}), 200
    except Exception as e:
        print(f"Delete customer address error: {str(e)}")
        return jsonify({"message": f"删除地址失败: {str(e)}"}), 500

@app.errorhandler(413)
def request_entity_too_large(_error):
    return jsonify({"message": "文件大小不能超过 30MB"}), 413

if __name__ == '__main__':
    init_db()
    app.run(debug=True, port=5000)
