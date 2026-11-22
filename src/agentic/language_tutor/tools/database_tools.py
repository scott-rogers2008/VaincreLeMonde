# src/agentic/language_tutor/tools/database_tools.py
from sqlalchemy import text, inspect
from .database_manager import engine
from .embeddings import get_embeddings

def db_content_loader(sentences: list, lang_id: int, work_id: int, start_order: int = 0) -> str:
    """Inserts an ordered list of sentences into the 'sentences' table linked to a specific work."""
    if not sentences:
        return f"No sentences provided for Work ID {work_id}."

    success_count = 0
    try:
        raw_embeddings = get_embeddings(sentences)
        with engine.connect() as conn:
            for i, sentence in enumerate(sentences):
                vector_str = f"[{','.join(map(str, raw_embeddings[i]))}]"
                query = text("""
                    INSERT INTO sentences (language_id, work_id, full_text, text_embedding, sentence_order)
                    VALUES (:lang, :work, :text, :embedding, :order)
                """)
                conn.execute(query, {
                    "lang": lang_id,
                    "work": work_id,
                    "text": sentence,
                    "embedding": vector_str,
                    "order": start_order + i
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
    """Atomically removes a literary work, its sentences, and any associated quiz questions from PostgreSQL."""
    try:
        inspector = inspect(engine)
        with engine.begin() as conn:
            if inspector.has_table("study_quiz_bank"):
                conn.execute(text("DELETE FROM study_quiz_bank WHERE work_id = :work"), {"work": int(work_id)})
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
    """Truncates literary_works, sentences, and study_quiz_bank while keeping dictionary and language tables intact."""
    try:
        inspector = inspect(engine)
        tables = ["sentences", "literary_works"]
        if inspector.has_table("study_quiz_bank"):
            tables.insert(0, "study_quiz_bank")

        table_list = ", ".join(tables)
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE;"))
        return f"Successfully reset study tables ({table_list}). Dictionary and language tables preserved."
    except Exception as e:
        return f"Database Error resetting study tables: {str(e)}"
