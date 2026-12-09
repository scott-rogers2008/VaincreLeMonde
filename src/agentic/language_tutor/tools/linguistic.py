# src/agentic/language_tutor/tools/linguistic.py
import re
import spacy
from sqlalchemy import text
from .chunker import SemanticChunker
from .database_tools import db_content_loader, ensure_study_schema_extensions
from .database_manager import engine
from .library_tools import register_work
from .audio_sync import align_audio_with_chunks, map_alignments_to_sentences

_SPACY_MODEL_CACHE = {}


def _get_spacy_pipeline(lang_id: int):
    """Loads and caches the configured spaCy pipeline for a language ID."""
    with engine.connect() as conn:
        query = text("SELECT spacy_model FROM language WHERE id = :lang")
        model_name = conn.execute(query, {"lang": lang_id}).scalar()

    if not model_name:
        model_name = "en_core_web_sm"

    if model_name not in _SPACY_MODEL_CACHE:
        nlp = spacy.load(model_name)
        if "parser" not in nlp.pipe_names and "senter" not in nlp.pipe_names and "sentencizer" not in nlp.pipe_names:
            nlp.add_pipe("sentencizer")
        _SPACY_MODEL_CACHE[model_name] = nlp

    return _SPACY_MODEL_CACHE[model_name]


def sentence_splitter(text_block: str, lang_id: int) -> list[str]:
    """Splits a text block into clean sentences while keeping Markdown headings atomic."""
    lines = text_block.splitlines()
    results = []
    prose_buffer = []

    def _flush_prose():
        if not prose_buffer:
            return
        combined = " ".join(prose_buffer).strip()
        prose_buffer.clear()
        if not combined:
            return
        nlp = _get_spacy_pipeline(lang_id)
        doc = nlp(combined)
        for sent in doc.sents:
            cleaned = sent.text.strip()
            if cleaned:
                results.append(cleaned)

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            _flush_prose()
            continue
        if stripped.startswith("<!--") and stripped.endswith("-->"):
            continue
        if re.match(r'^#{1,6}\s+', stripped):
            _flush_prose()
            results.append(stripped)
        else:
            prose_buffer.append(stripped)

    _flush_prose()
    return results


def loader(document_text: str, lang_id: int, work_id: int) -> list:
    """Divides a document into a sequence of sentences and stores them in monotonic order."""
    chnkr = SemanticChunker()
    chunks = chnkr.chunk_text(text=document_text)
    all_sentences = []
    cumulative_order = 0

    for chunk in chunks:
        sentences = sentence_splitter(chunk, lang_id)
        if sentences:
            db_content_loader(sentences, lang_id, work_id, start_order=cumulative_order)
            cumulative_order += len(sentences)
            all_sentences.extend(sentences)
    return all_sentences


def loader_with_result_handle(
    document_text: str,
    lang_id: int,
    title: str,
    path: str,
    source_url: str = "",
    audio_path: str | None = None
) -> int:
    """
    Registers a literary work as DISCOURSE, splits on headings and paragraph breaks FIRST
    so chunks never slice mid-sentence or mid-paragraph, and syncs audio timestamps.
    """
    ensure_study_schema_extensions()

    if not source_url:
        url_match = re.search(r'<!--\s*source_url:\s*\{?(https?://[^\s}>]+)\}?\s*-->', document_text)
        if url_match:
            source_url = url_match.group(1).strip()

    clean_doc_text = re.sub(r'<!--\s*source_url:.*?-->\s*', '', document_text).strip()

    reg_msg = register_work(
        title=title,
        lang_id=lang_id,
        work_type="DISCOURSE",
        source_url=source_url,
        path=path
    )
    id_match = re.search(r'ID:\s*(\d+)', reg_msg)
    if not id_match:
        raise RuntimeError(f"Failed to allocate work_id: {reg_msg}")
    work_id = int(id_match.group(1))

    if audio_path:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE literary_works SET audio_path = :apath WHERE id = :wid"),
                {"apath": audio_path, "wid": work_id}
            )

    # Isolate every Markdown heading onto its own paragraph block, then split on blank lines
    normalized_md = re.sub(r'(?m)^(#{1,6}\s+.+)$', r'\n\n\1\n\n', clean_doc_text)
    raw_blocks = [b.strip() for b in re.split(r'\n\s*\n', normalized_md) if b.strip()]

    structured_records = []
    chunk_texts = []
    current_chunk_paras = []
    current_char_count = 0
    chunk_idx = 0

    for para_idx, block_text in enumerate(raw_blocks):
        is_heading = bool(re.match(r'^#{1,6}\s+', block_text))

        # Start a new chunk on section headers (##) or when ~1200 chars is reached,
        # but NEVER break inside a paragraph or leave a heading orphaned at the end of a chunk
        if current_chunk_paras and not is_heading and (current_char_count + len(block_text) > 1200):
            # Ensure we don't leave a trailing heading at the bottom of the previous chunk
            trailing_headings = []
            while current_chunk_paras and re.match(r'^#{1,6}\s+', current_chunk_paras[-1]):
                trailing_headings.insert(0, current_chunk_paras.pop())

            if current_chunk_paras:
                chunk_texts.append("\n\n".join(current_chunk_paras))
                chunk_idx += 1

            current_chunk_paras = trailing_headings
            current_char_count = sum(len(p) for p in current_chunk_paras)

        current_chunk_paras.append(block_text)
        current_char_count += len(block_text)

        sents = sentence_splitter(block_text, lang_id)
        for s_text in sents:
            structured_records.append({
                "text": s_text,
                "paragraph_index": para_idx,
                "chunk_index": chunk_idx,
                "time_start": None,
                "time_end": None,
                "word_timings": []
            })

    if current_chunk_paras:
        chunk_texts.append("\n\n".join(current_chunk_paras))

    if audio_path:
        from .audio_sync import load_sync_json
        loaded_from_json = load_sync_json(audio_path, structured_records)
        if loaded_from_json is not None:
            structured_records = loaded_from_json
        elif chunk_texts:
            alignment_data = align_audio_with_chunks(audio_path, chunk_texts)
            structured_records = map_alignments_to_sentences(structured_records, alignment_data, audio_path=audio_path)

    db_content_loader(
        sentences=structured_records,
        lang_id=lang_id,
        work_id=work_id,
        start_order=0
    )
    return work_id
