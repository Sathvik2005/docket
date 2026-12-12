"""Canonical extraction schemas for mortgage document types (synthetic-data friendly).

Seeded as active version 1 per tenant, like the insurance defaults. Sensitive identifiers are
never extracted in full: SSNs and account numbers are last-4 only.
"""

from typing import Any

LAST4 = r"^\d{4}$"
EIN = r"^\d{2}-\d{7}$"


def _f(name: str, label: str, type_: str, *labels: str, **kw: Any) -> dict[str, Any]:
    return {"name": name, "label": label, "type": type_, "labels": list(labels or [label]), **kw}


def _cmp(rule_id: str, left: str, right: str, message: str) -> dict[str, Any]:
    return {
        "id": rule_id,
        "kind": "compare",
        "left": left,
        "op": "le",
        "right": right,
        "message": message,
    }


MORTGAGE_SCHEMAS: list[dict[str, Any]] = [
    {
        "document_type": "urla_1003",
        "description": "Uniform Residential Loan Application (Fannie Mae 1003 / Freddie Mac 65)",
        "fields": [
            _f(
                "borrower_name", "Borrower Name", "name", "Borrower Name", "Borrower", required=True
            ),
            _f("ssn_last4", "SSN (last 4)", "reference", "SSN Last 4", pattern=LAST4),
            _f(
                "property_address",
                "Subject Property Address",
                "string",
                "Property Address",
                "Subject Property Address",
                required=True,
            ),
            _f(
                "loan_purpose",
                "Loan Purpose",
                "enum",
                "Loan Purpose",
                "Purpose of Loan",
                required=True,
                allowed_values=["purchase", "refinance", "other"],
            ),
            _f(
                "loan_amount",
                "Loan Amount",
                "money",
                "Loan Amount",
                "Mortgage Amount Requested",
                required=True,
                critical=True,
                min_value="1",
                max_value="100000000",
            ),
            _f(
                "occupancy",
                "Occupancy",
                "enum",
                "Occupancy",
                allowed_values=["primary_residence", "second_home", "investment"],
            ),
            _f("application_date", "Application Date", "date", "Application Date", "Date"),
        ],
    },
    {
        "document_type": "pay_stub",
        "description": "Employee pay stub",
        "fields": [
            _f(
                "employee_name", "Employee Name", "name", "Employee Name", "Employee", required=True
            ),
            _f(
                "employer_name", "Employer Name", "name", "Employer Name", "Employer", required=True
            ),
            _f("pay_period_start", "Pay Period Start", "date", "Pay Period Start", required=True),
            _f("pay_period_end", "Pay Period End", "date", "Pay Period End", required=True),
            _f("pay_date", "Pay Date", "date", "Pay Date"),
            _f(
                "pay_frequency",
                "Pay Frequency",
                "enum",
                "Pay Frequency",
                allowed_values=["weekly", "biweekly", "semimonthly", "monthly"],
            ),
            _f(
                "gross_pay_current",
                "Gross Pay (Current)",
                "money",
                "Gross Pay Current",
                "Current Gross",
                required=True,
                critical=True,
                min_value="0",
            ),
            _f(
                "gross_pay_ytd",
                "Gross Pay (YTD)",
                "money",
                "Gross Pay YTD",
                "YTD Gross",
                critical=True,
                min_value="0",
            ),
        ],
        "cross_field_rules": [
            _cmp(
                "period_start_before_end",
                "pay_period_start",
                "pay_period_end",
                "Pay period starts after it ends",
            ),
            _cmp(
                "current_not_above_ytd",
                "gross_pay_current",
                "gross_pay_ytd",
                "Current gross pay exceeds year-to-date gross pay",
            ),
        ],
    },
    {
        "document_type": "w2_wage_statement",
        "description": "IRS Form W-2 wage and tax statement",
        "fields": [
            _f("employee_name", "Employee Name", "name", "Employee Name", required=True),
            _f("employer_name", "Employer Name", "name", "Employer Name", required=True),
            _f("employer_ein", "Employer EIN", "reference", "Employer EIN", "EIN", pattern=EIN),
            _f(
                "tax_year",
                "Tax Year",
                "integer",
                "Tax Year",
                required=True,
                critical=True,
                min_value="1990",
                max_value="2100",
            ),
            _f(
                "wages_box1",
                "Wages (Box 1)",
                "money",
                "Wages, tips, other compensation",
                "Box 1",
                required=True,
                critical=True,
                min_value="0",
            ),
            _f(
                "federal_tax_withheld_box2",
                "Federal Tax Withheld (Box 2)",
                "money",
                "Federal income tax withheld",
                "Box 2",
                min_value="0",
            ),
        ],
    },
    {
        "document_type": "bank_statement",
        "description": "Depository account statement",
        "fields": [
            _f("account_holder_name", "Account Holder", "name", "Account Holder", required=True),
            _f(
                "institution_name", "Institution", "name", "Institution", "Bank Name", required=True
            ),
            _f("account_last4", "Account (last 4)", "reference", "Account Last 4", pattern=LAST4),
            _f(
                "statement_period_start",
                "Statement Period Start",
                "date",
                "Statement Period Start",
                required=True,
            ),
            _f(
                "statement_period_end",
                "Statement Period End",
                "date",
                "Statement Period End",
                required=True,
            ),
            _f("beginning_balance", "Beginning Balance", "money", "Beginning Balance"),
            _f(
                "ending_balance",
                "Ending Balance",
                "money",
                "Ending Balance",
                required=True,
                critical=True,
            ),
        ],
        "cross_field_rules": [
            _cmp(
                "statement_start_before_end",
                "statement_period_start",
                "statement_period_end",
                "Statement period starts after it ends",
            ),
        ],
    },
    {
        "document_type": "closing_disclosure",
        "description": "Closing Disclosure (TRID)",
        "fields": [
            _f("borrower_name", "Borrower Name", "name", "Borrower", required=True),
            _f("property_address", "Property Address", "string", "Property", required=True),
            _f(
                "loan_amount",
                "Loan Amount",
                "money",
                "Loan Amount",
                required=True,
                critical=True,
                min_value="1",
            ),
            _f(
                "loan_term_months",
                "Loan Term (months)",
                "integer",
                "Loan Term",
                min_value="1",
                max_value="600",
            ),
            _f("closing_date", "Closing Date", "date", "Closing Date", required=True),
            _f("cash_to_close", "Cash to Close", "money", "Cash to Close", critical=True),
        ],
    },
]
