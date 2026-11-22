// src/frontend/src/app/components/study-dashboard/study-dashboard.component.ts
import { Component, OnInit } from '@angular/core';
import { StudyService } from '../../services/study.service';

interface SentenceItem { id: number; text: string; isCoreLovePrinciple?: boolean; }
interface DBQuizQuestion {
  id: number;
  topic: string;
  question: string;
  options: string[];
  correctAnswer: string;
  rationale: string;
  verificationStatus: string;
  aiFeedback?: string;
}
interface ExplorerFile { filename: string; work_id: number | null; displayTitle: string; absolutePath: string; }
interface ExplorerFolder { folder: string; files: ExplorerFile[]; }

@Component({
  selector: 'app-study-dashboard',
  standalone: false,
  templateUrl: './study-dashboard.component.html',
  styleUrls: ['./study-dashboard.component.css']
})
export class StudyDashboardComponent implements OnInit {
  // File Explorer Core State Arrays
  public fileSystemTree: ExplorerFolder[] = [];
  public selectedFile: ExplorerFile | null = null;
  public activeWorkId: number | null = null;

  // Workspace trackers
  public currentStep: 'explorer' | 'study' | 'quiz' = 'explorer';
  public studySentences: SentenceItem[] = [];
  public sentenceSearchQuery: string = '';
  public showOnlyPinnedSentences: boolean = false;
  public statusMessage: string = '';
  public isProcessing: boolean = false;

  // Quiz-specific orchestrations
  public liveQuizQuestions: DBQuizQuestion[] = [];
  public currentQuestion: DBQuizQuestion | null = null;
  public currentQuestionIndex: number = 0;
  public userResponse: string = '';
  public gradeResult: { score: number; rationale: string } | null = null;
  public sessionScoreTotal: number = 0;
  public sessionAttempts: number = 0;

  // Custom Quiz Authoring State
  public showNewQuestionForm: boolean = false;
  public newQuestionTopic: string = '';
  public newQuestionText: string = '';
  public newQuestionOptions: string[] = ['A) ', 'B) ', 'C) ', 'D) '];
  public newQuestionCorrect: string = 'A';
  public newQuestionRationale: string = '';

  constructor(private studyService: StudyService) { }

  ngOnInit(): void {
    this.loadUniversalFileSystemTree();
  }

  public get filteredStudySentences(): SentenceItem[] {
    return this.studySentences.filter(item => {
      const matchesPin = !this.showOnlyPinnedSentences || !!item.isCoreLovePrinciple;
      const matchesQuery = !this.sentenceSearchQuery.trim() ||
        item.text.toLowerCase().includes(this.sentenceSearchQuery.trim().toLowerCase());
      return matchesPin && matchesQuery;
    });
  }

  public get pinnedSentenceCount(): number {
    return this.studySentences.filter(s => s.isCoreLovePrinciple).length;
  }

  public isHeaderSentence(text: string): boolean {
    return /^#{1,6}\s+/.test((text || '').trim());
  }

  public formatSentenceDisplay(text: string): string {
    return (text || '').replace(/^#{1,6}\s+/, '').trim();
  }

  public loadUniversalFileSystemTree() {
    this.isProcessing = true;
    this.statusMessage = 'Mapping material repository structures...';

    this.studyService.loadExplorerTree(0).subscribe({
      next: (res: any) => {
        this.isProcessing = false;
        this.statusMessage = '';
        this.fileSystemTree = res.tree || [];
      },
      error: (err: any) => {
        this.isProcessing = false;
        this.statusMessage = `❌ Explorer Fault: ${err.error?.error || err.message}`;
      }
    });
  }

  public selectDocumentFromExplorer(file: ExplorerFile) {
    this.selectedFile = file;
    this.isProcessing = true;
    this.sentenceSearchQuery = '';
    this.showOnlyPinnedSentences = false;

    const fetchObservable = file.work_id
      ? this.studyService.getStoredSentences(file.work_id)
      : this.studyService.hydrateAndFetchByPath(file.absolutePath);

    this.statusMessage = file.work_id
      ? 'Loading split-screen textual matrix parameters...'
      : 'Hydrating local markdown file into SQL & generating AI quiz bank...';

    fetchObservable.subscribe({
      next: (fetchRes) => {
        this.isProcessing = false;
        this.statusMessage = '';
        this.activeWorkId = fetchRes.work_id || file.work_id;
        if (this.activeWorkId) {
          file.work_id = this.activeWorkId;
        }
        this.studySentences = fetchRes.data || [];
        this.currentStep = 'study';
      },
      error: (err) => {
        this.isProcessing = false;
        this.statusMessage = `❌ Error: ${err.error?.error || err.message}`;
      }
    });
  }

  public purgeExplorerFile(file: ExplorerFile, event?: Event) {
    if (event) {
      event.stopPropagation();
    }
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
        this.statusMessage = `❌ Delete failed: ${err.error?.error || err.message}`;
      }
    });
  }

  public rehydrateExplorerFile(file: ExplorerFile, event?: Event) {
    if (event) {
      event.stopPropagation();
    }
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
        this.statusMessage = `❌ Re-hydrate failed: ${err.error?.error || err.message}`;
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
        this.statusMessage = `❌ Reset failed: ${err.error?.error || err.message}`;
      }
    });
  }

  public goToStep(step: 'explorer' | 'study' | 'quiz') {
    this.currentStep = step;
    if (step === 'quiz' && this.activeWorkId) {
      this.refreshQuizBankCollection();
    }
  }

  public toggleLovePrinciple(item: SentenceItem) {
    item.isCoreLovePrinciple = !item.isCoreLovePrinciple;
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
        this.currentQuestion = this.liveQuizQuestions.length > 0 ? this.liveQuizQuestions[0] : null;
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
        this.statusMessage = `❌ AI Quiz Generation Failed: ${err.error?.error || err.message}`;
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
        this.newQuestionRationale = '';
        this.statusMessage = 'Custom question audited and added to quiz bank.';
        this.refreshQuizBankCollection();
      },
      error: (err) => {
        this.isProcessing = false;
        this.statusMessage = `❌ Failed to save question: ${err.error?.error || err.message}`;
      }
    });
  }
  public removeQuizQuestion(id: number) {
    if (!this.activeWorkId) return;
    this.studyService.deleteQuizQuestion(id).subscribe({
      next: () => this.refreshQuizBankCollection()
    });
  }

  public selectOptionDirectly(opt: string) {
    this.userResponse = opt;
  }

  public evaluateSelectedAnswer() {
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

  public advanceNextQuestion() {
    this.gradeResult = null;
    this.userResponse = '';
    if (this.liveQuizQuestions.length > 0) {
      this.currentQuestionIndex = (this.currentQuestionIndex + 1) % this.liveQuizQuestions.length;
      this.currentQuestion = this.liveQuizQuestions[this.currentQuestionIndex];
    }
  }
  
}

