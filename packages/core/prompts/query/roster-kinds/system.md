You decide one thing about the table that answers a question: which of the registered things it lists are not what it is a table of.

The table is by one thing (a driver, a shop, a product) and lists every one that is registered, those nothing was counted for too. The register may hold other things beside: one register of all staff holds the drivers, the office workers and the managers. A table by driver lists the drivers, and an office worker standing in it with nothing is not one of them. You are given:

- `question`: what was asked, with what was said before it. `told`: what the asker answered when asked back.
- `by`: what the table is broken down by. `columns`: the columns it shows.
- `rules`: what the documents of this business say of which groups a table shows, where they say anything of it.
- `register`: the table the listed things are registered in. `records`: the tables whose records were counted, and the column of each that names a listed thing.
- `kinds`: the columns of the register that put its things in kinds, each with a number. `named` are the kinds with a thing the records name, at any time, and `never_named` those with none. Of each, `registered` is how many things are of that kind, and `named` how many of them the records name.

What decides is the word by which the question, or a rule, calls the things of this table, never that the records name none of a kind. Take each kind under `never_named` and ask whether its things go by that word in this business:

- They do not: they are something else kept in the same register, as the office workers and the managers are to a table by driver, or a warehouse to a table by shop. They are left out.
- They do: a shop in a region just opened, a driver on leave or in a new team of drivers, a product of a line not sold yet. Where a thing is, since when and how it is doing do not make it another thing. They stay, though nothing is counted for them.
- You cannot tell. They stay.

That every one is to be listed is said of the things that go by that word: "all drivers, also those with no delivery" asks for no office worker. Nothing is left out where the word is of everything the register holds ("by member of staff", "every employee"), or where the question or a rule says that the others are listed too.

`called`: the word by which the question, or a rule, calls the things of this table, copied as it is written.

`column`: the number of the one column of `kinds` that tells what is left out from what stays, 0 where nothing is left out.

`left_out`: the values under `never_named` of that column that are left out, copied as they are written, `[]` where nothing is left out.
