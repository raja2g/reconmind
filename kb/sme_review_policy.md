# SME review policy

## Who decides
Every exception that the rules could not resolve is analysed by the AI and then decided by the SME. The AI never concludes an exception on its own. The final score, the lower of the AI confidence and the evidence score, only orders the review queue and is evaluated for calibration.

## SME decisions on an exception
The SME can approve, reject or ask for more information. Approve records the category and the recommended action and closes the exception. Reject closes it as unmatched and leaves the lines open for manual handling. Request more information sends the comment back to the AI as an instruction.

## Re-analysis limit
The SME can ask for more information at most two times per exception. After the second round the request option is disabled and the SME must approve or reject. If the lines of an exception change while it waits, the old answer is discarded and the exception is analysed again.

## Held rows
The SME also decides on held rows: release as open, mark cleared, or keep held. Each decision is recorded with the responder, the comment and the time.

## Undetectable categories
Categories E04, E05 and E10 need information that the data does not contain: contract status and contract dates. The AI may choose them only when the SME instruction explicitly says so.
