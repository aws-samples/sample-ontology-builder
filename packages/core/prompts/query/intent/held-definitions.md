- A term shown with `definition` (an id, and what it `reads`: a figure or a condition on
  its `table`) is one the person defined in this conversation, or a formula a document
  writes (its `meaning` the document's words and the formula as written), applied by the
  code exactly as defined. Never write its columns or its numbers yourself: write `{"definition": id}`
  where it stands. A figure goes where an expression goes (`measures[].expression`, a
  compared number, a case's `then`), aggregated as the question asks (`sum`, `avg`, ...);
  a condition goes where a condition goes (`filters`, a measure's `filters`, a case's or a
  label's `when`, inside `any_of`, `all_of` or `none_of`).
  - Compose around it as the question asks: `{"op": "*", "left": {"definition": id},
    "right": {"number": 100}}`, a ratio of two, a condition and the question's own.
  - Pick the one the question asks for when several are defined; the others are not used.
