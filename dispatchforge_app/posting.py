"""PostgreSQL shadow posting contract."""
from .errors import DomainError


def validate_delta(kind, units):
    directions = {'receive': 1, 'issue': -1, 'adjust': 0}
    if (kind not in directions or type(units) is not int or not 0 < abs(units) <= 1_000_000
            or directions[kind] * units < 0):
        raise DomainError('Invalid posting direction or quantity')


def validate_transition(before, after):
    if (before, after) not in {('reserved', 'fulfilled'), ('reserved', 'canceled')}:
        raise DomainError('Invalid order transition', 409)


def journal_enabled(session):
    from sqlalchemy import text
    return (session.get_bind().dialect.name == 'postgresql' and
            session.scalar(text("SELECT to_regclass('posting_commands') IS NOT NULL")))
