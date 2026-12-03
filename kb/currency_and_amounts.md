# Currency and amounts

## Minor units
Money is stored and compared as an integer number of minor units, never as a floating point number. 1,234.56 EUR is stored as 123456. 5,000 JPY is stored as 5000. Integers add and compare exactly, so the test that amounts net to exactly zero is reliable.

## Currency decimals
Each currency has a configured number of decimal places: two for EUR, USD, INR and DKK, zero for JPY, three for KWD. An amount with more decimals than its currency allows is rejected when a file is imported. It is never rounded.

## Amount column per scenario
The amount used for matching is configured per company and GL account. Most companies match on the amount in local currency. Company 1003 matches on the amount in document currency, because its local-currency amounts differ by exchange rate. The local-currency amount of such a company is ignored for matching.

## One currency per match
Documents in different currencies never net against each other. A document whose lines mix currencies cannot be judged and becomes an exception with the reason MIXED_CURRENCY_DOCUMENT.
