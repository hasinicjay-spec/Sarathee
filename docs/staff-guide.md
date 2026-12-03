# Staff guide

Sign in at `/sarathee` with the email you were given. The header shows the location assigned to you. Colombo time and LKR are the books. If a screen refuses you, the server has already decided. Refreshing does not grant the action.

## Cashier

You sell at the retail shop assigned to you.

1. Open **pos**.
2. Scan or type the barcode. The line shows the variant and the quantity on hand at your shop.
3. Hold a basket when the customer is still deciding. Holding does not move stock.
4. Take cash, card, or both. Give the change from the till. Only the net cash is posted. A card payment asks for the card reference.
5. Print the 80 mm slip or the A4 copy. Reprint uses the same sale.
6. For an exchange, take the returned piece back only through the return path. It is not sellable again until someone inspects it.
7. Close the shift with the counted cash. Closing twice does not post a second variance.

You cannot open a wholesale invoice, print one, or download its file. You cannot see the Owner screen.

## Stock clerk

You receive, look up, transfer, and count stock in the warehouses assigned to you.

1. Open **receive** for a fabric delivery. Enter the supplier, the location, the USD price, the exchange rate, and the freight. Each roll needs its own id and yards.
2. Submit once. A second submit of the same receipt returns the original posting.
3. Open **lookup** and scan a barcode, a roll id, or a batch. The batches stay separate.
4. Open **transfer** to move stock to another location. A partial receipt stays in transit until the rest arrives.
5. A blind count waits until a different director approves it. You cannot approve your own count.

You cannot release a work order, approve payroll, or open the Owner screen.

## Production supervisor

You release work at the garment factory.

1. Open **production**.
2. Check the style, the size and colour quantities, the material, and the roll or shade lot.
3. Read the cost preview. Labour that already has a source id is part of the jean. Paying that wage later does not add the cloth cost again.
4. Release only when the material and the route are right. A second release of the same key returns the original work order.
5. Operators see the job cards assigned to them. They cannot release.

You cannot sell from the retail till, and you cannot open the Owner screen unless you also have the Director role.

## Owner

You see the posted books. The Owner item appears only for a director.

1. Open **owner**. The panel shows your current location.
2. Choose **Show the books**.
3. Read what each shop sold, whether a collection was matched to the bank line, who still owes money, which styles are under the reorder level, and which work orders are not finished.

The figures come from posted documents. A cashier, a stock clerk, and a supervisor do not get this screen. The server refuses the books even if the button were visible.
