ROLES = ("cashier", "manager", "owner")
PAYMENT_METHODS = ("cash", "transfer", "pos")           # money received
ORDER_PAYMENT_METHODS = PAYMENT_METHODS + ("deposit",)  # "deposit" = a held deposit applied at pickup
CATEGORIES = ("poultry", "livestock", "fish", "eggs", "other")
SEGMENTS = ("walk-in", "regular", "restaurant", "reseller", "other")

DEFAULT_SETTINGS = {
    "business_name": "FarmCo",
    "business_phone": "",
    "receipt_footer": "Thank you for buying from FarmCo.",
    "preorder_hold_hours": "24",        # a pre-order is held this long after the pickup time
    "late_fee_bp": "100",               # then this many basis points (100 = 1%) of the order total, per extra day
    "large_price_change_pct": "15",     # a price change at least this big alerts the owner
    "slow_mover_days": "14",            # a product unsold this long is marked as stuck
    "margin_low_pct": "10",             # a price giving less profit than this over cost shows "too low"
    "margin_high_pct": "30",            # a price giving more profit than this over cost shows "too high"
    "split_rules": "{}",                # how each kind of general farm cost is shared across departments (see costrules.py)
    "dept_percent": "{}",               # owner-set percentage per department for costs shared by "percent"
    "backup_copy_folder": "",           # every backup is also copied here (a USB drive or cloud-synced folder)
    "advisor_groq_model": "openai/gpt-oss-120b",   # the Groq model behind the advisor chat
    "supplier_due_days": "14",          # a supplier bill unpaid after this many days is overdue
    "credit_due_days": "14",            # a credit sale not paid after this many days is overdue
    "preorder_cancel_fee_pct": "10",    # cancelling a pre-order keeps this % of the deposit
}
