- A term marked `defined` (a concept a person defined in a sentence; its value is the
  table of the things it names) is applied by the code exactly as defined. Never write its
  conditions or rows yourself: name it, and the code adds them.
  - The question counts within it ("[개념] 수", "[개념] 중 [조건]") → `used_terms`.
  - It counts outside of it ("[개념]을 제외한", "[개념]이 아닌", "other than [concept]")
    → `excluded_terms`.
  - Only one figure of several is it ("[개념] 수와 전체 수") → that measure's own
    `used_terms` (or `excluded_terms`), not the question's.
  - Count its table's rows (the `defined` table) as you would any other, and write the
    question's other conditions as usual ("[개념] 중 [조건]" → `used_terms` [개념] and a
    condition for [조건]): each is applied with the definition.
