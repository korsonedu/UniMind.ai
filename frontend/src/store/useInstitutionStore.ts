import { create } from 'zustand';
import api from '@/lib/api';
import { queryClient } from '@/lib/queryClient';
import { queryKeys } from '@/lib/queryKeys';

interface InstitutionState {
  isPlatformAdmin: boolean;
  hasCourseCatalog: boolean;
  features: string[];
  loading: boolean;
  featuresError: boolean;

  fetchFeatures: () => Promise<void>;
  hasFeature: (feature: string) => boolean;
  clear: () => void;
}

let accessGeneration = 0;

export const useInstitutionStore = create<InstitutionState>((set, get) => ({
  isPlatformAdmin: false,
  hasCourseCatalog: false,
  features: [],
  loading: true,
  featuresError: false,

  fetchFeatures: async () => {
    const generation = accessGeneration;
    const state = get();
    const isInitial = state.features.length === 0 && !state.isPlatformAdmin;
    if (isInitial) {
      set({ loading: true });
    }
    try {
      const data = await queryClient.fetchQuery({
        queryKey: queryKeys.institution.features,
        queryFn: ({ signal }) => api.get('/users/institution/me/features/', { signal }).then(r => r.data),
        staleTime: 0,
      });
      if (generation !== accessGeneration) return;
      set({
        isPlatformAdmin: data.is_platform_admin,
        hasCourseCatalog: data.has_course_catalog === true,
        features: data.features || [],
        loading: false,
        featuresError: false,
      });
    } catch {
      if (generation !== accessGeneration) return;
      console.error('Fetch institution features failed');
      set({ loading: false, featuresError: true });
    }
  },

  hasFeature: (feature: string) => {
    const { features, loading, featuresError } = get();
    if (loading || featuresError) return false;
    return features.includes(feature);
  },

  clear: () => {
    accessGeneration++;
    void queryClient.cancelQueries({ queryKey: queryKeys.institution.features });
    queryClient.removeQueries({ queryKey: queryKeys.institution.features });
    set({
      isPlatformAdmin: false,
      hasCourseCatalog: false,
      features: [],
      loading: true,
      featuresError: false,
    });
  },
}));

// Feature keys returned by backend users.learning.LEARNING_FEATURES.
export const FEATURES = {
  AI_ASSISTANT: 'ai.assistant',
  QUIZ_MANUAL: 'quiz.manual',
  QUIZ_EXAM: 'quiz.exam',
  MEMORIX_REVIEW: 'memorix.review',
  WRONG_REVIEW: 'wrong.review',
  BASIC_STATS: 'basic.stats',
  FULL_REPORT: 'full.report',
  COURSE_VIDEO: 'course.video',
  VIDEO_OUTLINE: 'video.outline',
  PDF_MOCK: 'pdf.mock',
} as const;
