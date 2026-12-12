"""Synthetic mortgage documents (fictional parties) for demos, tests and evaluation."""


def pay_stub_pages(
    employee: str = "Jordan Sample",
    employer: str = "Example Manufacturing Co",
    start: str = "2026-09-01",
    end: str = "2026-09-15",
    current: str = "2,125.00",
    ytd: str = "19,125.00",
) -> list[list[str]]:
    return [
        [
            "PAY STUB (synthetic)",
            f"Employer Name: {employer}",
            f"Employee Name: {employee}",
            f"Pay Period Start: {start}",
            f"Pay Period End: {end}",
            "Pay Date: 2026-09-20",
            "Pay Frequency: semimonthly",
            f"Gross Pay Current: {current}",
            f"Gross Pay YTD: {ytd}",
            "Net Pay: 1,702.10",
        ]
    ]


def w2_pages(
    employee: str = "Jordan Sample", year: str = "2025", wages: str = "51,000.00"
) -> list[list[str]]:
    return [
        [
            "Form W-2 Wage and Tax Statement (synthetic)",
            f"Tax Year: {year}",
            "Employer Name: Example Manufacturing Co",
            "Employer EIN: 12-3456789",
            f"Employee Name: {employee}",
            f"Wages, tips, other compensation: {wages}",
            "Federal income tax withheld: 6,120.00",
        ]
    ]


def bank_statement_pages(
    holder: str = "Jordan Sample", start: str = "2026-08-01", end: str = "2026-08-31"
) -> list[list[str]]:
    return [
        [
            "BANK STATEMENT (synthetic)",
            "Institution: Example Community Bank",
            f"Account Holder: {holder}",
            "Account Last 4: 4821",
            f"Statement Period Start: {start}",
            f"Statement Period End: {end}",
            "Beginning Balance: 8,420.55",
            "Ending Balance: 9,115.20",
            "Page 1 of 1",
        ]
    ]


def urla_pages(
    borrower: str = "Jordan Sample", loan_number: str = "LN-2026-0001", amount: str = "320,000.00"
) -> list[list[str]]:
    return [
        [
            "UNIFORM RESIDENTIAL LOAN APPLICATION (synthetic)",
            f"Loan Number: {loan_number}",
            "Borrower Information",
            f"Borrower Name: {borrower}",
            "Subject Property",
            "Property Address: 100 Example Street, Sampletown",
            "Loan Purpose: purchase",
            f"Loan Amount: {amount}",
            "Occupancy: primary_residence",
            "Application Date: 2026-08-10",
            "END OF APPLICATION",
            "Page 1 of 1",
        ]
    ]


def closing_disclosure_pages(
    borrower: str = "Jordan Sample", loan_number: str = "LN-2026-0001", amount: str = "320,000.00"
) -> list[list[str]]:
    return [
        [
            "CLOSING DISCLOSURE (synthetic)",
            f"Loan Number: {loan_number}",
            f"Borrower: {borrower}",
            "Property: 100 Example Street, Sampletown",
            "Loan Terms",
            f"Loan Amount: {amount}",
            "Loan Term: 360",
            "Closing Date: 2026-10-30",
            "Cash to Close: 14,250.00",
            "Page 1 of 1",
        ]
    ]
