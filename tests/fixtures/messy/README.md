# Messy fixtures (Set 2)

Twelve tiny files, one per case the typed loader must handle. Written by hand, except
`sales.xls`, made once with xlwt 1.3.0 (not a project dependency) and `latin1.csv`,
written in Latin-1.

| File | Case |
|---|---|
| money_text.csv | money as text: "$1,200", "₹2,500.50", "($300)" |
| percent.csv | percentages: "15%" -> 0.15 |
| date_iso.csv | ISO dates |
| date_dmy.csv | DD-MM-YYYY dates |
| date_mdy.csv | MM/DD/YYYY dates |
| latin1.csv | Latin-1 encoding |
| sales.xls | old Excel format |
| all_null.csv | a column with no values |
| inf.csv | inf, -inf and nan in a number column |
| overflow.csv | 1e400, too large for a float |
| thousands.csv | thousands separators, including Indian grouping |
| revenue_bad_cells.csv | a Revenue column with 3 bad cells out of 60 |
