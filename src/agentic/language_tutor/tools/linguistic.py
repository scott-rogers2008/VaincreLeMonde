# src/agentic/language_tutor/tools/linguistic.py
import re
import spacy
from sqlalchemy import text
from .chunker import SemanticChunker
from .database_tools import db_content_loader
from .database_manager import engine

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
        # Ensure sentence boundary detection is always active even on minimal pipelines
        if "parser" not in nlp.pipe_names and "senter" not in nlp.pipe_names and "sentencizer" not in nlp.pipe_names:
            nlp.add_pipe("sentencizer")
        _SPACY_MODEL_CACHE[model_name] = nlp

    return _SPACY_MODEL_CACHE[model_name]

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

def loader_with_result_handle(document_text: str, lang_id: int, title: str, path: str) -> int:
    """
    Allocates a registry record inside literary_works, splits document chunks,
    and commits structural sentence tokens safely down your database schema.
    """
    with engine.begin() as conn:
        # Register the literary work and extract the tracking primary key
        query = text("""
            INSERT INTO literary_works (title, language_id, work_type, local_path)
            VALUES (:title, :lang, 'BOOK', :path)
            RETURNING id;
        """)
        work_id = conn.execute(query, {
            "title": title, "lang": lang_id, "path": path
        }).scalar()

    # Dispatch structural chunk processing paths
    loader(document_text, lang_id, work_id)
    return work_id

def sentence_splitter(text_block: str, lang_id: int) -> list:
    """
    Splits raw text segments into verified clean sentences via SpaCy pipelines,
    pre-isolating Markdown headers and paragraph newlines so unpunctuated titles
    never merge into opening body sentences.
    """
    if not text_block or not text_block.strip():
        return []

    nlp = _get_spacy_pipeline(lang_id)
    clean_sentences = []

    # Step 1: Split by line/paragraph boundaries before spaCy runs
    raw_lines = [line.strip() for line in text_block.splitlines() if line.strip()]

    for line in raw_lines:
        # Step 2: Treat Markdown headers (# Title, ### By Author) as standalone structural entries
        if re.match(r'^#{1,6}\s+', line):
            clean_sentences.append(line)
            continue

        # Step 3: Treat blockquotes (> verse/quote) cleanly while preserving their marker
        doc = nlp(line)
        for sent in doc.sents:
            s_text = sent.text.strip()
            if s_text:
                clean_sentences.append(s_text)

    return clean_sentences
