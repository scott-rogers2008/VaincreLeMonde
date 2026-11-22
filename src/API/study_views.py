# src/API/study_views.py
"""
Backwards-compatible re-export barrel for modular study views.
"""
from .study.ingestion_views import ContentIngestionView
from .study.document_views import FetchStudyDocumentView, CurriculumExplorerListView
from .study.quiz_views import DynamicQuizEndpoint

__all__ = [
    "ContentIngestionView",
    "FetchStudyDocumentView",
    "CurriculumExplorerListView",
    "DynamicQuizEndpoint",
]
