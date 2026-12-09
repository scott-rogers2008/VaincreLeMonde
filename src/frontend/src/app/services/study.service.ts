// src/frontend/src/app/services/study.service.ts
import { Injectable } from '@angular/core';
import { HttpClient, HttpHeaders } from '@angular/common/http';
import { Observable } from 'rxjs';
import { CookieService } from 'ngx-cookie-service';

@Injectable({
  providedIn: 'root'
})
export class StudyService {
  private baseIngestUrl = 'http://127.0.0.1:8000/study/ingest/';
  private baseFetchUrl = 'http://127.0.0.1:8000/study/fetch/';
  private baseExplorerUrl = 'http://127.0.0.1:8000/study/explorer/list/';
  private baseAnnotationsUrl = 'http://127.0.0.1:8000/study/annotations/';

  constructor(private http: HttpClient, private cookieService: CookieService) { }

  private getAuthHeaders(): HttpHeaders {
    return new HttpHeaders({
      'Content-Type': 'application/json',
      'X-CSRFToken': this.cookieService.get('csrftoken')
    });
  }

  public processTalkContent(
    talkUrl: string,
    targetLanguage: string,
    customFilename?: string,
    audioUrl?: string
  ): Observable<any> {
    const payload = {
      url: talkUrl,
      language: targetLanguage,
      filename: customFilename || '',
      audio_url: audioUrl || ''
    };
    return this.http.post(this.baseIngestUrl, payload, { headers: this.getAuthHeaders() });
  }

  public getStoredSentences(workId: number): Observable<any> {
    return this.http.get(`${this.baseFetchUrl}?work_id=${workId}`);
  }

  public hydrateAndFetchByPath(absolutePath: string): Observable<any> {
    return this.http.get(`${this.baseFetchUrl}?path=${encodeURIComponent(absolutePath)}`);
  }

  public purgeStudyWork(workId: number): Observable<any> {
    return this.http.delete(`${this.baseFetchUrl}?work_id=${workId}`, { headers: this.getAuthHeaders() });
  }

  public resetAllStudyWorks(): Observable<any> {
    return this.http.delete(`${this.baseFetchUrl}?reset_all=true`, { headers: this.getAuthHeaders() });
  }

  public createStudyAnnotation(payload: {
    work_id: number;
    block_type: 'NOTE' | 'HIGHLIGHT' | 'VERBATIM_QUOTE' | 'CUSTOM_BLOCK';
    label?: string;
    selected_text?: string;
    note_body?: string;
    start_sentence_order?: number | null;
    end_sentence_order?: number | null;
    time_start?: number | null;
    time_end?: number | null;
  }): Observable<any> {
    return this.http.post(this.baseAnnotationsUrl, payload, { headers: this.getAuthHeaders() });
  }

  public updateStudyAnnotation(payload: {
    id: number;
    block_type: 'NOTE' | 'HIGHLIGHT' | 'VERBATIM_QUOTE' | 'CUSTOM_BLOCK';
    label: string;
    selected_text: string;
    note_body: string;
  }): Observable<any> {
    return this.http.put(this.baseAnnotationsUrl, payload, { headers: this.getAuthHeaders() });
  }

  public deleteStudyAnnotation(id: number): Observable<any> {
    return this.http.delete(`${this.baseAnnotationsUrl}?id=${id}`, { headers: this.getAuthHeaders() });
  }

  public loadQuizBank(workId: number): Observable<any> {
    return this.http.get(`${this.baseFetchUrl}quiz/bank/?work_id=${workId}`);
  }

  public generateAiQuizBatch(workId: number): Observable<any> {
    return this.http.post(
      `${this.baseFetchUrl}quiz/bank/`,
      { work_id: workId, action: 'generate_ai_batch' },
      { headers: this.getAuthHeaders() }
    );
  }

  public recordQuizAttempt(workId: number, topic: string, score: number): Observable<any> {
    return this.http.post(
      `${this.baseFetchUrl}quiz/bank/`,
      { work_id: workId, action: 'record_attempt', topic, score },
      { headers: this.getAuthHeaders() }
    );
  }

  public createQuizQuestion(questionPayload: any): Observable<any> {
    return this.http.post(`${this.baseFetchUrl}quiz/bank/`, questionPayload, { headers: this.getAuthHeaders() });
  }

  public deleteQuizQuestion(id: number): Observable<any> {
    return this.http.delete(`${this.baseFetchUrl}quiz/bank/?id=${id}`, { headers: this.getAuthHeaders() });
  }

  public loadExplorerTree(id: number): Observable<any> {
    return this.http.get(`${this.baseExplorerUrl}?id=${id}`, { headers: this.getAuthHeaders() });
  }
}
