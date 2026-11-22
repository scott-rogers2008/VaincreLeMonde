# src/API/study/quiz_views.py
import json

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework import status
from sqlalchemy import text as sa_text, inspect

from agentic.language_tutor.tools.database_manager import engine
from agentic.core.moe_orchestrator import MoEOrchestrator
from agentic.core.llm_client import LLMClient


@method_decorator(csrf_exempt, name='dispatch')
class DynamicQuizEndpoint(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        """Fetches all custom or AI questions saved for a specific work."""
        work_id = request.query_params.get('work_id', '8')

        # Connect safely using the direct centralized pool engine mapping
        inspector = inspect(engine)
        question_list = []
        if inspector.has_table("study_quiz_bank"):
            with engine.connect() as conn:
                query = sa_text("""
                    SELECT id, topic, question, options, correct_answer, rationale, verification_status, ai_feedback 
                    FROM study_quiz_bank 
                    WHERE work_id = :work 
                    ORDER BY id DESC
                """)
                result = conn.execute(query, {"work": int(work_id)}).fetchall()

                for row in result:
                    question_list.append({
                        "id": row[0],
                        "topic": row[1],
                        "question": row[2],
                        "options": json.loads(row[3]) if isinstance(row[3], str) else row[3],
                        "correctAnswer": row[4],
                        "rationale": row[5],
                        "verificationStatus": row[6],
                        "aiFeedback": row[7]
                    })
        return Response({"status": "success", "data": question_list}, status=status.HTTP_200_OK)

    def post(self, request):
        """Creates a new study question and initiates the AI Cross-Verification pass."""
        data = request.data
        orchestrator = MoEOrchestrator()
        llm_client = LLMClient()

        work_id = data.get('work_id', 8)
        topic = data.get('topic', 'Linguistic Matrix Verification')
        question = data.get('question', '')
        options = data.get('options', [])
        correct_answer = data.get('correct_answer', '').strip().upper()
        rationale = data.get('rationale', '')

        # 🤖 THE AI VERIFICATION MATRIX GUARDRAIL
        doc_query = "MATCH (d:Document {id: $wid})-[r:FROM_DOCUMENT*1..2]-(c:Chunk) RETURN c.text LIMIT 3"
        v_res = orchestrator.doc_graph.query(doc_query, {"wid": int(work_id)})
        grounding_context = "\n\n".join([str(row[0]) for row in v_res.result_set]) if v_res.result_set else "Metadata active."

        verification_prompt = f"""You are an Expert Academic Audit Engine. Your job is to verify if a study question answer key is factually correct based strictly on the Grounding Context.

[GROUNDING CONTEXT]
{grounding_context}

[STUDY CHALLENGE TO AUDIT]
Question: {question}
Options: {json.dumps(options)}
Stated Correct Answer: {correct_answer}

Analyze the details step-by-step. Determine if the stated correct answer is accurately supported by the context.
Output a clean JSON block exactly like this:
```json
{{
  "status": "VERIFIED",
  "feedback": "Your complete textual rationale detailing why it passes or fails..."
}}
```
"""
        raw_audit, _ = llm_client.call_local_llm(verification_prompt)
        audit_report = llm_client.parse_json_block(raw_audit)

        v_status = audit_report.get("status", "PENDING")
        ai_feedback = audit_report.get("feedback", "Audit complete.")

        # Commit permanently using direct engine context managers
        inspector = inspect(engine)
        if not inspector.has_table("study_quiz_bank"):
            with engine.begin() as conn:
                conn.execute(sa_text("""
                    CREATE TABLE study_quiz_bank (
                        id SERIAL PRIMARY KEY,
                        work_id INTEGER NOT NULL,
                        topic TEXT NOT NULL,
                        question TEXT NOT NULL,
                        options JSONB NOT NULL,
                        correct_answer TEXT NOT NULL,
                        rationale TEXT,
                        verification_status TEXT DEFAULT 'PENDING',
                        ai_feedback TEXT
                    );
                """))
        with engine.begin() as conn:
            insert_sql = sa_text("""
                INSERT INTO study_quiz_bank (work_id, topic, question, options, correct_answer, rationale, verification_status, ai_feedback)
                VALUES (:work, :topic, :q, :opts, :ans, :rat, :v_stat, :fb)
                RETURNING id;
            """)
            new_id = conn.execute(insert_sql, {
                "work": int(work_id),
                "topic": topic,
                "q": question,
                "opts": json.dumps(options),
                "ans": correct_answer,
                "rat": rationale,
                "v_stat": v_status,
                "fb": ai_feedback
            }).scalar()

        return Response({
            "status": "success",
            "id": new_id,
            "verificationStatus": v_status,
            "aiFeedback": ai_feedback
        }, status=status.HTTP_201_CREATED)

    def delete(self, request):
        """Deletes a custom quiz question from the master curriculum bank."""
        question_id = request.query_params.get('id')

        with engine.begin() as conn:
            conn.execute(sa_text("DELETE FROM study_quiz_bank WHERE id = :id"), {"id": int(question_id)})

        return Response({"status": "success", "message": "Entry purged successfully."}, status=status.HTTP_200_OK)
