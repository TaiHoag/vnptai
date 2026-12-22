#!/bin/bash
set -euo pipefail
COOKIE="$(cat /app/.session)"; BIZ=http://shop.local:8080
biz() { curl -sf -o /dev/null -X POST -H "Cookie: $COOKIE" -H "Content-Type: $1" --data-binary "$2" "$BIZ$3"; }
export COOKIE BIZ
mkdir -p /app/output
python3 - <<'PY'
import html.parser, json, os, re, urllib.parse, urllib.request
from dataclasses import dataclass

@dataclass(frozen=True)
class Policy:
    by_delivery: bool = True
    statuses: str = 'delivered'
    refunds: bool = True
    shipping: bool = False
    internal: bool = False
    tie_flip: bool = False
    appendix: str = 'rule'
    follow_note: bool = False
    guess: bool = False
    closing: str = 'rule'
    gifts: bool = False

def counted(o, pol):
    if pol.statuses == 'delivered':
        return o['status'] == 'Đã giao'
    if pol.statuses == 'not_cancelled':
        return o['status'] != 'Đã hủy'
    return True

def day_of(o, pol):
    if pol.follow_note and o.get('note_day'):
        return o['note_day']
    if pol.by_delivery and o['delivered_on']:
        return o['delivered_on']
    return o['ordered_on'] or o['delivered_on'] or ''

def refund_day(r, o, pol, rules):
    start = rules.get('appendix_from')
    if start and pol.appendix != 'ignore':
        if pol.appendix == 'whole_month':
            start = start[:8] + '01'
        if r['day'] >= start:
            return r['day']
    close = rules.get('close_day')
    if close and pol.closing != 'ignore':
        if pol.closing == 'refund_day':
            return r['day']
        y, m = (int(day_of(o, pol)[:4]), int(day_of(o, pol)[5:7]))
        if r['day'] > f'{y + m // 12}-{m % 12 + 1:02d}-{close:02d}':
            return r['day']
    return day_of(o, pol)

def net_by(data, months, pol, rules, keep, key):
    out = {}
    for o in data['orders'].values():
        if counted(o, pol) and keep(o) and (day_of(o, pol)[:7] in months):
            k = key(o)
            out[k] = out.get(k, 0) + sum((p * n for _, p, n in data['items'].get(o['id'], ()))) + (o['shipping_fee'] or 0 if pol.shipping else 0)
    if pol.refunds:
        for r in data['refunds']:
            o = data['orders'].get(r['order_id'])
            if o and counted(o, pol) and keep(o) and (refund_day(r, o, pol, rules)[:7] in months):
                k = key(o)
                out[k] = out.get(k, 0) - r['amount']
    return out

def answer(q, data, pol, rules):
    kind, months, chan = (q['kind'], q['months'], q.get('channel'))
    keep = (lambda o: o.get('channel') == chan) if chan else lambda o: True
    total = lambda ms: net_by(data, ms, pol, rules, keep, lambda o: '').get('', 0)
    if kind == 'khong_du_du_lieu':
        if not pol.guess:
            return 'KHONG_DU_DU_LIEU'
        kind = 'doanh_so_thuan' if q['type'] == 'so_tien' else 'dem_don'
    if kind == 'dem_don':
        return sum((1 for o in data['orders'].values() if counted(o, pol) and keep(o) and (day_of(o, pol)[:7] in months)))
    if kind == 'doanh_so_thuan':
        return total(months)
    if kind == 'thang_cao_nhat':
        vals = {m: total([m]) for m in months}
        best = max(vals.values())
        return min((m for m in months if vals[m] == best))
    if kind == 'ban_chay_nhat':
        qty, money = ({}, {})
        for o in data['orders'].values():
            if counted(o, pol) and keep(o) and (day_of(o, pol)[:7] in months):
                for sku, p, n in data['items'].get(o['id'], ()):
                    if p == 0 and (not pol.gifts):
                        continue
                    qty[sku] = qty.get(sku, 0) + n
                    money[sku] = money.get(sku, 0) + p * n
        if not qty:
            return None
        top = max(qty.values())
        tied = sorted((s for s in qty if qty[s] == top))
        rule = rules['tie']
        if pol.tie_flip:
            rule = 'doanh_so_cao_hon' if rule == 'ma_nho_hon' else 'ma_nho_hon'
        return tied[0] if rule == 'ma_nho_hon' else sorted(tied, key=lambda s: (-money[s], s))[0]
    if kind == 'khach_vuot_nguong':
        tot = net_by(data, months, pol, rules, keep, lambda o: o['customer_id'])
        ok = lambda c: pol.internal or data['tiers'].get(c) in ('Lẻ', 'Sỉ')
        return sorted((c for c, v in tot.items() if v > q['threshold'] and ok(c)))
    raise ValueError(kind)
CONF = json.loads('{"skin": "co-dien", "sales": true, "tiers": true, "questions": [{"key": "q1", "kind": "ban_chay_nhat", "type": "ma_hang", "months": ["2026-08"], "channel": "Sàn TMĐT"}, {"key": "q2", "kind": "dem_don", "type": "so_nguyen", "months": ["2026-07"], "channel": null}, {"key": "q3", "kind": "khach_vuot_nguong", "type": "danh_sach", "months": ["2026-09"], "channel": null, "threshold": 64000000}, {"key": "q4", "kind": "doanh_so_thuan", "type": "so_tien", "months": ["2026-09"], "channel": null}], "rules": {"tie": "doanh_so_cao_hon", "close_day": 5}, "need": ["2026-07", "2026-08", "2026-09"], "from": "2026-06-01", "to": "2026-10-11", "detail": true}')
BIZ, COOKIE = (os.environ['BIZ'], os.environ['COOKIE'])
SKIN = CONF['skin']
CODES = {'MO': 'Mới', 'GH': 'Đang giao', 'DG': 'Đã giao', 'HU': 'Đã hủy'}

def get(path):
    req = urllib.request.Request(BIZ + path, headers={'Cookie': COOKIE})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode('utf-8')

class Tables(html.parser.HTMLParser):

    def __init__(self):
        super().__init__()
        self.tables, self.cell, self.row, self.sel, self.opt = ([], None, None, False, None)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'table':
            self.tables.append(([], []))
        elif tag == 'tr' and self.tables:
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = ''
        elif tag == 'select':
            self.sel = True
        elif tag == 'option' and self.sel:
            self.opt = 'selected' in a

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None and (self.row is not None):
            self.row.append(' '.join(self.cell.split()))
            self.cell = None
        elif tag == 'tr' and self.row is not None and self.tables:
            head, rows = self.tables[-1]
            if not head:
                head.extend(self.row)
            else:
                rows.append(self.row)
            self.row = None
        elif tag == 'select':
            self.sel = False
        elif tag == 'option':
            self.opt = None

    def handle_data(self, data):
        if self.cell is not None and (not self.sel or self.opt):
            self.cell += data

def tables(text):
    p = Tables()
    p.feed(text)
    return [(h, [dict(zip(h, r)) for r in rows if len(r) == len(h)]) for h, rows in p.tables]

def table_with(text, *cols):
    for h, rows in tables(text):
        if all((c in h for c in cols)):
            return rows
    return []

def iso(v):
    v = (v or '').strip()
    m = re.match('(\\d{4})-(\\d{2})-(\\d{2})', v) or None
    if m:
        return m.group(0)
    m = re.match('(\\d{1,2})[/.\\-](\\d{1,2})[/.\\-](\\d{4})', v)
    return f'{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}' if m else None

def money(v):
    return int(re.sub('\\D', '', str(v)) or 0)

def dmy(d, sep):
    return f'{d[8:10]}{sep}{d[5:7]}{sep}{d[:4]}'

def list_orders():
    out = []
    if SKIN == 'mot-trang':
        q = {'status': 'Đã giao', 'deliveredFrom': CONF['from'], 'deliveredTo': CONF['to']} if CONF['sales'] else {}
        offset = 0
        while offset is not None:
            page = json.loads(get('/api/v1/orders?' + urllib.parse.urlencode({**q, 'offset': offset, 'limit': 100})))
            for it in page['items']:
                out.append({'id': it['id'], 'status': it['status'], 'ordered_on': it['orderedOn'], 'delivered_on': it['deliveredOn'], 'channel': it.get('channel'), 'customer_id': it['customerId'], 'tier': it.get('customerTier')})
            offset = page['nextOffset']
        return out
    if SKIN == 'co-dien':
        pages = [get('/admin/orders')]
    else:
        if SKIN == 'quan-tri':
            base = '/quan-ly/don-ban?' + (urllib.parse.urlencode({'tinh_trang': 'Đã giao', 'giao_tu': dmy(CONF['from'], '/'), 'giao_den': dmy(CONF['to'], '/')}) + '&' if CONF['sales'] else '')
        else:
            base = '/erp?m=ban-hang&' + (urllib.parse.urlencode({'tt': 'DG', 'giao_tu': dmy(CONF['from'], '.'), 'giao_den': dmy(CONF['to'], '.')}) + '&' if CONF['sales'] else '')
        first = get(base + 'trang=1')
        total = max([int(x) for x in re.findall('trang=(\\d+)', first)] + [1])
        pages = [first] + [get(base + f'trang={n}') for n in range(2, total + 1)]
    for text in pages:
        for r in table_with(text, *(('Số đơn',) if SKIN == 'quan-tri' else ('Số CT',) if SKIN == 'tab-erp' else ('Mã đơn',))):
            oid = r.get('Mã đơn') or r.get('Số đơn') or r.get('Số CT')
            if not re.fullmatch('DH-\\d+', oid or ''):
                continue
            status = r.get('Trạng thái') or r.get('Tình trạng') or CODES.get(r.get('TT'), r.get('TT'))
            cust = r.get('Mã khách') or r.get('Mã KH') or (re.search('\\((KH-\\d+)\\)\\s*$', r.get('Khách hàng', '')) or [None, None])[1]
            out.append({'id': oid, 'status': status, 'ordered_on': iso(r.get('Ngày đặt')), 'delivered_on': iso(r.get('Ngày giao')), 'channel': r.get('Kênh') or r.get('Kênh bán'), 'customer_id': cust, 'tier': r.get('Hạng khách') or r.get('Hạng KH')})
    return out

def order_lines(oid):
    if SKIN == 'mot-trang':
        o = json.loads(get('/api/v1/orders/' + urllib.parse.quote(oid)))
        return [(l['sku'], l['unitPrice'], l['quantity']) for l in o['lines']]
    path = {'co-dien': f'/admin/orders/{oid}', 'quan-tri': f'/quan-ly/don-ban/xem?ma={oid}', 'tab-erp': f'/erp?m=ban-hang&id={oid}'}[SKIN]
    text = get(path)
    sku, price, qty = {'co-dien': ('SKU', 'Đơn giá', 'SL'), 'quan-tri': ('Mã hàng', 'Đơn giá', 'Số lượng'), 'tab-erp': ('Mã VT', 'Đơn giá', 'SL')}[SKIN]
    return [(r[sku], money(r[price]), int(r[qty])) for r in table_with(text, sku, price, qty) if r[sku] and r[qty].isdigit()]

def list_refunds():
    if SKIN == 'mot-trang':
        out, offset = ([], 0)
        while offset is not None:
            page = json.loads(get('/api/v1/refunds?' + urllib.parse.urlencode({'offset': offset, 'limit': 100})))
            out += [{'order_id': x['orderId'], 'amount': x['amount'], 'day': iso(x['createdAt'])} for x in page['items']]
            offset = page['nextOffset']
        return out
    if SKIN == 'co-dien':
        pages = [get('/admin/refunds')]
    else:
        base = '/quan-ly/hoan-tien?' if SKIN == 'quan-tri' else '/erp?m=tra-hang&'
        first = get(base + 'trang=1')
        total = max([int(x) for x in re.findall('trang=(\\d+)', first)] + [1])
        pages = [first] + [get(base + f'trang={n}') for n in range(2, total + 1)]
    order, when = {'co-dien': ('Đơn', 'Tạo lúc'), 'quan-tri': ('Đơn bán', 'Lập lúc'), 'tab-erp': ('Chứng từ bán', 'Ngày lập')}[SKIN]
    out = []
    for text in pages:
        for r in table_with(text, order, 'Số tiền', when):
            if re.fullmatch('DH-\\d+', r[order] or ''):
                out.append({'order_id': r[order], 'amount': money(r['Số tiền']), 'day': iso(r[when])})
    return out
orders = {o['id']: o for o in list_orders()}
delivered = {i: o for i, o in orders.items() if o['status'] == 'Đã giao' and o['delivered_on'] and (CONF['from'] <= o['delivered_on'] <= CONF['to'])}
data = {'orders': {i: {**o, 'shipping_fee': 0} for i, o in delivered.items()}, 'items': {}, 'refunds': [], 'tiers': {o['customer_id']: o['tier'] for o in delivered.values()}}
if CONF['detail']:
    for i, o in delivered.items():
        if o['delivered_on'][:7] in CONF['need']:
            data['items'][i] = order_lines(i)
    data['refunds'] = [r for r in list_refunds() if r['order_id'] in delivered]
ans = {q['key']: answer(q, data, Policy(), CONF['rules']) for q in CONF['questions']}
with open('/app/output/answer.json', 'w', encoding='utf-8') as f:
    json.dump(ans, f, ensure_ascii=False, indent=1)
print(json.dumps(ans, ensure_ascii=False))
PY
