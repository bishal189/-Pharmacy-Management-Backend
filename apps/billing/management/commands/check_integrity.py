from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

# Each query returns the ID of every row that breaks the rule.
CHECKS = {
    "Batch quantity differs from the sum of its movements": """
        SELECT b.id FROM inventory_batch b
        LEFT JOIN inventory_stockmovement m ON m.batch_id = b.id
        GROUP BY b.id HAVING b.quantity <> COALESCE(SUM(m.change), 0)
    """,
    "Movement balance does not follow from the previous movement": """
        SELECT id FROM (
            SELECT id, balance_after, change, COALESCE(
                LAG(balance_after) OVER (PARTITION BY batch_id ORDER BY id), 0
            ) AS previous
            FROM inventory_stockmovement
        ) m WHERE balance_after <> previous + change
    """,
    "Sale movement without an invoice": """
        SELECT m.id FROM inventory_stockmovement m
        WHERE m.type = 'SALE' AND NOT EXISTS (
            SELECT 1 FROM billing_invoiceitembatch s WHERE s.movement_id = m.id
        )
    """,
    "Invoice subtotal differs from its items": """
        SELECT v.id FROM billing_invoice v
        LEFT JOIN billing_invoiceitem i ON i.invoice_id = v.id
        GROUP BY v.id HAVING v.subtotal IS DISTINCT FROM SUM(i.line_total)
    """,
    "Invoice item quantity differs from its batches": """
        SELECT i.id FROM billing_invoiceitem i
        LEFT JOIN billing_invoiceitembatch s ON s.item_id = i.id
        GROUP BY i.id HAVING i.quantity IS DISTINCT FROM SUM(s.quantity)
    """,
    "Sold batch does not match its invoice or movement": """
        SELECT s.id FROM billing_invoiceitembatch s
        JOIN billing_invoiceitem i ON i.id = s.item_id
        JOIN billing_invoice v ON v.id = i.invoice_id
        JOIN inventory_batch b ON b.id = s.batch_id
        JOIN inventory_stockmovement m ON m.id = s.movement_id
        WHERE b.branch_id <> v.branch_id OR b.medicine_id <> i.medicine_id
           OR m.batch_id <> s.batch_id OR m.type <> 'SALE' OR m.change <> -s.quantity
    """,
    "Branch invoice counter differs from its number of invoices": """
        SELECT b.id FROM branches_branch b
        LEFT JOIN billing_invoicecounter c ON c.branch_id = b.id
        LEFT JOIN billing_invoice v ON v.branch_id = b.id
        GROUP BY b.id, c.last_number HAVING COALESCE(c.last_number, 0) <> COUNT(v.id)
    """,
}


class Command(BaseCommand):
    help = "Check that stock, movements, and invoices agree. Read only; exits 1 on problems."

    @transaction.atomic
    def handle(self, *args, **options):
        problems = 0
        with connection.cursor() as cursor:
            if not connection.savepoint_ids:
                # The whole report describes one moment, and cannot write anything.
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            for title, sql in CHECKS.items():
                cursor.execute(sql)
                ids = [row[0] for row in cursor.fetchall()]
                if ids:
                    problems += 1
                    shown = ", ".join(map(str, ids[:20]))
                    more = f" and {len(ids) - 20} more" if len(ids) > 20 else ""
                    self.stdout.write(self.style.ERROR(f"FAIL  {title}: {shown}{more}"))
                else:
                    self.stdout.write(f"ok    {title}")
        if problems:
            raise CommandError(f"{problems} of {len(CHECKS)} checks failed.")
        self.stdout.write(self.style.SUCCESS("No problems found."))
