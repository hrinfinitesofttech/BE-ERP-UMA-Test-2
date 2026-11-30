"""
Company Rules & Regulations of Uma Techno Fab, as issued by the company ("rules and regulation.pdf").

One source for the ERP: the HR "Rules & Regulations" page reads it from GET /api/hr/company-policy/, the offer letter
attaches it as its terms, and the shift / weekly-off defaults are applied from it by `manage.py apply_company_setup`.
"""

# "Office Timing For Workers 8:30 to 8:00 / For Staff 9:00 to 8:00" - read as 8:30 AM to 8:00 PM and 9:00 AM to 8:00 PM.
WORKER_SHIFT = {'name': 'Worker Shift', 'start': '08:30', 'end': '20:00', 'text': 'Office timing for Workers: 8:30 to 8:00'}
STAFF_SHIFT = {'name': 'Staff Shift', 'start': '09:00', 'end': '20:00', 'text': 'Office timing for Staff: 9:00 to 8:00'}

WEEKLY_OFF = 'Thursday'
WEEKLY_OFF_WEEKDAY = 3  # Python weekday (Monday=0)

HOLIDAYS = [
    {'name': 'Diwali', 'days': 7},
    {'name': 'Holi', 'days': 1},
    {'name': 'Janmashtami', 'days': 2},
    {'name': 'Ashadhibij', 'days': 1},
    {'name': 'Uttarayan', 'days': 2},
    {'name': 'Rakshabandhan', 'days': 1},
]

CONTACT_NUMBERS = '9925011676 / 9825098367 / 8735933517 / 9119176676'
WEBSITES = ['www.umafabrication.com', 'www.umatechnofab.com']

SECTIONS = [
    {'no': 1, 'title': 'Working Hours', 'points': [
        WORKER_SHIFT['text'],
        STAFF_SHIFT['text'],
        'Employees must report to work on time.',
        'All employees must follow the assigned duty schedule.',
    ]},
    {'no': 2, 'title': 'Weekly Off', 'points': [f'Weekly Off: {WEEKLY_OFF}']},
    {'no': 3, 'title': 'Leave Policy', 'points': [
        'Leave must be approved by the reporting manager or HR.',
        'Employees should inform HR in advance before taking leave.',
        'In case of emergency or sickness, HR must be informed as soon as possible.',
        'Unauthorized absence may result in salary deduction as per company policy.',
    ]},
    {'no': 4, 'title': 'Holidays', 'points': ['Company holidays will be as per the approved Holiday List.'],
     'holidays': HOLIDAYS},
    {'no': 5, 'title': 'Salary Policy', 'points': [
        'Salary will be paid monthly.',
        "Salary will be credited to the employee's registered bank account.",
    ]},
    {'no': 6, 'title': 'Overtime (OT)', 'points': [
        'Overtime must be approved by the authorized person.',
        'OT payment will be calculated as per applicable company policy and legal provisions.',
    ]},
    {'no': 7, 'title': 'General Rules', 'points': [
        'Employees must maintain discipline and punctuality.',
        'Company property must be handled carefully.',
        'Employees must maintain cleanliness in the workplace.',
        'Employees must follow safety instructions.',
        'Misconduct or violation of company rules may result in disciplinary action as per applicable rules.',
    ]},
]


def policy_payload():
    return {
        'title': 'Company Rules & Regulations',
        'weeklyOff': WEEKLY_OFF,
        'shifts': [WORKER_SHIFT, STAFF_SHIFT],
        'holidayEntitlement': HOLIDAYS,
        'holidayEntitlementDays': sum(h['days'] for h in HOLIDAYS),
        'contactNumbers': CONTACT_NUMBERS,
        'websites': WEBSITES,
        'sections': SECTIONS,
    }
