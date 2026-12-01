from django.db import migrations

TABLES = ("billing_invoice", "billing_invoiceitem", "billing_invoiceitembatch")

CREATE = """
CREATE FUNCTION billing_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Invoices cannot be changed or deleted'
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

-- Runs at commit, when the whole sale has been written.
CREATE FUNCTION billing_check_invoice() RETURNS trigger AS $$
DECLARE
    inv bigint;
BEGIN
    IF TG_TABLE_NAME = 'billing_invoice' THEN
        inv := NEW.id;
    ELSIF TG_TABLE_NAME = 'billing_invoiceitem' THEN
        inv := NEW.invoice_id;
    ELSE
        SELECT invoice_id INTO inv FROM billing_invoiceitem WHERE id = NEW.item_id;
    END IF;

    IF (SELECT subtotal FROM billing_invoice WHERE id = inv) IS DISTINCT FROM
       (SELECT SUM(line_total) FROM billing_invoiceitem WHERE invoice_id = inv) THEN
        RAISE EXCEPTION 'Invoice % does not match its items', inv
            USING ERRCODE = 'check_violation';
    END IF;

    IF EXISTS (
        SELECT 1 FROM billing_invoiceitem i
        WHERE i.invoice_id = inv AND i.quantity IS DISTINCT FROM (
            SELECT SUM(b.quantity) FROM billing_invoiceitembatch b WHERE b.item_id = i.id
        )
    ) THEN
        RAISE EXCEPTION 'Invoice % has items that do not match their batches', inv
            USING ERRCODE = 'check_violation';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM billing_invoiceitembatch ib
        JOIN billing_invoiceitem i ON i.id = ib.item_id
        JOIN billing_invoice v ON v.id = i.invoice_id
        JOIN inventory_batch b ON b.id = ib.batch_id
        JOIN inventory_stockmovement m ON m.id = ib.movement_id
        WHERE i.invoice_id = inv AND (
            b.branch_id <> v.branch_id OR b.medicine_id <> i.medicine_id
            OR m.batch_id <> b.id OR m.type <> 'SALE' OR m.change <> -ib.quantity
        )
    ) THEN
        RAISE EXCEPTION 'Invoice % does not match its stock movements', inv
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
""" + "".join(
    f"""
CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table}
FOR EACH ROW EXECUTE FUNCTION billing_immutable();
CREATE CONSTRAINT TRIGGER {table}_check AFTER INSERT ON {table}
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION billing_check_invoice();
"""
    for table in TABLES
)

DROP = "".join(
    f"DROP TRIGGER {table}_check ON {table}; DROP TRIGGER {table}_immutable ON {table};\n"
    for table in TABLES
) + "DROP FUNCTION billing_check_invoice(); DROP FUNCTION billing_immutable();"


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0001_initial"),
        ("inventory", "0003_movement_append_only"),
    ]

    operations = [migrations.RunSQL(CREATE, DROP)]
