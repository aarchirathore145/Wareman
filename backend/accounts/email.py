from django.db.models import CharField, Func, Value
from django.db.models.functions import Lower

# Characters stripped by Python's str.strip() for text.
EMAIL_EDGE_WHITESPACE = (
    "\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)


def normalize_email(email: str) -> str:
    return email.strip().lower()


class CanonicalEmail(Func):
    """Persist the same email comparison on PostgreSQL and Django-managed SQLite."""

    arity = 1
    function = "wareman_normalize_email"

    def as_postgresql(self, compiler, connection, **extra_context):
        trimmed = Func(
            self.source_expressions[0],
            Value(EMAIL_EDGE_WHITESPACE),
            function="BTRIM",
            output_field=CharField(),
        )
        return compiler.compile(Lower(trimmed))


def register_sqlite_email_function(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        # SQLite's LOWER() only folds ASCII. Register on every Django connection.
        connection.connection.create_function(
            CanonicalEmail.function, 1, normalize_email, deterministic=True
        )
