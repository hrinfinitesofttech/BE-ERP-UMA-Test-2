"""Who may change a task's progress in a project plan.

A plan task belongs to one department (Designer & Engineering, Nesting Programming, Production & Manufacturing,
Quality Control, ...). Only people of that department move it: Production cannot mark Design, BOM or Nesting
done. The company's admins (owners / directors) may update every task.

The screens send the whole plan on every save, so a change to a task the user may not update is not refused
outright: that task keeps the progress the server already has (this also stops a stale browser copy from undoing
another department's work), and the task is reported back so the screen can say why.
"""
import re

# the fields that record work done on a task; dates, team and the task list itself stay with the planners
PROGRESS_FIELDS = ('status', 'progressPercent', 'workDoneDetails', 'stageReached', 'workstationOrBay',
                   'supervisorName', 'lastUpdatedDate', 'progressLogs')

# department names written differently on older plans and in the master list
_KEYS = (
    ('nesting', ('nest',)),
    ('design', ('design',)),
    ('qc', ('quality', 'qc', 'inspection')),
    ('dispatch', ('dispatch', 'packing', 'packaging')),
    ('production', ('production', 'shop floor', 'shopfloor', 'manufactur', 'fabricat')),
    ('store', ('store', 'inventory')),
    ('purchase', ('purchase',)),
    ('project', ('project',)),
    ('crm', ('crm', 'sales')),
    ('accounts', ('account', 'finance')),
    ('maintenance', ('maintenance',)),
    ('hr', ('hr ', 'hr&', 'payroll', 'human')),
    ('documents', ('document',)),
)


def dept_key(name):
    text = ' ' + re.sub(r'\s+', ' ', str(name or '').lower()).strip() + ' '
    if not text.strip():
        return ''
    for key, words in _KEYS:
        if any(w in text for w in words):
            return key
    return text.strip()


def user_dept_key(user):
    dept = getattr(user, 'department', None)
    return dept_key(getattr(dept, 'name', '') or getattr(user, 'department_name', ''))


def is_plan_admin(user):
    return bool(user and (user.is_superuser or getattr(user, 'is_family_member', False)
                          or getattr(user, 'role_type', '') in ('super_admin', 'admin')))


def can_update_task(user, task):
    """True when this user may change the task's progress."""
    if is_plan_admin(user):
        return True
    want = dept_key((task or {}).get('department'))
    return not want or want == user_dept_key(user)


def _pct(t):
    try:
        return float((t or {}).get('progressPercent') or 0)
    except (TypeError, ValueError):
        return 0.0


def _done(t):
    return (t or {}).get('status') == 'completed' or _pct(t) >= 100


def _changed(old, new):
    return any(old.get(f) != new.get(f) for f in PROGRESS_FIELDS if f in old or f in new)


def guard_plan(user, old_data, new_data):
    """new_data with every task the user may not update put back to its saved progress.
    Returns (data, names of the tasks put back)."""
    if is_plan_admin(user) or not isinstance(new_data, dict):
        return new_data, []
    old_tasks = {str(t.get('id')): t for t in (old_data or {}).get('tasks') or [] if isinstance(t, dict) and t.get('id')}
    tasks = new_data.get('tasks')
    if not isinstance(tasks, list) or not old_tasks:
        return new_data, []
    refused, out = [], []
    for i, t in enumerate(tasks):
        old = old_tasks.get(str(t.get('id'))) if isinstance(t, dict) else None
        if not old or can_update_task(user, old) or not _changed(old, t):
            out.append(t)
            continue
        # finishing a task starts the next one (pending -> in progress, 25 %), whatever its department
        prev_new = out[i - 1] if i else None
        prev_old = old_tasks.get(str(prev_new.get('id'))) if isinstance(prev_new, dict) else None
        if (prev_new and prev_old and _done(prev_new) and not _done(prev_old) and can_update_task(user, prev_old)
                and old.get('status') == 'pending' and t.get('status') == 'in_progress' and _pct(t) <= 25
                and all(old.get(f) == t.get(f) for f in PROGRESS_FIELDS if f not in ('status', 'progressPercent', 'lastUpdatedDate'))):
            out.append(t)
            continue
        kept = dict(t)
        for f in PROGRESS_FIELDS:
            if f in old:
                kept[f] = old[f]
            else:
                kept.pop(f, None)
        out.append(kept)
        refused.append({'id': t.get('id'), 'taskName': t.get('taskName') or old.get('taskName') or '',
                        'department': old.get('department') or ''})
    if not refused:
        return new_data, []
    data = dict(new_data)
    data['tasks'] = out
    total = len(out)
    done = sum(1 for t in out if _done(t))
    progress = round(done * 100 / total) if total else 0
    data['totalTasks'], data['completedTasks'], data['overallProgress'] = total, done, progress
    if data.get('status') in ('planned', 'in_progress', 'completed'):
        data['status'] = 'completed' if progress >= 100 else 'in_progress' if progress > 0 else 'planned'
    return data, refused
