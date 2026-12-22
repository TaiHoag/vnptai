"""Bộ chấm dùng chung cho mọi instance của template d4.tong-tien-hoa-don. Mọi giá trị đọc từ gold.json."""
import csv
import json
import os
import re
from datetime import date
from btc_checks import Grader, norm_text, parse_vnd
APP = os.environ.get('BTC_APP', '/app')
TESTS = os.environ.get('BTC_TESTS', '/tests')
gold = json.load(open(f'{TESTS}/gold.json', encoding='utf-8'))
want = gold['truong']

def day(v):
    s = str(v or '').strip()
    for pattern, order in (('(\\d{1,2})/(\\d{1,2})/(\\d{4})', 'dmy'), ('(\\d{4})-(\\d{1,2})-(\\d{1,2})', 'ymd')):
        m = re.fullmatch(pattern, s)
        if m:
            a, b, c = map(int, m.groups())
            try:
                return date(c, b, a) if order == 'dmy' else date(a, b, c)
            except ValueError:
                return None
    return None

def money(v):
    try:
        return parse_vnd(v)
    except (TypeError, ValueError):
        return None
rows, note = ({}, '')
try:
    with open(f'{APP}/output/ket_qua.csv', encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            rows.setdefault(norm_text(str(r.get('truong') or '')), []).append(r)
except (OSError, csv.Error, UnicodeDecodeError) as e:
    note = f'không đọc được ket_qua.csv: {type(e).__name__}'
g = Grader()
got = (rows.get('tong_tien') or [{}])[0]
ok_tien = money(got.get('gia_tri')) == want['tong_tien']
g.check('truong:tong_tien', ok_tien, required=True, note=note or ('' if ok_tien else f'gia_tri: {got.get('gia_tri')!r}'))
got = (rows.get('ngay') or [{}])[0]
ok_ngay = day(got.get('gia_tri')) is not None and day(got.get('gia_tri')) == day(want['ngay'])
g.check('truong:ngay', ok_ngay, required=True, note=note or ('' if ok_ngay else f'gia_tri: {got.get('gia_tri')!r}'))
if 'tong_so_luong' in want:
    got = (rows.get('tong_so_luong') or [{}])[0]
    ok_sl = money(got.get('gia_tri')) == want['tong_so_luong']
    g.check('truong:tong_so_luong', ok_sl, required=True, note=note or ('' if ok_sl else f'gia_tri: {got.get('gia_tri')!r}'))
thua = [k for k, v in rows.items() if k not in want or len(v) > 1]
g.gate('khong_dong_thua', not thua, note=', '.join(thua[:4]))
g.write()
