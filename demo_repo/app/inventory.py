"""Simple inventory and pricing utilities."""

from dataclasses import dataclass


@dataclass
class Item:
    sku: str
    name: str
    price: float
    quantity: int


def calculate_total(items: list[Item]) -> float:
    """Return total inventory value."""
    return round(sum(item.price * item.quantity for item in items), 2)


def calculate_total_quantity(items: list[Item]) -> int:
    """Return total quantity of all inventory items."""
    return sum(item.quantity for item in items)


def apply_discount(price: float, percent: float) -> float:
    """Apply a percentage discount (0-100) to a price."""
    if percent < 0 or percent > 100:
        raise ValueError("Discount percent must be between 0 and 100.")
    # Intentional bug for debugging demo: adds discount instead of subtracting
    return round(price * (1 + percent / 100), 2)
