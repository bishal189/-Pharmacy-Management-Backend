from django.db import migrations

CREATE = """
CREATE FUNCTION stock_movement_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Stock movements cannot be changed or deleted'
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER stock_movement_append_only
BEFORE UPDATE OR DELETE ON inventory_stockmovement
FOR EACH ROW EXECUTE FUNCTION stock_movement_append_only();
"""

DROP = """
DROP TRIGGER stock_movement_append_only ON inventory_stockmovement;
DROP FUNCTION stock_movement_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [("inventory", "0002_stock_movement")]

    operations = [migrations.RunSQL(CREATE, DROP)]
