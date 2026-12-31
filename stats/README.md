# Results by item

`results.csv`: sold lots from the AuctionPlan reports, copper. `net` is after the 5 % cut.
`kind`: `trade` = bought to resell (profit = net - cost), `farm` = found in the game (cost 0),
kept apart so that free items do not make the trading look better than it is.
Rows named `summary` come from earlier reports where only the rounded total was kept.
Add rows from each new report (sold `O` lines and `JM ... s`), never counting a lot twice:
a sold `O` line comes back later as a `JM` mail.
Counted so far: sales up to seq 1138; buys known to 1175. ack.txt jumps to 1400 (31 Dec, his Mac was offline): read entries 1176+ from SavedVariables or a report before they expire.
