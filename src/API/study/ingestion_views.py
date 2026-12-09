# src/API/study/ingestion_views.py
import os
import re
import logging
from urllib.parse import urlparse

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework import status

from agentic.language_tutor.tools.database_tools import get_language_id
from agentic.language_tutor.tools.linguistic import loader_with_result_handle
from agentic.language_tutor.tools.scraping import (
    get_raw_html,
    process_and_save_document,
    extract_audio_url,
    download_audio_asset
)
from agentic.core.moe_orchestrator import MoEOrchestrator

logger = logging.getLogger(__name__)


@method_decorator(csrf_exempt, name='dispatch')
class ContentIngestionView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        raw_url = request.data.get('url', '')
        explicit_audio_url = request.data.get('audio_url', '').strip()
        language = request.data.get('language', 'English').strip().title()
        custom_filename = request.data.get('filename', '').strip()

        if isinstance(raw_url, list) and len(raw_url) > 0:
            target_base_url = str(raw_url[0]).strip()
        else:
            target_base_url = str(raw_url).strip()

        target_base_url = target_base_url.replace('[', '').replace(']', '')
        target_base_url = target_base_url.replace("'", "").replace('"', "")
        target_base_url = target_base_url.split('?')[0].rstrip(',/ ')

        db_lang_info = get_language_id(language)
        if "No matching language" in db_lang_info:
            fallback_codes = {"English": "en", "Spanish": "es", "French": "fr", "German": "de", "Korean": "ko"}
            if language in fallback_codes:
                db_lang_info = get_language_id(fallback_codes[language])

        if "No matching language" in db_lang_info:
            return Response(
                {"error": f"Language profile parameters '{language}' not configured in SQL lookup tables."},
                status=status.HTTP_400_BAD_REQUEST
            )

        lang_id_defaults = {"English": 1, "Spanish": 2, "French": 3, "German": 4, "Korean": 5}
        target_lang_id = lang_id_defaults.get(language, 1)

        if custom_filename:
            sanitized_name = re.sub(r'[^a-zA-Z0-9_.-]', '', custom_filename.replace(' ', '_'))
            if not sanitized_name.lower().endswith('.md'):
                sanitized_name += '.md'
            dynamic_filename = sanitized_name
        else:
            try:
                parsed_url = urlparse(target_base_url)
                path_segments = [seg for seg in parsed_url.path.split('/') if seg]
                if len(path_segments) >= 3:
                    url_slug = "_".join(path_segments[-3:])
                elif path_segments:
                    url_slug = "_".join(path_segments)
                else:
                    url_slug = "downloaded_discourse"
                url_slug = re.sub(r'[^a-zA-Z0-9_-]', '', url_slug)
                dynamic_filename = f"{url_slug}.md"
            except Exception:
                dynamic_filename = "fallback_conference_study.md"

        dynamic_category_path = f"stories/{language.lower()}"
        audio_category_path = f"audio/{language.lower()}"
        sanitized_target_url = target_base_url

        try:
            logger.info(f"Dispatching dynamic web asset target: {sanitized_target_url}")
            html_content = get_raw_html(sanitized_target_url)

            processed = process_and_save_document(html_content, dynamic_filename, dynamic_category_path)
            document_raw_text = processed["clean_text"]
            resolved_path = processed["file_path"]

            # Discover and download companion audio file if present
            saved_audio_path = None
            discovered_audio_url = explicit_audio_url or extract_audio_url(html_content, sanitized_target_url)
            if discovered_audio_url:
                try:
                    if os.path.exists(discovered_audio_url):
                        saved_audio_path = os.path.abspath(discovered_audio_url)
                    else:
                        saved_audio_path = download_audio_asset(
                            discovered_audio_url, dynamic_filename, audio_category_path
                        )
                    logger.info(f"Companion audio synced at: {saved_audio_path}")
                except Exception as audio_err:
                    logger.warning(f"Audio download/sync skipped: {audio_err}")

            display_title = dynamic_filename.replace('_', ' ').replace('.md', '').title()

            work_id = loader_with_result_handle(
                document_text=document_raw_text,
                lang_id=target_lang_id,
                title=display_title,
                path=resolved_path,
                source_url=sanitized_target_url,
                audio_path=saved_audio_path
            )

            orchestrator = MoEOrchestrator()
            loaded_suggestions_count = orchestrator.generate_and_cache_suggested_quiz(work_id)

            return Response({
                "status": "success",
                "message": f"Successfully completed dynamic text & audio extraction for {language}",
                "work_id": work_id,
                "title": display_title,
                "has_audio": bool(saved_audio_path),
                "audio_path": saved_audio_path,
                "ai_suggestions_loaded": loaded_suggestions_count,
                "processed_url": sanitized_target_url,
                "saved_path": resolved_path
            }, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f"Mesh execution engine process exception: {str(e)}", exc_info=True)
            return Response({"error": f"Internal pipeline framework exception: {str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
