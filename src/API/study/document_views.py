# src/API/study/document_views.py
import os
import logging

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework import status
from sqlalchemy import text as sa_text

from agentic.language_tutor.tools.database_manager import engine
from agentic.language_tutor.tools.database_tools import (
    delete_literary_work_cascade,
    clear_all_study_works,
)
from agentic.language_tutor.tools.linguistic import loader_with_result_handle
from agentic.language_tutor.tools.file_management import (
    _get_unified_references_path,
    read_markdown_content,
)
from agentic.core.moe_orchestrator import MoEOrchestrator

logger = logging.getLogger(__name__)


@method_decorator(csrf_exempt, name='dispatch')
class FetchStudyDocumentView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        """
        Fetches a study document by work_id, or lazily hydrates an unindexed .md
        file on disk when ?path=... is supplied.
        """
        work_id = request.query_params.get('work_id')
        disk_path = request.query_params.get('path')

        # Lazy hydration when selecting an unindexed local .md file
        if not work_id and disk_path:
            norm_disk_path = os.path.normpath(disk_path)
            base_refs = os.path.normpath(_get_unified_references_path())

            # Use normcase() so Windows 'D:\' vs 'd:\' drive letters match reliably
            if not os.path.normcase(norm_disk_path).startswith(os.path.normcase(base_refs)):
                return Response(
                    {"error": f"Path outside references directory: {norm_disk_path}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if not os.path.exists(norm_disk_path):
                return Response(
                    {"error": f"Markdown file not found on disk: {norm_disk_path}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            folder_lang = os.path.basename(os.path.dirname(norm_disk_path)).title()
            lang_id_defaults = {"English": 1, "Spanish": 2, "French": 3, "German": 4, "Korean": 5}
            target_lang_id = lang_id_defaults.get(folder_lang, 1)
            display_title = os.path.basename(norm_disk_path).replace('_', ' ').replace('.md', '').title()

            raw_text = read_markdown_content(norm_disk_path)
            work_id = loader_with_result_handle(
                document_text=raw_text,
                lang_id=target_lang_id,
                title=display_title,
                path=norm_disk_path,
            )

            try:
                orchestrator = MoEOrchestrator()
                orchestrator.generate_and_cache_suggested_quiz(work_id)
            except Exception as quiz_err:
                logger.warning(f"Auto-quiz generation skipped during hydration: {quiz_err}")

        if not work_id:
            return Response(
                {"error": "Missing critical query parameter: work_id or path"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            with engine.connect() as conn:
                query = sa_text("SELECT title, local_path FROM literary_works WHERE id = :work")
                result = conn.execute(query, {"work": int(work_id)}).fetchone()

            if not result:
                return Response(
                    {"error": f"No active discourse library match found for Work ID: {work_id}"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            resolved_title, registered_disk_path = result[0], result[1]

            if not registered_disk_path:
                base_refs = _get_unified_references_path()
                registered_disk_path = os.path.join(
                    base_refs, "stories", "english", resolved_title.replace(' ', '_').lower() + ".md"
                )

            if not os.path.exists(registered_disk_path):
                return Response(
                    {"error": f"Fetch study file missing on disk at: {registered_disk_path}"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            document_content = read_markdown_content(registered_disk_path)

            with engine.connect() as conn:
                sentence_query = sa_text(
                    "SELECT id, full_text FROM sentences WHERE work_id = :work ORDER BY sentence_order ASC, id ASC"
                )
                sentence_rows = conn.execute(sentence_query, {"work": int(work_id)}).fetchall()

            sentence_payload = [
                {"id": row[0], "text": row[1], "isCoreLovePrinciple": False}
                for row in sentence_rows
            ]

            return Response({
                "status": "success",
                "work_id": int(work_id),
                "title": resolved_title,
                "path": registered_disk_path,
                "content": document_content,
                "data": sentence_payload,
            }, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f"Failed to dynamically fetch study assets: {str(e)}", exc_info=True)
            return Response(
                {"error": f"Internal database retrieval error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def delete(self, request, *args, **kwargs):
        """Purges a single work_id (or all study works if reset_all=true) from PostgreSQL."""
        reset_all = request.query_params.get('reset_all', '').lower() == 'true'
        if reset_all:
            msg = clear_all_study_works()
            return Response({"status": "success", "message": msg}, status=status.HTTP_200_OK)

        work_id = request.query_params.get('work_id')
        if not work_id:
            return Response(
                {"error": "Provide either work_id or reset_all=true"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        msg = delete_literary_work_cascade(int(work_id))
        return Response({"status": "success", "message": msg}, status=status.HTTP_200_OK)


@method_decorator(csrf_exempt, name='dispatch')
class CurriculumExplorerListView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        """
        Recursively maps the curriculum directory layout on disk,
        joining filesystem presence with active database primary keys.
        """
        base_refs = _get_unified_references_path()
        stories_root = os.path.normpath(os.path.join(base_refs, "stories"))

        if not os.path.exists(stories_root):
            return Response({"status": "success", "tree": []})

        with engine.connect() as conn:
            db_query = sa_text("SELECT id, title, local_path, language_id FROM literary_works")
            db_records = conn.execute(db_query).fetchall()

        # Normalize paths with normcase so Windows drive-letter casing matches cleanly
        path_to_id_map = {
            os.path.normcase(os.path.normpath(row[2])): {"id": row[0], "title": row[1]}
            for row in db_records if row[2]
        }

        explorer_tree = []

        for root, dirs, files in os.walk(stories_root):
            category_name = os.path.basename(root)
            if category_name == "stories":
                continue

            category_node = {
                "folder": category_name.upper(),
                "files": [],
            }

            for f in files:
                if f.endswith('.md'):
                    full_disk_path = os.path.normpath(os.path.join(root, f))
                    db_match = path_to_id_map.get(os.path.normcase(full_disk_path), {})

                    category_node["files"].append({
                        "filename": f,
                        "work_id": db_match.get("id", None),
                        "displayTitle": db_match.get("title", f.replace('_', ' ').replace('.md', '').title()),
                        "absolutePath": full_disk_path,
                    })

            if category_node["files"]:
                explorer_tree.append(category_node)

        return Response({"status": "success", "tree": explorer_tree}, status=status.HTTP_200_OK)
