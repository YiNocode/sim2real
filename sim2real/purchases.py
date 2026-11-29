import json
import hashlib
import re
import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal
from uuid import uuid4
from urllib.parse import urlsplit

from flask import abort, jsonify, request


SCHEMA = """
CREATE TABLE IF NOT EXISTS models (
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS parts (
    id TEXT PRIMARY KEY, model TEXT NOT NULL REFERENCES models(id),
    name TEXT NOT NULL, spec TEXT NOT NULL, UNIQUE(model, name, spec)
);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, part TEXT NOT NULL REFERENCES parts(id),
    quantity INTEGER, amount INTEGER, vendor TEXT NOT NULL,
    status TEXT NOT NULL, day TEXT NOT NULL, notes TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS demand_imports (digest TEXT PRIMARY KEY);
"""


def validate_demand(row):
    if not isinstance(row, dict):
        raise ValueError('零件需求格式无效')
    name, spec, link = (row.get(key, '') for key in ('name', 'spec', 'link'))
    if any(not isinstance(value, str) or len(value.strip()) > limit
           for value, limit in [(name, 120), (spec, 160), (link, 500)]) or not name.strip():
        raise ValueError('请填写零件名称并检查规格与链接长度')
    quantity = row.get('quantity')
    if type(quantity) is not int or not 1 <= quantity <= 999999:
        raise ValueError('零件数量须为 1 至 999999 的整数')
    if link:
        parsed = urlsplit(link)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username is not None:
            raise ValueError('购买链接须为 HTTP 或 HTTPS 网页地址')
    return dict(name=name.strip(), spec=spec.strip(), quantity=quantity, link=link.strip())


def open_database(directory):
    directory.mkdir(exist_ok=True)
    db = sqlite3.connect(directory / 'ledger.sqlite3', timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    db.executescript(SCHEMA)
    if db.execute("SELECT 1 FROM migrations WHERE name='legacy'").fetchone():
        return db
    with db:
        claimed = db.execute("INSERT OR IGNORE INTO migrations VALUES ('legacy')")
        if claimed.rowcount:
            migrate_legacy(db, directory)
    return db


def migrate_legacy(db, directory):
    paths = sorted(directory.glob('*.json'))
    if not paths:
        return
    model = uuid4().hex
    db.execute('INSERT INTO models VALUES (?, ?)', (model, '历史采购（待归类）'))
    parts = {}
    for path in paths:
        old = json.loads(path.read_text(encoding='utf-8'))
        name = old['part']
        if name not in parts:
            parts[name] = uuid4().hex
            db.execute('INSERT INTO parts VALUES (?, ?, ?, ?)', (parts[name], model, name, ''))
        amount = int(Decimal(old['price']) * 100) if old['price'] else None
        db.execute('INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                   (old['id'], parts[name], None, amount, old['vendor'], old['status'],
                    old['created_at'][:10], old['notes']))


def purchase_fields(kind, data, old):
    def field(key, label, limit, required=False):
        value = data.get(key, '')
        if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
            raise ValueError(f'请检查{label}（最多 {limit} 字）')
        return value.strip()

    if kind == 'models':
        return {'name': field('name', '机型名称', 120, True)}
    if kind == 'parts':
        return dict(model=field('model', '机型', 32, True), name=field('name', '零件名称', 120, True),
                    spec=field('spec', '规格型号', 160))

    status = field('status', '采购状态', 12, True)
    if status not in {'planned', 'purchased'}:
        raise ValueError('请选择待购买或已购买')
    quantity = field('quantity', '数量', 8)
    if not re.fullmatch(r'[1-9][0-9]{0,5}', quantity):
        if quantity or not old or old['quantity'] is not None:
            raise ValueError('数量须为 1 至 999999 的整数')
    amount = field('amount', '整笔金额', 16, status == 'purchased')
    if amount and not re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,2})?', amount):
        raise ValueError('整笔金额须为非负数字，最多两位小数')
    day = field('day', '采购日期', 10, status == 'purchased')
    if day:
        date.fromisoformat(day)
    return dict(part=field('part', '零件', 32, True),
                quantity=int(quantity) if quantity else None,
                amount=int(Decimal(amount) * 100) if amount else None,
                vendor=field('vendor', '购买渠道', 500, status == 'purchased'),
                status=status, day=day, notes=field('notes', '备注', 500))


def register_purchase_routes(app, directory):
    tables = ('models', 'parts', 'orders')

    @app.post('/api/purchases/import')
    def import_demand():
        try:
            raw = request.stream.read(2 * 1024 ** 2 + 1)
            if len(raw) > 2 * 1024 ** 2:
                raise ValueError('采购需求文件不能超过 2 MiB')
            data = json.loads(raw)
        except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError('采购需求文件不是有效的 JSON') from exc
        if not isinstance(data, dict) or data.get('format') != 'sim2real-purchase-demand-v1':
            raise ValueError('请选择教程编写器导出的采购需求文件')
        model = purchase_fields('models', {'name': data.get('model')}, None)['name']
        rows = data.get('items')
        if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
            raise ValueError('采购需求须包含 1 至 500 项零件')
        items = []
        for row in rows:
            item = validate_demand(row)
            material = row.get('material', '')
            if not isinstance(material, str) or len(material.strip()) > 120:
                raise ValueError('材料名称最多 120 字')
            items.append(dict(item, material=material.strip()))
        normalized = sorted(json.dumps(item, sort_keys=True, ensure_ascii=False) for item in items)
        digest = hashlib.sha256(json.dumps([model, normalized]).encode()).hexdigest()
        with closing(open_database(directory)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            found = db.execute('SELECT id FROM models WHERE name=?', (model,)).fetchone()
            model_id = found['id'] if found else uuid4().hex
            if not db.execute('INSERT OR IGNORE INTO demand_imports VALUES (?)', (digest,)).rowcount:
                return jsonify(duplicate=True, count=0, model=model_id if found else None)
            if not found:
                db.execute('INSERT INTO models VALUES (?, ?)', (model_id, model))
            for item in items:
                match = db.execute('SELECT id FROM parts WHERE model=? AND name=? AND spec=?',
                                   (model_id, item['name'], item['spec'])).fetchone()
                part_id = match['id'] if match else uuid4().hex
                if not match:
                    db.execute('INSERT INTO parts VALUES (?, ?, ?, ?)',
                               (part_id, model_id, item['name'], item['spec']))
                notes = '教程采购需求' + (f" · 材料：{item['material']}" if item['material'] else '')
                db.execute('INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                           (uuid4().hex, part_id, item['quantity'], None, item['link'], 'planned', '', notes))
        return jsonify(duplicate=False, count=len(items), model=model_id), 201

    @app.get('/api/purchases')
    def list_purchases():
        with closing(open_database(directory)) as db:
            return jsonify({table: [dict(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid DESC')]
                            for table in tables})

    @app.post('/api/purchases/<kind>')
    @app.route('/api/purchases/<kind>/<identifier>', methods=['PUT', 'DELETE'])
    def change_purchase(kind, identifier=None):
        if kind not in tables or (identifier and not re.fullmatch('[a-f0-9]{32}', identifier)):
            abort(404)
        with closing(open_database(directory)) as db:
            try:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    old = None
                    if identifier:
                        old = db.execute(f'SELECT * FROM {kind} WHERE id = ?', (identifier,)).fetchone()
                        if not old:
                            abort(404)
                    if request.method == 'DELETE':
                        db.execute(f'DELETE FROM {kind} WHERE id = ?', (identifier,))
                        return '', 204
                    data = request.get_json()
                    if not isinstance(data, dict):
                        raise ValueError('采购数据格式无效')
                    fields = purchase_fields(kind, data, old)
                    key = identifier or uuid4().hex
                    if identifier:
                        columns = ', '.join(f'{name} = ?' for name in fields)
                        db.execute(f'UPDATE {kind} SET {columns} WHERE id = ?', (*fields.values(), key))
                    else:
                        columns = ', '.join(('id', *fields))
                        markers = ', '.join('?' for _ in range(len(fields) + 1))
                        db.execute(f'INSERT INTO {kind} ({columns}) VALUES ({markers})', (key, *fields.values()))
                    return jsonify(id=key, **fields), 200 if identifier else 201
            except sqlite3.IntegrityError as exc:
                if request.method == 'DELETE':
                    raise ValueError('请先处理该机型的零件或该零件的采购记录，再删除。') from exc
                raise ValueError('名称与规格已存在，或选中的机型、零件已经删除。') from exc
