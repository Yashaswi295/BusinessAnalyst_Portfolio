# Retail & Wholesale Sales Performance and Revenue Analysis System

Internal web app for an electronics retail + wholesale company.
Built with Python, Flask, SQLite (no separate database server needed).

## Roles

| Role | Can do |
|---|---|
| Sales Employee | Enter own DSR, see own dashboard/performance, record reason for own shortfall, update own plan status |
| Sales Manager | See own team, set team targets, add reasons, create improvement plans |
| Sales Head | Everything a manager can, across all teams |
| Admin | Everything above + create/deactivate users, reset passwords, delete DSR entries |
| Management | Read-only: dashboard, DSR, performance, reasons & plans, CSV export |

## Monthly and weekly views

Dashboard, Performance, Targets and the CSV export have a **Monthly | Weekly** switch (weeks run Monday to Sunday).
- Weekly is optional. Stay on Monthly whenever weekly figures do not apply; the choice is remembered while you move between pages.
- Weekly targets are optional too. If none is set for a week, the monthly target is **prorated by days** (a week that spans two months uses both months' targets). Managers can set an explicit weekly target on Targets > Weekly; leaving a row blank goes back to the prorated value.
- Reasons and improvement plans stay monthly.
- Product, discount and return analysis have a date-range filter with presets: This week, Last week, Last 30 days, and so on.

## Roles

The in-app page **Roles & access** (link at the bottom of every page) explains who each role is, why there is an Admin, how Sales Manager differs from Management (view-only), and shows the full permission matrix.

## Product analytics (new)

| Page (menu) | What it shows |
|---|---|
| Analysis > Product sales & best sellers | Revenue / units / margin per product, top 10 by revenue, units and profit, category champions, ABC (Pareto) classes, key insights, per-product drill-down |
| Analysis > Slow-moving products | Every active product tagged No sales / Slow-moving / Overstocked / Healthy, with stock value locked up and a suggested action (rules are adjustable on the page) |
| Analysis > Discount analysis | Discount given vs MRP, average % by employee / category / channel, deals above the product's policy limit, deals sold below cost |
| Analysis > Return analysis | Return rate by product, category, employee and month, return reasons, recent returns |
| Catalog | Product master: MRP, cost, max discount %, stock (Admin / Sales Head edit it) |

How the numbers work:
- A DSR line is now **one product**: product, units, selling price per unit. The system keeps the MRP and cost at the time of sale.
- Discount % = (MRP value - billed value) / MRP value. Each product has a max discount %; wholesale gets +5 points.
- Returns are recorded against a sale line (DSR list > Return). They reduce the seller's revenue in the month of the return, so Performance and the Dashboard show **net** revenue.
- Cost price, margin and stock value are hidden from Sales Employees.
- Product dates use SQLite `strftime`; on PostgreSQL replace it with `to_char` in `analytics.py` (`_ym`).

## Run it

```bash
python -m venv venv
venv\Scripts\activate          # Windows   (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
python seed.py                 # creates sales.db with demo data
python app.py                  # open http://127.0.0.1:5000
```

Demo logins (after `python seed.py`):

- admin@company.com / Admin@123
- head@company.com / Pass@123
- management@company.com / Pass@123
- kiran@company.com / Pass@123 (manager)
- arjun@company.com / Pass@123 (employee)

For a clean database with only your own users, skip `seed.py`, run `python app.py`
once (it creates empty tables), then add your first admin with:

```bash
python -c "from app import app; from models import db, User; ctx=app.app_context(); ctx.push(); db.create_all(); u=User(name='Admin', email='you@company.com', role='admin'); u.set_password('ChangeMe123'); db.session.add(u); db.session.commit()"
```

## Project layout

```
app.py            routes, permissions, performance calculations
models.py         database tables (User, DSR, Target, Reason, Plan)
seed.py           demo data
templates/        HTML pages (Jinja2)
static/style.css  styling
```

## Before real use

- Set a strong secret key: `set SECRET_KEY=some-long-random-text` (Windows) / `export SECRET_KEY=...`
- Add CSRF protection (Flask-WTF) and run behind a production server (gunicorn/waitress) with HTTPS.
- Move from SQLite to PostgreSQL/MySQL if many people use it at once.

## Sign-up approval

- **Admin creates the account** (Users page) -> approved at once. Give the person their email and password.
- **Person signs up by themselves** (Sign up page) -> saved as **Pending**. They cannot sign in yet.
- **Check registration status** (link on the login page) shows Pending / Approved ("you can now access the system") / Not approved (with the Admin's reason).
- **Admin** sees a "Pending sign-up requests" box at the top of the Users page and a red count on the Users menu. Approve (choose channel and manager) or Reject (optional reason). A rejected request can be approved later.
- The very first account created on an empty database becomes Admin and is approved automatically.
- Demo data includes two pending requests (neha@, rohit@) and one rejected (sam@example.com).
- The database changed: delete `sales.db` and run `python seed.py` again.
