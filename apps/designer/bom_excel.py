"""
Read BOM material lines from an uploaded Excel (.xlsx) or CSV job card. Nothing is saved here: the lines go back to
the New BOM form, where the user checks them and saves.
"""
import csv
import io
import re

MAX_BYTES = 5 * 1024 * 1024
MAX_LINES = 1000
PROCESS_CODES = ('C', 'B', 'OC', 'P', 'M')

# column heading (letters only, lower case) -> field. The job card spells it "DISCRIPTION".
HEADINGS = {
    'description': ('discription', 'description', 'descriptionofmaterial', 'materialdescription', 'particulars', 'partname', 'itemname', 'item'),
    'pCode': ('p', 'pcode', 'process', 'processcode'),
    'thk': ('thk', 'thick', 'thickness', 'thkmm', 'thicknessmm'),
    'size': ('size', 'sizemm', 'dimension', 'dimensions', 'specification'),
    'mat': ('mat', 'material', 'matl', 'moc', 'materialgrade', 'grade'),
    'quantity': ('qty', 'quantity', 'qtynos', 'nos'),
    'remarks': ('remark', 'remarks'),
    'partNumber': ('partno', 'partnumber', 'bomcode', 'drawingno', 'drgno'),
}


class BOMFileError(Exception):
    pass


def _text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _tables(upload):
    """Each worksheet as a list of rows of text."""
    name = (upload.name or '').lower()
    if upload.size > MAX_BYTES:
        raise BOMFileError('The file is bigger than 5 MB.')
    if name.endswith('.csv'):
        raw = upload.read()
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('cp1252', errors='replace')
        yield [[_text(c) for c in row] for row in csv.reader(io.StringIO(text, newline=''))]
        return
    if name.endswith('.xls'):
        raise BOMFileError('Old .xls files cannot be read. In Excel use "Save As" → Excel Workbook (.xlsx) and upload that.')
    if not name.endswith(('.xlsx', '.xlsm')):
        raise BOMFileError('Upload an Excel (.xlsx) or CSV file.')
    import openpyxl
    try:
        book = openpyxl.load_workbook(upload, data_only=True, read_only=True)
    except Exception:
        raise BOMFileError('This file could not be opened as an Excel workbook.')
    for sheet in book.worksheets:
        yield [[_text(c) for c in row] for row in sheet.iter_rows(values_only=True)]


def _columns(row):
    """{field: column index} when this row is the table heading, else None."""
    keys = [re.sub(r'[^a-z]', '', cell.lower()) for cell in row]
    found = {}
    for field, names in HEADINGS.items():
        for wanted in names:
            if wanted in keys:
                found[field] = keys.index(wanted)
                break
    return found if 'description' in found and len(found) >= 2 else None


def parse(upload):
    for rows in _tables(upload):
        for start, row in enumerate(rows):
            columns = _columns(row)
            if columns:
                return _lines(rows, start, columns)
    raise BOMFileError('No heading row found. The file needs columns like DISCRIPTION, P., THK, SIZE, MAT, QTY, REMARK.')


def _lines(rows, start, columns):
    lines, warnings = [], []
    for number, row in enumerate(rows[start + 1:], start + 2):
        def value(field):
            index = columns.get(field)
            return row[index] if index is not None and index < len(row) else ''

        description = value('description')
        if not description:
            if any(value(f) for f in ('thk', 'size', 'quantity')):
                warnings.append(f'Row {number}: no description, skipped.')
            continue
        # one line can need several processes, e.g. "OC+B" or "C, B"
        given_codes = [c for c in re.split(r'[\s+,/&]+', value('pCode').upper().replace('.', '')) if c]
        wrong = [c for c in given_codes if c not in PROCESS_CODES]
        if wrong:
            warnings.append(f'Row {number}: process "{value("pCode")}" is not C, B, OC, P or M - {", ".join(wrong)} left out.')
        code = '+'.join(dict.fromkeys(c for c in given_codes if c in PROCESS_CODES)) or 'C'
        quantity = 1
        given = value('quantity')
        if given:
            match = re.match(r'^\s*(\d+(?:\.\d+)?)\s*(nos?\.?|pcs\.?|set)?\s*$', given.replace(',', ''), re.I)
            if match and float(match[1]) > 0:
                quantity = float(match[1])
                quantity = int(quantity) if quantity.is_integer() else quantity
            else:
                warnings.append(f'Row {number}: quantity "{given}" is not a number - set to 1, please check.')
        else:
            warnings.append(f'Row {number}: quantity is empty - set to 1, please check.')
        lines.append({
            'description': description[:255], 'pCode': code, 'thk': value('thk')[:50], 'size': value('size')[:100],
            'mat': value('mat')[:50], 'quantity': quantity, 'remarks': value('remarks')[:255],
            'partNumber': value('partNumber')[:64],
        })
        if len(lines) > MAX_LINES:
            raise BOMFileError(f'More than {MAX_LINES} lines. Split the file.')
    if not lines:
        raise BOMFileError('The heading row was found but there are no material lines under it.')
    return {'lines': lines, 'warnings': warnings[:50]}
