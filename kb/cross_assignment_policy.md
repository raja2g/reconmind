# Cross-assignment matching

## The car name pattern
In some companies the lease is posted under a car name such as BMW X3 while the invoice carries a purchase order number and names the car only in its text. These postings never meet inside one assignment group, so a second step links them. It works only inside one company, one GL account and one currency.

## Text link and exact amount
If the leasing assignment appears in the invoice text, ignoring case, spaces and punctuation (BMW X3 equals BMWX3), the groups are linked. All linked groups together are checked as one component. If the component adds up to exactly zero, with at most eight documents per side, it is cleared as a CROSS_ASSIGNMENT match. One purchase order invoice that names two cars can clear two lease groups at once.

## Amount alone is not enough
Two groups with an equal and opposite amount but no text link are only candidates. The amount could be a coincidence. They become exceptions with the rule reason EXACT_UNCORROBORATED and the suggested category E01, and the SME validates the link. This guard can be switched off in the configuration, in which case a unique amount-only pair is cleared.

## Candidate counterparts
When a text link exists but the amounts do not net to zero, the groups are listed as candidate counterparts of each other, with the basis TEXT. At most six candidates are given to the AI. The AI may propose a counterpart group only for category E01.
