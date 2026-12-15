"""Helpers shared by app.py and analytics.py (permissions, formatting, month helpers)."""
from calendar import monthrange
from datetime import date, datetime, timedelta
from functools import wraps

from flask import abort, redirect, request, session, url_for

from models import User, db


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def inr(value):
    """Format a number as Indian rupees with lakh/crore grouping."""
    v = int(round(value or 0))
    s = str(abs(v))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return ("-" if v < 0 else "") + "₹" + s


def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    u = db.session.get(User, uid)
    return u if u and u.active and u.status == "approved" else None


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not current_user():
            return redirect(url_for("login", next=request.path))
        return f(*a, **kw)
    return wrapper


def roles_required(*roles):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **kw):
            u = current_user()
            if not u:
                return redirect(url_for("login", next=request.path))
            if u.role not in roles:
                abort(403)
            return f(*a, **kw)
        return wrapper
    return deco


def team_employees():
    """Query of sales employees the logged-in user is allowed to see."""
    u = current_user()
    q = User.query.filter_by(role="employee", active=True, status="approved")
    if u.role == "employee":
        q = q.filter(User.id == u.id)
    elif u.role == "manager":
        q = q.filter(User.manager_id == u.id)
    return q.order_by(User.name)


def can_access(user_id):
    return team_employees().filter(User.id == user_id).first() is not None


def get_month():
    m = request.args.get("month") or request.form.get("month") or ""
    try:
        datetime.strptime(m, "%Y-%m")
        return m
    except ValueError:
        return date.today().strftime("%Y-%m")


def month_range(month):
    y, m = map(int, month.split("-"))
    return date(y, m, 1), date(y, m, monthrange(y, m)[1])


def month_label(month):
    return datetime.strptime(month, "%Y-%m").strftime("%B %Y")


# --------------------------------------------------------------------------
# Monthly / weekly reporting view
# --------------------------------------------------------------------------
def week_key(d):
    """ISO week label for a date, e.g. 2026-W50 (weeks run Monday to Sunday)."""
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def week_range(week):
    start = datetime.strptime(week + "-1", "%G-W%V-%u").date()
    return start, start + timedelta(days=6)


def get_view():
    """The reporting view requested: monthly (?month=YYYY-MM) or weekly (?week=YYYY-Www).
    The chosen kind is remembered in the session so it carries across pages."""
    kind = request.args.get("view") or request.form.get("view")
    if kind in ("monthly", "weekly"):
        session["view"] = kind
    else:
        kind = session.get("view", "monthly")
    today = date.today()
    if kind == "weekly":
        w = request.args.get("week") or request.form.get("week") or ""
        try:
            start, end = week_range(w)
        except ValueError:
            w = week_key(today)
            start, end = week_range(w)
        label = f"Week {w[-2:]} \u00b7 {start.strftime('%d %b')} - {end.strftime('%d %b %Y')}"
        return {"kind": "weekly", "key": w, "start": start, "end": end, "label": label,
                "month": end.strftime("%Y-%m"), "week_key": w, "args": {"view": "weekly", "week": w}}
    m = get_month()
    start, end = month_range(m)
    return {"kind": "monthly", "key": m, "start": start, "end": end, "label": month_label(m),
            "month": m, "week_key": week_key(min(end, today)), "args": {"view": "monthly", "month": m}}
