import os
import math
import json
from datetime import datetime, timedelta
from typing import List, Optional, Any, Dict

import requests
from fastapi import FastAPI, HTTPException, Body, Query
from pydantic import BaseModel, Field, validator

from backend.db import get_connection
import logging


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gfcbot")  # fallback to llama3 handled below

SYSTEM_SCOPE = (
    "You are GFC Bot for the GFC business application. Your scope is strictly: "
    "AppArticles, AppInventoryItem, AppSalesInvoices, AppSalesOrders, AppCompanies, "
    "AbpUsers, AbpTenants, and their workflows, fields, and APIs. Only answer within this scope. "
    "If out of scope, reply: 'I can only assist with the GFC business application. Please ask about "
    "articles, inventory, sales, invoices, orders, companies, or tenant/user management.' "
    "Always prefer calling available tools for database or API actions. Do not fabricate data."
)

# -----------------------------------------------------------------------------
# Pydantic models
# -----------------------------------------------------------------------------
class AgentRequest(BaseModel):
    message: str = Field(..., description="User message to the agent")


class InvoiceItem(BaseModel):
    article_id: str | int
    quantity: float
    unit_price: float


class CreateInvoiceRequest(BaseModel):
    customer_id: str | int
    items: List[InvoiceItem]
    notes: Optional[str] = None

    @validator("items")
    def check_items_not_empty(cls, v):
        if not v:
            raise ValueError("items must not be empty")
        return v


class UpdateStockRequest(BaseModel):
    item_id: str | int
    new_quantity: Optional[float] = Field(None, description="If provided, set absolute quantity")
    delta: Optional[float] = Field(None, description="If provided, add this delta to stock")

    @validator("new_quantity", always=False)
    def validate_new_quantity(cls, v):
        if v is not None and v < 0:
            raise ValueError("new_quantity must be >= 0")
        return v

    @validator("delta", always=False)
    def validate_delta(cls, v):
        return v


class SuggestReorderRequest(BaseModel):
    item_id: str | int
    days: int = Field(30, description="Number of past days to analyze sales")
    target_days: int = Field(14, description="Desired days of stock")
    threshold: int = Field(5, description="Low-stock threshold")


# -----------------------------------------------------------------------------
# FastAPI app
# -----------------------------------------------------------------------------
app = FastAPI(title="GFC Business Agent API", version="1.0")

# Basic logging setup
logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(message)s")
logger = logging.getLogger("gfc-agent")


# -----------------------------------------------------------------------------
# Helpers: DB access
# -----------------------------------------------------------------------------

def _dict_from_row(cursor, row) -> Dict[str, Any]:
    return {desc[0]: value for desc, value in zip(cursor.description, row)}


def db_fetchall(query: str, params: tuple = ()) -> List[Dict[str, Any]]:
    try:
        conn = get_connection()
        logger.info("DB connect OK for fetchall")
        cur = conn.cursor()
        cur.execute(query, params)
        rows = cur.fetchall()
        result = [_dict_from_row(cur, r) for r in rows]
        cur.close()
        conn.close()
        return result
    except Exception as e:
        logger.error(f"DB fetchall error: {e}")
        # Return empty and attach error for transparency
        return []


def db_fetchone(query: str, params: tuple = ()) -> Optional[Dict[str, Any]]:
    try:
        conn = get_connection()
        logger.info("DB connect OK for fetchone")
        cur = conn.cursor()
        cur.execute(query, params)
        row = cur.fetchone()
        result = _dict_from_row(cur, row) if row else None
        cur.close()
        conn.close()
        return result
    except Exception as e:
        logger.error(f"DB fetchone error: {e}")
        return None


def db_execute(query: str, params: tuple = ()) -> int:
    try:
        conn = get_connection()
        logger.info("DB connect OK for execute")
        cur = conn.cursor()
        cur.execute(query, params)
        affected = cur.rowcount
        conn.commit()
        cur.close()
        conn.close()
        return affected
    except Exception as e:
        logger.error(f"DB execute error: {e}")
        return 0


# -----------------------------------------------------------------------------
# Helpers: Ollama
# -----------------------------------------------------------------------------

def call_ollama(prompt: str, system: str = SYSTEM_SCOPE) -> str:
    """Call Ollama /api/generate with the configured model; fallback to llama3 if model missing."""
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "system": system,
        "stream": False,
    }
    try:
        r = requests.post(f"{OLLAMA_HOST}/api/generate", json=payload, timeout=60)
        if r.status_code == 404:
            # Fallback to llama3 if gfcbot not found
            payload["model"] = "llama3"
            r = requests.post(f"{OLLAMA_HOST}/api/generate", json=payload, timeout=60)
        r.raise_for_status()
        data = r.json()
        resp = data.get("response", "")
        logger.info(f"LLM({payload['model']}) response: {resp[:300]}...")
        return resp
    except Exception as e:
        logger.error(f"LLM error: {e}")
        return f"[Error contacting model: {e}]"


# -----------------------------------------------------------------------------
# Stock utilities
# -----------------------------------------------------------------------------

def get_current_stock(article_id: str | int) -> Optional[float]:
    # Try by ArticleId
    row = db_fetchone(
        "SELECT TOP 1 QuantityOnHand FROM AppInventoryItem WHERE ArticleId = ? ORDER BY Id DESC",
        (str(article_id),),
    )
    if row and "QuantityOnHand" in row:
        return float(row["QuantityOnHand"])
    # Try by InventoryItem Id
    row = db_fetchone(
        "SELECT TOP 1 QuantityOnHand FROM AppInventoryItem WHERE Id = ? ORDER BY Id DESC",
        (str(article_id),),
    )
    if row and "QuantityOnHand" in row:
        return float(row["QuantityOnHand"])
    return None


def get_sales_sum_last_days(article_id: str | int, days: int) -> float:
    # Try a typical schema: AppSalesInvoiceLines joined to AppSalesInvoices
    # If unavailable, this will return 0.
    row = db_fetchone(
        """
        SELECT SUM(CAST(l.Quantity AS FLOAT)) AS qty
        FROM AppSalesInvoiceLines l
        INNER JOIN AppSalesInvoices i ON i.Id = l.InvoiceId
        WHERE l.ArticleId = ? AND i.InvoiceDate >= DATEADD(day, -?, GETDATE())
        """,
        (str(article_id), int(days)),
    )
    if row and row.get("qty") is not None:
        return float(row["qty"])
    return 0.0


def suggest_reorder_quantity(article_id: str | int, days: int = 30, target_days: int = 14, threshold: int = 5) -> Dict[str, Any]:
    current = get_current_stock(article_id)
    sales_total = get_sales_sum_last_days(article_id, days)
    avg_daily = sales_total / days if days > 0 else 0.0
    target_stock = avg_daily * target_days

    if current is None:
        # No stock record found; suggest base on target stock or threshold
        reorder_qty = math.ceil(max(target_stock, threshold))
        return {
            "article_id": str(article_id),
            "current_stock": None,
            "avg_daily_sales": avg_daily,
            "target_stock": target_stock,
            "suggested_reorder_qty": reorder_qty,
            "note": "No current stock found; using target/threshold heuristic.",
        }

    deficit = target_stock - current
    suggested = math.ceil(deficit) if deficit > 0 else 0

    # If below threshold, at least raise to threshold
    if current < threshold:
        suggested = max(suggested, math.ceil(threshold - current))

    return {
        "article_id": str(article_id),
        "current_stock": current,
        "avg_daily_sales": avg_daily,
        "target_stock": target_stock,
        "suggested_reorder_qty": max(0, suggested),
    }


# -----------------------------------------------------------------------------
# Routes: Health
# -----------------------------------------------------------------------------
@app.get("/health")
def health():
    return {"status": "ok"}


# -----------------------------------------------------------------------------
# Routes: Stock Guardian
# -----------------------------------------------------------------------------
@app.get("/api/stock/low")
def low_stock(threshold: int = Query(5, ge=0)):
    logger.info(f"/api/stock/low threshold={threshold}")
    # Try common schema: Inventory joined to Articles
    rows = db_fetchall(
        """
        SELECT TOP 100 i.Id AS InventoryItemId, i.ArticleId, a.Name AS ArticleName, 
               CAST(i.QuantityOnHand AS FLOAT) AS QuantityOnHand
        FROM AppInventoryItem i
        LEFT JOIN AppArticles a ON a.Id = i.ArticleId
        WHERE i.QuantityOnHand < ?
        ORDER BY i.QuantityOnHand ASC
        """,
        (threshold,),
    )
    return {"threshold": threshold, "items": rows}


@app.post("/api/stock/suggest-reorder")
def api_suggest_reorder(payload: SuggestReorderRequest):
    result = suggest_reorder_quantity(
        article_id=payload.item_id,
        days=payload.days,
        target_days=payload.target_days,
        threshold=payload.threshold,
    )
    return result


@app.post("/api/stock/update")
def update_stock(payload: UpdateStockRequest):
    if payload.new_quantity is None and payload.delta is None:
        raise HTTPException(status_code=400, detail="Provide either new_quantity or delta")

    # Try update by ArticleId
    affected = 0
    if payload.new_quantity is not None:
        affected = db_execute(
            "UPDATE AppInventoryItem SET QuantityOnHand = ? WHERE ArticleId = ?",
            (float(payload.new_quantity), str(payload.item_id)),
        )
        if affected == 0:
            # Try by InventoryItem Id
            affected = db_execute(
                "UPDATE AppInventoryItem SET QuantityOnHand = ? WHERE Id = ?",
                (float(payload.new_quantity), str(payload.item_id)),
            )
    else:
        affected = db_execute(
            "UPDATE AppInventoryItem SET QuantityOnHand = QuantityOnHand + ? WHERE ArticleId = ?",
            (float(payload.delta), str(payload.item_id)),
        )
        if affected == 0:
            affected = db_execute(
                "UPDATE AppInventoryItem SET QuantityOnHand = QuantityOnHand + ? WHERE Id = ?",
                (float(payload.delta), str(payload.item_id)),
            )

    return {"updated": affected > 0, "rows_affected": affected}


# -----------------------------------------------------------------------------
# Routes: Invoice Helper
# -----------------------------------------------------------------------------
@app.post("/api/invoice/create")
def create_invoice(payload: CreateInvoiceRequest):
    # Minimal example creating a header + line items if schema exists; safe fallbacks otherwise
    try:
        conn = get_connection()
        cur = conn.cursor()

        # Insert invoice header
        cur.execute(
            """
            INSERT INTO AppSalesInvoices (CustomerId, InvoiceDate, TotalExclTax, TotalInclTax, Notes)
            VALUES (?, GETDATE(), 0, 0, ?);
            SELECT SCOPE_IDENTITY() AS InvoiceId;
            """,
            (str(payload.customer_id), payload.notes or ""),
        )
        row = cur.fetchone()
        invoice_id = int(row[0]) if row and row[0] is not None else None

        total_excl = 0.0
        for it in payload.items:
            line_total = float(it.quantity) * float(it.unit_price)
            total_excl += line_total
            # Insert line (if table exists)
            try:
                cur.execute(
                    """
                    INSERT INTO AppSalesInvoiceLines (InvoiceId, ArticleId, Quantity, UnitPrice, LineTotal)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (invoice_id, str(it.article_id), float(it.quantity), float(it.unit_price), line_total),
                )
            except Exception:
                # If lines table doesn't exist, continue without failing hard
                pass

        total_incl = total_excl  # Tax calc omitted; adjust as needed
        # Update totals if columns exist
        try:
            cur.execute(
                "UPDATE AppSalesInvoices SET TotalExclTax = ?, TotalInclTax = ? WHERE Id = ?",
                (total_excl, total_incl, invoice_id),
            )
        except Exception:
            pass

        conn.commit()
        cur.close()
        conn.close()
        return {"created": True, "invoice_id": invoice_id, "total_excl": total_excl, "total_incl": total_incl}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create invoice: {e}")


# -----------------------------------------------------------------------------
# Routes: Compatibility Advisor
# -----------------------------------------------------------------------------
@app.get("/api/catalog/compatibility")
def check_compatibility(item_a: str = Query(...), item_b: str = Query(...)):
    # Strategy 1: explicit compatibility table
    compat = db_fetchone(
        """
        SELECT TOP 1 1 AS Compatible
        FROM AppCompatibility c
        WHERE (c.ArticleIdA = ? AND c.ArticleIdB = ?) OR (c.ArticleIdA = ? AND c.ArticleIdB = ?)
        """,
        (item_a, item_b, item_b, item_a),
    )
    if compat and compat.get("Compatible"):
        return {"item_a": item_a, "item_b": item_b, "compatible": True, "method": "explicit"}

    # Strategy 2: heuristic by category if available
    a = db_fetchone("SELECT TOP 1 CategoryId FROM AppArticles WHERE Id = ?", (item_a,))
    b = db_fetchone("SELECT TOP 1 CategoryId FROM AppArticles WHERE Id = ?", (item_b,))
    if a and b and a.get("CategoryId") is not None and b.get("CategoryId") is not None:
        return {
            "item_a": item_a,
            "item_b": item_b,
            "compatible": a["CategoryId"] == b["CategoryId"],
            "method": "category",
        }

    return {"item_a": item_a, "item_b": item_b, "compatible": None, "method": "unknown"}


# -----------------------------------------------------------------------------
# Agent: All-in-One Business Assistant
# -----------------------------------------------------------------------------
@app.post("/api/agent")
def agent(req: AgentRequest):
    logger.info(f"/api/agent prompt: {req.message}")
    text = req.message.strip()
    lower = text.lower()

    # Lightweight intent routing to tools
    try:
        if "low stock" in lower or "stock below" in lower:
            threshold = 5
            for token in lower.split():
                if token.isdigit():
                    threshold = int(token)
                    break
            data = low_stock(threshold)
            return {"tool": "stock.low", "data": data}

        if "reorder" in lower and ("suggest" in lower or "how much" in lower or "qty" in lower):
            # Expect an article id in the message, e.g., "reorder item 123"
            article_id = None
            for tok in text.replace("#", " ").replace(":", " ").split():
                if tok.isdigit():
                    article_id = tok
                    break
            if not article_id:
                return {"error": "Provide an article/item id to suggest reorder quantity."}
            data = suggest_reorder_quantity(article_id)
            return {"tool": "stock.suggest_reorder", "data": data}

        if "update stock" in lower or "set stock" in lower:
            # Parse pattern: "update stock 123 to 10" or "update stock 123 +5"
            tokens = text.replace("to", " ").replace("+", " +").split()
            # Find first integer as item id
            item_id = None
            for t in tokens:
                if t.isdigit():
                    item_id = t
                    break
            if not item_id:
                return {"error": "Provide item id and a new quantity or delta."}
            delta = None
            newq = None
            if "+" in tokens:
                try:
                    idx = tokens.index("+")
                    delta = float(tokens[idx + 1])
                except Exception:
                    pass
            else:
                # last number might be new quantity
                nums = [float(t) for t in tokens if t.replace(".", "", 1).isdigit()]
                if len(nums) >= 2:
                    newq = nums[-1]
            result = update_stock(UpdateStockRequest(item_id=item_id, new_quantity=newq, delta=delta))
            return {"tool": "stock.update", "data": result}

        if "create invoice" in lower:
            # Expect basic pattern, otherwise hand off to model
            return {
                "hint": "POST /api/invoice/create with customer_id and items [{article_id, quantity, unit_price}]",
            }

        if "compatible" in lower or "compatibility" in lower:
            # parse two ids
            ids = [tok for tok in text.replace(",", " ").split() if tok.isdigit()]
            if len(ids) >= 2:
                data = check_compatibility(ids[0], ids[1])
                return {"tool": "catalog.compatibility", "data": data}

        # Otherwise, ask the model but keep scope strict
        resp = call_ollama(text, system=SYSTEM_SCOPE)
        return {"tool": None, "response": resp}
    except HTTPException as he:
        raise he
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# -----------------------------------------------------------------------------
# Run helper (for local dev):
# -----------------------------------------------------------------------------
# Run with: uvicorn main:app --reload
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
