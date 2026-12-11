from django.db.migrations import RunSQL


class PostgreSQLSchema(RunSQL):
    """Apply the MVP migrations in a namespace separate from the earlier Django tables."""

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            schema_editor.execute("SET LOCAL search_path TO faheem_mvp")
            super().database_forwards(app_label, schema_editor, from_state, to_state)
            schema_editor.execute("RESET search_path")

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            schema_editor.execute("SET LOCAL search_path TO faheem_mvp")
            super().database_backwards(app_label, schema_editor, from_state, to_state)
            schema_editor.execute("RESET search_path")
