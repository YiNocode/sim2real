import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from flask import abort, jsonify, request


def register_purchase_routes(app, directory):
    @app.get('/api/purchases')
    def list_purchases():
        records = [json.loads(path.read_text(encoding='utf-8')) for path in directory.glob('*.json')]
        return jsonify(sorted(records, key=lambda item: item['created_at'], reverse=True))

    @app.post('/api/purchases')
    @app.put('/api/purchases/<identifier>')
    def save_purchase(identifier=None):
        data = request.get_json()
        if not isinstance(data, dict):
            raise ValueError('采购记录格式无效')
        if identifier and not re.fullmatch('[a-f0-9]{32}', identifier):
            abort(404)
        key = identifier or uuid4().hex
        target = directory / f'{key}.json'
        old = None
        if identifier:
            if not target.is_file():
                abort(404)
            old = json.loads(target.read_text(encoding='utf-8'))

        def entry(key, label, limit, required=False):
            value = data.get(key, '')
            if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
                raise ValueError(f'请检查{label}（最多 {limit} 字）')
            return value.strip()

        status = entry('status', '采购状态', 12)
        if status not in {'planned', 'purchased'}:
            raise ValueError('请选择待购买或已购买')
        price = entry('price', '金额', 16, status == 'purchased')
        if price and not re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,2})?', price):
            raise ValueError('金额须为非负数字，最多两位小数')
        now = datetime.now(timezone(timedelta(hours=8))).isoformat()
        record = dict(id=key, part=entry('part', '零件名称', 120, True),
                      vendor=entry('vendor', '购买渠道', 500, status == 'purchased'),
                      price=format(Decimal(price), '.2f') if price else '',
                      status=status, notes=entry('notes', '备注', 500),
                      created_at=old['created_at'] if old else now, updated_at=now)
        directory.mkdir(exist_ok=True)
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as temporary:
            json.dump(record, temporary, ensure_ascii=False)
        staged = Path(temporary.name)
        try:
            staged.replace(target)
        finally:
            staged.unlink(missing_ok=True)
        return jsonify(record), 200 if identifier else 201
