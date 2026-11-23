"""Map Plaid's categories to your own. Edit the lists and maps below freely, then run
`python sync.py` to re-apply them to every stored transaction.

Plaid's category list: https://plaid.com/documents/transactions-personal-finance-category-taxonomy.csv
"""

# Money moving around, not spending. Never counted against a budget.
NON_SPENDING = {"Income", "Reimbursement", "Transfers", "Investment"}

# Name matching, checked before Plaid's categories (lowercase substrings of name/merchant).
P2P_APPS = ("zelle", "venmo", "cash app", "paypal")
DELIVERY_APPS = ("doordash", "uber eats", "ubereats", "grubhub", "seamless", "caviar", "postmates")
INVESTMENT_APPS = (
    "robinhood", "fidelity", "vanguard", "schwab", "webull", "etrade", "e*trade",
    "wealthfront", "betterment", "acorns", "public.com", "interactive brokers",
)

# Checked next (most specific Plaid category).
DETAILED_MAP = {
    "FOOD_AND_DRINK_GROCERIES": "Groceries",
    "FOOD_AND_DRINK_RESTAURANT": "Eating out",
    "FOOD_AND_DRINK_FAST_FOOD": "Eating out",
    "FOOD_AND_DRINK_COFFEE": "Eating out",
    "FOOD_AND_DRINK_BEER_WINE_AND_LIQUOR": "Eating out",
    "TRANSFER_OUT_INVESTMENT_AND_RETIREMENT_FUNDS": "Investment",
    # Paying off your credit card from checking would double count every purchase.
    "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT": "Transfers",
}

PRIMARY_MAP = {
    "FOOD_AND_DRINK": "Eating out",
    "ENTERTAINMENT": "Entertainment",
    "TRANSPORTATION": "Transport",
    "TRAVEL": "Travel",
    "GENERAL_MERCHANDISE": "Shopping",
    "HOME_IMPROVEMENT": "Shopping",
    "PERSONAL_CARE": "Personal care",
    "MEDICAL": "Health",
    "RENT_AND_UTILITIES": "Bills",
    "GENERAL_SERVICES": "Bills",
    "LOAN_PAYMENTS": "Bills",
    "BANK_FEES": "Bills",
    "INCOME": "Income",
    "TRANSFER_IN": "Transfers",
    "TRANSFER_OUT": "Transfers",
}


def _matches(text: str, names: tuple) -> bool:
    return any(n in text for n in names)


def categorize(amount: float, name: str | None, primary: str | None, detailed: str | None,
               merchant: str | None = None) -> str:
    text = f"{name or ''} {merchant or ''}".lower()

    if amount < 0:  # money coming in
        # Friends paying you back. Your share is handled by splits instead, so these
        # inflows must not also reduce spending (that would count the payback twice).
        if _matches(text, P2P_APPS):
            return "Reimbursement"
        # Selling stock / withdrawing from a brokerage is your own money coming back.
        if _matches(text, INVESTMENT_APPS):
            return "Transfers"
        # Money arriving in a credit card / loan account is the other half of you paying
        # it off from checking. Counting it as income would inflate your income.
        if primary in ("TRANSFER_IN", "LOAN_PAYMENTS", "LOAN_DISBURSEMENTS"):
            return "Transfers"
        return "Income"

    # Plaid files delivery apps under restaurants; "uber eats" won't match plain Uber rides.
    if _matches(text, DELIVERY_APPS):
        return "Takeout"
    if _matches(text, INVESTMENT_APPS) or detailed == "TRANSFER_OUT_INVESTMENT_AND_RETIREMENT_FUNDS":
        return "Investment"
    return DETAILED_MAP.get(detailed or "") or PRIMARY_MAP.get(primary or "") or "Other"
