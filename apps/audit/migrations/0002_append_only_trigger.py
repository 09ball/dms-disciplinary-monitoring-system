"""Make the audit table append-only inside SQL Server itself.

The application also refuses to update or delete audit rows, but this trigger holds even for raw SQL
and for bugs. Only INSERT and SELECT remain possible.

Who can remove the guarantee: dropping the trigger needs ALTER on the table. In the Docker deployment the
web runtime login has only db_datareader/db_datawriter, so it cannot; the schema-owner login (used solely
by the one-shot migrate service) and server administrators can, and are outside this guarantee.

The trigger raises with RAISERROR, not THROW: inside a trigger SQL Server treats THROW as fatal to the
whole transaction and rolls it back without Django noticing, which could let the rest of a unit of
work commit on its own. RAISERROR fails only the offending statement, and because this is an INSTEAD OF
trigger with an empty action, the rows are never touched either way.
"""
from django.db import migrations

TRIGGER = "audit_audittrail_append_only"

CREATE_TRIGGER = f"""
CREATE TRIGGER {TRIGGER} ON audit_audittrail
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    RAISERROR('audit_audittrail is append-only: UPDATE and DELETE are not permitted.', 16, 1);
END
"""


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "microsoft":
        raise RuntimeError("The append-only audit guarantee is implemented for SQL Server only.")
    schema_editor.execute(CREATE_TRIGGER)


def drop_trigger(apps, schema_editor):
    schema_editor.execute(f"DROP TRIGGER IF EXISTS {TRIGGER}")


class Migration(migrations.Migration):
    dependencies = [("audit", "0001_initial")]
    operations = [migrations.RunPython(create_trigger, drop_trigger)]
