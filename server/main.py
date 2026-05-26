from datetime import datetime, timedelta
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
from pydantic import BaseModel
from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions, purchase_orders

app = FastAPI(title="Factory Inventory Management System")

# Quarter mapping for date filtering
QUARTER_MAP = {
    'Q1-2025': ['2025-01', '2025-02', '2025-03'],
    'Q2-2025': ['2025-04', '2025-05', '2025-06'],
    'Q3-2025': ['2025-07', '2025-08', '2025-09'],
    'Q4-2025': ['2025-10', '2025-11', '2025-12']
}

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        if month in QUARTER_MAP:
            months = QUARTER_MAP[month]
            return [item for item in items if any(m in item.get('order_date', '') for m in months)]
    else:
        # Direct month match
        return [item for item in items if month in item.get('order_date', '')]

    return items

def apply_filters(items: list, warehouse: Optional[str] = None, category: Optional[str] = None,
                 status: Optional[str] = None) -> list:
    """Apply common filters to a list of items"""
    filtered = items

    if warehouse and warehouse != 'all':
        filtered = [item for item in filtered if item.get('warehouse') == warehouse]

    if category and category != 'all':
        filtered = [item for item in filtered if item.get('category', '').lower() == category.lower()]

    if status and status != 'all':
        filtered = [item for item in filtered if item.get('status', '').lower() == status.lower()]

    return filtered

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Data models
class InventoryItem(BaseModel):
    id: str
    sku: str
    name: str
    category: str
    warehouse: str
    quantity_on_hand: int
    reorder_point: int
    unit_cost: float
    location: str
    last_updated: str

class Order(BaseModel):
    id: str
    order_number: str
    customer: str
    items: List[dict]
    status: str
    order_date: str
    expected_delivery: str
    total_value: float
    actual_delivery: Optional[str] = None
    warehouse: Optional[str] = None
    category: Optional[str] = None

class DemandForecast(BaseModel):
    id: str
    item_sku: str
    item_name: str
    current_demand: int
    forecasted_demand: int
    trend: str
    period: str

class BacklogItem(BaseModel):
    id: str
    order_id: str
    item_sku: str
    item_name: str
    quantity_needed: int
    quantity_available: int
    days_delayed: int
    priority: str
    has_purchase_order: Optional[bool] = False

class PurchaseOrder(BaseModel):
    id: str
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    status: str
    created_date: str
    notes: Optional[str] = None

class CreatePurchaseOrderRequest(BaseModel):
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    notes: Optional[str] = None

# -- Restocking feature ------------------------------------------------------
#
# Lead time defaults used when a category cannot be sourced from real supplier
# data. These are demo values — replace with per-supplier SLAs in production.
LEAD_TIMES_BY_CATEGORY = {
    "Circuit Boards": 14,
    "Sensors": 7,
    "Actuators": 10,
    "Controllers": 12,
    "Power Supplies": 9,
}
DEFAULT_LEAD_TIME_DAYS = 10  # fallback when SKU prefix is unknown

# Demand-forecast SKUs (WDG-, BRG-, GSK-, etc.) do not overlap with inventory
# SKUs (PCB-, PSU-, SNR-, etc.) in this dataset. We use the 3-letter prefix to
# infer a category so lead time + display stay reasonable for non-matching items.
SKU_PREFIX_TO_CATEGORY = {
    "PCB": "Circuit Boards",
    "PSU": "Power Supplies",
    "SNR": "Sensors",
    "CTL": "Controllers",
    "ACT": "Actuators",
    "MTR": "Actuators",       # Motors behave like actuators for lead-time purposes
    "VLV": "Actuators",
    "WDG": "Components",
    "BRG": "Components",
    "GSK": "Components",
    "FLT": "Components",
    "SPR": "Components",
    "LED": "Power Supplies",
    "ULS": "Sensors",
}

def infer_category(sku: str) -> str:
    """Best-effort category guess from a SKU like 'WDG-001'."""
    prefix = sku.split("-", 1)[0] if "-" in sku else sku[:3]
    return SKU_PREFIX_TO_CATEGORY.get(prefix.upper(), "Components")

def estimate_unit_cost(sku: str, item_name: str) -> float:
    """
    Return a unit cost for a forecast item.

    First tries an exact SKU match against inventory (real cost). When the
    forecast item is not stocked, falls back to a deterministic synthetic price
    derived from the SKU string so the same item always quotes the same price
    across UI refreshes — important for a budget-driven recommender.
    """
    match = next((i for i in inventory_items if i["sku"] == sku), None)
    if match:
        return float(match["unit_cost"])

    # Deterministic synthetic price in the $20–$220 range, seeded by SKU only
    # (so re-running the recommender with the same budget yields the same plan).
    seed = sum(ord(c) for c in sku)
    return round(20 + (seed % 200) + (seed % 17) * 0.13, 2)

def lead_time_for_category(category: str) -> int:
    return LEAD_TIMES_BY_CATEGORY.get(category, DEFAULT_LEAD_TIME_DAYS)

# API endpoints
@app.get("/")
def root():
    return {"message": "Factory Inventory Management System API", "version": "1.0.0"}

@app.get("/api/inventory", response_model=List[InventoryItem])
def get_inventory(
    warehouse: Optional[str] = None,
    category: Optional[str] = None
):
    """Get all inventory items with optional filtering"""
    return apply_filters(inventory_items, warehouse, category)

@app.get("/api/inventory/{item_id}", response_model=InventoryItem)
def get_inventory_item(item_id: str):
    """Get a specific inventory item"""
    item = next((item for item in inventory_items if item["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

@app.get("/api/orders", response_model=List[Order])
def get_orders(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get all orders with optional filtering"""
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)
    return filtered_orders

@app.get("/api/orders/{order_id}", response_model=Order)
def get_order(order_id: str):
    """Get a specific order"""
    order = next((order for order in orders if order["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@app.get("/api/demand", response_model=List[DemandForecast])
def get_demand_forecasts():
    """Get demand forecasts"""
    return demand_forecasts

@app.get("/api/backlog", response_model=List[BacklogItem])
def get_backlog():
    """Get backlog items with purchase order status"""
    # Add has_purchase_order flag to each backlog item
    result = []
    for item in backlog_items:
        item_dict = dict(item)
        # Check if this backlog item has a purchase order
        has_po = any(po["backlog_item_id"] == item["id"] for po in purchase_orders)
        item_dict["has_purchase_order"] = has_po
        result.append(item_dict)
    return result

@app.get("/api/dashboard/summary")
def get_dashboard_summary(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get summary statistics for dashboard with optional filtering"""
    # Filter inventory
    filtered_inventory = apply_filters(inventory_items, warehouse, category)

    # Filter orders
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)

    total_inventory_value = sum(item["quantity_on_hand"] * item["unit_cost"] for item in filtered_inventory)
    low_stock_items = len([item for item in filtered_inventory if item["quantity_on_hand"] <= item["reorder_point"]])
    pending_orders = len([order for order in filtered_orders if order["status"] in ["Processing", "Backordered"]])
    total_backlog_items = len(backlog_items)

    return {
        "total_inventory_value": round(total_inventory_value, 2),
        "low_stock_items": low_stock_items,
        "pending_orders": pending_orders,
        "total_backlog_items": total_backlog_items,
        "total_orders_value": sum(order["total_value"] for order in filtered_orders)
    }

@app.get("/api/spending/summary")
def get_spending_summary():
    """Get spending summary statistics"""
    return spending_summary

@app.get("/api/spending/monthly")
def get_monthly_spending():
    """Get monthly spending breakdown"""
    return monthly_spending

@app.get("/api/spending/categories")
def get_category_spending():
    """Get spending by category"""
    return category_spending

@app.get("/api/spending/transactions")
def get_recent_transactions():
    """Get recent transactions"""
    return recent_transactions

class RestockOrderItem(BaseModel):
    sku: str
    name: str
    quantity: int
    unit_price: float

class CreateOrderRequest(BaseModel):
    """Payload for POST /api/orders. Restocking submits with status='Submitted'."""
    items: List[RestockOrderItem]
    customer: Optional[str] = "Internal Restock"
    status: Optional[str] = "Submitted"
    warehouse: Optional[str] = None
    category: Optional[str] = None
    notes: Optional[str] = None

@app.get("/api/restocking/recommendations")
def get_restocking_recommendations(budget: float = 10000.0):
    """
    Greedy-by-urgency recommendation against the demand forecast.

    Algorithm:
      1. urgency_gap = max(0, forecasted_demand - current_demand)
         (We use current_demand as the on-hand proxy because forecast SKUs are
         not stocked in the demo inventory. For SKUs that ARE in inventory we
         could swap in quantity_on_hand; left as a TODO since the demo data
         doesn't overlap.)
      2. Sort all items by urgency_gap descending.
      3. Walk the list; for each item take as many units as the remaining
         budget can cover (capped at urgency_gap). Items with gap=0 are skipped.
      4. Return the plan plus rolled-up totals.
    """
    if budget is None or budget < 0:
        raise HTTPException(status_code=400, detail="budget must be non-negative")

    # Build candidates with urgency, cost, category, lead time.
    candidates = []
    for f in demand_forecasts:
        gap = max(0, f["forecasted_demand"] - f["current_demand"])
        if gap == 0:
            continue  # nothing to restock for this item
        unit_cost = estimate_unit_cost(f["item_sku"], f["item_name"])
        category = infer_category(f["item_sku"])
        candidates.append({
            "item_sku": f["item_sku"],
            "item_name": f["item_name"],
            "category": category,
            "trend": f["trend"],
            "urgency_gap": gap,
            "unit_cost": unit_cost,
            "lead_time_days": lead_time_for_category(category),
        })

    # Most-urgent-first; tie-broken by higher unit_cost so heavier items don't
    # get crowded out by many cheap small items at the tail of the budget.
    candidates.sort(key=lambda c: (c["urgency_gap"], c["unit_cost"]), reverse=True)

    remaining = float(budget)
    plan = []
    for c in candidates:
        if remaining < c["unit_cost"]:
            continue  # cannot afford even one unit
        max_affordable = int(remaining // c["unit_cost"])
        qty = min(c["urgency_gap"], max_affordable)
        if qty <= 0:
            continue
        line_total = round(qty * c["unit_cost"], 2)
        remaining = round(remaining - line_total, 2)
        plan.append({**c, "recommended_qty": qty, "line_total": line_total})

    total_cost = round(sum(p["line_total"] for p in plan), 2)
    return {
        "budget": float(budget),
        "total_cost": total_cost,
        "budget_remaining": round(float(budget) - total_cost, 2),
        "item_count": len(plan),
        "total_units": sum(p["recommended_qty"] for p in plan),
        # Lead time for the order = the longest item lead time (the order is
        # only fully delivered once the slowest item arrives).
        "max_lead_time_days": max((p["lead_time_days"] for p in plan), default=0),
        "items": plan,
    }

@app.post("/api/orders", response_model=Order, status_code=201)
def create_order(req: CreateOrderRequest):
    """
    Create a new order in-memory. Used by the Restocking flow to submit a
    finalized restocking plan; status defaults to 'Submitted' so the Orders
    tab can render it in its own section. Persists only until server restart
    (in-memory data store).
    """
    if not req.items:
        raise HTTPException(status_code=400, detail="order must contain at least one item")

    total_value = round(sum(it.quantity * it.unit_price for it in req.items), 2)

    # Pick a representative category for the order header. Submitted restock
    # orders typically span categories, but the existing Order shape only
    # carries one — use the category of the first item's SKU as the label.
    category = req.category or infer_category(req.items[0].sku)
    lead_time = max(lead_time_for_category(infer_category(it.sku)) for it in req.items)

    now = datetime.now()
    expected = now + timedelta(days=lead_time)

    # Generate the next order_number by counting existing orders. Sufficient
    # for a single-process demo; in production this would be a DB sequence.
    next_seq = len(orders) + 1
    new_order = {
        "id": str(next_seq),
        "order_number": f"ORD-{now.year}-RST-{next_seq:04d}",
        "customer": req.customer or "Internal Restock",
        "items": [it.model_dump() for it in req.items],
        "status": req.status or "Submitted",
        "warehouse": req.warehouse or "Central Distribution",
        "category": category,
        "order_date": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "expected_delivery": expected.strftime("%Y-%m-%dT%H:%M:%S"),
        "total_value": total_value,
        "actual_delivery": None,
    }
    orders.append(new_order)  # mutate in-memory store — lost on restart
    return new_order

@app.get("/api/reports/quarterly")
def get_quarterly_reports():
    """Get quarterly performance reports"""
    # Calculate quarterly statistics from orders
    quarters = {}

    for order in orders:
        order_date = order.get('order_date', '')
        # Determine quarter
        if '2025-01' in order_date or '2025-02' in order_date or '2025-03' in order_date:
            quarter = 'Q1-2025'
        elif '2025-04' in order_date or '2025-05' in order_date or '2025-06' in order_date:
            quarter = 'Q2-2025'
        elif '2025-07' in order_date or '2025-08' in order_date or '2025-09' in order_date:
            quarter = 'Q3-2025'
        elif '2025-10' in order_date or '2025-11' in order_date or '2025-12' in order_date:
            quarter = 'Q4-2025'
        else:
            continue

        if quarter not in quarters:
            quarters[quarter] = {
                'quarter': quarter,
                'total_orders': 0,
                'total_revenue': 0,
                'delivered_orders': 0,
                'avg_order_value': 0
            }

        quarters[quarter]['total_orders'] += 1
        quarters[quarter]['total_revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            quarters[quarter]['delivered_orders'] += 1

    # Calculate averages and fulfillment rate
    result = []
    for q, data in quarters.items():
        if data['total_orders'] > 0:
            data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
            data['fulfillment_rate'] = round((data['delivered_orders'] / data['total_orders']) * 100, 1)
        result.append(data)

    # Sort by quarter
    result.sort(key=lambda x: x['quarter'])
    return result

@app.get("/api/reports/monthly-trends")
def get_monthly_trends():
    """Get month-over-month trends"""
    months = {}

    for order in orders:
        order_date = order.get('order_date', '')
        if not order_date:
            continue

        # Extract month (format: YYYY-MM-DD)
        month = order_date[:7]  # Gets YYYY-MM

        if month not in months:
            months[month] = {
                'month': month,
                'order_count': 0,
                'revenue': 0,
                'delivered_count': 0
            }

        months[month]['order_count'] += 1
        months[month]['revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            months[month]['delivered_count'] += 1

    # Convert to list and sort
    result = list(months.values())
    result.sort(key=lambda x: x['month'])
    return result

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
