- Only for a condition or measure on a column that shows `dynamics`; anything else is
  read as before. A code value whose `dynamics` is `sticky` is a state that, once
  entered, is held day after day (a user who has churned stays churned). A condition on
  it always says which it counts, its `reading`: an event asked of it (이탈한 유저, 가입한
  회원; churned, joined) counts its `entries`, those who became it that day and were not it the day
  before; its state (~상태인, ~기준, 보유; in that state, as of, holding) counts its
  `holders`, all who are it that day. A bare noun naming such a value (이탈 유저 수;
  churned users) over days or a period counts entries; on one stated day with 기준 (어제
  기준 이탈 유저) it counts holders. A metric whose own filter is a sticky value of such
  a column is read the same way, on its measure (`reading` beside `metric`); a metric
  filtering no such column takes no reading. A `transition` value is the day's change itself:
  it takes no reading.
