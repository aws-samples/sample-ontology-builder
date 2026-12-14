- `separator` of an output `joined`: the characters written between two of its values,
  never a word naming them ("comma", "semicolons"). A mark named alone
  ("comma-separated", "쉼표로 연결", "カンマ区切り", "separated by semicolons") is written
  as running text writes it, the mark and one space after it (', ', '; '), with
  `separator_exact` false: it is held as that mark with at most one space before it and
  one after. Characters the person fixes are written as they are, with `separator_exact`
  true, and held exactly: characters they quote ("joined by ' | '": ' | '), no spaces
  ("공백 없이", "without spaces", "スペースなし": ','), a tab or a line break
  ("탭으로 구분", "tab-separated", "改行区切り", "one per line"), nothing between the
  values ("구분자 없이", "with no separator", "区切りなし": empty). None named: empty,
  `separator_exact` false, the values joined by ', '. Joined text is the values as they
  are with the separator between them, none quoted or escaped: a cell asked as CSV is
  recorded with its comma exactly and its values joined as they are; CSV's quoting of a
  value holding a comma, a quote or a line break is neither written nor checked.
