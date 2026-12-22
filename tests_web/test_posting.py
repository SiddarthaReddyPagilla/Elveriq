import pytest
from sqlalchemy import text
from dispatchforge_app.errors import DomainError
from dispatchforge_app.posting import validate_delta, validate_transition
from tests_web.test_transfers_postgres import pg_store


def test_contract():
    validate_delta('issue', -1)
    validate_transition('reserved', 'fulfilled')
    for args in [('receive', -1), ('issue', True), ('adjust', 0), ('fake', 1)]:
        with pytest.raises(DomainError):
            validate_delta(*args)
    with pytest.raises(DomainError):
        validate_transition('fulfilled', 'reserved')
