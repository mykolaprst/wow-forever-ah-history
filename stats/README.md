# Results by item

`results.csv`: sold lots from the AuctionPlan reports, copper. `net` is after the 5 % cut.
`kind`: `trade` = bought to resell (profit = net - cost), `farm` = found in the game (cost 0),
kept apart so that free items do not make the trading look better than it is.
Rows named `summary` come from earlier reports where only the rounded total was kept.
Add rows from each new report (sold `O` lines and `JM ... s`), never counting a lot twice:
a sold `O` line comes back later as a `JM` mail.
Counted so far: the report up to journal seq 1083, including its sold `O` lines (ack.txt jumps to 1300: his Mac was offline on 26 Dec; entries 1084+ are still in the file and not counted yet).
