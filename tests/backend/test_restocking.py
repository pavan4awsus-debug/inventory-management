"""
Tests for restocking API endpoints.
"""
from datetime import datetime


class TestRestockingEndpoints:
    """Test suite for restocking-related endpoints."""

    def _forecasts_by_sku(self, client):
        response = client.get("/api/demand")
        return {f["item_sku"]: f for f in response.json()}

    def test_demand_forecasts_include_cost_fields(self, client):
        """Test that every forecast has a unit cost and lead time for restocking."""
        response = client.get("/api/demand")
        assert response.status_code == 200

        for forecast in response.json():
            assert isinstance(forecast["unit_cost"], (int, float))
            assert isinstance(forecast["lead_time_days"], int)
            assert forecast["unit_cost"] > 0
            assert forecast["lead_time_days"] > 0

    def test_get_restocking_orders_empty(self, client):
        """Test that no restocking orders exist before any are submitted."""
        response = client.get("/api/restocking-orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_restocking_order(self, client):
        """Test submitting a restocking order within budget."""
        forecasts = self._forecasts_by_sku(client)
        payload = {
            "budget": 100000,
            "items": [
                {"sku": "WDG-001", "quantity": 10},
                {"sku": "FLT-405", "quantity": 20},
            ],
        }

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert order["status"] == "Submitted"
        assert order["order_number"].startswith("RST-")
        assert order["budget"] == 100000
        assert len(order["items"]) == 2

        for line in order["items"]:
            assert line["name"] == forecasts[line["sku"]]["item_name"]
            assert line["unit_cost"] == forecasts[line["sku"]]["unit_cost"]

    def test_restocking_order_total_value_calculation(self, client):
        """Test that the total is computed on the server from forecast prices."""
        forecasts = self._forecasts_by_sku(client)
        payload = {
            "budget": 100000,
            "items": [
                {"sku": "WDG-001", "quantity": 10},
                {"sku": "GSK-203", "quantity": 7},
            ],
        }

        order = client.post("/api/restocking-orders", json=payload).json()

        expected = 10 * forecasts["WDG-001"]["unit_cost"] + 7 * forecasts["GSK-203"]["unit_cost"]
        assert abs(order["total_value"] - expected) < 0.01

    def test_restocking_order_ignores_client_prices(self, client):
        """Test that extra price fields sent by the client do not change the total."""
        forecasts = self._forecasts_by_sku(client)
        payload = {
            "budget": 100000,
            "items": [{"sku": "MTR-304", "quantity": 2, "unit_cost": 0.01}],
        }

        order = client.post("/api/restocking-orders", json=payload).json()

        assert order["items"][0]["unit_cost"] == forecasts["MTR-304"]["unit_cost"]
        assert abs(order["total_value"] - 2 * forecasts["MTR-304"]["unit_cost"]) < 0.01

    def test_restocking_order_lead_time_calculation(self, client):
        """Test that lead time is the longest lead time among the order's lines."""
        forecasts = self._forecasts_by_sku(client)
        skus = ["FLT-405", "MTR-304", "GSK-203"]
        payload = {
            "budget": 100000,
            "items": [{"sku": sku, "quantity": 1} for sku in skus],
        }

        order = client.post("/api/restocking-orders", json=payload).json()

        expected_lead = max(forecasts[sku]["lead_time_days"] for sku in skus)
        assert order["lead_time_days"] == expected_lead

        order_date = datetime.fromisoformat(order["order_date"])
        expected_delivery = datetime.fromisoformat(order["expected_delivery"])
        assert (expected_delivery - order_date).days == expected_lead

    def test_restocking_order_over_budget(self, client):
        """Test that an order costing more than the budget is rejected."""
        payload = {
            "budget": 100,
            "items": [{"sku": "CTL-330", "quantity": 5}],
        }

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 400
        assert "exceeds budget" in response.json()["detail"]

        # A rejected order must not be stored
        assert client.get("/api/restocking-orders").json() == []

    def test_restocking_order_unknown_sku(self, client):
        """Test that an order with a SKU missing from the forecast is rejected."""
        payload = {
            "budget": 100000,
            "items": [{"sku": "NOPE-999", "quantity": 1}],
        }

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 400
        assert "unknown sku" in response.json()["detail"].lower()

    def test_restocking_order_duplicate_sku(self, client):
        """Test that an order listing the same SKU twice is rejected."""
        payload = {
            "budget": 100000,
            "items": [
                {"sku": "WDG-001", "quantity": 1},
                {"sku": "WDG-001", "quantity": 2},
            ],
        }

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 400
        assert "only once" in response.json()["detail"]

    def test_restocking_order_budget_above_max(self, client):
        """Test that a budget above the 500K slider maximum fails validation."""
        payload = {"budget": 500001, "items": [{"sku": "WDG-001", "quantity": 1}]}
        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 422

    def test_restocking_order_empty_items(self, client):
        """Test that an order with no items fails validation."""
        response = client.post("/api/restocking-orders", json={"budget": 1000, "items": []})
        assert response.status_code == 422

    def test_restocking_order_invalid_quantity(self, client):
        """Test that a zero quantity fails validation."""
        payload = {"budget": 1000, "items": [{"sku": "WDG-001", "quantity": 0}]}
        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 422

    def test_get_restocking_orders_newest_first(self, client):
        """Test that submitted orders are listed with the newest first."""
        for sku in ["WDG-001", "BRG-102"]:
            payload = {"budget": 100000, "items": [{"sku": sku, "quantity": 1}]}
            assert client.post("/api/restocking-orders", json=payload).status_code == 201

        response = client.get("/api/restocking-orders")
        assert response.status_code == 200

        data = response.json()
        assert len(data) == 2
        assert data[0]["items"][0]["sku"] == "BRG-102"
        assert data[1]["items"][0]["sku"] == "WDG-001"
        assert data[0]["order_number"] != data[1]["order_number"]
