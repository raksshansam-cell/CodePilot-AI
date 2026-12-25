"""Unit tests for demo inventory package."""

import pytest

from app.inventory import Item, apply_discount, calculate_total, calculate_total_quantity


def test_calculate_total():
    items = [
        Item(sku="A1", name="Widget", price=10.0, quantity=2),
        Item(sku="B2", name="Gadget", price=5.5, quantity=4),
    ]
    assert calculate_total(items) == 42.0


def test_calculate_total_quantity():
    items = [
        Item(sku="A1", name="Widget", price=10.0, quantity=2),
        Item(sku="B2", name="Gadget", price=5.5, quantity=4),
    ]
    assert calculate_total_quantity(items) == 6
    assert isinstance(calculate_total_quantity(items), int)


def test_calculate_total_quantity_empty():
    items = []
    assert calculate_total_quantity(items) == 0
    assert isinstance(calculate_total_quantity(items), int)


def test_apply_discount_invalid():
    with pytest.raises(ValueError):
        apply_discount(100.0, -5)
    with pytest.raises(ValueError):
        apply_discount(100.0, 120)
