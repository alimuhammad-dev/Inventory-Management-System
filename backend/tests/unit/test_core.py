import pytest

from inventory_os.core.errors import ConflictError, NotFoundError, ValidationError
from inventory_os.core.pagination import resolve_pagination


class TestPaginationClamping:
    def test_defaults(self) -> None:
        limit, offset = resolve_pagination(None, None)
        assert limit == 20
        assert offset == 0

    def test_valid_values(self) -> None:
        assert resolve_pagination(50, 100) == (50, 100)

    def test_limit_above_max_rejected(self) -> None:
        with pytest.raises(ValidationError):
            resolve_pagination(101, 0)

    def test_limit_zero_rejected(self) -> None:
        with pytest.raises(ValidationError):
            resolve_pagination(0, 0)

    def test_negative_offset_rejected(self) -> None:
        with pytest.raises(ValidationError):
            resolve_pagination(20, -1)


class TestDecimalWireEncoding:
    def test_string_round_trip(self) -> None:
        from pydantic import BaseModel

        from inventory_os.core.decimals import DecimalString

        class Price(BaseModel):
            amount: DecimalString

        parsed = Price.model_validate({"amount": "123.4567"})
        assert str(parsed.amount) == "123.4567"
        assert parsed.model_dump(mode="json") == {"amount": "123.4567"}

    def test_float_rejected(self) -> None:
        from pydantic import BaseModel
        from pydantic import ValidationError as PydanticValidationError

        from inventory_os.core.decimals import DecimalString

        class Price(BaseModel):
            amount: DecimalString

        with pytest.raises(PydanticValidationError):
            Price.model_validate({"amount": 123.4567})

    def test_no_float_drift(self) -> None:
        from pydantic import BaseModel

        from inventory_os.core.decimals import DecimalString

        class Quantity(BaseModel):
            value: DecimalString

        value = "0.1"
        for _ in range(10):
            quantity = Quantity.model_validate({"value": value})
            value = quantity.model_dump(mode="json")["value"]
        assert value == "0.1"


class TestErrorEnvelope:
    def test_not_found_attributes(self) -> None:
        exc = NotFoundError("entity not found")
        assert exc.status_code == 404
        assert exc.code == "not_found"

    def test_conflict_attributes(self) -> None:
        exc = ConflictError("duplicate sku", details=[{"field": "sku"}])
        assert exc.status_code == 409
        assert exc.code == "conflict"
        assert exc.details == [{"field": "sku"}]

    def test_error_response_shape(self) -> None:
        from inventory_os.core.errors import error_response

        response = error_response(404, "not_found", "missing", "req-1")
        import json

        body = json.loads(response.body)
        assert body == {"error": {"code": "not_found", "message": "missing", "request_id": "req-1", "details": []}}