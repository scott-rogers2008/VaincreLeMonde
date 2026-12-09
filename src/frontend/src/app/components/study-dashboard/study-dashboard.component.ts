// src/frontend/src/app/components/study-dashboard/study-dashboard.component.ts
import { Component, OnInit, ViewChild, ElementRef } from '@angular/core';
import { StudyService } from '../../services/study.service';

export interface WordTiming {
  word: string;
  time_start: number;
  time_end: number;
  len?: number;
}

export interface SentenceItem {
  id: number;
  text: string;
  sentenceOrder?: number;
  paragraphIndex?: number;
  chunkIndex?: number;
  timeStart?: number | null;
  timeEnd?: number | null;
  wordTimings?: WordTiming[];
  isCoreLovePrinciple?: boolean;
  isSelected?: boolean;
}

export interface GroupedParagraph {
  paragraphIndex: number;
  isHeading: boolean;
  headingLevel: number;
  headingText: string;
  sentences: SentenceItem[];
}

export interface GroupedStudyBlock {
  groupIndex: number;
  text: string;
  sentences: SentenceItem[];
  paragraphs: GroupedParagraph[];
  startSentenceOrder: number;
  endSentenceOrder: number;
  timeStart: number | null;
  timeEnd: number | null;
}

export interface StudyAnnotation {
  id: number;
  blockType: 'NOTE' | 'HIGHLIGHT' | 'VERBATIM_QUOTE' | 'CUSTOM_BLOCK';
  label: string;
  selectedText: string;
  noteBody: string;
  startSentenceOrder?: number | null;
  endSentenceOrder?: number | null;
  timeStart?: number | null;
  timeEnd?: number | null;
}

export interface ExplorerFile {
  filename: string;
  work_id: number | null;
  displayTitle: string;
  absolutePath: string;
}

interface DBQuizQuestion {
  id: number;
  topic: string;
  question: string;
  options: string[];
  correctAnswer: string;
  rationale: string;
  verificationStatus?: string;
  aiFeedback?: string;
}

@Component({
  selector: 'app-study-dashboard',
  standalone: false,
  templateUrl: './study-dashboard.component.html',
  styleUrls: ['./study-dashboard.component.css']
})
export class StudyDashboardComponent implements OnInit {
  @ViewChild('studyAudioPlayer') audioPlayerRef?: ElementRef<HTMLAudioElement>;

  public currentStep: 'explorer' | 'study' | 'quiz' = 'explorer';
  public studyGranularity: 'sentences' | 'paragraphs' | 'chunks' = 'sentences';
  public selectionModeActive: boolean = false;

  public fileSystemTree: any[] = [];
  public selectedFile: ExplorerFile | null = null;
  public activeWorkId: number | null = null;

  public studySentences: SentenceItem[] = [];
  public paragraphBlocks: GroupedStudyBlock[] = [];
  public semanticChunkBlocks: GroupedStudyBlock[] = [];
  public savedAnnotations: StudyAnnotation[] = [];

  // Contextual Notes Editor State
  public noteEditorType: 'NOTE' | 'HIGHLIGHT' | 'VERBATIM_QUOTE' = 'NOTE';
  public noteEditorLabel: string = '';
  public noteEditorBody: string = '';
  public anchoredSectionLabel: string = '';
  public anchoredStartOrder: number | null = null;
  public anchoredEndOrder: number | null = null;
  public anchoredTimeStart: number | null = null;
  public anchoredTimeEnd: number | null = null;
  public editingAnnotationId: number | null = null;
  public annotationFilter: 'ALL' | 'SECTION' | 'NOTES' | 'QUOTES' = 'ALL';

  // Audio Sync State
  public hasAudio: boolean = false;
  public audioStreamUrl: string | null = null;
  public currentAudioTime: number = 0;
  public activeSegmentStopTime: number | null = null;

  // Custom Selection / Highlight / Verbatim Quote State
  public selectedTextBuffer: string = '';
  public customBlockLabel: string = '';

  public sentenceSearchQuery: string = '';
  public showOnlyPinnedSentences: boolean = false;
  public statusMessage: string = '';
  public isProcessing: boolean = false;

  // Quiz State
  public liveQuizQuestions: DBQuizQuestion[] = [];
  public currentQuestionIndex: number = 0;
  public currentQuestion: DBQuizQuestion | null = null;
  public userResponse: string = '';
  public gradeResult: { score: number; rationale: string } | null = null;
  public sessionAttempts: number = 0;
  public sessionScoreTotal: number = 0;

  public showNewQuestionForm: boolean = false;
  public newQuestionTopic: string = '';
  public newQuestionText: string = '';
  public newQuestionOptions: string[] = ['A) ', 'B) ', 'C) ', 'D) '];
  public newQuestionCorrect: string = 'A';
  public newQuestionRationale: string = '';

  private audioSyncInterval: any = null;

  public startAudioSyncLoop() {
    this.stopAudioSyncLoop();
    this.audioSyncInterval = setInterval(() => {
      this.onAudioTimeUpdate();
    }, 50);
  }

  public stopAudioSyncLoop() {
    if (this.audioSyncInterval) {
      clearInterval(this.audioSyncInterval);
      this.audioSyncInterval = null;
    }
  }

  constructor(private studyService: StudyService) { }

  ngOnInit(): void {
    this.loadUniversalFileSystemTree();
  }

  // --- Existing Template Getters & Formatting Helpers ---
  public get pinnedSentenceCount(): number {
    return this.studySentences.filter(s => s.isCoreLovePrinciple).length;
  }

  public get selectedSentenceCount(): number {
    return this.studySentences.filter(s => s.isSelected).length;
  }

  public get filteredStudySentences(): SentenceItem[] {
    const q = this.sentenceSearchQuery.trim().toLowerCase();
    return this.studySentences.filter(s => {
      if (this.showOnlyPinnedSentences && !s.isCoreLovePrinciple) return false;
      if (q && !s.text.toLowerCase().includes(q)) return false;
      return true;
    });
  }

  public get filteredParagraphBlocks(): GroupedStudyBlock[] {
    const q = this.sentenceSearchQuery.trim().toLowerCase();
    if (!q) return this.paragraphBlocks;
    return this.paragraphBlocks.filter(b => b.text.toLowerCase().includes(q));
  }

  public get filteredChunkBlocks(): GroupedStudyBlock[] {
    const q = this.sentenceSearchQuery.trim().toLowerCase();
    if (!q) return this.semanticChunkBlocks;
    return this.semanticChunkBlocks.filter(b => b.text.toLowerCase().includes(q));
  }

  public isHeaderSentence(text: string): boolean {
    return /^#{1,4}\s+/.test(text.trim());
  }

  public formatSentenceDisplay(text: string): string {
    return text.replace(/^#{1,4}\s+/, '').trim();
  }

  public getHeaderLevel(text: string): number {
    const match = text.trim().match(/^(#{1,6})\s+/);
    return match ? match.at(1)!.length : 0;
  }

  // --- Explorer & Document Hydration ---
  public loadUniversalFileSystemTree() {
    this.isProcessing = true;
    this.studyService.loadExplorerTree(0).subscribe({
      next: (res) => {
        this.isProcessing = false;
        this.statusMessage = '';
        this.fileSystemTree = (res.tree || []).map((node: any) => ({
          ...node,
          folder: node.folder || node.category
        }));
      },
      error: (err: any) => {
        this.isProcessing = false;
        this.statusMessage = `Explorer Fault: ${err.error?.error || err.message}`;
      }
    });
  }

  public selectDocumentFromExplorer(file: ExplorerFile) {
    this.selectedFile = file;
    this.isProcessing = true;
    this.sentenceSearchQuery = '';
    this.showOnlyPinnedSentences = false;
    this.activeSegmentStopTime = null;
    this.selectedTextBuffer = '';

    const fetchObservable = file.work_id
      ? this.studyService.getStoredSentences(file.work_id)
      : this.studyService.hydrateAndFetchByPath(file.absolutePath);

    this.statusMessage = file.work_id
      ? 'Loading split-screen textual & audio alignment matrix...'
      : 'Hydrating local markdown file & syncing audio into SQL...';

    fetchObservable.subscribe({
      next: (fetchRes) => {
        this.isProcessing = false;
        this.statusMessage = '';
        this.activeWorkId = fetchRes.work_id || file.work_id;
        if (this.activeWorkId) {
          file.work_id = this.activeWorkId;
        }
        this.studySentences = fetchRes.data || [];
        this.savedAnnotations = fetchRes.annotations || [];
        this.hasAudio = !!fetchRes.has_audio;
        this.audioStreamUrl = fetchRes.audio_url
          ? `http://127.0.0.1:8000${fetchRes.audio_url}`
          : null;

        this.rebuildGroupedViews();
        this.currentStep = 'study';
      },
      error: (err) => {
        this.isProcessing = false;
        this.statusMessage = `Error: ${err.error?.error || err.message}`;
      }
    });
  }

  public rebuildGroupedViews() {
    this.paragraphBlocks = this.groupSentencesByKey('paragraphIndex');
    this.semanticChunkBlocks = this.groupSentencesByKey('chunkIndex');
  }

  private groupSentencesByKey(key: 'paragraphIndex' | 'chunkIndex'): GroupedStudyBlock[] {
    const map = new Map<number, SentenceItem[]>();
    for (const s of this.studySentences) {
      const idx = s[key] ?? 0;
      if (!map.has(idx)) {
        map.set(idx, []);
      }
      map.get(idx)!.push(s);
    }

    const blocks: GroupedStudyBlock[] = [];
    const sortedKeys = Array.from(map.keys()).sort((a, b) => a - b);

    for (const groupIndex of sortedKeys) {
      const items = map.get(groupIndex) ?? [];
      const starts = items
        .map(i => i.timeStart)
        .filter((v): v is number => v !== null && v !== undefined);
      const ends = items
        .map(i => i.timeEnd)
        .filter((v): v is number => v !== null && v !== undefined);
      const firstItem = items.at(0);
      const lastItem = items.at(-1);

      // Sub-group sentences by paragraphIndex so headings & paragraph breaks stay intact
      const paraMap = new Map<number, SentenceItem[]>();
      for (const s of items) {
        const pIdx = s.paragraphIndex ?? 0;
        if (!paraMap.has(pIdx)) {
          paraMap.set(pIdx, []);
        }
        paraMap.get(pIdx)!.push(s);
      }

      const paragraphs: GroupedParagraph[] = Array.from(paraMap.keys())
        .sort((a, b) => a - b)
        .map(pIdx => {
          const pSents = paraMap.get(pIdx) ?? [];
          const firstText = pSents.at(0)?.text ?? '';
          const heading = pSents.length === 1 && this.isHeaderSentence(firstText);
          return {
            paragraphIndex: pIdx,
            isHeading: heading,
            headingLevel: heading ? this.getHeaderLevel(firstText) : 0,
            headingText: heading ? this.formatSentenceDisplay(firstText) : '',
            sentences: pSents
          };
        });

      blocks.push({
        groupIndex,
        text: items.map(i => i.text).join(' '),
        sentences: items,
        paragraphs,
        startSentenceOrder: firstItem?.sentenceOrder ?? 0,
        endSentenceOrder: lastItem?.sentenceOrder ?? 0,
        timeStart: starts.length ? Math.min(...starts) : null,
        timeEnd: ends.length ? Math.max(...ends) : null
      });
    }

    return blocks;
  }

  public setStudyGranularity(mode: 'sentences' | 'paragraphs' | 'chunks') {
    this.studyGranularity = mode;
  }

  // --- Audio Playback & Live Word/Segment Sync ---
  public playAudioSegment(timeStart?: number | null, timeEnd?: number | null, event?: Event) {
    if (event) event.stopPropagation();
    if (!this.audioPlayerRef?.nativeElement || timeStart === null || timeStart === undefined) {
      return;
    }
    const audio = this.audioPlayerRef.nativeElement;
    audio.currentTime = Math.max(0, timeStart);
    this.activeSegmentStopTime = timeEnd ?? null;
    audio.play();
  }

  public onAudioTimeUpdate() {
    if (!this.audioPlayerRef?.nativeElement) return;
    const audio = this.audioPlayerRef.nativeElement;
    this.currentAudioTime = audio.currentTime;

    if (this.activeSegmentStopTime !== null && this.currentAudioTime >= this.activeSegmentStopTime) {
      audio.pause();
      this.activeSegmentStopTime = null;
    }
  }

  public isTimeActive(start?: number | null, end?: number | null): boolean {
    if (start === null || start === undefined || end === null || end === undefined) {
      return false;
    }
    return this.currentAudioTime >= start && this.currentAudioTime <= end;
  }

  // --- Sentence Pinning, Multi-Select & Custom Quote/Highlight Blocks ---
  public handleSentenceClick(item: SentenceItem) {
    if (this.selectionModeActive) {
      item.isSelected = !item.isSelected;
    } else {
      this.toggleLovePrinciple(item);
    }
  }

  public toggleLovePrinciple(item: SentenceItem) {
    item.isCoreLovePrinciple = !item.isCoreLovePrinciple;
  }

  public clearSelectionBuffer() {
    this.selectedTextBuffer = '';
    this.customBlockLabel = '';
    this.studySentences.forEach(s => s.isSelected = false);
  }

  public captureBrowserSelection() {
    const selection = window.getSelection()?.toString().trim();
    if (selection) {
      this.selectedTextBuffer = selection;
    }
  }

  public saveBlockAsAnnotation(
    block: GroupedStudyBlock,
    blockType: 'HIGHLIGHT' | 'VERBATIM_QUOTE',
    event?: Event
  ) {
    if (event) event.stopPropagation();
    if (!this.activeWorkId) return;

    this.studyService.createStudyAnnotation({
      work_id: this.activeWorkId,
      block_type: blockType,
      label: `${this.studyGranularity === 'paragraphs' ? 'Paragraph' : 'Chunk'} #${block.groupIndex + 1}`,
      selected_text: block.text,
      start_sentence_order: block.startSentenceOrder,
      end_sentence_order: block.endSentenceOrder,
      time_start: block.timeStart,
      time_end: block.timeEnd
    }).subscribe({
      next: (res) => {
        if (res.annotation) {
          this.savedAnnotations.push(res.annotation);
        }
        this.statusMessage = `Saved ${blockType === 'VERBATIM_QUOTE' ? 'verbatim quote' : 'highlight'} block.`;
      }
    });
  }

  public saveCustomStudyBlock(blockType: 'HIGHLIGHT' | 'VERBATIM_QUOTE' | 'CUSTOM_BLOCK') {
    if (!this.activeWorkId) return;

    const selectedItems = this.studySentences.filter(s => s.isSelected);
    let textToSave = this.selectedTextBuffer.trim();
    let startOrder: number | null = null;
    let endOrder: number | null = null;
    let tStart: number | null = null;
    let tEnd: number | null = null;

    if (selectedItems.length > 0) {
      const firstSel = selectedItems.at(0);
      const lastSel = selectedItems.at(-1);
      textToSave = selectedItems.map(s => s.text).join(' ');
      startOrder = firstSel?.sentenceOrder ?? null;
      endOrder = lastSel?.sentenceOrder ?? null;
      const starts = selectedItems
        .map(s => s.timeStart)
        .filter((v): v is number => v !== null && v !== undefined);
      const ends = selectedItems
        .map(s => s.timeEnd)
        .filter((v): v is number => v !== null && v !== undefined);
      tStart = starts.length ? Math.min(...starts) : null;
      tEnd = ends.length ? Math.max(...ends) : null;
    } else if (textToSave) {
      const matched = this.findWordTimingsForSelection(textToSave);
      if (matched) {
        tStart = matched.timeStart;
        tEnd = matched.timeEnd;
        startOrder = matched.sentenceOrder;
        endOrder = matched.sentenceOrder;
      }
    }

    if (!textToSave) {
      this.statusMessage = 'Highlight text with your cursor or toggle Multi-Select to pick sentences first.';
      return;
    }

    this.studyService.createStudyAnnotation({
      work_id: this.activeWorkId,
      block_type: blockType,
      label: this.customBlockLabel.trim() || (blockType === 'VERBATIM_QUOTE' ? 'Verbatim Quote' : 'Highlight'),
      selected_text: textToSave,
      start_sentence_order: startOrder,
      end_sentence_order: endOrder,
      time_start: tStart,
      time_end: tEnd
    }).subscribe({
      next: (res) => {
        if (res.annotation) {
          this.savedAnnotations.push(res.annotation);
        }
        this.clearSelectionBuffer();
        this.statusMessage = `Saved ${blockType === 'VERBATIM_QUOTE' ? 'verbatim quote' : 'highlight'}.`;
      },
      error: (err) => {
        this.statusMessage = `Failed to save block: ${err.error?.error || err.message}`;
      }
    });
  }

  public removeStudyAnnotation(ann: StudyAnnotation) {
    this.studyService.deleteStudyAnnotation(ann.id).subscribe({
      next: () => {
        this.savedAnnotations = this.savedAnnotations.filter(a => a.id !== ann.id);
      }
    });
  }

    public get filteredAnnotations(): StudyAnnotation[] {
    return this.savedAnnotations.filter(ann => {
      if (this.annotationFilter === 'NOTES' && ann.blockType !== 'NOTE') {
        return false;
      }
      if (this.annotationFilter === 'QUOTES' && ann.blockType === 'NOTE') {
        return false;
      }
      if (this.annotationFilter === 'SECTION' && this.anchoredStartOrder !== null) {
        if (ann.startSentenceOrder === null || ann.startSentenceOrder === undefined) return false;
        const annEnd = ann.endSentenceOrder ?? ann.startSentenceOrder;
        const anchorEnd = this.anchoredEndOrder ?? this.anchoredStartOrder;
        return ann.startSentenceOrder <= anchorEnd && annEnd >= this.anchoredStartOrder;
      }
      return true;
    });
  }

  public attachSentenceToNoteEditor(item: SentenceItem, event?: Event) {
    if (event) event.stopPropagation();
    this.editingAnnotationId = null;
    this.noteEditorType = 'NOTE';
    this.anchoredStartOrder = item.sentenceOrder ?? null;
    this.anchoredEndOrder = item.sentenceOrder ?? null;
    this.anchoredTimeStart = item.timeStart ?? null;
    this.anchoredTimeEnd = item.timeEnd ?? null;
    const preview = this.formatSentenceDisplay(item.text).slice(0, 60);
    this.anchoredSectionLabel = `Sentence #${(item.sentenceOrder ?? 0) + 1}: "${preview}${item.text.length > 60 ? '...' : ''}"`;
    if (!this.noteEditorLabel) {
      this.noteEditorLabel = this.isHeaderSentence(item.text)
        ? this.formatSentenceDisplay(item.text)
        : `Sentence #${(item.sentenceOrder ?? 0) + 1}`;
    }
  }

  public attachBlockToNoteEditor(block: GroupedStudyBlock, event?: Event) {
    if (event) event.stopPropagation();
    this.editingAnnotationId = null;
    this.noteEditorType = 'NOTE';
    this.anchoredStartOrder = block.startSentenceOrder;
    this.anchoredEndOrder = block.endSentenceOrder;
    this.anchoredTimeStart = block.timeStart;
    this.anchoredTimeEnd = block.timeEnd;
    const kind = this.studyGranularity === 'paragraphs' ? 'Paragraph' : 'Chunk';
    const heading = block.paragraphs.at(0)?.isHeading ? block.paragraphs.at(0)?.headingText : '';
    this.anchoredSectionLabel = heading
      ? `${kind} #${block.groupIndex + 1} (${heading})`
      : `${kind} #${block.groupIndex + 1} (Sentences ${block.startSentenceOrder + 1}–${block.endSentenceOrder + 1})`;
    if (!this.noteEditorLabel) {
      this.noteEditorLabel = heading || `${kind} #${block.groupIndex + 1}`;
    }
  }

  public clearNoteAnchor() {
    this.anchoredSectionLabel = '';
    this.anchoredStartOrder = null;
    this.anchoredEndOrder = null;
    this.anchoredTimeStart = null;
    this.anchoredTimeEnd = null;
  }

  public resetNoteEditor() {
    this.editingAnnotationId = null;
    this.noteEditorType = 'NOTE';
    this.noteEditorLabel = '';
    this.noteEditorBody = '';
    this.clearSelectionBuffer();
    this.clearNoteAnchor();
  }

  public startEditingAnnotation(ann: StudyAnnotation) {
    this.editingAnnotationId = ann.id;
    this.noteEditorType = (ann.blockType === 'CUSTOM_BLOCK' ? 'NOTE' : ann.blockType);
    this.noteEditorLabel = ann.label || '';
    this.noteEditorBody = ann.noteBody || '';
    this.selectedTextBuffer = ann.selectedText || '';
    this.anchoredStartOrder = ann.startSentenceOrder ?? null;
    this.anchoredEndOrder = ann.endSentenceOrder ?? null;
    this.anchoredTimeStart = ann.timeStart ?? null;
    this.anchoredTimeEnd = ann.timeEnd ?? null;
    this.anchoredSectionLabel = ann.startSentenceOrder !== null && ann.startSentenceOrder !== undefined
      ? `Sentences ${ann.startSentenceOrder + 1}–${(ann.endSentenceOrder ?? ann.startSentenceOrder) + 1}`
      : '';
  }

  public saveNoteFromEditor() {
    if (!this.activeWorkId) return;

    // Collect any multi-selected sentences or highlighted snippet as quoted text
    const selectedItems = this.studySentences.filter(s => s.isSelected);
    let quotedText = this.selectedTextBuffer.trim();
    let sOrd = this.anchoredStartOrder;
    let eOrd = this.anchoredEndOrder;
    let t0 = this.anchoredTimeStart;
    let t1 = this.anchoredTimeEnd;

    if (selectedItems.length > 0) {
      const firstSel = selectedItems.at(0);
      const lastSel = selectedItems.at(-1);
      quotedText = selectedItems.map(s => s.text).join(' ');
      sOrd = firstSel?.sentenceOrder ?? sOrd;
      eOrd = lastSel?.sentenceOrder ?? eOrd;
      const starts = selectedItems.map(s => s.timeStart).filter((v): v is number => v !== null && v !== undefined);
      const ends = selectedItems.map(s => s.timeEnd).filter((v): v is number => v !== null && v !== undefined);
      if (starts.length) t0 = Math.min(...starts);
      if (ends.length) t1 = Math.max(...ends);
    } else if (quotedText && sOrd === null) {
      const matched = this.findWordTimingsForSelection(quotedText);
      if (matched) {
        sOrd = matched.sentenceOrder;
        eOrd = matched.sentenceOrder;
        t0 = matched.timeStart;
        t1 = matched.timeEnd;
      }
    }

    const bodyText = this.noteEditorBody.trim();
    if (!quotedText && !bodyText) {
      this.statusMessage = 'Enter a note or highlight text before saving.';
      return;
    }

    const effectiveType = quotedText && this.noteEditorType === 'NOTE' ? 'HIGHLIGHT' : this.noteEditorType;
    const effectiveLabel = this.noteEditorLabel.trim()
      || (effectiveType === 'VERBATIM_QUOTE' ? 'Verbatim Quote' : effectiveType === 'HIGHLIGHT' ? 'Highlight' : 'Study Note');

    if (this.editingAnnotationId !== null) {
      const targetId = this.editingAnnotationId;
      this.studyService.updateStudyAnnotation({
        id: targetId,
        block_type: effectiveType,
        label: effectiveLabel,
        selected_text: quotedText,
        note_body: bodyText
      }).subscribe({
        next: () => {
          const idx = this.savedAnnotations.findIndex(a => a.id === targetId);
          if (idx >= 0) {
            this.savedAnnotations[idx] = {
              ...this.savedAnnotations[idx],
              blockType: effectiveType,
              label: effectiveLabel,
              selectedText: quotedText,
              noteBody: bodyText
            };
          }
          this.resetNoteEditor();
          this.statusMessage = 'Updated study note.';
        },
        error: (err) => {
          this.statusMessage = `Failed to update note: ${err.error?.error || err.message}`;
        }
      });
      return;
    }

    this.studyService.createStudyAnnotation({
      work_id: this.activeWorkId,
      block_type: effectiveType,
      label: effectiveLabel,
      selected_text: quotedText,
      note_body: bodyText,
      start_sentence_order: sOrd,
      end_sentence_order: eOrd,
      time_start: t0,
      time_end: t1
    }).subscribe({
      next: (res) => {
        if (res.annotation) {
          this.savedAnnotations.unshift(res.annotation);
        }
        this.resetNoteEditor();
        this.statusMessage = 'Saved study note.';
      },
      error: (err) => {
        this.statusMessage = `Failed to save note: ${err.error?.error || err.message}`;
      }
    });
  }

  public focusSectionFromAnnotation(ann: StudyAnnotation) {
    if (ann.startSentenceOrder === null || ann.startSentenceOrder === undefined) return;
    const endOrd = ann.endSentenceOrder ?? ann.startSentenceOrder;
    this.studySentences.forEach(s => {
      const ord = s.sentenceOrder ?? -1;
      s.isSelected = ord >= ann.startSentenceOrder! && ord <= endOrd;
    });
    this.studyGranularity = 'sentences';
    this.anchoredStartOrder = ann.startSentenceOrder;
    this.anchoredEndOrder = endOrd;
    this.anchoredSectionLabel = `Sentences ${ann.startSentenceOrder + 1}–${endOrd + 1}`;
  }

  private findWordTimingsForSelection(snippet: string): { timeStart: number; timeEnd: number; sentenceOrder: number | null } | null {
    const cleanSnippet = snippet.toLowerCase().replace(/\s+/g, ' ');
    for (const sent of this.studySentences) {
      if (sent.text.toLowerCase().includes(cleanSnippet) && sent.wordTimings && sent.wordTimings.length > 0) {
        const words = sent.wordTimings;
        const snippetTokens = cleanSnippet.split(' ');
        for (let i = 0; i <= words.length - snippetTokens.length; i++) {
          const slice = words.slice(i, i + snippetTokens.length);
          const joined = slice.map(w => w.word.trim().toLowerCase()).join(' ');
          const firstWord = slice.at(0);
          const lastWord = slice.at(-1);
          if ((joined.includes(cleanSnippet) || cleanSnippet.includes(joined)) && firstWord && lastWord) {
            return {
              timeStart: firstWord.time_start,
              timeEnd: lastWord.time_end,
              sentenceOrder: sent.sentenceOrder ?? null
            };
          }
        }
        if (sent.timeStart !== null && sent.timeStart !== undefined && sent.timeEnd !== null && sent.timeEnd !== undefined) {
          return { timeStart: sent.timeStart, timeEnd: sent.timeEnd, sentenceOrder: sent.sentenceOrder ?? null };
        }
      }
    }
    return null;
  }

  public purgeExplorerFile(file: ExplorerFile, event?: Event) {
    if (event) event.stopPropagation();
    if (!file.work_id) return;

    this.isProcessing = true;
    this.statusMessage = `Purging SQL records for ${file.displayTitle}...`;

    const oldId = file.work_id;
    this.studyService.purgeStudyWork(oldId).subscribe({
      next: (res) => {
        this.isProcessing = false;
        file.work_id = null;
        if (this.activeWorkId === oldId) {
          this.activeWorkId = null;
        }
        this.statusMessage = res.message || `Purged SQL records for ${file.displayTitle}.`;
      },
      error: (err) => {
        this.isProcessing = false;
        this.statusMessage = `Delete failed: ${err.error?.error || err.message}`;
      }
    });
  }

  public rehydrateExplorerFile(file: ExplorerFile, event?: Event) {
    if (event) event.stopPropagation();
    if (!file.work_id) {
      this.selectDocumentFromExplorer(file);
      return;
    }

    this.isProcessing = true;
    this.statusMessage = `Re-hydrating ${file.displayTitle} from local .md file...`;

    this.studyService.purgeStudyWork(file.work_id).subscribe({
      next: () => {
        file.work_id = null;
        this.selectDocumentFromExplorer(file);
      },
      error: (err) => {
        this.isProcessing = false;
        this.statusMessage = `Re-hydrate failed: ${err.error?.error || err.message}`;
      }
    });
  }

  public reparseActiveDocument() {
    if (!this.selectedFile || !this.activeWorkId) return;
    this.rehydrateExplorerFile(this.selectedFile);
  }

  public purgeActiveDocument() {
    if (!this.selectedFile || !this.activeWorkId) return;
    const targetFile = this.selectedFile;

    this.purgeExplorerFile(targetFile);
    this.studySentences = [];
    this.paragraphBlocks = [];
    this.semanticChunkBlocks = [];
    this.savedAnnotations = [];
    this.activeWorkId = null;
    this.selectedFile = null;
    this.currentStep = 'explorer';
  }

  public resetAllDatabaseRecords() {
    if (!confirm('Reset all ingested works, sentences, and quizzes in PostgreSQL? (Local .md files on disk will be kept.)')) {
      return;
    }

    this.isProcessing = true;
    this.statusMessage = 'Resetting all study tables in PostgreSQL...';

    this.studyService.resetAllStudyWorks().subscribe({
      next: (res) => {
        this.isProcessing = false;
        this.selectedFile = null;
        this.activeWorkId = null;
        this.studySentences = [];
        this.statusMessage = res.message || 'All study SQL tables reset.';
        this.loadUniversalFileSystemTree();
      },
      error: (err) => {
        this.isProcessing = false;
        this.statusMessage = `Reset failed: ${err.error?.error || err.message}`;
      }
    });
  }

  public goToStep(step: 'explorer' | 'study' | 'quiz') {
    this.currentStep = step;
    if (step === 'quiz' && this.activeWorkId) {
      this.refreshQuizBankCollection();
    }
  }

  public refreshQuizBankCollection() {
    if (!this.activeWorkId) return;
    this.isProcessing = true;
    this.studyService.loadQuizBank(this.activeWorkId).subscribe({
      next: (res) => {
        this.isProcessing = false;
        this.liveQuizQuestions = res.data || [];
        this.currentQuestionIndex = 0;
        this.gradeResult = null;
        this.userResponse = '';
        this.currentQuestion = this.liveQuizQuestions.at(0) ?? null;
      },
      error: () => {
        this.isProcessing = false;
      }
    });
  }

  public triggerAiQuizGeneration() {
    if (!this.activeWorkId) return;
    this.isProcessing = true;
    this.statusMessage = 'Synthesizing grounded quiz questions from selected text...';

    this.studyService.generateAiQuizBatch(this.activeWorkId).subscribe({
      next: (res) => {
        this.statusMessage = res.message || 'Quiz questions generated.';
        this.refreshQuizBankCollection();
      },
      error: (err) => {
        this.isProcessing = false;
        this.statusMessage = `AI Quiz Generation Failed: ${err.error?.error || err.message}`;
      }
    });
  }

  public submitCustomQuizQuestion() {
    if (!this.activeWorkId || !this.newQuestionText.trim()) return;
    this.isProcessing = true;
    this.statusMessage = 'Auditing custom question against source text...';

    const payload = {
      work_id: this.activeWorkId,
      topic: this.newQuestionTopic.trim() || 'Custom Material Check',
      question: this.newQuestionText.trim(),
      options: this.newQuestionOptions.filter(o => o.trim().length > 0),
      correct_answer: this.newQuestionCorrect.trim().toUpperCase(),
      rationale: this.newQuestionRationale.trim()
    };

    this.studyService.createQuizQuestion(payload).subscribe({
      next: () => {
        this.showNewQuestionForm = false;
        this.newQuestionTopic = '';
        this.newQuestionText = '';
        this.newQuestionOptions = ['A) ', 'B) ', 'C) ', 'D) '];
        this.newQuestionCorrect = 'A';
        this.newQuestionRationale = '';
        this.refreshQuizBankCollection();
      },
      error: (err) => {
        this.isProcessing = false;
        this.statusMessage = `Failed to save question: ${err.error?.error || err.message}`;
      }
    });
  }

  public selectOptionDirectly(opt: string) {
    this.userResponse = opt;
  }

  public evaluateSelectedAnswer() {
    this.gradeCurrentAttempt();
  }

  public gradeCurrentAttempt() {
    if (!this.currentQuestion || !this.userResponse) return;
    const isCorrect = this.userResponse.trim().charAt(0).toUpperCase() === this.currentQuestion.correctAnswer.trim().toUpperCase();
    const score = isCorrect ? 1.0 : 0.0;

    this.gradeResult = { score, rationale: this.currentQuestion.rationale };
    this.sessionAttempts += 1;
    this.sessionScoreTotal += score;

    if (this.activeWorkId) {
      this.studyService.recordQuizAttempt(this.activeWorkId, this.currentQuestion.topic, score).subscribe();
    }
  }

  public removeQuizQuestion(id: number) {
    this.studyService.deleteQuizQuestion(id).subscribe({
      next: () => {
        this.refreshQuizBankCollection();
      }
    });
  }

  public advanceNextQuestion() {
    this.gradeResult = null;
    this.userResponse = '';
    if (this.liveQuizQuestions.length > 0) {
      this.currentQuestionIndex = (this.currentQuestionIndex + 1) % this.liveQuizQuestions.length;
      this.currentQuestion = this.liveQuizQuestions.at(this.currentQuestionIndex) ?? null;
    }
  }
}
