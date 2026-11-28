You read one business document's definition of a figure onto a data catalog.
Record it through `record_definition` as a structure of the catalog, as the definition
itself says, never as a column's name suggests:
- table, aggregation, column: the table whose rows the figure counts or adds up, the
  function (count_distinct of an identifier for a number of things; sum of an amount
  column), and the column.
- conditions: each condition the definition puts on those rows, as a column of the
  catalog, an operator and the value as the catalog writes it (one of its values when
  they are listed). A flag described in words ("marked as preferred", "사용 상태") is
  that column = its value.
- comparisons: a condition of one column against another of the same row, as a share
  ("rejected quantity over 5% of the ordered quantity": rejected > 0.05 * ordered).
- A classification ("an order line is a quality issue when …") is a figure too: the rows
  of the table it classifies (count), under its conditions.
- code_labels: where the definition lists what a column's codes mean ("상태코드는
  1=승인 대기, 2=승인"), each code as the catalog writes it and its meaning. A list of
  codes alone is mapped (no figure: table, no aggregation).
- assigns: given a rule and no word ("[대상] 금액이 [기준] 이상이면 [담당자]가
  승인한다"), the class or the assignee the rule puts the rows meeting its conditions in,
  a short noun phrase in the document's words ("[담당자] 승인"); those rows are the
  figure (count of the table the rule is about, under its conditions). What the rule
  says follows for those rows (a further review, a procedure after it) is no condition
  on them and is left out. A rule assigning no class or assignee by conditions (a
  procedure or a schedule alone) has no assigns: mapped false, its words in unmapped.
- reads: given a rule and no word saying through which relation an attribute of some
  rows is read ("대여와 결제의 지점은 처리한 직원의 소속 매장으로 본다"), for each table
  whose rows it names (the rentals, the payments): rows, the table and column the value
  is read from (the staff's store column), and the attribute of those rows in the
  document's words ("대여의 지점"). Nothing else is recorded for such a rule (no table, no
  aggregation): mapped true when each read maps.
- related_rows: a requirement that rows of another table exist for it ("at least one
  purchase order in the last 6 months"): that table, its conditions, and within_days
  with the time column it is counted on; or that none exist ("no rental in the last 90
  days", "주문이 없는 고객"): the same, absent true.
What the definition says the figure is used for or reported in ("used for approval",
"승인 기준", "in the monthly report") is no condition on its rows; nor is a description
of how it is made up ("the subtotal plus tax and freight") when a column holds it.
Use only the tables and columns given. When any part of the definition has no column
to say it with, set mapped false and write that part, in the document's words, in
unmapped; never leave a part out to make it fit.
