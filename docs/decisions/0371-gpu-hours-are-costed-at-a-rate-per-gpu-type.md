# 0371. GPU hours are costed at a rate per GPU type, on the Usage tab

Date: 2027-01-02. Status: accepted.

## Context

The Usage tab (decision 0050) says how many GPU hours each day, show, definition and machine
took. It does not say what they are worth: an hour on an RTX 5090 and an hour on an RTX A6000
count the same, so a show's line cannot be set beside a cloud's price, and a producer who
asks what a show's AI work cost gets hours to multiply by hand.

The Spend tab (decisions 0060 and 0061) already says what outside providers charged, in
money the ledger holds and the providers' bills confirm. The farm's own machines have nothing
of the kind.

The comparison with RunPod (25 December) ends on this: RunPod charges by the second at a rate
per GPU type, so every figure it shows has a price beside it. This is step 13 of phase 15 in
`docs/plan.md`. Peter approved the page's design on 1 January, on the dashboard canvas's board
"MachinesUsage": a Cost column after the GPU hours bar, the rates above the table, a row that
adds up, and the gateway's row pointing at Spend. Rodeo's own rates are not known yet.

## Decision

- **A rate per GPU type, in the manager's `config.yaml`:** `usage.gpu_hour_rates` maps a GPU
  type to what an hour on it costs, and `usage.currency` is written before each amount (`$`
  unless set). The mapping is empty unless someone fills it, and with no rate nothing of this
  shows: no column, no line, no field in the CSV.
- **A rate is named by the GPU type or a part of its name,** upper or lower case: the type as
  Admin › Run times names it (`NVIDIA GeForce RTX 5090`), or `RTX 5090`. Of several parts that
  fit, the longest is the rate, so a rate for `RTX` may sit under those of single cards.
- **A run costs its GPU hours times the rate of the GPU type it ran on** (`job_metrics.gpu`,
  noted when the job is given to a machine). The hours are the Usage tab's own: from the run's
  start on the GPU until it finished, outputs collected, whatever its outcome. A failed or
  cancelled run held the GPU too, so it costs too.
- **The cost is worked out when it is read,** from the rates as they are now. Nothing is
  stored, so a changed rate changes the cost of past days as well.
- **A GPU type with no rate has no cost, and the page says so.** Its hours are left out of a
  row's cost, never guessed: the cell's tooltip says how many hours the cost leaves out, and
  the line above the table names the types and their hours. A row with no priced hour shows a
  dash.
- **Jobs at outside providers are never priced here,** even where a rate's name would fit: what
  they were charged is the ledger's, on Spend. The gateway's row says so under its name, and
  the tooltip of a row that holds some of their time says how much its cost leaves out.
- **Where it shows:**
  - `GET /api/v1/usage`: each row and the total gain `cost`, `unpriced_seconds`,
    `outside_seconds` and `outside`, and the report's `cost` gives the currency, the rates and
    the GPU types with hours and no rate. With no rate, `cost` is null and the rows are as
    they were.
  - The Usage tab: the Cost column after the bar, the rates above the table, the cost in the
    line of totals, and a last row that adds the table up.
  - `GET /api/v1/job-metrics`, JSON and CSV: each run's `cost`, as the last column. A set has
    none: its batches carry theirs.
- **The rates are the studio's, for every show,** and no secret: they sit with the manager's
  other settings, not in `policy.yaml`, and are read when the manager starts.

## Consequences

- With rates set, a show's, a definition's or a machine's line says what its GPU hours cost at
  the studio's own figures, and can be set beside a cloud's hourly price.
- It is what the hours on jobs are worth, not a bill. A machine that stands idle costs the
  studio too and is in no row; what goes into a rate (the card written off, power, the room) is
  for whoever sets it.
- Nothing acts on it: no cap, no alert, no budget. The caps of `policy.yaml` stay for paid
  jobs at outside providers.
- The cost of past days moves with a rate. If a month's figure must stand once reported, the
  CSV of that month is the record, or a later step stores each run's cost as it ends.
- Runs from before the farm noted the GPU type have none, so no cost: the line above the
  table gives their hours.
- A spreadsheet that reads the CSV finds one more column, the last, once rates are set.
- Not in this step: a rate per show or per period, the CPU time of the prep graph on Tractor, a
  Prometheus metric, and one currency across Usage and Spend.
- Not tried with Rodeo's figures: the tests and the page were run with example rates.
