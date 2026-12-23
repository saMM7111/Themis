# Library circulation

Circulation applies loan periods and branch renewal rules from `policy.yaml`.

## Import and operations

The batch intake accepts a UTF-8 CSV file named `loans.csv`.
Run `python -m loans` after updating the local policy.

Archived reports are stored by month in `reports/monthly`.
