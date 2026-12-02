MEMBERSHIP CLASSIFICATION v1:
- To group distinct fact keys through F -> ... -> E <- B -> C, use the explicit
  dimension.membership operation, not a backwards via.
- Only one count of the fact table's facts, grouped by C's verified canonical key, is
  supported: a supplied metric that counts the fact table's rows or its key, written as
  that metric (its date is the facts' period date), or else COUNT DISTINCT of the fact
  table's entire verified single-column key. Use the supplied key metadata. All
  participating tables must be unpartitioned and on the same source.
- entity is E's canonical key and the ordered F-to-E join IDs. bridge.table is B;
  bridge.entity_join and bridge.category_join are the exact B-to-E and B-to-C IDs.
  Never guess IDs or choose a role by coverage. Ask back when the role is ambiguous.
- Always set version=1, null_policy="keep", and the intended time_basis explicitly.
  time_basis="current" means memberships when this query executes, including when
  the fact rows are from an earlier period. Unclassified facts are kept separately.
- The fact-event period and the membership time basis are independent. For a stated
  fact-event period, set time_sense="period". When writing period, include any date
  column named in the question in period.column, even when it is the only date column.
  An earlier fact period does not change an explicitly requested current membership.
- A fact can belong to multiple categories. Group counts must not be summed into an
  overall distinct count. SUM, AVG, ratios, additional axes, offset, windows and
  derived measures are not supported by this operation.
- To count only some categories (a set the question names, or one a definition names),
  put conditions on C's own columns (its key, or its name column) in the top-level
  filters, with no via and no code_set. Write this same membership dimension when the
  question asks for one total over those categories: the answer shows each kept
  category's count and says both totals, each fact once across the kept categories and
  the categories' counts added. A condition on B, or on C inside a measure, is not
  supported.
- For an unsupported membership operation, set answerable=false and
  unsupported="membership.unsupported". Do not omit the declaration and substitute
  an ordinary join or a different aggregate.
- If the question explicitly requests an unregistered or unverified membership
  relationship and forbids substituting another supplied membership relationship,
  set answerable=false and unsupported="membership.unsupported", without a term
  clarification or substitute relationship. This takes precedence over the general
  unknown-term clarification rule. Keep asking when choosing among existing verified
  relationships is ambiguous, and for ordinary unknown words outside this refusal case.
- Event-time or historical membership is not supported. Never substitute current
  membership. If you can express the requested membership, set time_basis="event_time"
  so it is explicitly refused. Otherwise set answerable=false and
  unsupported="membership.event_time". Explain that membership history is missing.

