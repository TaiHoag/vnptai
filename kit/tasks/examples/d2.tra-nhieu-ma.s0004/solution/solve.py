"""Lời giải mẫu dùng chung cho template bảng tính: ghi đáp án (hoặc một biến thể sai) vào bản sao của file đầu vào."""
import argparse
import json
import warnings
from datetime import date, datetime
from pathlib import Path
import openpyxl

def decode(v):
    if isinstance(v, dict) and 'date' in v:
        return datetime.combine(date.fromisoformat(v['date']), datetime.min.time())
    if isinstance(v, dict) and 'datetime' in v:
        return datetime.fromisoformat(v['datetime'])
    return v

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--spec', required=True)
    ap.add_argument('--input', default='/app/files/data.xlsx')
    ap.add_argument('--output', default='/app/output/data.xlsx')
    a = ap.parse_args()
    spec = json.loads(Path(a.spec).read_text(encoding='utf-8'))
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        wb = openpyxl.load_workbook(a.input)
    for sheet, rows in spec.get('grids', {}).items():
        ws = wb[sheet] if sheet in wb.sheetnames else wb.create_sheet(sheet)
        ws.delete_rows(1, ws.max_row + 1)
        for r, line in enumerate(rows, 1):
            for c, v in enumerate(line, 1):
                ws.cell(r, c).value = decode(v)
    for ref in list(spec.get('cells', {})) + list(spec.get('extra', {})):
        value = {**spec.get('cells', {}), **spec.get('extra', {})}[ref]
        sheet, _, cell = ref.rpartition('!')
        wb[sheet][cell].value = decode(value)
    if spec.get('new_sheet'):
        wb.create_sheet(spec['new_sheet'])
    Path(a.output).parent.mkdir(parents=True, exist_ok=True)
    wb.save(a.output)
if __name__ == '__main__':
    main()
