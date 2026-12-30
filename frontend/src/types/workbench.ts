export type ProjectSourceType = 'pdf' | 'pptx' | 'docx' | 'text' | 'image' | 'web_url' | 'uploaded_media' | 'course' | 'external_video';
export type ProjectSourceStatus = 'pending' | 'processing' | 'ready' | 'failed';
export type WorkbenchAnchorType = 'page' | 'slide' | 'section' | 'timestamp';

interface ChunkLocator {
  anchor_type: WorkbenchAnchorType;
  locator_label: string;
  heading: string;
  chunk_index: number;
  page_number: number | null;
  slide_number: number | null;
  start_seconds: number | null;
  end_seconds: number | null;
}

export interface ProjectSourceChunk extends ChunkLocator {
  id: number;
  content: string;
  token_estimate: number;
  metadata: Record<string, unknown>;
}

export interface ProjectSourceSummary {
  id: string;
  project_id: number;
  source_type: ProjectSourceType;
  title: string;
  mime_type: string;
  file_size: number;
  source_url: string;
  course_id: number | null;
  companion_course_id: number | null;
  external_key: string;
  status: ProjectSourceStatus;
  error_message: string;
  is_selected: boolean;
  is_primary?: boolean;
  summary: string;
  unit_count: number;
  word_count: number;
  build_chunk_count?: number;
  build_char_count?: number;
  aligned_atom_count?: number;
  duration_seconds: number;
  metadata: Record<string, unknown> & {
    platform?: string;
    external_id?: string;
    part?: number;
  };
  file_preview_url: string | null;
  companion_play_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectSourceDetail extends ProjectSourceSummary {
  reading_position?: Pick<SourceAnchor, 'pageNumber' | 'chunkId'>;
  questions?: { id: number; conversation_id: string; text: string; passage: SourcePassage }[];
  chunks: ProjectSourceChunk[];
}

export interface ProjectSourceCounts {
  project_id: number;
  total_count: number;
  selected_count: number;
  ready_count: number;
}

export interface ProjectSourceList extends ProjectSourceCounts {
  sources: ProjectSourceSummary[];
}

export interface WorkbenchCitation extends ChunkLocator {
  cite_key: string;
  index: number;
  source_id: string;
  source_title: string;
  source_updated_at?: string;
  source_type: ProjectSourceType;
  chunk_id: number;
  quote: string;
  companion_url: string | null;
  line?: number;
  chunk_line?: number;
}

export interface WorkbenchOverview {
  overview: string;
  suggested_questions: string[];
  source_signature: string;
}

export type PageRegion = [number, number, number, number];
export type SourcePassage = SourceAnchor & { updated: string };

export interface SourceAnchor {
  span?: [number, number];
  region?: PageRegion;
  sourceId: string;
  blockId?: number;
  chunkId?: number;
  chunkIndex?: number;
  pageNumber?: number | null;
  slideNumber?: number | null;
  startSeconds?: number | null;
  quote?: string;
  line?: number;
  chunkLine?: number;
}

export type StudioMarkdownKind = 'study_guide' | 'briefing' | 'faq';
export type StudioKind = StudioMarkdownKind | 'flashcards' | 'quiz';
export type FlashcardMastery = 'unseen' | 'learning' | 'mastered';

export interface StudioFlashcard {
  id: string;
  front: string;
  back: string;
  hint: string;
  cite_key: string;
  mastery: FlashcardMastery;
}

export type StudioQuizQuestion = { id: string; prompt: string; cite_key: string } & (
  | { type: 'single_choice'; options: string[] }
  | { type: 'subjective' }
);

export type StudioQuizAnswer = { question_id: string; answer: number | string };

export interface StudioQuizResult {
  question_id: string;
  answer: StudioQuizAnswer['answer'] | null;
  correct_answer: StudioQuizAnswer['answer'];
  score: number;
  max_score: number;
  explanation: string;
  feedback: string;
  citation: WorkbenchCitation;
}

export interface StudioQuizAttempt {
  platform_calls?: number;
  score: number;
  max_score: number;
  results: StudioQuizResult[];
  submitted_at: string;
}

interface StudioArtifactDetails {
  id: string;
  title: string;
  error_message: string;
  source_ids: string[];
  content_markdown: string;
  linked_note: number | null;
  created_at: string;
  updated_at: string;
}

export type StudioArtifact = StudioArtifactDetails & (
  | { status: 'generating'; kind: StudioKind }
  | { status: 'failed'; kind: StudioKind }
  | ({ status: 'ready' } & (
    | { kind: StudioMarkdownKind; citations: WorkbenchCitation[] }
    | { kind: 'flashcards'; citations: WorkbenchCitation[]; structured_payload: { cards: StudioFlashcard[] } }
    | { kind: 'quiz'; structured_payload: { questions: StudioQuizQuestion[]; latest_attempt?: StudioQuizAttempt } }
  ))
);

export interface ProjectNote {
  id: number;
  notebook_id: number;
  title: string;
  content: string;
  version: number;
  updated_at: string;
}

export type ProjectQuestionBankStatus = 'pending' | 'processing' | 'ready' | 'partial' | 'failed';
export type ProjectQuestionType = 'single_choice' | 'multiple_choice' | 'true_false' | 'fill_blank' | 'subjective';
export type QuestionAnswerValue = string | string[] | null;

export interface ProjectQuestionOption {
  key: string;
  text: string;
}

export interface ProjectQuestionRubricPoint {
  criterion: string;
  keywords: string[];
}

export interface ProjectQuestionProgress {
  last_answer: QuestionAnswerValue;
  is_correct: boolean | null;
  last_score: number | null;
  last_feedback: string;
  last_grading_method: string;
  attempt_count: number;
  wrong_count: number;
  is_favorite: boolean;
  user_note: string;
  last_answered_at: string | null;
}

export interface ProjectQuestionItemDetail {
  id: string;
  order_index: number;
  number_label: string;
  section_title: string;
  question_type: ProjectQuestionType;
  material_stem: string;
  prompt: string;
  options: ProjectQuestionOption[];
  correct_answer: QuestionAnswerValue;
  has_official_answer: boolean;
  explanation: string;
  rubric: ProjectQuestionRubricPoint[];
  has_figure: boolean;
  figure_url: string | null;
  figure_caption: string;
  source_id: string | null;
  source_chunk_id: number | null;
  source_page: number | null;
  source_locator: string;
  source_quote: string;
  confidence: number;
  is_edited: boolean;
  progress: ProjectQuestionProgress;
}

export interface ProjectQuestionExamResultRow {
  item_id: string;
  answer: QuestionAnswerValue;
  correct_answer: QuestionAnswerValue;
  is_correct: boolean | null;
  score: number | null;
  max_score: number;
  grading_method: string;
  feedback: string;
}

export interface ProjectQuestionExamDetail {
  platform_calls?: number;
  items?: ProjectQuestionItemDetail[] | null;
  id: string;
  duration_seconds: number;
  score: number;
  max_score: number;
  correct_count: number;
  answered_count: number;
  total_count: number;
  results: ProjectQuestionExamResultRow[];
  created_at: string;
}

export interface ProjectQuestionBankSummary {
  platform_calls?: number;
  id: string;
  project_id: number;
  title: string;
  status: ProjectQuestionBankStatus;
  error_message: string;
  source_ids: string[];
  answer_source_ids: string[];
  total_units: number;
  processed_units: number;
  question_count: number;
  answered_count: number;
  correct_count: number;
  wrong_count: number;
  favorite_count: number;
  schema_version: string;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ProjectQuestionBankDetail extends ProjectQuestionBankSummary {
  items: ProjectQuestionItemDetail[];
  recent_exams: ProjectQuestionExamDetail[];
}

export interface QuestionAnswerResponse {
  item_id: string;
  is_correct: boolean | null;
  score: number | null;
  max_score: number;
  grading_method: string;
  feedback: string;
  correct_answer: QuestionAnswerValue;
  explanation: string;
  progress: ProjectQuestionProgress;
}
