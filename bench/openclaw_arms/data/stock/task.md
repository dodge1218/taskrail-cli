Write `build_stock.py` in the project folder (Python, standard library only) and run it, so that it produces `out/stock.json` and `out/rejects.csv`.

It reads `data/counts.csv` (columns count_id, sku, qty, unit, counted_at) and `data/items.json` (list of items with sku, name, box_size). Paths are relative to the current directory.

Rules, applied in this order:
1. If a count_id occurs more than once, only the row with the latest counted_at counts (on a tie: the row that comes last in the file). The other rows are dropped silently.
2. SKUs are compared without regard to upper/lower case and surrounding spaces; write them in upper case.
3. A row is rejected, with the first reason that applies: `unknown_sku` (not in items.json), `bad_qty` (not a whole number of 0 or more; a thousands separator as in `1,250` is fine), `bad_unit` (unit is not `each` or `box`, upper/lower case does not matter), `no_box_size` (unit is box and the item has no box_size).
4. A row in boxes counts qty times box_size.

`out/stock.json`: an object with `items`, a list of {"sku", "name", "on_hand"} for every item that has at least one accepted row, sorted by on_hand from high to low and then by sku, and `accepted` and `rejected`, the numbers of rows.
`out/rejects.csv`: header `count_id,sku,reason`, sorted by count_id.
Do not change anything in `data/`.
