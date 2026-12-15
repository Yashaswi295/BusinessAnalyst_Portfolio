from datetime import datetime

from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()

ROLES = ["employee", "manager", "head", "admin", "management"]
ROLE_LABELS = {
    "employee": "Sales Employee",
    "manager": "Sales Manager",
    "head": "Sales Head",
    "admin": "Admin",
    "management": "Management (view-only)",
}
CHANNELS = ["Retail", "Wholesale"]
CHANNEL_CHOICES = ["Retail", "Wholesale", "Both"]  # an employee sells in one channel or both
PRODUCT_CATEGORIES = [
    "Mobiles", "Laptops", "TVs", "Appliances", "Audio", "Accessories", "Networking",
]
REASON_CATEGORIES = [
    "Low footfall / demand",
    "Stock unavailability",
    "Pricing / competitor pressure",
    "Customer credit issues",
    "Supplier / delivery delays",
    "Leave / absence",
    "Product knowledge gap",
    "Poor lead quality",
    "Other",
]
PLAN_STATUSES = ["Open", "In Progress", "Done"]
RETURN_REASONS = [
    "Defective / DOA",
    "Warranty claim",
    "Wrong product supplied",
    "Customer changed mind",
    "Damaged in transit",
    "Price / offer mismatch",
    "Other",
]
# Wholesale deals may carry this many extra percentage points of discount over the product limit.
WHOLESALE_EXTRA_DISCOUNT = 5.0


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="employee")
    manager_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    channel = db.Column(db.String(12), nullable=False, default="Retail")  # Retail / Wholesale / Both
    active = db.Column(db.Boolean, default=True, nullable=False)
    # sign-up approval: accounts made by an Admin are approved at once; self sign-ups start as pending
    status = db.Column(db.String(10), nullable=False, default="approved")  # pending / approved / rejected
    reviewed_by = db.Column(db.Integer)      # id of the Admin who decided (plain column, no FK)
    reviewed_at = db.Column(db.DateTime)
    review_note = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    manager = db.relationship("User", remote_side=[id], backref="team")

    @property
    def allowed_channels(self):
        return list(CHANNELS) if self.channel == "Both" else [self.channel]

    def set_password(self, raw):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw):
        return check_password_hash(self.password_hash, raw)

    @property
    def role_label(self):
        return ROLE_LABELS.get(self.role, self.role)


class DSR(db.Model):
    """Daily Sales Report entry (one row per sale / activity line)."""
    __tablename__ = "dsr"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    date = db.Column(db.Date, nullable=False, index=True)
    channel = db.Column(db.String(20), nullable=False)  # Retail / Wholesale
    product_category = db.Column(db.String(40), nullable=False)
    customer_name = db.Column(db.String(150))
    units = db.Column(db.Integer, default=0)
    revenue = db.Column(db.Float, nullable=False, default=0)
    visits = db.Column(db.Integer, default=0)  # customer visits / calls that day
    notes = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # --- product level detail (used by product / discount / return analysis) ---
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=True, index=True)
    mrp_value = db.Column(db.Float, default=0)    # units x MRP at the time of sale
    cost_value = db.Column(db.Float, default=0)   # units x cost price at the time of sale

    user = db.relationship("User", backref="dsr_entries")
    product = db.relationship("Product")
    returns = db.relationship("SaleReturn", backref="sale", cascade="all, delete-orphan")

    @property
    def discount_amount(self):
        return max((self.mrp_value or 0) - (self.revenue or 0), 0)

    @property
    def discount_pct(self):
        return (self.discount_amount / self.mrp_value * 100) if self.mrp_value else 0

    @property
    def returned_units(self):
        return sum(r.units for r in self.returns)

    @property
    def returnable_units(self):
        return max((self.units or 0) - self.returned_units, 0)


class Target(db.Model):
    """Monthly revenue target per sales employee, split by channel."""
    __tablename__ = "targets"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    month = db.Column(db.String(7), nullable=False)  # YYYY-MM
    retail_target = db.Column(db.Float, default=0)
    wholesale_target = db.Column(db.Float, default=0)
    set_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    __table_args__ = (db.UniqueConstraint("user_id", "month", name="uq_target_user_month"),)

    user = db.relationship("User", foreign_keys=[user_id])

    @property
    def total(self):
        return (self.retail_target or 0) + (self.wholesale_target or 0)


class WeeklyTarget(db.Model):
    """Optional explicit weekly target (ISO week, Mon-Sun). If none exists the monthly
    target is prorated by days instead."""
    __tablename__ = "weekly_targets"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    week = db.Column(db.String(8), nullable=False)  # e.g. 2026-W50
    retail_target = db.Column(db.Float, default=0)
    wholesale_target = db.Column(db.Float, default=0)
    set_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    __table_args__ = (db.UniqueConstraint("user_id", "week", name="uq_wtarget_user_week"),)

    user = db.relationship("User", foreign_keys=[user_id])

    @property
    def total(self):
        return (self.retail_target or 0) + (self.wholesale_target or 0)


class Reason(db.Model):
    """Why the target was not achieved."""
    __tablename__ = "reasons"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    month = db.Column(db.String(7), nullable=False)
    category = db.Column(db.String(60), nullable=False)
    details = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", foreign_keys=[user_id])
    author = db.relationship("User", foreign_keys=[created_by])


class Plan(db.Model):
    """Improvement plan / action item for an employee."""
    __tablename__ = "plans"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    month = db.Column(db.String(7), nullable=False)
    action = db.Column(db.Text, nullable=False)
    due_date = db.Column(db.Date)
    status = db.Column(db.String(20), default="Open", nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", foreign_keys=[user_id])
    author = db.relationship("User", foreign_keys=[created_by])


class Product(db.Model):
    """Product master / catalog."""
    __tablename__ = "products"
    id = db.Column(db.Integer, primary_key=True)
    sku = db.Column(db.String(40), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(40), nullable=False)
    brand = db.Column(db.String(60))
    mrp = db.Column(db.Float, nullable=False)                 # list price per unit
    cost_price = db.Column(db.Float, nullable=False, default=0)  # landed cost per unit
    max_discount_pct = db.Column(db.Float, nullable=False, default=10)  # policy limit
    stock_qty = db.Column(db.Integer, nullable=False, default=0)
    active = db.Column(db.Boolean, nullable=False, default=True)

    def policy_limit(self, channel):
        """Maximum allowed discount % for this product in the given channel."""
        return (self.max_discount_pct or 0) + (WHOLESALE_EXTRA_DISCOUNT if channel == "Wholesale" else 0)

    @property
    def list_margin_pct(self):
        return ((self.mrp - self.cost_price) / self.mrp * 100) if self.mrp else 0


class SaleReturn(db.Model):
    """A customer return against one DSR sale line."""
    __tablename__ = "sale_returns"
    id = db.Column(db.Integer, primary_key=True)
    dsr_id = db.Column(db.Integer, db.ForeignKey("dsr.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)  # seller
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=True, index=True)
    units = db.Column(db.Integer, nullable=False)
    amount = db.Column(db.Float, nullable=False)  # refunded value
    reason = db.Column(db.String(60), nullable=False)
    details = db.Column(db.String(500))
    return_date = db.Column(db.Date, nullable=False, index=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", foreign_keys=[user_id])
    author = db.relationship("User", foreign_keys=[created_by])
    product = db.relationship("Product")
