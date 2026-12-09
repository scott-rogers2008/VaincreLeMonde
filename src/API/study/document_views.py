# src/API/study/document_views.py
import os
import re
import json
import logging

from django.http import FileResponse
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
    ensure_study_schema_extensions
)
from agentic.language_tutor.tools.file_management import _get_unified_references_path, read_markdown_content
from agentic.language_tutor.tools.linguistic import loader_with_result_handle
from agentic.core.moe_orchestrator import MoEOrchestrator

logger = logging.getLogger(__name__)


@method_decorator(csrf_exempt, name='dispatch')
class FetchStudyDocumentView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        ensure_study_schema_extensions()
        work_id = request.query_params.get('work_id')
        disk_path = request.query_params.get('path')

        # Lazy hydration when selecting an unindexed local .md file
        if not work_id and disk_path:
            norm_disk_path = os.path.normpath(disk_path)
            base_refs = os.path.normpath(_get_unified_references_path())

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

            # Check for matching sibling audio file in references/audio/<lang>/
            base_stem, _ = os.path.splitext(os.path.basename(norm_disk_path))
            candidate_audio = None
            for ext in ('.mp3', '.m4a', '.wav', '.ogg'):
                p = os.path.join(base_refs, "audio", folder_lang.lower(), base_stem + ext)
                if os.path.exists(p):
                    candidate_audio = p
                    break

            raw_text = read_markdown_content(norm_disk_path)

            # Check for matching sibling audio file in references/audio/<lang>/
            base_stem, _ = os.path.splitext(os.path.basename(norm_disk_path))
            candidate_audio = None
            for ext in ('.mp3', '.m4a', '.wav', '.ogg'):
                p = os.path.join(base_refs, "audio", folder_lang.lower(), base_stem + ext)
                if os.path.exists(p):
                    candidate_audio = p
                    break

            # If no local audio file yet, check embedded <!-- source_url: ... --> and fetch it
            if not candidate_audio:
                url_match = re.search(r'<!--\s*source_url:\s*\{?(https?://[^\s}>]+)\}?\s*-->', raw_text)
                if url_match:
                    embedded_url = url_match.group(1).strip()
                    try:
                        from agentic.language_tutor.tools.scraping import (
                            get_raw_html,
                            extract_audio_url,
                            download_audio_asset
                        )
                        html_doc = get_raw_html(embedded_url)
                        found_mp3 = extract_audio_url(html_doc, embedded_url)
                        if found_mp3:
                            candidate_audio = download_audio_asset(
                                found_mp3,
                                os.path.basename(norm_disk_path),
                                f"audio/{folder_lang.lower()}"
                            )
                    except Exception as audio_fetch_err:
                        logger.warning(f"Embedded source_url audio sync skipped: {audio_fetch_err}")

            work_id = loader_with_result_handle(
                document_text=raw_text,
                lang_id=target_lang_id,
                title=display_title,
                path=norm_disk_path,
                audio_path=candidate_audio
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
                query = sa_text("SELECT title, local_path, audio_path FROM literary_works WHERE id = :work")
                result = conn.execute(query, {"work": int(work_id)}).fetchone()

            if not result:
                return Response(
                    {"error": f"No active discourse library match found for Work ID: {work_id}"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            resolved_title, registered_disk_path, audio_path = result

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
                    "SELECT id, full_text, sentence_order, paragraph_index, chunk_index, "
                    "time_start, time_end, word_timings "
                    "FROM sentences WHERE work_id = :work ORDER BY sentence_order ASC, id ASC"
                )
                sentence_rows = conn.execute(sentence_query, {"work": int(work_id)}).fetchall()

                ann_query = sa_text(
                    "SELECT id, block_type, label, selected_text, COALESCE(note_body, ''), "
                    "start_sentence_order, end_sentence_order, time_start, time_end "
                    "FROM study_annotations WHERE work_id = :work ORDER BY id ASC"
                )
                ann_rows = conn.execute(ann_query, {"work": int(work_id)}).fetchall()

            sentence_payload = []
            for row in sentence_rows:
                s_id, f_text, s_ord, p_idx, c_idx, t_start, t_end, w_timings = row
                if isinstance(w_timings, str):
                    try:
                        w_timings = json.loads(w_timings)
                    except Exception:
                        w_timings = []
                sentence_payload.append({
                    "id": s_id,
                    "text": f_text,
                    "sentenceOrder": s_ord,
                    "paragraphIndex": p_idx or 0,
                    "chunkIndex": c_idx or 0,
                    "timeStart": t_start,
                    "timeEnd": t_end,
                    "wordTimings": w_timings or [],
                    "isCoreLovePrinciple": False
                })

            annotations_payload = []
            for r in ann_rows:
                a_id, b_type, lbl, sel_txt, n_body, s_ord, e_ord, t_start, t_end = r
                annotations_payload.append({
                    "id": a_id,
                    "blockType": b_type,
                    "label": lbl,
                    "selectedText": sel_txt,
                    "noteBody": n_body,
                    "startSentenceOrder": s_ord,
                    "endSentenceOrder": e_ord,
                    "timeStart": t_start,
                    "timeEnd": t_end
                })

            has_audio = bool(audio_path and os.path.exists(audio_path))
            audio_url = f"/study/audio/?work_id={int(work_id)}" if has_audio else None

            return Response({
                "status": "success",
                "work_id": int(work_id),
                "title": resolved_title,
                "path": registered_disk_path,
                "has_audio": has_audio,
                "audio_url": audio_url,
                "content": document_content,
                "data": sentence_payload,
                "annotations": annotations_payload
            }, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f"Failed to dynamically fetch study assets: {str(e)}", exc_info=True)
            return Response(
                {"error": f"Internal database retrieval error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def delete(self, request, *args, **kwargs):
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
class StudyAudioStreamView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        import mimetypes
        work_id = request.query_params.get('work_id')
        if not work_id:
            return Response({"error": "Missing work_id"}, status=status.HTTP_400_BAD_REQUEST)

        with engine.connect() as conn:
            row = conn.execute(
                sa_text("SELECT audio_path FROM literary_works WHERE id = :wid"),
                {"wid": int(work_id)}
            ).fetchone()

        resolved_audio = row[0] if row else None
        if not resolved_audio or not os.path.exists(resolved_audio):
            return Response({"error": "Audio file not found for work"}, status=status.HTTP_404_NOT_FOUND)

        content_type, _ = mimetypes.guess_type(resolved_audio)
        response = FileResponse(open(resolved_audio, 'rb'), content_type=content_type or 'audio/mpeg')
        response['Accept-Ranges'] = 'bytes'
        return response

    def post(self, request, *args, **kwargs):
        """Fetches and forced-aligns audio for an existing work using its stored source_url or a provided URL."""
        from agentic.language_tutor.tools.scraping import get_raw_html, extract_audio_url, download_audio_asset
        from agentic.language_tutor.tools.audio_sync import align_audio_with_chunks, map_alignments_to_sentences
        from agentic.language_tutor.tools.chunker import SemanticChunker

        work_id = int(request.data.get('work_id'))
        supplied_url = str(request.data.get('audio_url', '')).strip()

        with engine.connect() as conn:
            work_row = conn.execute(
                sa_text("SELECT title, local_path, source_url, language_id FROM literary_works WHERE id = :wid"),
                {"wid": work_id}
            ).fetchone()

        if not work_row:
            return Response({"error": "Work not found"}, status=status.HTTP_404_NOT_FOUND)

        title, local_path, stored_source_url, lang_id = work_row
        lookup_url = supplied_url or stored_source_url

        if not lookup_url:
            return Response(
                {"error": "No source_url stored for this work. Paste the talk URL or direct .mp3 URL."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if os.path.exists(lookup_url):
            saved_audio_path = os.path.abspath(lookup_url)
        else:
            if re.search(r'\.(mp3|m4a|wav|ogg)(\?.*)?$', lookup_url, re.IGNORECASE):
                direct_audio_url = lookup_url
            else:
                html_content = get_raw_html(lookup_url)
                direct_audio_url = extract_audio_url(html_content, lookup_url)
                if not direct_audio_url:
                    return Response(
                        {"error": "Could not find an audio link on that page. Paste a direct .mp3 URL."},
                        status=status.HTTP_404_NOT_FOUND
                    )

            lang_folder = os.path.basename(os.path.dirname(local_path)).lower() if local_path else "english"
            md_filename = os.path.basename(local_path) if local_path else f"work_{work_id}.md"
            saved_audio_path = download_audio_asset(direct_audio_url, md_filename, f"audio/{lang_folder}")

        # Re-align existing sentences in PostgreSQL without losing annotations
        raw_text = read_markdown_content(local_path)
        clean_doc_text = re.sub(r'<!--\s*source_url:.*?-->\s*', '', raw_text).strip()
        chunks = SemanticChunker().chunk_text(text=clean_doc_text)
        alignment_data = align_audio_with_chunks(saved_audio_path, chunks)

        with engine.connect() as conn:
            sent_rows = conn.execute(
                sa_text("SELECT id, full_text FROM sentences WHERE work_id = :wid ORDER BY sentence_order ASC, id ASC"),
                {"wid": work_id}
            ).fetchall()

        records = [{"id": r[0], "text": r[1]} for r in sent_rows]
        aligned_records = map_alignments_to_sentences(records, alignment_data)

        with engine.begin() as conn:
            conn.execute(
                sa_text("UPDATE literary_works SET audio_path = :apath, source_url = COALESCE(NULLIF(:surl, ''), source_url) WHERE id = :wid"),
                {"apath": saved_audio_path, "surl": supplied_url, "wid": work_id}
            )
            for rec in aligned_records:
                if rec.get("time_start") is not None:
                    conn.execute(
                        sa_text(
                            "UPDATE sentences SET time_start = :ts, time_end = :te, word_timings = CAST(:wt AS jsonb) WHERE id = :sid"
                        ),
                        {
                            "ts": rec["time_start"],
                            "te": rec["time_end"],
                            "wt": json.dumps(rec.get("word_timings", [])),
                            "sid": rec["id"]
                        }
                    )

        return Response({"status": "success", "has_audio": True, "audio_url": f"/study/audio/?work_id={work_id}"})


@method_decorator(csrf_exempt, name='dispatch')
class StudyAnnotationView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        ensure_study_schema_extensions()
        payload = request.data
        wid = int(payload.get("work_id"))
        btype = str(payload.get("block_type", "NOTE")).upper()
        lbl = str(payload.get("label", "")).strip()
        txt = str(payload.get("selected_text", "")).strip()
        n_body = str(payload.get("note_body", "")).strip()
        s_ord = payload.get("start_sentence_order")
        e_ord = payload.get("end_sentence_order")
        t0 = payload.get("time_start")
        t1 = payload.get("time_end")

        if not txt and not n_body:
            return Response({"error": "Either selected_text or note_body is required"}, status=status.HTTP_400_BAD_REQUEST)

        if (t0 is None or t1 is None) and s_ord is not None:
            end_val = e_ord if e_ord is not None else s_ord
            with engine.connect() as conn:
                bounds = conn.execute(
                    sa_text(
                        "SELECT MIN(time_start), MAX(time_end) FROM sentences "
                        "WHERE work_id = :wid AND sentence_order BETWEEN :s_ord AND :e_ord"
                    ),
                    {"wid": wid, "s_ord": int(s_ord), "e_ord": int(end_val)}
                ).fetchone()
                if bounds:
                    min_s, max_e = bounds
                    if t0 is None:
                        t0 = min_s
                    if t1 is None:
                        t1 = max_e

        with engine.begin() as conn:
            sql = sa_text(
                "INSERT INTO study_annotations "
                "(work_id, block_type, label, selected_text, note_body, start_sentence_order, end_sentence_order, time_start, time_end) "
                "VALUES (:wid, :btype, :lbl, :txt, :nbody, :s_ord, :e_ord, :t0, :t1) RETURNING id"
            )
            new_id = conn.execute(
                sql,
                {
                    "wid": wid,
                    "btype": btype,
                    "lbl": lbl,
                    "txt": txt,
                    "nbody": n_body,
                    "s_ord": s_ord,
                    "e_ord": e_ord,
                    "t0": t0,
                    "t1": t1
                }
            ).scalar()

        return Response({
            "status": "success",
            "annotation": {
                "id": new_id,
                "blockType": btype,
                "label": lbl,
                "selectedText": txt,
                "noteBody": n_body,
                "startSentenceOrder": s_ord,
                "endSentenceOrder": e_ord,
                "timeStart": t0,
                "timeEnd": t1
            }
        }, status=status.HTTP_201_CREATED)

    def put(self, request, *args, **kwargs):
        ensure_study_schema_extensions()
        payload = request.data
        ann_id = int(payload.get("id"))
        btype = str(payload.get("block_type", "NOTE")).upper()
        lbl = str(payload.get("label", "")).strip()
        txt = str(payload.get("selected_text", "")).strip()
        n_body = str(payload.get("note_body", "")).strip()

        with engine.begin() as conn:
            conn.execute(
                sa_text(
                    "UPDATE study_annotations "
                    "SET block_type = :btype, label = :lbl, selected_text = :txt, note_body = :nbody "
                    "WHERE id = :id"
                ),
                {"id": ann_id, "btype": btype, "lbl": lbl, "txt": txt, "nbody": n_body}
            )
        return Response({"status": "success"}, status=status.HTTP_200_OK)

    def delete(self, request, *args, **kwargs):
        ann_id = request.query_params.get('id')
        if not ann_id:
            return Response({"error": "Missing annotation id"}, status=status.HTTP_400_BAD_REQUEST)
        with engine.begin() as conn:
            conn.execute(sa_text("DELETE FROM study_annotations WHERE id = :id"), {"id": int(ann_id)})
        return Response({"status": "success"}, status=status.HTTP_200_OK)


@method_decorator(csrf_exempt, name='dispatch')
class CurriculumExplorerListView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        base_refs = _get_unified_references_path()
        stories_root = os.path.normpath(os.path.join(base_refs, "stories"))

        if not os.path.exists(stories_root):
            return Response({"status": "success", "tree": []})

        db_works = {}
        try:
            with engine.connect() as conn:
                rows = conn.execute(sa_text("SELECT id, title, local_path FROM literary_works")).fetchall()
                for r in rows:
                    w_id, w_title, w_path = r
                    if w_path:
                        db_works[os.path.normcase(os.path.normpath(w_path))] = {"id": w_id, "title": w_title}
        except Exception as e:
            logger.warning(f"Explorer DB lookup skipped: {e}")

        explorer_tree = []
        for lang_dir in sorted(os.listdir(stories_root)):
            full_lang_path = os.path.join(stories_root, lang_dir)
            if not os.path.isdir(full_lang_path):
                continue

            category_node = {"category": lang_dir.title(), "files": []}
            for f in sorted(os.listdir(full_lang_path)):
                if f.endswith('.md'):
                    full_disk_path = os.path.normpath(os.path.join(full_lang_path, f))
                    db_match = db_works.get(os.path.normcase(full_disk_path), {})
                    category_node["files"].append({
                        "filename": f,
                        "work_id": db_match.get("id", None),
                        "displayTitle": db_match.get("title", f.replace('_', ' ').replace('.md', '').title()),
                        "absolutePath": full_disk_path,
                    })

            if category_node["files"]:
                explorer_tree.append(category_node)

        return Response({"status": "success", "tree": explorer_tree}, status=status.HTTP_200_OK)

