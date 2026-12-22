"""Datasets: the data a run can analyse, each with its template of business knowledge.

    from app.datasets import DatasetCatalog

    catalog = DatasetCatalog.from_settings(settings)
    template = catalog.get("restaurant")      # rules, metrics, dimensions, examples
    source = catalog.data_source("restaurant")  # the Data Source Layer for its schema

See model.py for what a template holds and catalog.py for how they are loaded.
"""

from .catalog import (
    TEMPLATES_DIR,
    DatasetCatalog,
    DatasetError,
    UnknownDatasetError,
    load_template,
    load_templates,
)
from .model import (
    Coverage,
    DashboardBreakdown,
    DashboardKpi,
    DashboardSpec,
    DashboardSql,
    DatasetTemplate,
    Dimension,
    Metric,
    QualityCheckSpec,
    Relationship,
    VerifiedQuery,
    describe_coverage,
)

__all__ = [
    "TEMPLATES_DIR",
    "Coverage",
    "DashboardBreakdown",
    "DashboardKpi",
    "DashboardSpec",
    "DashboardSql",
    "DatasetCatalog",
    "DatasetError",
    "DatasetTemplate",
    "Dimension",
    "Metric",
    "QualityCheckSpec",
    "Relationship",
    "UnknownDatasetError",
    "VerifiedQuery",
    "describe_coverage",
    "load_template",
    "load_templates",
]
