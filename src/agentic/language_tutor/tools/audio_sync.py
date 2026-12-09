# src/agentic/language_tutor/tools/audio_sync.py
import os
import re
import json
import tempfile
import logging
from difflib import SequenceMatcher

import torch
from pydub import AudioSegment
from pydub.silence import detect_nonsilent

logger = logging.getLogger(__name__)

_QWEN_ALIGNER_INSTANCE = None

LANG_ID_TO_QWEN_NAME = {
    1: "English",
    2: "Spanish",
    3: "French",
    4: "German",
    5: "Korean",
}


def _get_qwen_aligner():
    """Lazily loads and caches Qwen/Qwen3-ForcedAligner-0.6B."""
    global _QWEN_ALIGNER_INSTANCE
    if _QWEN_ALIGNER_INSTANCE is None:
        from qwen_asr import Qwen3ForcedAligner

        use_cuda = torch.cuda.is_available()
        dtype = torch.bfloat16 if use_cuda else torch.float32
        device_map = "cuda:0" if use_cuda else "cpu"

        logger.info(f"Loading Qwen/Qwen3-ForcedAligner-0.6B on {device_map} ({dtype})...")
        _QWEN_ALIGNER_INSTANCE = Qwen3ForcedAligner.from_pretrained(
            "Qwen/Qwen3-ForcedAligner-0.6B",
            dtype=dtype,
            device_map=device_map,
        )
    return _QWEN_ALIGNER_INSTANCE


def get_sync_json_path(audio_path: str) -> str:
    """Returns the companion .sync.json path next to an audio file."""
    stem, _ = os.path.splitext(audio_path)
    return f"{stem}.sync.json"


def save_sync_json(audio_path: str, sentences: list[dict]) -> str:
    """Writes editable sentence & word timestamps to <audio_stem>.sync.json."""
    sync_path = get_sync_json_path(audio_path)
    export_payload = {
        "audio_file": os.path.basename(audio_path),
        "aligner": "Qwen/Qwen3-ForcedAligner-0.6B",
        "global_offset_sec": 0.0,
        "sentences": [
            {
                "sentence_order": idx,
                "text": s["text"],
                "time_start": s.get("time_start"),
                "time_end": s.get("time_end"),
                "words": s.get("word_timings", []),
            }
            for idx, s in enumerate(sentences)
        ],
    }
    with open(sync_path, "w", encoding="utf-8") as f:
        json.dump(export_payload, f, ensure_ascii=False, indent=2)
    return sync_path


def load_sync_json(audio_path: str, sentences: list[dict]) -> list[dict] | None:
    """Loads manually tuned timestamps from <audio_stem>.sync.json if it exists."""
    sync_path = get_sync_json_path(audio_path)
    if not os.path.exists(sync_path):
        return None

    try:
        with open(sync_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        offset = float(data.get("global_offset_sec", 0.0))
        saved_sents = data.get("sentences", [])
        by_order = {int(item["sentence_order"]): item for item in saved_sents if "sentence_order" in item}

        for idx, sent in enumerate(sentences):
            match = by_order.get(idx)
            if not match:
                continue
            ts = match.get("time_start")
            te = match.get("time_end")
            words = match.get("words", [])
            if ts is not None:
                sent["time_start"] = round(float(ts) + offset, 3)
            if te is not None:
                sent["time_end"] = round(float(te) + offset, 3)
            if words:
                sent["word_timings"] = [
                    {
                        "word": w["word"],
                        "time_start": round(float(w["time_start"]) + offset, 3),
                        "time_end": round(float(w["time_end"]) + offset, 3),
                        "len": w.get("len", len(w["word"].strip())),
                    }
                    for w in words
                ]
        return sentences
    except Exception as e:
        logger.warning(f"Failed to load edited sync JSON {sync_path}: {e}")
        return None


def _normalize_token(tok: str) -> str:
    """Normalizes a word token for fuzzy/sequence matching against aligner output."""
    return re.sub(r"[^\w]", "", tok.lower())


def _partition_audio_windows(audio: AudioSegment, max_window_ms: int = 240_000) -> list[tuple[int, int]]:
    """Splits long audio into <= 4-minute windows along natural pauses (well under Qwen's 300s cap)."""
    total_ms = len(audio)
    if total_ms <= max_window_ms:
        return [(0, total_ms)]

    nonsilent = detect_nonsilent(audio, min_silence_len=500, silence_thresh=-40)
    if not nonsilent:
        return [(start, min(total_ms, start + max_window_ms)) for start in range(0, total_ms, max_window_ms)]

    windows = []
    win_start = 0
    for seg_start, seg_end in nonsilent:
        if (seg_end - win_start) > max_window_ms and seg_start > win_start:
            windows.append((win_start, seg_start))
            win_start = seg_start
    if win_start < total_ms:
        windows.append((win_start, total_ms))
    return windows


def _is_byline_metadata(text_line: str) -> bool:
    """Byline and calling/role lines are never spoken verbatim inside the talk body."""
    s = text_line.strip()
    return bool(re.match(r"^#{1,6}\s+(By\s+|Young Men|Relief Society|Primary|Sunday School|Quorum|Presidency)", s, re.I))


def _is_markdown_heading(text_line: str) -> bool:
    return bool(re.match(r"^#{1,6}\s+", text_line.strip()))


_QWEN_ASR_INSTANCE = None


def _get_qwen_asr():
    """Lazily loads Qwen/Qwen3-ASR-0.6B to verify whether opening headings are actually spoken."""
    global _QWEN_ASR_INSTANCE
    if _QWEN_ASR_INSTANCE is None:
        from qwen_asr import Qwen3ASRModel

        use_cuda = torch.cuda.is_available()
        dtype = torch.bfloat16 if use_cuda else torch.float32
        device_map = "cuda:0" if use_cuda else "cpu"

        logger.info(f"Loading Qwen/Qwen3-ASR-0.6B on {device_map} ({dtype}) for heading verification...")
        _QWEN_ASR_INSTANCE = Qwen3ASRModel.from_pretrained(
            "Qwen/Qwen3-ASR-0.6B",
            dtype=dtype,
            device_map=device_map,
        )
    return _QWEN_ASR_INSTANCE


def _detect_unspoken_headings(
    audio_path: str,
    text_chunks: list[str],
    lang_id: int,
) -> bool:
    """
    Transcribes the first 20 seconds of audio with Qwen3-ASR-0.6B and checks whether
    the opening Markdown heading is actually spoken aloud.
    """
    heading_words = []
    for chunk in text_chunks:
        for line in chunk.splitlines():
            s = line.strip()
            if not s or _is_byline_metadata(s):
                continue
            if _is_markdown_heading(s):
                clean_s = re.sub(r"^#{1,6}\s+", "", s)
                heading_words.extend([_normalize_token(t) for t in clean_s.split() if _normalize_token(t)])
            else:
                break
        if heading_words:
            break

    if not heading_words:
        return False

    try:
        asr = _get_qwen_asr()
        language_name = LANG_ID_TO_QWEN_NAME.get(lang_id, "English")
        audio = AudioSegment.from_file(audio_path)

        with tempfile.TemporaryDirectory() as tmp_dir:
            probe_wav = os.path.join(tmp_dir, "probe_asr.wav")
            audio[:20_000].export(probe_wav, format="wav")
            asr_out = asr.transcribe(audio=probe_wav, language=language_name)

        first_asr = next(iter(asr_out), None)
        spoken_text = getattr(first_asr, "text", "") if first_asr else ""
        spoken_norms = set(_normalize_token(t) for t in spoken_text.split() if _normalize_token(t))

        matched = sum(1 for hw in heading_words if hw in spoken_norms)
        match_ratio = matched / max(1, len(heading_words))
        is_silent = match_ratio < 0.6
        logger.info(
            f"ASR heading check: heading={heading_words}, matched={matched}/{len(heading_words)} "
            f"({match_ratio:.0%}) -> skip_headings={is_silent}"
        )
        return is_silent
    except Exception as e:
        logger.warning(f"ASR heading probe fallback (defaulting to skip_headings=True): {e}")
        return True

def align_audio_with_chunks(audio_path: str, text_chunks: list[str], lang_id: int = 1) -> list[dict]:
    """
    Runs Qwen/Qwen3-ForcedAligner-0.6B over <=4-minute audio windows.
    Uses Qwen3-ASR on multi-window files to bracket the exact words spoken in each
    audio window so timestamps never stretch or drift behind the audio.
    """
    if not audio_path or not os.path.exists(audio_path) or not text_chunks:
        return []

    skip_headings = _detect_unspoken_headings(audio_path, text_chunks, lang_id)
    aligner = _get_qwen_aligner()
    language_name = LANG_ID_TO_QWEN_NAME.get(lang_id, "English")
    audio = AudioSegment.from_file(audio_path)
    windows = _partition_audio_windows(audio, max_window_ms=240_000)

    # Build clean spoken transcript across all chunks
    spoken_blocks = []
    for chunk in text_chunks:
        for line in chunk.splitlines():
            s = line.strip()
            if not s or _is_byline_metadata(s):
                continue
            if skip_headings and _is_markdown_heading(s):
                continue
            s = re.sub(r"^#{1,6}\s+", "", s)
            spoken_blocks.append(s)

    full_transcript = " ".join(spoken_blocks).strip()
    if not full_transcript:
        return []

    all_words = full_transcript.split()
    all_norms = [_normalize_token(w) for w in all_words]
    total_words = len(all_words)
    aligned_items = []
    word_cursor = 0

    with tempfile.TemporaryDirectory() as tmp_dir:
        temp_wav = os.path.join(tmp_dir, "window.wav")

        for win_idx, (w_start_ms, w_end_ms) in enumerate(windows):
            audio[w_start_ms:w_end_ms].export(temp_wav, format="wav")
            window_offset_sec = w_start_ms / 1000.0

            if len(windows) == 1:
                w_idx_start = 0
                w_idx_end = total_words
            elif win_idx == len(windows) - 1:
                w_idx_start = word_cursor
                w_idx_end = total_words
            else:
                # Transcribe this <=4-min window to find the exact last word spoken before w_end_ms
                asr = _get_qwen_asr()
                asr_out = asr.transcribe(audio=temp_wav, language=language_name)
                first_asr = next(iter(asr_out), None)
                win_asr_text = getattr(first_asr, "text", "") if first_asr else ""
                asr_norms = [_normalize_token(t) for t in win_asr_text.split() if _normalize_token(t)]

                w_idx_start = word_cursor
                search_end = min(total_words, w_idx_start + len(asr_norms) + 40)
                candidate_norms = all_norms[w_idx_start:search_end]

                matcher = SequenceMatcher(None, candidate_norms, asr_norms, autojunk=False)
                matched_end_rel = len(asr_norms)
                for tag, i1, i2, j1, j2 in reversed(matcher.get_opcodes()):
                    if tag == "equal" and (i2 - i1) >= 2:
                        matched_end_rel = i2
                        break

                w_idx_end = min(total_words, w_idx_start + max(1, matched_end_rel))
                word_cursor = w_idx_end

            sub_transcript = " ".join(all_words[w_idx_start:w_idx_end]).strip()
            if not sub_transcript:
                continue

            results = aligner.align(
                audio=temp_wav,
                text=sub_transcript,
                language=language_name,
            )

            first_result = next(iter(results), None)
            if not first_result:
                continue

            for item in first_result:
                aligned_items.append({
                    "word": item.text,
                    "time_start": round(float(item.start_time) + window_offset_sec, 3),
                    "time_end": round(float(item.end_time) + window_offset_sec, 3),
                })

    return [{
        "paragraph_id": 0,
        "chunk_index": 0,
        "skip_headings": skip_headings,
        "contents": aligned_items,
    }]


def map_alignments_to_sentences(
    sentences: list[dict],
    alignment_data: list[dict],
    audio_path: str | None = None,
) -> list[dict]:
    """
    Uses SequenceMatcher to map Qwen3-ForcedAligner word timestamps back onto the exact
    clean display tokens of each sentence without altering punctuation or headings.
    """
    flat_aligned = []
    skip_headings = False
    for para in alignment_data:
        if para.get("skip_headings"):
            skip_headings = True
        for w in para.get("contents", []):
            flat_aligned.append(w)

    if not flat_aligned:
        return sentences


    # Build flat list of (sentence_idx, display_token, normalized_token)
    sentence_token_slots = []
    for s_idx, sent in enumerate(sentences):
        raw_text = sent["text"].strip()
        if _is_byline_metadata(raw_text):
            continue
        if skip_headings and _is_markdown_heading(raw_text):
            continue
        clean_spoken = re.sub(r"^#{1,6}\s+", "", raw_text)
        display_tokens = re.findall(r"\S+\s*", clean_spoken)
        for tok in display_tokens:
            norm = _normalize_token(tok)
            if norm:
                sentence_token_slots.append((s_idx, tok, norm))

    aligned_norms = [_normalize_token(w["word"]) for w in flat_aligned]
    target_norms = [slot for slot in sentence_token_slots]

    matcher = SequenceMatcher(None, target_norms, aligned_norms, autojunk=False)
    matched_timing_by_slot: dict[int, dict] = {}

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for t_idx, a_idx in zip(range(i1, i2), range(j1, j2)):
                matched_timing_by_slot[t_idx] = flat_aligned[a_idx]
        elif tag == "replace" and (i2 - i1) > 0 and (j2 - j1) > 0:
            span_start = flat_aligned[j1]["time_start"]
            span_end = flat_aligned[j2 - 1]["time_end"]
            count = i2 - i1
            step = (span_end - span_start) / count
            for offset_i, t_idx in enumerate(range(i1, i2)):
                matched_timing_by_slot[t_idx] = {
                    "time_start": round(span_start + offset_i * step, 3),
                    "time_end": round(span_start + (offset_i + 1) * step, 3),
                }

    # Reconstruct per-sentence word_timings
    per_sentence_words: dict[int, list[dict]] = {}
    for slot_idx, (s_idx, display_tok, _) in enumerate(sentence_token_slots):
        timing = matched_timing_by_slot.get(slot_idx)
        if timing:
            per_sentence_words.setdefault(s_idx, []).append({
                "word": display_tok,
                "time_start": timing["time_start"],
                "time_end": timing["time_end"],
                "len": len(display_tok.strip()),
            })

    for s_idx, words in per_sentence_words.items():
        if not words:
            continue
        first_w = next(iter(words))
        last_w = words[-1]
        sentences[s_idx]["time_start"] = first_w["time_start"]
        sentences[s_idx]["time_end"] = last_w["time_end"]
        sentences[s_idx]["word_timings"] = words

    if audio_path:
        save_sync_json(audio_path, sentences)

    return sentences
