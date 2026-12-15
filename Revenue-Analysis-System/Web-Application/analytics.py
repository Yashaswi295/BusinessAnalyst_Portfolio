"""Product catalog + Product / Slow-moving / Discount / Return analysis.

Registered in app.py as the blueprint "an" (endpoints look like an.product_sales).
"""
from collections import defaultdict
from datetime import date, datetime, timedelta
from math import ceil

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from sqlalchemy import func
from sqlalchemy.orm import joinedload

from common import current_user, login_required, roles_required, team_employees
from models import (CHANNELS, DSR, PRODUCT_CATEGORIES, RETURN_REASONS, Product,
                    SaleReturn, User, db)

bp = Blueprint("an", __name__)

PRESETS = [("this_week", "This week"), ("last_week", "Last week"), ("30", "Last 30 days"), ("90", "Last 90 days"), ("180", "Last 6 months"),
           ("this_month", "This month"), ("last_month", "Last month"), ("ytd", "Year to date")]


@bp.app_context_processor
def _inject():
    return {"PRESETS": PRESETS, "CHANNELS": CHANNELS,
            "PRODUCT_CATEGORIES": PRODUCT_CATEGORIES, "RETURN_REASONS": RETURN_REASONS}


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------
def get_period():
    """Reporting period from ?start=&end= (custom) or ?p= preset. Default: last 90 days."""
    today = date.today()
    start = end = None
    p = request.args.get("p", "")
    try:
        if request.args.get("start") and request.args.get("end"):
            start = datetime.strptime(request.args["start"], "%Y-%m-%d").date()
            end = datetime.strptime(request.args["end"], "%Y-%m-%d").date()
            p = "custom"
    except ValueError:
        start = end = None
    if start is None or end is None or start > end:
        if p == "this_week":
            start, end = today - timedelta(days=today.weekday()), today
        elif p == "last_week":
            start = today - timedelta(days=today.weekday() + 7)
            end = start + timedelta(days=6)
        elif p == "this_month":
            start, end = today.replace(day=1), today
        elif p == "last_month":
            end = today.replace(day=1) - timedelta(days=1)
            start = end.replace(day=1)
        elif p == "ytd":
            start, end = date(today.year, 1, 1), today
        elif p in ("30", "90", "180"):
            start, end = today - timedelta(days=int(p) - 1), today
        else:
            p = "90"
            start, end = today - timedelta(days=89), today
    end = min(end, today)
    start = min(start, end)
    return {"start": start, "end": end, "days": (end - start).days + 1, "p": p,
            "label": f"{start.strftime('%d %b %Y')} to {end.strftime('%d %b %Y')}"}


def get_filters():
    channel = request.args.get("channel", "")
    category = request.args.get("category", "")
    return (channel if channel in CHANNELS else ""), (category if category in PRODUCT_CATEGORIES else "")


def scope_ids():
    """Employees the logged-in user may see (self / own team / everyone)."""
    return [e.id for e in team_employees().all()]


def _sales_by_product(ids, per, channel, category, pid=None):
    q = (db.session.query(DSR.product_id, func.sum(DSR.units), func.sum(DSR.revenue),
                          func.sum(DSR.mrp_value), func.sum(DSR.cost_value),
                          func.count(DSR.id), func.max(DSR.date))
         .filter(DSR.user_id.in_(ids), DSR.product_id.isnot(None),
                 DSR.date >= per["start"], DSR.date <= per["end"]))
    if channel:
        q = q.filter(DSR.channel == channel)
    if category:
        q = q.filter(DSR.product_category == category)
    if pid:
        q = q.filter(DSR.product_id == pid)
    return {r[0]: {"units": r[1] or 0, "gross": r[2] or 0.0, "mrp": r[3] or 0.0,
                   "cost": r[4] or 0.0, "orders": r[5], "last": r[6]}
            for r in q.group_by(DSR.product_id).all()}


def _returns_by_product(ids, per, channel, category, pid=None):
    q = (db.session.query(SaleReturn.product_id, func.sum(SaleReturn.units),
                          func.sum(SaleReturn.amount), func.count(SaleReturn.id))
         .join(DSR, DSR.id == SaleReturn.dsr_id)
         .filter(SaleReturn.user_id.in_(ids), SaleReturn.product_id.isnot(None),
                 SaleReturn.return_date >= per["start"], SaleReturn.return_date <= per["end"]))
    if channel:
        q = q.filter(DSR.channel == channel)
    if category:
        q = q.filter(DSR.product_category == category)
    if pid:
        q = q.filter(SaleReturn.product_id == pid)
    return {r[0]: {"units": r[1] or 0, "amount": r[2] or 0.0, "count": r[3]}
            for r in q.group_by(SaleReturn.product_id).all()}


def product_rows(ids, per, channel, category, include_all=False, pid=None):
    """One dict per product with sales, discount, margin and return figures for the period."""
    sales = _sales_by_product(ids, per, channel, category, pid)
    rets = _returns_by_product(ids, per, channel, category, pid)
    pq = Product.query
    if pid:
        pq = pq.filter(Product.id == pid)
    elif include_all:
        pq = pq.filter(Product.active == True)  # noqa: E712
    else:
        pq = pq.filter(Product.id.in_(list(set(sales) | set(rets))))
    if category:
        pq = pq.filter(Product.category == category)
    rows = []
    for p in pq.order_by(Product.name).all():
        s, r = sales.get(p.id, {}), rets.get(p.id, {})
        gross, mrp, cost = s.get("gross", 0.0), s.get("mrp", 0.0), s.get("cost", 0.0)
        ret_amt = r.get("amount", 0.0)
        rows.append({
            "p": p, "units": s.get("units", 0), "gross": gross, "orders": s.get("orders", 0),
            "last": s.get("last"), "mrp_val": mrp, "cost_val": cost,
            "discount": max(mrp - gross, 0), "disc_pct": (max(mrp - gross, 0) / mrp * 100) if mrp else 0,
            "margin": gross - cost, "margin_pct": ((gross - cost) / gross * 100) if gross else 0,
            "ret_units": r.get("units", 0), "ret_amt": ret_amt, "ret_count": r.get("count", 0),
            "ret_rate": (ret_amt / gross * 100) if gross else (100.0 if ret_amt else 0.0),
            "net": gross - ret_amt,
        })
    return rows


def _month_keys(start, end):
    keys, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        keys.append(f"{y}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return keys


def _ym(col):
    return func.strftime("%Y-%m", col)  # SQLite; use to_char(col,'YYYY-MM') on PostgreSQL


# --------------------------------------------------------------------------
# 1 + 2.  Product-wise sales analysis and best sellers
# --------------------------------------------------------------------------
@bp.route("/analysis/products")
@login_required
def product_sales():
    per = get_period()
    channel, category = get_filters()
    rows = product_rows(scope_ids(), per, channel, category)

    total_gross = sum(r["gross"] for r in rows)
    sold = [r for r in rows if r["units"] > 0]
    ranked = sorted(rows, key=lambda r: r["gross"], reverse=True)
    best_cut = max(1, ceil(0.2 * len(sold))) if sold else 0
    cum = 0.0
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
        r["share"] = (r["gross"] / total_gross * 100) if total_gross else 0
        before = (cum / total_gross * 100) if total_gross else 100
        r["abc"] = "A" if before < 70 else ("B" if before < 90 else "C")   # Pareto classes
        r["is_best"] = r["units"] > 0 and i <= best_cut
        cum += r["gross"]

    sort = request.args.get("sort", "gross")
    keyfn = {"gross": lambda r: r["gross"], "units": lambda r: r["units"],
             "margin": lambda r: r["margin"], "discount": lambda r: r["disc_pct"],
             "returns": lambda r: r["ret_rate"], "name": lambda r: r["p"].name.lower()}
    table = sorted(rows, key=keyfn.get(sort, keyfn["gross"]), reverse=(sort != "name"))

    top_units = sorted(sold, key=lambda r: r["units"], reverse=True)[:10]
    top_rev = sorted(sold, key=lambda r: r["gross"], reverse=True)[:10]
    top_profit = sorted(sold, key=lambda r: r["margin"], reverse=True)[:10]
    champions = {}
    for r in sold:
        c = r["p"].category
        if c not in champions or r["gross"] > champions[c]["gross"]:
            champions[c] = r
    champions = [champions[c] for c in PRODUCT_CATEGORIES if c in champions]

    cat_tot = defaultdict(float)
    for r in rows:
        cat_tot[r["p"].category] += r["gross"]
    cats = sorted(cat_tot.items(), key=lambda kv: kv[1], reverse=True)

    mrp_val = sum(r["mrp_val"] for r in rows)
    tot = {
        "units": sum(r["units"] for r in rows), "gross": total_gross,
        "discount": sum(r["discount"] for r in rows),
        "disc_pct": (sum(r["discount"] for r in rows) / mrp_val * 100) if mrp_val else 0,
        "ret": sum(r["ret_amt"] for r in rows), "margin": sum(r["margin"] for r in rows),
        "products": len(sold),
        "abc_a": sum(1 for r in rows if r["abc"] == "A" and r["gross"] > 0),
    }
    tot["margin_pct"] = (tot["margin"] / total_gross * 100) if total_gross else 0

    insights = []
    if top_rev:
        b = top_rev[0]
        insights.append(f"Best seller by revenue: {b['p'].name} - {b['share']:.1f}% of sales "
                        f"({b['units']} units).")
        if top_units and top_units[0]["p"].id != b["p"].id:
            insights.append(f"Best seller by volume: {top_units[0]['p'].name} "
                            f"({top_units[0]['units']} units).")
    if cats and total_gross:
        insights.append(f"{cats[0][0]} is the biggest category with {cats[0][1] / total_gross * 100:.0f}% of revenue.")
    if sold:
        insights.append(f"{tot['abc_a']} of {len(sold)} products (class A) generate about 70% of revenue.")
    risky = [r for r in sold if r["units"] >= 5 and r["ret_rate"] >= 5]
    if risky:
        w = max(risky, key=lambda r: r["ret_rate"])
        insights.append(f"Highest return rate: {w['p'].name} at {w['ret_rate']:.1f}% of its sales value.")

    chart = {"rev_labels": [r["p"].name for r in top_rev], "rev_values": [round(r["gross"]) for r in top_rev],
             "cat_labels": [c[0] for c in cats], "cat_values": [round(c[1]) for c in cats]}
    return render_template("product_sales.html", per=per, channel=channel, category=category,
                           table=table, sort=sort, tot=tot, top_units=top_units, top_rev=top_rev,
                           top_profit=top_profit, champions=champions, insights=insights, chart=chart)


@bp.route("/analysis/products/<int:pid>")
@login_required
def product_detail(pid):
    p = db.get_or_404(Product, pid)
    per = get_period()
    channel, _ = get_filters()
    ids = scope_ids()
    rows = product_rows(ids, per, channel, "", pid=pid)
    row = rows[0] if rows else None

    today = date.today()
    months = _month_keys(today.replace(day=1) - timedelta(days=150), today)[-6:]
    first = date(int(months[0][:4]), int(months[0][5:]), 1)
    ym = _ym(DSR.date).label("ym")
    q = (db.session.query(ym, func.sum(DSR.units), func.sum(DSR.revenue))
         .filter(DSR.product_id == pid, DSR.user_id.in_(ids), DSR.date >= first))
    if channel:
        q = q.filter(DSR.channel == channel)
    trend = {m: (u or 0, r or 0) for m, u, r in q.group_by(ym).all()}

    qe = (db.session.query(DSR.user_id, func.sum(DSR.units), func.sum(DSR.revenue), func.sum(DSR.mrp_value))
          .filter(DSR.product_id == pid, DSR.user_id.in_(ids),
                  DSR.date >= per["start"], DSR.date <= per["end"]))
    if channel:
        qe = qe.filter(DSR.channel == channel)
    emp_rows = qe.group_by(DSR.user_id).all()
    names = {u.id: u.name for u in User.query.filter(User.id.in_([r[0] for r in emp_rows] or [0])).all()}
    by_emp = sorted(({"name": names.get(uid), "units": u or 0, "rev": r or 0,
                      "disc": ((m - r) / m * 100) if m and m > r else 0}
                     for uid, u, r, m in emp_rows), key=lambda x: x["rev"], reverse=True)

    by_channel = (db.session.query(DSR.channel, func.sum(DSR.units), func.sum(DSR.revenue))
                  .filter(DSR.product_id == pid, DSR.user_id.in_(ids),
                          DSR.date >= per["start"], DSR.date <= per["end"])
                  .group_by(DSR.channel).all())
    rr = (db.session.query(SaleReturn.reason, func.sum(SaleReturn.units), func.sum(SaleReturn.amount))
          .filter(SaleReturn.product_id == pid, SaleReturn.user_id.in_(ids),
                  SaleReturn.return_date >= per["start"], SaleReturn.return_date <= per["end"])
          .group_by(SaleReturn.reason).all())
    chart = {"labels": months, "units": [trend.get(m, (0, 0))[0] for m in months],
             "revenue": [round(trend.get(m, (0, 0))[1]) for m in months]}
    return render_template("product_detail.html", p=p, per=per, channel=channel, row=row,
                           by_emp=by_emp, by_channel=by_channel, reasons=rr, chart=chart)


# --------------------------------------------------------------------------
# 3.  Slow-moving / dead stock identification
# --------------------------------------------------------------------------
@bp.route("/analysis/slow-moving")
@roles_required("manager", "head", "admin", "management")
def slow_moving():
    per = get_period()
    channel, category = get_filters()
    slow_days = min(max(request.args.get("slow_days", 30, type=int), 1), 365)
    min_rate = min(max(request.args.get("min_rate", 5.0, type=float), 0), 1000)
    cover_limit = 180  # stock covering more than this many days of sales = overstocked
    # Stock is company-wide, so movement is measured over ALL sales staff.
    ids = [u.id for u in User.query.filter_by(role="employee").all()]
    rows = product_rows(ids, per, channel, category, include_all=True)

    lq = (db.session.query(DSR.product_id, func.max(DSR.date))
          .filter(DSR.user_id.in_(ids), DSR.product_id.isnot(None), DSR.date <= per["end"]))
    if channel:
        lq = lq.filter(DSR.channel == channel)
    last_any = dict(lq.group_by(DSR.product_id).all())

    order = {"No sales": 0, "Slow-moving": 1, "Overstocked": 2, "Healthy": 3}
    for r in rows:
        p = r["p"]
        last = last_any.get(p.id)
        r["last_any"] = last
        r["days_since"] = (per["end"] - last).days if last else None
        r["rate"] = r["units"] / per["days"] * 30
        daily = r["units"] / per["days"]
        r["cover"] = (p.stock_qty / daily) if daily > 0 and p.stock_qty > 0 else None
        r["stock_value"] = p.stock_qty * p.cost_price
        if r["units"] == 0:
            r["status"] = "No sales"
            r["why"] = (f"Not sold in this period (last sale {r['days_since']} days before period end)"
                        if last else "Never sold")
        elif r["rate"] < min_rate:
            r["status"], r["why"] = "Slow-moving", f"Only {r['rate']:.1f} units per month"
        elif r["days_since"] is not None and r["days_since"] > slow_days:
            r["status"], r["why"] = "Slow-moving", f"No sale for {r['days_since']} days"
        elif r["cover"] and r["cover"] > cover_limit:
            r["status"], r["why"] = "Overstocked", f"Stock covers about {r['cover']:.0f} days of sales"
        else:
            r["status"], r["why"] = "Healthy", ""
    rows.sort(key=lambda r: (order[r["status"]], -r["stock_value"]))

    counts = {k: sum(1 for r in rows if r["status"] == k) for k in order}
    problem = [r for r in rows if r["status"] != "Healthy"]
    locked = sum(r["stock_value"] for r in problem)
    locked_units = sum(r["p"].stock_qty for r in problem)
    by_cat = defaultdict(float)
    for r in problem:
        by_cat[r["p"].category] += r["stock_value"]
    chart = {"status_labels": list(counts), "status_values": list(counts.values()),
             "cat_labels": list(by_cat), "cat_values": [round(v) for v in by_cat.values()]}
    return render_template("slow_moving.html", per=per, channel=channel, category=category,
                           rows=rows, counts=counts, locked=locked, locked_units=locked_units,
                           slow_days=slow_days, min_rate=min_rate, cover_limit=cover_limit, chart=chart)


# --------------------------------------------------------------------------
# 4.  Discount analysis
# --------------------------------------------------------------------------
def _agg():
    return {"n": 0, "units": 0, "mrp": 0.0, "rev": 0.0, "disc": 0.0, "over": 0, "below": 0, "excess": 0.0}


def _add(a, line, over, below, excess):
    a["n"] += 1
    a["units"] += line.units or 0
    a["mrp"] += line.mrp_value or 0
    a["rev"] += line.revenue or 0
    a["disc"] += line.discount_amount
    a["over"] += 1 if over else 0
    a["below"] += 1 if below else 0
    a["excess"] += excess


def _pct(a):
    return (a["disc"] / a["mrp"] * 100) if a["mrp"] else 0


@bp.route("/analysis/discounts")
@login_required
def discounts():
    per = get_period()
    channel, category = get_filters()
    ids = scope_ids()
    show_cost = current_user().role != "employee"
    q = (DSR.query.options(joinedload(DSR.product), joinedload(DSR.user))
         .filter(DSR.user_id.in_(ids), DSR.product_id.isnot(None),
                 DSR.date >= per["start"], DSR.date <= per["end"]))
    if channel:
        q = q.filter(DSR.channel == channel)
    if category:
        q = q.filter(DSR.product_category == category)
    lines = q.all()

    total, by_emp, by_cat, by_ch, by_prod = _agg(), defaultdict(_agg), defaultdict(_agg), defaultdict(_agg), defaultdict(_agg)
    edges = [("No discount", 0.0001), ("0-5%", 5), ("5-10%", 10), ("10-15%", 15), ("15-20%", 20), ("20%+", 1e9)]
    buckets = [{"label": l, "n": 0, "value": 0.0} for l, _ in edges]
    flagged = []
    for l in lines:
        limit = l.product.policy_limit(l.channel)
        dp = l.discount_pct
        over = dp > limit + 0.01
        excess = (dp - limit) / 100 * (l.mrp_value or 0) if over else 0.0
        below = show_cost and (l.revenue or 0) < (l.cost_value or 0) - 0.01
        for agg, key in ((total, None), (by_emp, l.user.name), (by_cat, l.product_category),
                         (by_ch, l.channel), (by_prod, l.product.name)):
            _add(agg if key is None else agg[key], l, over, below, excess)
        for i, (_, hi) in enumerate(edges):
            if dp < hi or i == len(edges) - 1:
                buckets[i]["n"] += 1
                buckets[i]["value"] += l.discount_amount
                break
        if over or below:
            flagged.append({"l": l, "dp": dp, "limit": limit, "over": over, "below": below, "excess": excess})
    flagged.sort(key=lambda f: (f["excess"], f["dp"]), reverse=True)

    def table(d, n=None):
        out = [dict(name=k, pct=_pct(v), **v) for k, v in d.items()]
        out.sort(key=lambda x: x["disc"], reverse=True)
        return out[:n] if n else out
    emp_t, cat_t, ch_t, prod_t = table(by_emp), table(by_cat), table(by_ch), table(by_prod, 10)
    avg = _pct(total)
    chart = {"emp_labels": [e["name"] for e in sorted(emp_t, key=lambda x: x["pct"], reverse=True)],
             "emp_values": [round(e["pct"], 1) for e in sorted(emp_t, key=lambda x: x["pct"], reverse=True)],
             "cat_labels": [c["name"] for c in cat_t], "cat_values": [round(c["pct"], 1) for c in cat_t],
             "b_labels": [b["label"] for b in buckets], "b_values": [b["n"] for b in buckets], "avg": round(avg, 1)}
    return render_template("discounts.html", per=per, channel=channel, category=category, total=total,
                           avg=avg, emp_t=emp_t, cat_t=cat_t, ch_t=ch_t, prod_t=prod_t,
                           flagged=flagged[:25], n_flagged=len(flagged), buckets=buckets,
                           chart=chart, show_cost=show_cost)


# --------------------------------------------------------------------------
# 5.  Return analysis + recording returns
# --------------------------------------------------------------------------
@bp.route("/analysis/returns")
@login_required
def returns():
    per = get_period()
    channel, category = get_filters()
    ids = scope_ids()
    high = min(max(request.args.get("high", 5.0, type=float), 0), 100)

    rq = (SaleReturn.query.join(DSR, DSR.id == SaleReturn.dsr_id)
          .options(joinedload(SaleReturn.product), joinedload(SaleReturn.user))
          .filter(SaleReturn.user_id.in_(ids), SaleReturn.return_date >= per["start"],
                  SaleReturn.return_date <= per["end"]))
    sq = db.session.query(DSR.user_id, DSR.product_category, DSR.units, DSR.revenue, DSR.date) \
        .filter(DSR.user_id.in_(ids), DSR.date >= per["start"], DSR.date <= per["end"])
    if channel:
        rq, sq = rq.filter(DSR.channel == channel), sq.filter(DSR.channel == channel)
    if category:
        rq, sq = rq.filter(DSR.product_category == category), sq.filter(DSR.product_category == category)
    rets = rq.order_by(SaleReturn.return_date.desc(), SaleReturn.id.desc()).all()
    sales = sq.all()

    sold_value = sum(s[3] or 0 for s in sales)
    sold_units = sum(s[2] or 0 for s in sales)
    ret_value = sum(r.amount for r in rets)
    ret_units = sum(r.units for r in rets)
    kpi = {"value": ret_value, "units": ret_units, "count": len(rets), "sold": sold_value,
           "rate": (ret_value / sold_value * 100) if sold_value else 0,
           "unit_rate": (ret_units / sold_units * 100) if sold_units else 0}

    reasons = defaultdict(lambda: {"count": 0, "units": 0, "value": 0.0})
    cat_ret, emp_ret = defaultdict(float), defaultdict(lambda: {"count": 0, "value": 0.0})
    mon_ret = defaultdict(float)
    for r in rets:
        x = reasons[r.reason]
        x["count"] += 1
        x["units"] += r.units
        x["value"] += r.amount
        cat_ret[r.sale.product_category] += r.amount
        emp_ret[r.user.name]["count"] += 1
        emp_ret[r.user.name]["value"] += r.amount
        mon_ret[r.return_date.strftime("%Y-%m")] += r.amount
    reason_t = sorted(({"reason": k, **v, "share": (v["value"] / ret_value * 100) if ret_value else 0}
                       for k, v in reasons.items()), key=lambda x: x["value"], reverse=True)

    cat_sales, emp_sales, mon_sales = defaultdict(float), defaultdict(float), defaultdict(float)
    uname = {u.id: u.name for u in User.query.filter(User.id.in_(ids or [0])).all()}
    for uid, cat, _u, rev, d in sales:
        cat_sales[cat] += rev or 0
        emp_sales[uname.get(uid)] += rev or 0
        mon_sales[d.strftime("%Y-%m")] += rev or 0
    cat_t = sorted(({"name": c, "value": v, "sales": cat_sales.get(c, 0),
                     "rate": (v / cat_sales[c] * 100) if cat_sales.get(c) else 0}
                    for c, v in cat_ret.items()), key=lambda x: x["rate"], reverse=True)
    emp_t = sorted(({"name": n, "count": v["count"], "value": v["value"], "sales": emp_sales.get(n, 0),
                     "rate": (v["value"] / emp_sales[n] * 100) if emp_sales.get(n) else 0}
                    for n, v in emp_ret.items()), key=lambda x: x["rate"], reverse=True)
    prod_t = sorted((r for r in product_rows(ids, per, channel, category) if r["ret_units"] > 0),
                    key=lambda r: r["ret_rate"], reverse=True)

    months = _month_keys(per["start"], per["end"])
    chart = {"reason_labels": [r["reason"] for r in reason_t], "reason_values": [round(r["value"]) for r in reason_t],
             "cat_labels": [c["name"] for c in cat_t], "cat_values": [round(c["rate"], 1) for c in cat_t],
             "m_labels": months,
             "m_rate": [round(mon_ret[m] / mon_sales[m] * 100, 2) if mon_sales.get(m) else 0 for m in months],
             "m_value": [round(mon_ret.get(m, 0)) for m in months]}
    return render_template("returns.html", per=per, channel=channel, category=category, kpi=kpi,
                           reason_t=reason_t, cat_t=cat_t, emp_t=emp_t, prod_t=prod_t, rets=rets[:30],
                           high=high, chart=chart)


@bp.route("/returns/new", methods=["GET", "POST"])
@roles_required("employee", "manager", "head", "admin")
def return_new():
    me = current_user()
    ids = scope_ids()
    today = date.today()
    if request.method == "POST":
        line = db.session.get(DSR, request.form.get("dsr_id", type=int) or 0)
        if not line or line.user_id not in ids or not line.product_id:
            abort(403)
        units = request.form.get("units", type=int) or 0
        reason = request.form.get("reason")
        try:
            rdate = datetime.strptime(request.form.get("return_date", ""), "%Y-%m-%d").date()
        except ValueError:
            rdate = None
        if reason not in RETURN_REASONS:
            flash("Choose a return reason.", "error")
        elif rdate is None or rdate > today or rdate < line.date:
            flash("Return date must be between the sale date and today.", "error")
        elif units < 1 or units > line.returnable_units:
            flash(f"Units must be between 1 and {line.returnable_units} (units still returnable on this sale).", "error")
        else:
            db.session.add(SaleReturn(
                dsr_id=line.id, user_id=line.user_id, product_id=line.product_id, units=units,
                amount=round(line.revenue * units / line.units, 2), reason=reason,
                details=request.form.get("details", "").strip()[:500], return_date=rdate,
                created_by=me.id))
            db.session.commit()
            flash("Return recorded. It is deducted from the seller's revenue for the return month.", "ok")
            return redirect(url_for("an.returns"))
    lines = (DSR.query.options(joinedload(DSR.product), joinedload(DSR.user))
             .filter(DSR.user_id.in_(ids), DSR.product_id.isnot(None),
                     DSR.date >= today - timedelta(days=120))
             .order_by(DSR.date.desc(), DSR.id.desc()).limit(400).all())
    lines = [l for l in lines if l.returnable_units > 0]
    sel = request.args.get("dsr_id", type=int)
    if sel and sel not in [l.id for l in lines]:
        extra = db.session.get(DSR, sel)
        if extra and extra.user_id in ids and extra.product_id and extra.returnable_units > 0:
            lines.insert(0, extra)
    return render_template("return_form.html", lines=lines, sel=sel, today=today.isoformat())


# --------------------------------------------------------------------------
# Product catalog (master data)
# --------------------------------------------------------------------------
@bp.route("/products")
@login_required
def products():
    cat = request.args.get("category", "")
    q = Product.query
    if cat in PRODUCT_CATEGORIES:
        q = q.filter(Product.category == cat)
    items = q.order_by(Product.category, Product.name).all()
    return render_template("products.html", items=items, cat=cat)


def _read_product_form(existing=None):
    f = request.form
    try:
        data = {
            "sku": f.get("sku", "").strip().upper(), "name": f.get("name", "").strip(),
            "category": f.get("category"), "brand": f.get("brand", "").strip(),
            "mrp": float(f.get("mrp") or 0), "cost_price": float(f.get("cost_price") or 0),
            "max_discount_pct": float(f.get("max_discount_pct") or 0),
            "stock_qty": int(f.get("stock_qty") or 0), "active": f.get("active") == "on",
        }
    except ValueError:
        return None, "Please enter valid numbers."
    if not data["sku"] or not data["name"]:
        return None, "SKU and product name are required."
    if data["category"] not in PRODUCT_CATEGORIES:
        return None, "Choose a category."
    if data["mrp"] <= 0 or data["cost_price"] < 0 or data["cost_price"] > data["mrp"]:
        return None, "MRP must be above 0 and cost price must be between 0 and the MRP."
    if not 0 <= data["max_discount_pct"] <= 60 or data["stock_qty"] < 0:
        return None, "Max discount must be 0-60% and stock cannot be negative."
    dup = Product.query.filter(func.upper(Product.sku) == data["sku"])
    if existing:
        dup = dup.filter(Product.id != existing.id)
    if dup.first():
        return None, "That SKU already exists."
    return data, None


@bp.route("/products/new", methods=["GET", "POST"])
@roles_required("admin", "head")
def product_new():
    if request.method == "POST":
        data, err = _read_product_form()
        if err:
            flash(err, "error")
        else:
            db.session.add(Product(**data))
            db.session.commit()
            flash("Product added.", "ok")
            return redirect(url_for("an.products"))
    return render_template("product_form.html", p=None)


@bp.route("/products/<int:pid>/edit", methods=["GET", "POST"])
@roles_required("admin", "head")
def product_edit(pid):
    p = db.get_or_404(Product, pid)
    if request.method == "POST":
        data, err = _read_product_form(p)
        if err:
            flash(err, "error")
        else:
            for k, v in data.items():
                setattr(p, k, v)
            db.session.commit()
            flash("Product updated. Past sales keep the MRP and cost they were sold at.", "ok")
            return redirect(url_for("an.products"))
    return render_template("product_form.html", p=p)
