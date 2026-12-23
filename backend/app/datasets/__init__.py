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
    DatasetTemplate,
    Dimension,
    EventDate,
    Metric,
    QualityCheckSpec,
    Relationship,
    VerifiedQuery,
    coverage_end,
    describe_coverage,
)

__all__ = [
    "TEMPLATES_DIR",
    "Coverage",
    "DatasetCatalog",
    "DatasetError",
    "DatasetTemplate",
    "Dimension",
    "EventDate",
    "Metric",
    "QualityCheckSpec",
    "Relationship",
    "UnknownDatasetError",
    "VerifiedQuery",
    "coverage_end",
    "describe_coverage",
    "load_template",
    "load_templates",
]
