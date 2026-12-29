"""A quotation may be sent to the customer only after the sales manager (or an admin) has approved that revision."""
import hashlib
import json

from apps.core.approval_routes import find_user, may_decide
from apps.core.keys import both_cases

from .models import QuotationApproval

NOT_APPROVED = ('This quotation is not approved yet. Ask the CRM & Sales manager to approve it; '
                'after that it can be sent to the customer.')


def is_top_management(department):
    """True only for executive/top-level management departments — never 'Project Management' or 'Documents Management'."""
    dept = (department or '').strip().lower()
    return dept in {
        'management', 'top management', 'executive', 'director', 'directors',
        'admin', 'administration', 'founder', 'owner',
    }


def can_approve(user):
    if not user or not user.is_authenticated:
        return False
    role_type = (getattr(user, 'role_type', '') or '').lower()
    if user.is_superuser or role_type in ('super_admin', 'admin'):
        return True
    department = (getattr(user, 'department_name', '') or '').lower()
    role = (getattr(user, 'role_name', '') or '').lower()
    in_sales = any(word in department for word in ('crm', 'sales')) or is_top_management(department)
    is_manager = role_type == 'department_manager' or any(word in role for word in ('manager', 'head', 'director'))
    return in_sales and is_manager


def requester_of(quotation):
    return find_user(quotation.sales_person_id, quotation.sales_person_name)


def is_self_quotation(user, quotation, revision=None):
    """Maker-checker: nobody may approve or reject a quotation they raised/prepared themselves."""
    if not user or not user.is_authenticated:
        return False
    uid = str(getattr(user, 'id', '') or '').strip()
    uname = str(getattr(user, 'username', '') or '').strip().lower()
    ufull = approver_name(user).strip().lower()
    if uid and str(getattr(quotation, 'sales_person_id', '') or '').strip() == uid:
        return True
    sp_name = str(getattr(quotation, 'sales_person_name', '') or '').strip().lower()
    if sp_name and sp_name in (uname, ufull):
        return True
    rev = revision if revision is not None else find_revision(quotation)
    if isinstance(rev, dict):
        for key in ('preparedBy', 'prepared_by', 'createdBy', 'created_by'):
            val = str(rev.get(key) or '').strip().lower()
            if val and val in (uname, ufull):
                return True
    req = requester_of(quotation)
    if req and str(req.id) == uid:
        return True
    return False


def can_decide(user, quotation, revision=None):
    if is_self_quotation(user, quotation, revision):
        return False
    return may_decide(user, requester_of(quotation), can_approve(user))


def approver_name(user):
    return user.get_full_name() or user.get_username()


def _number(value):
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def fingerprint(revision):
    rev = both_cases(revision or {})
    items = [[str(i.get('productName') or ''), str(i.get('description') or ''), str(i.get('unit') or ''),
              _number(i.get('quantity')), _number(i.get('rate')), _number(i.get('discountPercent')),
              _number(i.get('taxPercent'))] for i in (rev.get('items') or [])]
    terms = str(rev.get('termsAndConditions') or '').strip()
    return hashlib.sha256(json.dumps([items, terms]).encode()).hexdigest()


def number_of(revision):
    return str(revision.get('revisionNumber') or revision.get('revision_number') or 'Rev-00')


def find_revision(quotation, revision_number=None):
    revisions = [r for r in (quotation.revisions or []) if isinstance(r, dict)]
    wanted = str(revision_number or quotation.current_revision or '').lower()
    for rev in revisions:
        if number_of(rev).lower() == wanted:
            return rev
    return revisions[-1] if revisions else None


def approval_of(quotation, revision):
    """The valid approval of this revision, or None."""
    if revision is None:
        return None
    record = QuotationApproval.objects.filter(quotation_id=quotation.id, revision=number_of(revision)).first()
    return record if record and record.fingerprint == fingerprint(revision) else None


def record_approval(quotation, revision, user):
    return QuotationApproval.objects.update_or_create(
        quotation_id=quotation.id, revision=number_of(revision),
        defaults={'fingerprint': fingerprint(revision), 'approved_by': approver_name(user)})[0]


def show_approvals(quotation, revisions, records=None):
    """What the screens are told: approvedBy comes only from a valid approval record.
    records: this quotation's approval records by revision, when the caller has read them already (lists)."""
    if records is None:
        records = {r.revision: r for r in QuotationApproval.objects.filter(quotation_id=quotation.id)}
    out = []
    for rev in revisions:
        if not isinstance(rev, dict):
            out.append(rev)
            continue
        rev = {k: v for k, v in rev.items() if k not in ('approvedBy', 'approved_by', 'approvedAt', 'approved_at')}
        record = records.get(number_of(rev))
        if record and record.fingerprint == fingerprint(rev):
            rev['approvedBy'] = record.approved_by
            rev['approvedAt'] = record.approved_at.isoformat()
        out.append(rev)
    return out
