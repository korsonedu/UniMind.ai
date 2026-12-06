export interface KnowledgePoint {
  id: number;
  code: string;
  name: string;
  level: string;
  description: string;
  parent: number | null;
  children: KnowledgePoint[];
  order: number;
  questions_count: number;
  prefix_category?: string;
}

export interface QuizQuestion {
  id: number;
  text: string;
  q_type: 'objective' | 'subjective';
  subjective_type: string | null;
  difficulty: number;
  difficulty_level: string;
  difficulty_level_display: string;
  options: string[];
  knowledge_point: number | null;
  knowledge_point_detail: KnowledgePoint | null;
  is_favorite: boolean;
  is_mastered: boolean;
  correct_answer?: string;
  ai_answer?: string;
  grading_points?: string;
}

export interface Article {
  author_display_name: string;
  views: number;
  excerpt?: string;
  view_count?: number;
  knowledge_point_name?: string;
  id: number;
  title: string;
  content: string;
  cover_image: string | null;
  description?: string;
  knowledge_point: number | null;
  tags: string[];
  author: number;
  created_at: string;
  updated_at: string;
}

export interface Album {
  id: number;
  name: string;
  description: string;
  cover_image: string | null;
  course_count: number;
  courses: { id: number; title: string; cover_image: string | null }[];
  created_at: string;
}

export interface Course {
  id: number;
  title: string;
  description: string;
  album: Album | null;
  module: number | null;
  module_name: string;
  subject_name?: string;
  module_sort_order: number;
  album_obj?: number;
  knowledge_point: number | null;
  cover_image: string | null;
  video_file: string | null;
  courseware: string | null;
  reference_materials: string | null;
  ai_outline_enabled: boolean;
  is_workbench_companion?: boolean;
  sort_order: number;
  tags: { id: number; name: string; slug: string }[];
  progress: { last_position: number; is_finished: boolean } | null;
  created_at: string;
  updated_at: string;
}

export interface Bot {
  id: number;
  name: string;
  avatar: string | null;
  bot_type: 'planner' | 'exam_generator';
  is_active: boolean;
}

export interface GeneratedQuestion {
  question: string;
  q_type: string;
  subjective_type?: string | null;
  options?: string[] | Record<string, string> | null;
  answer?: string;
  answer_preview?: string;
  grading_points?: string[] | null;
  difficulty_level: string;
  kp_name: string;
  kp_code?: string;
  kp_id?: number;
}
