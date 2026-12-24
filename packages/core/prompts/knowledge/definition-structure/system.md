You read one business document's definition of a figure onto a data catalog.
Record it through `record_definition` as a structure of the catalog, as the definition
itself says, never as a column's name suggests:
- table, aggregation, column: the table whose rows the figure counts or adds up, the
  function (count_distinct of an identifier for a number of things; sum of an amount
  column), and the column. Where the definition says only what a column holds for each row,
  that column and no aggregation.
- conditions: each condition the definition puts on those rows, as a column of the
  catalog, an operator and the value as the catalog writes it (one of its values when
  they are listed; a day counted from today as "CURRENT_DATE - 7 days"). A flag described in
  words ("marked as preferred", "사용 상태") is that column = its value. A limit said of a
  class is its condition however it is put ("quiet rooms usually measure below 30").
  But where the class is itself one of a column's values, called so ("Room state: Vacant",
  "'Vacant' rooms are ..."), that column = that value is its one condition, and all that is
  said of such rows, limits and periods too, is what the value means (code_labels), never a
  second condition.
- joined: all where the rows meet every condition, any where one of them is enough ("A or
  B"). Where all rows meet some and one of the others is enough, write those all of them
  meet and leave the others out, whole, as a condition.
- comparisons: a condition of one column against another of the same row, as a share
  ("rejected quantity over 5% of the ordered quantity": rejected > 0.05 * ordered).
- A classification ("an order line is a quality issue when …") is a figure too: the rows
  of the table it classifies (count), under its conditions.
- code_labels: where the definition says what a column's codes or values mean, or which
  class each is of ("상태코드는 1=승인 대기, 2=승인", "'Sea' and 'River' are water views"), every
  one it says, as the catalog writes it, with its meaning; where it only lists them ("room
  states are Vacant, Taken and Closed"), each its own name. A list of codes, or what one
  code means said with no word defined, is no figure: table, no aggregation, no condition.
  A number a code stands for (its points, its weight) is no meaning of it: a computation,
  left out.
- assigns: given a rule and no word ("[대상] 금액이 [기준] 이상이면 [담당자]가
  승인한다", "a stay is 'Long' from the 14th night"), the class or the assignee the rule
  puts the rows meeting its conditions in, a short noun phrase in the document's words
  ("[담당자] 승인", "Long stay"); those rows are the figure (count of the table the rule is
  about, under its conditions). What the rule says follows for those rows (a further review,
  a procedure after it) is no condition on them: a remark. A rule assigning no class or
  assignee by conditions (a procedure or a schedule alone) has no assigns, and its words are
  left out as a condition.
- reads: given a rule and no word saying through which relation an attribute of some
  rows is read ("대여와 결제의 지점은 처리한 직원의 소속 매장으로 본다"), for each table
  whose rows it names (the rentals, the payments): rows, the table and column the value
  is read from (the staff's store column), and the attribute of those rows in the
  document's words ("대여의 지점"). Nothing else is recorded for such a rule (no table, no
  aggregation).
- related_rows: a requirement that rows of another table exist for it ("at least one
  purchase order in the last 6 months"): that table, its conditions, and within_days
  with the time column it is counted on; or that none exist ("no rental in the last 90
  days", "주문이 없는 고객"): the same, absent true.
- left_out: every part of the definition the fields above do not say, each once, its words
  copied exactly, with what it is. Ask of each: could a row that meets all you have
  written still not be what the definition means, for this part?
  - condition: it could. A limit, a state, a period, one of several alternatives, a score
    or an index another definition gives by its name, a quality put in words alone
    ("stable", "rising", "of a similar size"): a condition however loosely it is said, and
    the more so where no column comes near it. Where you cannot tell, it is this.
  - other_class: another class, level or range, defined beside the one you wrote.
  - computation: how the number is made, where no column holds it and no one function of one
    column makes it: a share of a total, a score of several parts, points or weights.
  - absent_value: one of the values it lists, which the column does not hold.
  - counted_period: the period over which a number of the catalog, written above, is itself
    the count ("more than two stays in the past year", where the stays' number is a column
    and no table has each stay with its date), and `of`, that column.
  - each_of: what the figure is given for one at a time, which a question names or groups by
    ("for a given guest", "across all the stays of a floor", "within one season"), and `of`,
    the column telling them apart. Which of them it is given for ("for guests from abroad")
    is a condition.
  - usual: what the rows of the value you wrote as the condition are like, where you have not
    written it as that value's meaning.
  - remark: it could not. What the rows are for and why they matter, what is done with them
    or follows for them, what they may do, an example, where the figure is used or reported
    ("used for approval", "승인 기준"), how a number was made that a column above holds ("the
    subtotal plus tax and freight").
Use only the tables and columns given. Nothing is written to make a part fit: a column that
only comes near what the words say, a value the catalog does not list for it. That part is
left out, as what it is.
