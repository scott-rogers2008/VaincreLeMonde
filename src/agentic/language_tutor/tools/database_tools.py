# src/agentic/language_tutor/tools/database_tools.py
import json
from sqlalchemy import text, inspect
from .database_manager import engine
from .embeddings import get_embeddings


def ensure_study_schema_extensions():
    """Idempotently provisions work_types, audio alignment columns, and custom study annotation tables."""
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO work_types (type_id, description) "
            "VALUES ('DISCOURSE', 'A spoken talk, sermon, address, or conference discourse') "
            "ON CONFLICT (type_id) DO NOTHING;"
        ))
        conn.execute(text("ALTER TABLE literary_works ADD COLUMN IF NOT EXISTS audio_path TEXT;"))
        conn.execute(text("ALTER TABLE sentences ADD COLUMN IF NOT EXISTS paragraph_index INTEGER DEFAULT 0;"))
        conn.execute(text("ALTER TABLE sentences ADD COLUMN IF NOT EXISTS chunk_index INTEGER DEFAULT 0;"))
        conn.execute(text("ALTER TABLE sentences ADD COLUMN IF NOT EXISTS time_start DOUBLE PRECISION;"))
        conn.execute(text("ALTER TABLE sentences ADD COLUMN IF NOT EXISTS time_end DOUBLE PRECISION;"))
        conn.execute(text("ALTER TABLE sentences ADD COLUMN IF NOT EXISTS word_timings JSONB DEFAULT '[]'::jsonb;"))
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS study_annotations ("
            "id SERIAL PRIMARY KEY, "
            "work_id INTEGER NOT NULL, "
            "block_type TEXT NOT NULL DEFAULT 'HIGHLIGHT', "
            "label TEXT, "
            "selected_text TEXT NOT NULL DEFAULT '', "
            "note_body TEXT DEFAULT '', "
            "start_sentence_order INTEGER, "
            "end_sentence_order INTEGER, "
            "time_start DOUBLE PRECISION, "
            "time_end DOUBLE PRECISION, "
            "created_at TIMESTAMP DEFAULT NOW()"
            ");"
        ))
        conn.execute(text("ALTER TABLE study_annotations ADD COLUMN IF NOT EXISTS note_body TEXT DEFAULT '';"))
        conn.execute(text("ALTER TABLE study_annotations ALTER COLUMN selected_text SET DEFAULT '';"))

def db_content_loader(sentences: list, lang_id: int, work_id: int, start_order: int = 0) -> str:
    """Inserts an ordered list of sentences (strings or enriched alignment dicts) into 'sentences'."""
    if not sentences:
        return f"No sentences provided for Work ID {work_id}."

    ensure_study_schema_extensions()
    success_count = 0
    try:
        plain_texts = [s["text"] if isinstance(s, dict) else str(s) for s in sentences]
        raw_embeddings = get_embeddings(plain_texts)

        with engine.connect() as conn:
            for i, item in enumerate(sentences):
                is_dict = isinstance(item, dict)
                sentence_text = item["text"] if is_dict else str(item)
                para_idx = item.get("paragraph_index", 0) if is_dict else 0
                chunk_idx = item.get("chunk_index", 0) if is_dict else 0
                t_start = item.get("time_start") if is_dict else None
                t_end = item.get("time_end") if is_dict else None
                w_timings = json.dumps(item.get("word_timings", [])) if is_dict else "[]"

                vector_str = f"[{','.join(map(str, raw_embeddings[i]))}]"
                query = text("""
                    INSERT INTO sentences (
                        language_id, work_id, full_text, text_embedding, sentence_order,
                        paragraph_index, chunk_index, time_start, time_end, word_timings
                    )
                    VALUES (
                        :lang, :work, :text, :embedding, :order,
                        :p_idx, :c_idx, :t_start, :t_end, CAST(:w_timings AS jsonb)
                    )
                """)
                conn.execute(query, {
                    "lang": lang_id,
                    "work": work_id,
                    "text": sentence_text,
                    "embedding": vector_str,
                    "order": start_order + i,
                    "p_idx": para_idx,
                    "c_idx": chunk_idx,
                    "t_start": t_start,
                    "t_end": t_end,
                    "w_timings": w_timings
                })
                success_count += 1
            conn.commit()
        return f"Successfully loaded {success_count} sentences into Work ID {work_id} ({lang_id})."
    except Exception as e:
        return f"Database Error: {str(e)}"


def db_content_reader(work_id: int, index: int = -1) -> list:
    """Reads all sentences for a specific work, perfectly ordered from start to finish."""
    try:
        if index < 0:
            with engine.connect() as conn:
                result = conn.execute(
                    text("""
                        SELECT full_text FROM sentences WHERE work_id = :work ORDER BY sentence_order ASC, id ASC
                    """), {"work": work_id}
                )
                return [row[0] for row in result.fetchall()]
        else:
            with engine.connect() as conn:
                result = conn.execute(
                    text("""
                        SELECT full_text FROM sentences WHERE work_id = :work AND sentence_order = :index ORDER BY sentence_order ASC, id ASC
                    """), {"work": work_id, "index": index}
                )
                return [row[0] for row in result.fetchall()]
    except Exception as e:
        return [f"Error reading database: {str(e)}"]


def get_language_id(search_term: str) -> str:
    """Looks up the correct id in the 'language' table using a name or era."""
    try:
        with engine.connect() as conn:
            query = text("""
                SELECT id, iso_639_1, iso_639_3, name_english, name_native, spacy_model 
                FROM language 
                WHERE name_english ILIKE :term OR name_native ILIKE :term OR iso_639_3 ILIKE :term OR iso_639_1 ILIKE :term 
                LIMIT 1
            """)
            result = conn.execute(query, {"term": f"%{search_term}%"}).fetchone()
            if result:
                return f"Found: {result.id} ({result.name_english} / {result.name_native})."
            return "No matching language code found. Please ask the user for clarification."
    except Exception as e:
        return f"Database Error: {str(e)}"


def delete_literary_work_cascade(work_id: int) -> str:
    """Atomically removes a literary work, its sentences, annotations, and quizzes from PostgreSQL."""
    try:
        inspector = inspect(engine)
        with engine.begin() as conn:
            if inspector.has_table("study_quiz_bank"):
                conn.execute(text("DELETE FROM study_quiz_bank WHERE work_id = :work"), {"work": int(work_id)})
            if inspector.has_table("study_annotations"):
                conn.execute(text("DELETE FROM study_annotations WHERE work_id = :work"), {"work": int(work_id)})
            conn.execute(text("DELETE FROM sentences WHERE work_id = :work"), {"work": int(work_id)})
            deleted = conn.execute(
                text("DELETE FROM literary_works WHERE id = :work RETURNING title"),
                {"work": int(work_id)}
            ).fetchone()

        if not deleted:
            return f"No literary work found with ID {work_id}."
        return f"Successfully purged Work ID {work_id} ('{deleted[0]}') and all downstream sentences/quizzes."
    except Exception as e:
        return f"Database Error purging work {work_id}: {str(e)}"


def clear_all_study_works() -> str:
    """Truncates literary_works, sentences, study_annotations, and study_quiz_bank."""
    try:
        inspector = inspect(engine)
        tables = ["sentences", "literary_works"]
        if inspector.has_table("study_quiz_bank"):
            tables.append("study_quiz_bank")
        if inspector.has_table("study_annotations"):
            tables.append("study_annotations")
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE TABLE {', '.join(tables)} RESTART IDENTITY CASCADE;"))
        return "All study works, sentences, annotations, and quizzes have been reset."
    except Exception as e:
        return f"Database Error resetting study works: {str(e)}"
