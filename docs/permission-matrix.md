# Permission matrix

These are the starter roles and the checks the server already enforces. A role that is not listed for an action is denied. The desk permission rows are not a second way in: the Python checks run again on the request, including print and file download.

Guests are denied. A suspended user is denied on the next request. Their old documents stay.

| Action | Who is allowed |
| --- | --- |
| Sign in to `/sarathee` | An enabled user. The password is checked by Frappe. |
| See the current location | The warehouses assigned to that user. |
| Receive fabric rolls | Stock Clerk, Purchasing Officer, or Director, and only into an assigned warehouse. |
| Look up a barcode, transfer, or count stock | Stock Clerk, Purchasing Officer, or Director, inside an assigned warehouse. |
| Approve their own stock adjustment | Nobody. A different Director has to approve it. |
| Release a work order | Production Supervisor assigned to the factory. |
| See an assigned job card | Production Supervisor or Operator assigned to the factory. An operator cannot release. |
| Sell at the retail till | Retail Cashier assigned to that shop, or a Director. A retail cashier cannot sell from a wholesale or factory warehouse. |
| Sell wholesale, quote, or reserve | Wholesale Seller or Director assigned to that warehouse. |
| Approve a discount above the cashier's authority, or a sale over the credit limit | A different user with Sales Approver or Director. The sale is not posted before that approval. |
| Open, print, or download another shop's invoice | Denied for a retail cashier when the invoice is for a wholesale warehouse. The download checks again on the server. |
| Record a shared-device punch | A signed-in user can post the punch without a payroll role. |
| Prepare payroll | Payroll Preparer or Director. A missed punch blocks preparation until a different user corrects it. |
| Approve payroll or a missed punch | Payroll Approver or Director, and not the person who prepared that run. |
| Download a payslip | Payroll Preparer, Payroll Approver, Director, or the employee linked to that slip. The download checks again on the server. |
| See team attendance | Branch Manager or Director, for that branch. A branch manager does not get salaries. |
| See one's own attendance | The employee linked to that login. |
| Approve petty cash | A different user with Payroll Approver or Director. |
| Lock an accounting period, or open the owner screen | Director. |
| Suspend a user | User Administrator or Director. |
| Create a staff login | User Administrator. That role does not grant pay, cost, or bank fields unless a payroll role is also granted. |

Opening imports refuse the operating company name, so a preview cannot post into Sarathee Denim.
