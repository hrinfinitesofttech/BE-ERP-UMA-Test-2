"""JSON stored inside records (quotation revisions, item lines ...) is saved with snake_case keys by the camelCase
parser (payment_terms, sub_total), while much of the reading code asks for camelCase (paymentTerms, subTotal).
both_cases() gives every dict both spellings so either lookup works."""


def _camel(k):
    parts = k.split('_')
    return parts[0] + ''.join(x[:1].upper() + x[1:] for x in parts[1:])


def _snake(k):
    out = []
    for ch in k:
        if ch.isupper():
            out.append('_')
            out.append(ch.lower())
        else:
            out.append(ch)
    return ''.join(out)


def both_cases(obj, deep=True):
    if isinstance(obj, list):
        return [both_cases(x, deep) for x in obj] if deep else obj
    if not isinstance(obj, dict):
        return obj
    out = {}
    for k, v in obj.items():
        out[k] = both_cases(v, deep) if deep else v
    for k, v in list(out.items()):
        if not isinstance(k, str):
            continue
        alt = _camel(k) if '_' in k else (_snake(k) if any(c.isupper() for c in k) else None)
        if alt and alt not in out:
            out[alt] = v
    return out
