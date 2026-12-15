import csv
import io
import os
from calendar import monthrange
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (Flask, Response, abort, flash, redirect, render_template,
                   request, session, url_for)
from sqlalchemy import func, or_

from analytics import bp as analytics_bp
from common import (can_access, current_user, get_month, get_view, inr, login_required,
                    month_label, month_range, roles_required, team_employees)
from models import (CHANNEL_CHOICES, CHANNELS, DSR, PLAN_STATUSES, PRODUCT_CATEGORIES,
                    REASON_CATEGORIES, ROLE_LABELS, ROLES, Plan, Product, Reason,
                    SaleReturn, Target, User, WHOLESALE_EXTRA_DISCOUNT, WeeklyTarget, db)

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-in-production")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(BASE_DIR, "sales.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db.init_app(app)
app.jinja_env.filters["inr"] = inr
app.register_blueprint(analytics_bp)


def prorated_targets(ids, start, end):
    """Target for any date range, derived from monthly targets by the days falling in each month.
    Returns {user_id: [retail, wholesale, has_monthly_target]}."""
    days, d = {}, start
    while d <= end:
        k = d.strftime("%Y-%m")
        days[k] = days.get(k, 0) + 1
        d += timedelta(days=1)
    out = {i: [0.0, 0.0, False] for i in ids}
    for t in Target.query.filter(Target.user_id.in_(ids), Target.month.in_(list(days))).all():
        dim = monthrange(int(t.month[:4]), int(t.month[5:]))[1]
        share = days[t.month] / dim
        o = out[t.user_id]
        o[0] += (t.retail_target or 0) * share
        o[1] += (t.wholesale_target or 0) * share
        o[2] = True
    return out


def perf_rows(view, employees):
    """Target vs achievement per employee for a monthly or weekly view."""
    ids = [e.id for e in employees]
    start, end = view["start"], view["end"]
    monthly = view["kind"] == "monthly"
    rev = {}
    for uid, ch, total in (
        db.session.query(DSR.user_id, DSR.channel, func.sum(DSR.revenue))
        .filter(DSR.user_id.in_(ids), DSR.date >= start, DSR.date <= end)
        .group_by(DSR.user_id, DSR.channel).all()
    ):
        rev[(uid, ch)] = total or 0
    # returns recorded in the period are deducted from the channel they were sold in
    ret = {}
    for uid, ch, total in (
        db.session.query(SaleReturn.user_id, DSR.channel, func.sum(SaleReturn.amount))
        .join(DSR, DSR.id == SaleReturn.dsr_id)
        .filter(SaleReturn.user_id.in_(ids), SaleReturn.return_date >= start,
                SaleReturn.return_date <= end)
        .group_by(SaleReturn.user_id, DSR.channel).all()
    ):
        ret[(uid, ch)] = total or 0

    targets, reasons, plans = {}, {}, {}   # targets: uid -> (retail, wholesale, source)
    if monthly:
        for t in Target.query.filter(Target.user_id.in_(ids), Target.month == view["key"]).all():
            targets[t.user_id] = (t.retail_target or 0, t.wholesale_target or 0, "set")
        for r in Reason.query.filter(Reason.user_id.in_(ids), Reason.month == view["key"]).all():
            reasons.setdefault(r.user_id, []).append(r)
        for p in Plan.query.filter(Plan.user_id.in_(ids), Plan.month == view["key"]).all():
            plans.setdefault(p.user_id, []).append(p)
    else:
        # weekly: an explicit weekly target wins; otherwise prorate the monthly target
        for uid, (rt, wt, has) in prorated_targets(ids, start, end).items():
            if has:
                targets[uid] = (round(rt), round(wt), "prorated")
        for t in WeeklyTarget.query.filter(WeeklyTarget.user_id.in_(ids),
                                           WeeklyTarget.week == view["key"]).all():
            targets[t.user_id] = (t.retail_target or 0, t.wholesale_target or 0, "set")

    rows = []
    for e in employees:
        rt, wt, src = targets.get(e.id, (0, 0, "none"))
        returns_amt = ret.get((e.id, "Retail"), 0) + ret.get((e.id, "Wholesale"), 0)
        retail = rev.get((e.id, "Retail"), 0) - ret.get((e.id, "Retail"), 0)
        wholesale = rev.get((e.id, "Wholesale"), 0) - ret.get((e.id, "Wholesale"), 0)
        achieved = retail + wholesale   # net of returns
        target = rt + wt
        pct = (achieved / target * 100) if target else None
        if pct is None:
            status = "No target"
        elif pct >= 100:
            status = "Achieved"
        elif pct >= 80:
            status = "Near target"
        else:
            status = "Below target"
        rows.append({
            "user": e, "channel": e.channel, "retail": retail, "wholesale": wholesale,
            "returns": returns_amt,
            "achieved": achieved, "target": target, "target_source": src,
            "retail_target": rt, "wholesale_target": wt,
            "gap": max(target - achieved, 0), "pct": pct, "status": status,
            "reasons": reasons.get(e.id, []), "plans": plans.get(e.id, []),
            "shortfall": pct is not None and pct < 100,
        })
    return rows


# --------------------------------------------------------------------------
# Context
# --------------------------------------------------------------------------
@app.context_processor
def inject():
    u = current_user()
    return {"user": u, "ROLE_LABELS": ROLE_LABELS, "month_label": month_label,
            # cost price / margin / stock value are hidden from sales employees
            "show_cost": bool(u and u.role != "employee"),
            "pending_count": (User.query.filter_by(status="pending").count()
                              if u and u.role == "admin" else 0)}


@app.errorhandler(403)
def forbidden(_):
    return render_template("error.html", code=403,
                           msg="You do not have access to this page."), 403


@app.errorhandler(404)
def not_found(_):
    return render_template("error.html", code=404, msg="Page not found."), 404


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        u = User.query.filter(func.lower(User.email) == email).first()
        if u and u.check_password(request.form.get("password", "")) and u.status == "pending":
            flash("Your registration is waiting for Admin approval. You can sign in once it is approved - "
                  "use 'Check registration status' to see where it stands.", "warn")
            return render_template("login.html")
        if u and u.check_password(request.form.get("password", "")) and u.status == "rejected":
            flash("Your registration was not approved."
                  + (f" Reason: {u.review_note}." if u.review_note else "") + " Please contact your Admin.", "error")
            return render_template("login.html")
        if u and u.check_password(request.form.get("password", "")) and not u.active:
            flash("This account has been deactivated. Please contact your Admin.", "error")
            return render_template("login.html")
        if u and u.active and u.status == "approved" and u.check_password(request.form.get("password", "")):
            session.clear()
            session["user_id"] = u.id
            nxt = request.args.get("next") or url_for("dashboard")
            if not nxt.startswith("/"):
                nxt = url_for("dashboard")
            return redirect(nxt)
        flash("Invalid email or password.", "error")
    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    """Self sign-up. The very first account becomes Admin; later ones are Sales Employees."""
    first_user = User.query.count() == 0
    managers = User.query.filter(User.role.in_(["manager", "head"]),
                                 User.active == True).order_by(User.name).all()  # noqa: E712
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        mgr = request.form.get("manager_id", type=int)
        channel = request.form.get("channel", "Retail")
        if not name or "@" not in email:
            flash("Please enter your name and a valid email.", "error")
        elif not first_user and channel not in CHANNELS:
            flash("Choose whether you sell Retail (showroom) or Wholesale.", "error")
        elif len(pw) < 6:
            flash("Password must be at least 6 characters.", "error")
        elif pw != request.form.get("confirm", ""):
            flash("Passwords do not match.", "error")
        elif User.query.filter(func.lower(User.email) == email).first():
            flash("That email is already registered. Please sign in, or check your registration status.", "error")
        elif not first_user and mgr and mgr not in [m.id for m in managers]:
            flash("Choose a valid manager.", "error")
        else:
            u = User(name=name, email=email,
                     role="admin" if first_user else "employee",
                     channel="Retail" if first_user else channel,
                     manager_id=None if first_user else mgr,
                     status="approved" if first_user else "pending")
            u.set_password(pw)
            db.session.add(u)
            db.session.commit()
            session.clear()
            if first_user:     # the very first account is the Admin and is approved straight away
                session["user_id"] = u.id
                flash("Welcome! Your account has been created. You are the Admin - add other users from the Users page.", "ok")
                return redirect(url_for("dashboard"))
            return render_template("register_done.html", u=u)    # pending: cannot sign in yet
    return render_template("register.html", first_user=first_user, managers=managers)


@app.route("/status", methods=["GET", "POST"])
def registration_status():
    """Lets a person see whether their sign-up is Pending, Approved or Not approved."""
    found = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        u = User.query.filter(func.lower(User.email) == email).first()
        if u and u.check_password(request.form.get("password", "")):
            found = u
        else:
            flash("Email or password is incorrect.", "error")
    return render_template("status.html", found=found)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/")
def index():
    """Public home page. Signed-in users see an Open dashboard button."""
    return render_template("home.html")


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------
@app.route("/dashboard")
@login_required
def dashboard():
    view = get_view()
    emps = team_employees().all()
    ids = [e.id for e in emps]
    rows = perf_rows(view, emps)
    start, end = view["start"], view["end"]

    total_target = sum(r["target"] for r in rows)
    achieved = sum(r["achieved"] for r in rows)
    retail = sum(r["retail"] for r in rows)
    wholesale = sum(r["wholesale"] for r in rows)
    kpi = {
        "target": total_target, "achieved": achieved,
        "pct": (achieved / total_target * 100) if total_target else None,
        "retail": retail, "wholesale": wholesale,
        "returns": sum(r["returns"] for r in rows),
        "gap": max(total_target - achieved, 0),
        "below": sum(1 for r in rows if r["status"] == "Below target"),
        "met": sum(1 for r in rows if r["status"] == "Achieved"),
        "pending_reasons": (sum(1 for r in rows if r["shortfall"] and not r["reasons"])
                            if view["kind"] == "monthly" else 0),
    }

    daily = dict(
        db.session.query(DSR.date, func.sum(DSR.revenue))
        .filter(DSR.user_id.in_(ids), DSR.date >= start, DSR.date <= end)
        .group_by(DSR.date).all()
    )
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    daily_labels = [d.strftime("%d" if view["kind"] == "monthly" else "%a %d") for d in days]
    daily_values, running, cum = [], 0, []
    for d in days:
        v = float(daily.get(d, 0) or 0)
        daily_values.append(v)
        running += v
        cum.append(running)

    cats = (
        db.session.query(DSR.product_category, func.sum(DSR.revenue))
        .filter(DSR.user_id.in_(ids), DSR.date >= start, DSR.date <= end)
        .group_by(DSR.product_category).order_by(func.sum(DSR.revenue).desc()).all()
    )
    chart = {
        "daily_labels": daily_labels, "daily": daily_values, "cumulative": cum,
        "cat_labels": [c[0] for c in cats], "cat_values": [float(c[1] or 0) for c in cats],
        "emp_labels": [r["user"].name for r in rows],
        "emp_target": [r["target"] for r in rows],
        "emp_achieved": [r["achieved"] for r in rows],
        "channel": [retail, wholesale],
    }
    ranked = sorted([r for r in rows if r["pct"] is not None],
                    key=lambda r: r["pct"], reverse=True)
    return render_template("dashboard.html", view=view, kpi=kpi, chart=chart,
                           ranked=ranked, n_emps=len(emps))


# --------------------------------------------------------------------------
# DSR
# --------------------------------------------------------------------------
@app.route("/dsr")
@login_required
def dsr_list():
    month = get_month()
    start, end = month_range(month)
    emps = team_employees().all()
    ids = [e.id for e in emps]
    q = DSR.query.filter(DSR.user_id.in_(ids), DSR.date >= start, DSR.date <= end)
    emp_id = request.args.get("employee", type=int)
    channel = request.args.get("channel", "")
    if emp_id and emp_id in ids:
        q = q.filter(DSR.user_id == emp_id)
    if channel in CHANNELS:
        q = q.filter(DSR.channel == channel)
    entries = q.order_by(DSR.date.desc(), DSR.id.desc()).limit(500).all()
    total = sum(e.revenue for e in entries)
    return render_template("dsr_list.html", month=month, entries=entries, emps=emps,
                           emp_id=emp_id, channel=channel, channels=CHANNELS, total=total)


@app.route("/dsr/new", methods=["GET", "POST"])
@roles_required("employee")
def dsr_new():
    u = current_user()
    products = Product.query.filter_by(active=True).order_by(Product.category, Product.name).all()
    if request.method == "POST":
        try:
            d = datetime.strptime(request.form["date"], "%Y-%m-%d").date()
            units = int(request.form.get("units") or 0)
            unit_price = float(request.form.get("unit_price") or 0)
            visits = int(request.form.get("visits") or 0)
            product_id = int(request.form.get("product_id") or 0)
        except (ValueError, KeyError):
            flash("Please enter valid values.", "error")
            return redirect(url_for("dsr_new"))
        channel = request.form.get("channel")
        p = db.session.get(Product, product_id)
        if d > date.today():
            flash("Date cannot be in the future.", "error")
        elif not p or not p.active:
            flash("Choose a product from the catalog.", "error")
        elif units < 1 or visits < 0:
            flash("Units must be at least 1 and visits cannot be negative.", "error")
        elif unit_price <= 0:
            flash("Enter the selling price per unit.", "error")
        elif unit_price > p.mrp:
            flash(f"Selling price cannot be above the MRP ({inr(p.mrp)}).", "error")
        elif channel not in u.allowed_channels:
            flash("Choose a valid channel. Your account sells in: "
                  + ", ".join(u.allowed_channels) + ".", "error")
        else:
            row = DSR(
                user_id=u.id, date=d, channel=channel, product_id=p.id,
                product_category=p.category,
                customer_name=request.form.get("customer_name", "").strip()[:150],
                units=units, revenue=round(units * unit_price, 2),
                mrp_value=round(units * p.mrp, 2), cost_value=round(units * p.cost_price, 2),
                visits=visits, notes=request.form.get("notes", "").strip()[:500])
            db.session.add(row)
            db.session.commit()
            limit = p.policy_limit(channel)
            if row.discount_pct > limit + 0.01:
                flash(f"Saved - but the {row.discount_pct:.1f}% discount is above the "
                      f"{limit:.0f}% policy limit for this product, so it is flagged for review.", "warn")
            else:
                flash("DSR entry saved.", "ok")
            return redirect(url_for("dsr_list", month=d.strftime("%Y-%m")))
    return render_template("dsr_form.html", today=date.today().isoformat(),
                           channels=u.allowed_channels, products=products,
                           wholesale_extra=WHOLESALE_EXTRA_DISCOUNT)


@app.route("/dsr/<int:entry_id>/delete", methods=["POST"])
@login_required
def dsr_delete(entry_id):
    u = current_user()
    e = db.get_or_404(DSR, entry_id)
    if e.user_id != u.id and u.role != "admin":
        abort(403)
    month = e.date.strftime("%Y-%m")
    db.session.delete(e)
    db.session.commit()
    flash("Entry deleted.", "ok")
    return redirect(url_for("dsr_list", month=month))


# --------------------------------------------------------------------------
# Targets
# --------------------------------------------------------------------------
@app.route("/targets", methods=["GET", "POST"])
@roles_required("manager", "head", "admin")
def targets():
    view = get_view()
    emps = team_employees().all()
    ids = [e.id for e in emps]
    me = current_user()

    def read_pair(e):
        """(retail, wholesale) from the form, zeroed for the channel the employee does not sell."""
        rv = max(float(request.form.get(f"retail_{e.id}") or 0), 0)
        wv = max(float(request.form.get(f"wholesale_{e.id}") or 0), 0)
        if e.channel == "Wholesale":
            rv = 0
        if e.channel == "Retail":
            wv = 0
        return rv, wv

    if request.method == "POST":
        if view["kind"] == "weekly":
            for e in emps:
                r, w = request.form.get(f"retail_{e.id}"), request.form.get(f"wholesale_{e.id}")
                if r is None and w is None:
                    continue
                existing = WeeklyTarget.query.filter_by(user_id=e.id, week=view["key"]).first()
                if not (r or "").strip() and not (w or "").strip():
                    if existing:                       # blank = go back to the prorated monthly target
                        db.session.delete(existing)
                    continue
                try:
                    rv, wv = read_pair(e)
                except ValueError:
                    flash(f"Invalid number for {e.name}.", "error")
                    continue
                if not existing:
                    existing = WeeklyTarget(user_id=e.id, week=view["key"])
                    db.session.add(existing)
                existing.retail_target, existing.wholesale_target, existing.set_by = rv, wv, me.id
            db.session.commit()
            flash(f"Weekly targets saved for {view['label']}. Blank rows use the prorated monthly target.", "ok")
        else:
            for e in emps:
                if request.form.get(f"retail_{e.id}") is None and request.form.get(f"wholesale_{e.id}") is None:
                    continue
                try:
                    rv, wv = read_pair(e)
                except ValueError:
                    flash(f"Invalid number for {e.name}.", "error")
                    continue
                t = Target.query.filter_by(user_id=e.id, month=view["key"]).first()
                if not t:
                    t = Target(user_id=e.id, month=view["key"])
                    db.session.add(t)
                t.retail_target, t.wholesale_target, t.set_by = rv, wv, me.id
            db.session.commit()
            flash(f"Targets saved for {view['label']}.", "ok")
        return redirect(url_for("targets", **view["args"]))

    if view["kind"] == "weekly":
        wmap = {t.user_id: t for t in WeeklyTarget.query.filter(
            WeeklyTarget.week == view["key"], WeeklyTarget.user_id.in_(ids)).all()}
        pro = prorated_targets(ids, view["start"], view["end"])
        return render_template("targets.html", view=view, emps=emps, wmap=wmap, pro=pro, tmap={})
    tmap = {t.user_id: t for t in Target.query.filter(
        Target.month == view["key"], Target.user_id.in_(ids)).all()}
    return render_template("targets.html", view=view, emps=emps, tmap=tmap, wmap={}, pro={})


# --------------------------------------------------------------------------
# Performance + reasons + plans
# --------------------------------------------------------------------------
@app.route("/performance")
@login_required
def performance():
    view = get_view()
    rows = perf_rows(view, team_employees().all())
    return render_template("performance.html", view=view, month=view["month"], rows=rows)


@app.route("/export/performance.csv")
@login_required
def export_performance():
    view = get_view()
    rows = perf_rows(view, team_employees().all())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Employee", "Period", "Retail Target", "Wholesale Target", "Total Target", "Target Source",
                "Retail Revenue (net)", "Wholesale Revenue (net)", "Total Revenue (net)",
                "Returns Deducted", "Achievement %",
                "Status", "Reason(s)", "Improvement plan(s)"])
    for r in rows:
        w.writerow([
            r["user"].name, view["key"], r["retail_target"], r["wholesale_target"], r["target"],
            r["target_source"],
            round(r["retail"], 2), round(r["wholesale"], 2), round(r["achieved"], 2),
            round(r["returns"], 2),
            "" if r["pct"] is None else round(r["pct"], 1), r["status"],
            "; ".join(x.category for x in r["reasons"]),
            "; ".join(f"{x.action} [{x.status}]" for x in r["plans"]),
        ])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=performance_{view['key']}.csv"})


@app.route("/improvement")
@login_required
def improvement():
    month = get_month()
    ids = [e.id for e in team_employees().all()]
    reasons = Reason.query.filter(Reason.user_id.in_(ids), Reason.month == month) \
        .order_by(Reason.created_at.desc()).all()
    plans = Plan.query.filter(Plan.user_id.in_(ids), Plan.month == month) \
        .order_by(Plan.created_at.desc()).all()
    return render_template("improvement.html", month=month, reasons=reasons,
                           plans=plans, statuses=PLAN_STATUSES)


@app.route("/reasons/new", methods=["GET", "POST"])
@roles_required("employee", "manager", "head", "admin")
def reason_new():
    me = current_user()
    month = get_month()
    emps = team_employees().all()
    if request.method == "POST":
        uid = request.form.get("user_id", type=int)
        if not uid or not can_access(uid):
            abort(403)
        cat = request.form.get("category")
        if cat not in REASON_CATEGORIES:
            flash("Choose a reason category.", "error")
        else:
            db.session.add(Reason(user_id=uid, month=month, category=cat,
                                  details=request.form.get("details", "").strip(),
                                  created_by=me.id))
            db.session.commit()
            flash("Reason recorded.", "ok")
            return redirect(url_for("improvement", month=month))
    return render_template("reason_form.html", month=month, emps=emps,
                           categories=REASON_CATEGORIES,
                           sel=request.args.get("user_id", type=int))


@app.route("/plans/new", methods=["GET", "POST"])
@roles_required("manager", "head", "admin")
def plan_new():
    me = current_user()
    month = get_month()
    emps = team_employees().all()
    if request.method == "POST":
        uid = request.form.get("user_id", type=int)
        if not uid or not can_access(uid):
            abort(403)
        action = request.form.get("action", "").strip()
        due = None
        if request.form.get("due_date"):
            try:
                due = datetime.strptime(request.form["due_date"], "%Y-%m-%d").date()
            except ValueError:
                flash("Invalid due date.", "error")
                return redirect(url_for("plan_new", month=month))
        if not action:
            flash("Describe the action to be taken.", "error")
        else:
            db.session.add(Plan(user_id=uid, month=month, action=action,
                                due_date=due, created_by=me.id))
            db.session.commit()
            flash("Improvement plan created.", "ok")
            return redirect(url_for("improvement", month=month))
    return render_template("plan_form.html", month=month, emps=emps,
                           sel=request.args.get("user_id", type=int))


@app.route("/plans/<int:plan_id>/status", methods=["POST"])
@roles_required("employee", "manager", "head", "admin")
def plan_status(plan_id):
    p = db.get_or_404(Plan, plan_id)
    if not can_access(p.user_id):
        abort(403)
    s = request.form.get("status")
    if s in PLAN_STATUSES:
        p.status = s
        db.session.commit()
        flash("Plan status updated.", "ok")
    return redirect(url_for("improvement", month=p.month))


# --------------------------------------------------------------------------
# Admin: employees
# --------------------------------------------------------------------------
@app.route("/employees", methods=["GET", "POST"])
@roles_required("admin")
def employees():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role")
        channel = request.form.get("channel", "Retail")
        pw = request.form.get("password", "")
        mgr = request.form.get("manager_id", type=int)
        if not name or not email or role not in ROLES or len(pw) < 6 or channel not in CHANNEL_CHOICES:
            flash("Name, email, role and a password of 6+ characters are required.", "error")
        elif User.query.filter(func.lower(User.email) == email).first():
            flash("That email is already registered.", "error")
        else:
            u = User(name=name, email=email, role=role, channel=channel,
                     manager_id=mgr if role == "employee" else None)
            u.set_password(pw)
            db.session.add(u)
            db.session.commit()
            flash(f"User {name} created.", "ok")
        return redirect(url_for("employees"))
    pending = User.query.filter_by(status="pending").order_by(User.created_at).all()
    users = User.query.filter(User.status != "pending").order_by(User.role, User.name).all()
    managers = User.query.filter(User.role.in_(["manager", "head"]), User.active == True).all()  # noqa: E712
    return render_template("employees.html", users=users, managers=managers, roles=ROLES,
                           channels=CHANNEL_CHOICES, pending=pending)


@app.route("/employees/<int:uid>/approve", methods=["POST"])
@roles_required("admin")
def employee_approve(uid):
    u = db.get_or_404(User, uid)
    if u.status == "approved":
        flash(f"{u.name} is already approved.", "ok")
        return redirect(url_for("employees"))
    ch = request.form.get("channel")
    if ch in CHANNEL_CHOICES:
        u.channel = ch
    mgr = request.form.get("manager_id", type=int)
    if mgr and User.query.filter(User.id == mgr, User.role.in_(["manager", "head"]),
                                 User.active == True).first():  # noqa: E712
        u.manager_id = mgr
    u.status, u.active = "approved", True
    u.reviewed_by, u.reviewed_at, u.review_note = current_user().id, datetime.utcnow(), None
    db.session.commit()
    flash(f"{u.name} approved - they can sign in now.", "ok")
    return redirect(url_for("employees"))


@app.route("/employees/<int:uid>/reject", methods=["POST"])
@roles_required("admin")
def employee_reject(uid):
    u = db.get_or_404(User, uid)
    if u.id == current_user().id:
        flash("You cannot reject your own account.", "error")
        return redirect(url_for("employees"))
    u.status = "rejected"
    u.reviewed_by, u.reviewed_at = current_user().id, datetime.utcnow()
    u.review_note = request.form.get("note", "").strip()[:200] or None
    db.session.commit()
    flash(f"{u.name}'s request was rejected.", "ok")
    return redirect(url_for("employees"))


@app.route("/employees/<int:uid>/toggle", methods=["POST"])
@roles_required("admin")
def employee_toggle(uid):
    u = db.get_or_404(User, uid)
    if u.id == current_user().id:
        flash("You cannot deactivate yourself.", "error")
    else:
        u.active = not u.active
        db.session.commit()
    return redirect(url_for("employees"))


@app.route("/employees/<int:uid>/channel", methods=["POST"])
@roles_required("admin")
def employee_channel(uid):
    u = db.get_or_404(User, uid)
    c = request.form.get("channel")
    if u.role == "employee" and c in CHANNEL_CHOICES:
        u.channel = c
        db.session.commit()
        flash(f"{u.name} now sells in: {c}.", "ok")
    return redirect(url_for("employees"))


@app.route("/employees/<int:uid>/reset", methods=["POST"])
@roles_required("admin")
def employee_reset(uid):
    u = db.get_or_404(User, uid)
    pw = request.form.get("password", "")
    if len(pw) < 6:
        flash("Password must be at least 6 characters.", "error")
    else:
        u.set_password(pw)
        db.session.commit()
        flash(f"Password reset for {u.name}.", "ok")
    return redirect(url_for("employees"))


@app.route("/roles")
@login_required
def roles():
    """Plain-language explanation of every role and what it can do."""
    return render_template("roles.html")


@app.cli.command("init-db")
def init_db():
    db.create_all()
    print("Database created.")


if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(debug=True)
