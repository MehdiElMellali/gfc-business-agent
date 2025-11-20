import os
from typing import Optional, Dict, Any, List

import pyodbc

try:
    import yaml  # type: ignore
except Exception:
    yaml = None  # YAML support optional; fallback to default connection


DEFAULT_CONNECTION_STRING = (
    "Driver={ODBC Driver 17 for SQL Server};Server=(LocalDb)\\MSSQLLocalDB;Database=GFCPOS;Trusted_Connection=yes;"
)


def _project_root() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, os.pardir))


def _load_model_config() -> Optional[Dict[str, Any]]:
    """Load model-config.yaml if present, else return None."""
    config_path = os.path.join(_project_root(), "model-config.yaml")
    if not os.path.exists(config_path):
        return None
    if yaml is None:
        # PyYAML not installed; cannot parse YAML
        return None
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)  # type: ignore
    except Exception:
        return None


def _connection_string_from_config(cfg: Dict[str, Any]) -> Optional[str]:
    try:
        sources = cfg.get("data_sources") or []
        for src in sources:
            if isinstance(src, dict) and src.get("type") in ("sqlserver", "mssql", "mssql+pyodbc"):
                cs = src.get("connection_string") or src.get("connectionString")
                if cs:
                    return str(cs)
        return None
    except Exception:
        return None


def _resolve_connection_string() -> str:
    # 1) Environment override
    env_cs = os.getenv("GFC_SQLSERVER_CONNECTION_STRING") or os.getenv("SQLSERVER_CONNECTION_STRING")
    if env_cs:
        return env_cs

    # 2) model-config.yaml
    cfg = _load_model_config()
    if cfg:
        cs = _connection_string_from_config(cfg)
        if cs:
            return cs

    # 3) Default
    return DEFAULT_CONNECTION_STRING


CONNECTION_STRING = _resolve_connection_string()


def get_connection():
    conn = pyodbc.connect(CONNECTION_STRING)
    return conn


def get_config_tables() -> List[str]:
    """Return list of configured tables from model-config.yaml if available."""
    cfg = _load_model_config()
    if not cfg:
        return []
    try:
        sources = cfg.get("data_sources") or []
        for src in sources:
            if isinstance(src, dict) and src.get("type") in ("sqlserver", "mssql", "mssql+pyodbc"):
                tables = src.get("tables") or []
                return [str(t) for t in tables if isinstance(t, (str, int))]
        return []
    except Exception:
        return []
