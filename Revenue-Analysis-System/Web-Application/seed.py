"""Create the database and fill it with demo data.  Run:  python seed.py"""
import random
from datetime import date, timedelta

from app import app
from models import (DSR, RETURN_REASONS, Plan, Product, Reason, SaleReturn, Target, User, db)

random.seed(42)

CUSTOMERS_RETAIL = ["Walk-in customer", "Ramesh K", "Priya S", "Anil Reddy", "Sunita M", "Walk-in customer"]
CUSTOMERS_WHOLESALE = ["Sri Sai Traders", "Metro Electronics", "Bharat Distributors", "Lakshmi Mobiles", "City Tech Hub"]

# sku, name, category, brand, MRP, cost ratio, max discount %, stock, popularity weight,
# return rate, months it sells in (0 = this month, 1 = last month, 2 = two months ago)
ALL = (0, 1, 2)
PRODUCTS = [
    ("MOB-001", "Samsung Galaxy A55 5G", "Mobiles", "Samsung", 39999, 0.88, 8, 18, 2.0, 0.03, ALL),
    ("MOB-002", "Apple iPhone 15", "Mobiles", "Apple", 69900, 0.91, 5, 9, 1.2, 0.015, ALL),
    ("MOB-003", "Redmi Note 13 5G", "Mobiles", "Xiaomi", 17999, 0.87, 8, 60, 4.0, 0.04, ALL),
    ("MOB-004", "OnePlus Nord CE4", "Mobiles", "OnePlus", 24999, 0.88, 8, 20, 1.0, 0.035, ALL),
    ("MOB-005", "Realme Narzo 70", "Mobiles", "Realme", 14999, 0.87, 8, 45, 1.0, 0.11, ALL),
    ("LAP-001", "HP Pavilion 15", "Laptops", "HP", 62990, 0.87, 8, 10, 1.0, 0.03, ALL),
    ("LAP-002", "Dell Inspiron 14", "Laptops", "Dell", 54990, 0.87, 8, 12, 1.0, 0.03, ALL),
    ("LAP-003", "Lenovo IdeaPad Slim 3", "Laptops", "Lenovo", 41990, 0.86, 8, 25, 1.6, 0.025, ALL),
    ("LAP-004", "MacBook Air M2", "Laptops", "Apple", 99900, 0.92, 4, 6, 0.25, 0.01, ALL),
    ("LAP-005", "Asus Vivobook 16", "Laptops", "Asus", 47990, 0.86, 8, 30, 0.12, 0.03, ALL),
    ("TV-001", 'Sony Bravia 43" 4K', "TVs", "Sony", 49990, 0.84, 10, 8, 1.0, 0.02, ALL),
    ("TV-002", 'Samsung 55" Crystal 4K', "TVs", "Samsung", 54990, 0.84, 10, 6, 1.2, 0.03, ALL),
    ("TV-003", 'LG 32" HD Ready', "TVs", "LG", 17990, 0.82, 12, 40, 0.1, 0.02, ALL),
    ("TV-004", 'Mi 43" 4K Smart TV', "TVs", "Xiaomi", 24999, 0.83, 12, 22, 2.2, 0.05, ALL),
    ("APP-001", "LG 7kg Front Load Washer", "Appliances", "LG", 28990, 0.80, 15, 9, 1.0, 0.02, ALL),
    ("APP-002", "Samsung 253L Fridge", "Appliances", "Samsung", 27990, 0.80, 15, 11, 1.1, 0.02, ALL),
    ("APP-003", "Voltas 1.5T 3-Star Split AC", "Appliances", "Voltas", 38990, 0.80, 15, 14, 0.8, 0.03, ALL),
    ("APP-004", "IFB 28L Microwave", "Appliances", "IFB", 14990, 0.78, 15, 18, 0.15, 0.02, ALL),
    ("AUD-001", "boAt Rockerz 450", "Audio", "boAt", 1999, 0.60, 25, 150, 5.0, 0.09, ALL),
    ("AUD-002", "JBL Flip 6", "Audio", "JBL", 11999, 0.66, 15, 20, 1.0, 0.03, ALL),
    ("AUD-003", "Sony WH-CH520 Headphones", "Audio", "Sony", 5990, 0.65, 15, 30, 1.2, 0.03, ALL),
    ("AUD-004", "AirPods Pro (2nd gen)", "Audio", "Apple", 24900, 0.90, 5, 7, 0.6, 0.02, ALL),
    ("AUD-005", "Sony HT-S20R Soundbar", "Audio", "Sony", 17990, 0.75, 15, 15, 0.0, 0.0, ()),   # never sold
    ("ACC-001", "Anker 20W Charger", "Accessories", "Anker", 1299, 0.50, 30, 200, 3.0, 0.02, ALL),
    ("ACC-002", "Samsung 25W Charger", "Accessories", "Samsung", 1599, 0.55, 30, 120, 2.0, 0.02, ALL),
    ("ACC-003", "SanDisk 128GB Pen Drive", "Accessories", "SanDisk", 1099, 0.55, 30, 160, 2.0, 0.01, ALL),
    ("ACC-004", "Logitech M235 Mouse", "Accessories", "Logitech", 899, 0.58, 30, 90, 1.5, 0.02, ALL),
    ("NET-001", "TP-Link Archer C6 Router", "Networking", "TP-Link", 2999, 0.65, 20, 50, 1.5, 0.02, ALL),
    ("NET-002", "D-Link 8-Port Switch", "Networking", "D-Link", 1499, 0.65, 20, 35, 0.5, 0.01, ALL),
    ("NET-003", "Netgear AC1200 Extender", "Networking", "Netgear", 3499, 0.68, 20, 40, 0.8, 0.02, (2,)),  # stopped selling
]
# typical discount range per category, in %
DISCOUNT = {"Mobiles": (0, 8), "Laptops": (0, 9), "TVs": (3, 14), "Appliances": (5, 16),
            "Audio": (5, 28), "Accessories": (5, 30), "Networking": (5, 20)}
EXPENSIVE = {"Mobiles", "Laptops", "TVs", "Appliances"}
# how generous each salesperson is with discounts
BIAS = {"arjun": 0.8, "bhavna": 1.0, "chetan": 1.7, "divya": 1.0, "imran": 1.4, "farah": 0.9}
REASON_W = [0.38, 0.14, 0.10, 0.18, 0.08, 0.07, 0.05]


def add_user(name, email, role, pw, manager=None, channel="Retail"):
    u = User(name=name, email=email, role=role, channel=channel,
             manager_id=manager.id if manager else None)
    u.set_password(pw)
    db.session.add(u)
    db.session.flush()
    return u


def month_str(d):
    return d.strftime("%Y-%m")


with app.app_context():
    db.drop_all()
    db.create_all()

    admin = add_user("Admin User", "admin@company.com", "admin", "Admin@123")
    head = add_user("Vikram Head", "head@company.com", "head", "Pass@123")
    mgmt = add_user("Management User", "management@company.com", "management", "Pass@123")
    m1 = add_user("Kiran Manager", "kiran@company.com", "manager", "Pass@123")
    m2 = add_user("Meena Manager", "meena@company.com", "manager", "Pass@123")

    emps = [
        add_user("Arjun Rao", "arjun@company.com", "employee", "Pass@123", m1, "Retail"),
        add_user("Bhavna Shah", "bhavna@company.com", "employee", "Pass@123", m1, "Retail"),
        add_user("Chetan Kumar", "chetan@company.com", "employee", "Pass@123", m1, "Wholesale"),
        add_user("Divya Nair", "divya@company.com", "employee", "Pass@123", m2, "Wholesale"),
        add_user("Imran Khan", "imran@company.com", "employee", "Pass@123", m2, "Retail"),
        add_user("Farah Ali", "farah@company.com", "employee", "Pass@123", m2, "Both"),
    ]
    # demo sign-up requests, to show the Admin approval queue
    for nm, em, mg, ch in [("Neha Verma", "neha@company.com", m1, "Retail"),
                           ("Rohit Das", "rohit@company.com", m2, "Wholesale")]:
        pu = add_user(nm, em, "employee", "Pass@123", mg, ch)
        pu.status = "pending"
    ru = add_user("Sam Outsider", "sam@example.com", "employee", "Pass@123", None, "Retail")
    ru.status, ru.review_note = "rejected", "Not part of the sales team."
    skill = [1.05, 0.92, 0.65, 1.10, 0.78, 0.97]   # how close each person gets to target

    spec = {}
    for sku, name, cat, brand, mrp, cr, maxd, stock, w, rr, months_on in PRODUCTS:
        p = Product(sku=sku, name=name, category=cat, brand=brand, mrp=mrp, cost_price=round(mrp * cr, 2),
                    max_discount_pct=maxd, stock_qty=stock, active=True)
        db.session.add(p)
        db.session.flush()
        spec[p.id] = (p, w, rr, months_on)

    today = date.today()
    months = []
    d = today.replace(day=1)
    for _ in range(3):
        months.append(d)
        d = (d - timedelta(days=1)).replace(day=1)

    for e, k in zip(emps, skill):
        key = e.email.split("@")[0]
        bias = BIAS[key]
        retail_t = random.choice([600000, 700000, 800000])
        whole_t = random.choice([900000, 1100000, 1300000])
        if e.channel == "Retail":
            retail_t, whole_t = retail_t * 2, 0
        elif e.channel == "Wholesale":
            retail_t, whole_t = 0, whole_t * 2
        allowed = e.allowed_channels
        for mi, m in enumerate(months):
            db.session.add(Target(user_id=e.id, month=month_str(m), retail_target=retail_t,
                                  wholesale_target=whole_t, set_by=admin.id))
            next_first = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
            full_days = (next_first - timedelta(days=1)).day
            days_in_scope = today.day if mi == 0 else full_days
            expected_total = (retail_t + whole_t) * k * (days_in_scope / full_days)
            pool = [(p, w) for p, w, _rr, mon in spec.values() if mi in mon and w > 0]
            prods, weights = [x[0] for x in pool], [x[1] for x in pool]
            spent, lines = 0.0, []
            while spent < expected_total:
                ch = allowed[0] if len(allowed) == 1 else ("Wholesale" if random.random() < 0.45 else "Retail")
                p = random.choices(prods, weights)[0]
                if ch == "Retail":
                    units = random.choice([1, 1, 1, 2]) if p.category in EXPENSIVE else random.randint(1, 3)
                else:
                    units = random.randint(3, 12) if p.category in EXPENSIVE else random.randint(10, 40)
                lo, hi = DISCOUNT[p.category]
                disc = min(random.uniform(lo, hi) * bias + (4 if ch == "Wholesale" else 0), 35)
                price = min(round(p.mrp * (1 - disc / 100), 0), p.mrp)
                lines.append((ch, p, units, price))
                spent += units * price
            for ch, p, units, price in lines:
                day = random.randint(1, days_in_scope)
                row = DSR(
                    user_id=e.id, date=m.replace(day=day), channel=ch, product_id=p.id,
                    product_category=p.category,
                    customer_name=random.choice(CUSTOMERS_WHOLESALE if ch == "Wholesale" else CUSTOMERS_RETAIL),
                    units=units, revenue=round(units * price, 2), mrp_value=round(units * p.mrp, 2),
                    cost_value=round(units * p.cost_price, 2), visits=random.randint(3, 15))
                db.session.add(row)
                db.session.flush()
                # customer returns
                rr = spec[p.id][2] * 2.2 * (1.0 if ch == "Retail" else 0.6)
                rdate = row.date + timedelta(days=random.randint(1, 12))
                if random.random() < rr and rdate <= today:
                    ru = 1 if ch == "Retail" else random.randint(1, min(units, 3))
                    reason = random.choices(RETURN_REASONS, REASON_W)[0]
                    db.session.add(SaleReturn(
                        dsr_id=row.id, user_id=e.id, product_id=p.id, units=ru,
                        amount=round(row.revenue * ru / units, 2), reason=reason,
                        details="", return_date=rdate, created_by=e.id))

    # a few reasons + plans for previous month under-performers
    prev = month_str(months[1])
    db.session.add(Reason(user_id=emps[2].id, month=prev, category="Stock unavailability",
                          details="Top-selling laptop models out of stock for 2 weeks.", created_by=emps[2].id))
    db.session.add(Plan(user_id=emps[2].id, month=prev, status="In Progress", created_by=m1.id,
                        action="Daily follow-up with 10 wholesale leads; product training on laptops.",
                        due_date=today + timedelta(days=14)))
    db.session.add(Reason(user_id=emps[4].id, month=prev, category="Pricing / competitor pressure",
                          details="Competitor discounting on TVs.", created_by=m2.id))
    db.session.commit()
    print("Seeded:", Product.query.count(), "products,", DSR.query.count(), "sale lines,",
          SaleReturn.query.count(), "returns.")
    print("Logins:")
    print("  admin@company.com      / Admin@123")
    print("  head@company.com       / Pass@123")
    print("  management@company.com / Pass@123")
    print("  kiran@company.com      / Pass@123   (manager)")
    print("  arjun@company.com      / Pass@123   (employee)")
